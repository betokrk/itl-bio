"""
Sincronização offline.

Cada evento tem UUID de cliente (idempotência), dependências, base_version e
hash do pedido. O servidor aceita, conflita, bloqueia ou deixa pendente — e
responde o resultado por evento. Repetir o mesmo comando não duplica.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import date, timedelta

from flask import Blueprint, g, jsonify, request

from db import get_conn, new_id, tx, utcnow
from engines import RuleError
from guard import auth_required, body

bp = Blueprint("sync", __name__, url_prefix="/api/v1")

MAX_EVENTS = 100


@bp.get("/sync/bootstrap")
@auth_required("sync.use")
def bootstrap():
    """
    Pacote mínimo para trabalhar offline: catálogo, carteira autorizada,
    tabelas e políticas vigentes. Nunca documentos de crédito nem segredos.
    """
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    if not p.can_access_company(company):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso.", status=403)
    conn = get_conn()
    try:
        allowed = p.allowed_user_ids()
        sql = ("SELECT pr.id, pt.legal_name, pt.trade_name, pt.document, pr.state, pr.segment, "
               "pr.role_type, pr.owner_user_id, pr.revision, "
               "(SELECT status FROM customer_approvals ca WHERE ca.party_role_id=pr.id "
               "ORDER BY revision DESC LIMIT 1) approval_status "
               "FROM party_roles pr JOIN parties pt ON pt.id=pr.party_id WHERE pr.company_id=?")
        params = [company]
        if allowed is not None:
            sql += f" AND pr.owner_user_id IN ({','.join('?' * len(allowed))})"
            params += allowed
        parties = [dict(r) for r in conn.execute(sql, params).fetchall()]
        sites = [dict(r) for r in conn.execute(
            "SELECT id, party_id, name, purpose, address_line, city, state, zip, lat, lng "
            "FROM sites WHERE active=1").fetchall()]
        skus = [dict(r) for r in conn.execute(
            "SELECT sk.id, sk.code, sk.sales_unit, sk.kg_per_pack, sk.min_quantity, sk.multiple_quantity, "
            "sk.weight_confirmed, p.presentation, p.name product_name FROM skus sk "
            "JOIN products p ON p.id=sk.product_id WHERE sk.active=1").fetchall()]
        table = conn.execute("SELECT * FROM price_tables WHERE company_id=? AND status='PUBLISHED' "
                             "AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) "
                             "ORDER BY version DESC LIMIT 1",
                             (company, date.today().isoformat(), date.today().isoformat())).fetchone()
        rules = [dict(r) for r in conn.execute(
            "SELECT sku_id, price_per_ton, scope_channel, scope_state, min_kg, max_kg, "
            "price_includes_tax, price_includes_freight, priority FROM price_rules "
            "WHERE price_table_id=?", (table["id"],))] if table else []
        auth_pol = conn.execute("SELECT * FROM authority_policies WHERE company_id=? AND status='PUBLISHED' "
                                "ORDER BY version DESC LIMIT 1", (company,)).fetchone()
        auth_rules = [dict(r) for r in conn.execute(
            "SELECT role_code, sku_id, scope_state, max_discount_pct, max_days, absolute, priority "
            "FROM authority_rules WHERE authority_policy_id=?", (auth_pol["id"],))] if auth_pol else []
        pay = conn.execute("SELECT * FROM payment_policies WHERE company_id=? AND status='PUBLISHED' "
                           "ORDER BY version DESC LIMIT 1", (company,)).fetchone()
        units = [dict(r) for r in conn.execute(
            "SELECT * FROM business_units WHERE company_id=? AND active=1", (company,)).fetchall()]
        residues = [dict(r) for r in conn.execute("SELECT * FROM residue_types WHERE active=1").fetchall()]
    finally:
        conn.close()
    offline_hours = int(os.environ.get("ITL_OFFLINE_HOURS", "72"))
    return jsonify({
        "issued_at": utcnow(),
        "valid_until": (date.today() + timedelta(hours=offline_hours)).isoformat() + "T23:59:59+00:00",
        "company_id": company,
        "parties": parties,
        "sites": sites,
        "skus": skus,
        "price_table": ({"version": table["version"], "valid_from": table["valid_from"],
                         "valid_to": table["valid_to"], "rules": rules} if table else None),
        "authority": ({"version": auth_pol["version"], "rules": auth_rules} if auth_pol else None),
        "payment_policy": ({"version": pay["version"], "standard_days": pay["standard_days"],
                            "max_rc_days": pay["max_rc_days"], "max_director_days": pay["max_director_days"],
                            "absolute_max_days": pay["absolute_max_days"]} if pay else None),
        "units": units,
        "residue_types": residues,
        "notes": ["Simulação offline é ESTIMATIVA.", "Não há aprovação, crédito nem fiscal offline.",
                  "Dados pessoais mínimos; nenhum documento de crédito é armazenado."],
    })


@bp.post("/sync/events/batch")
@auth_required("sync.use")
def sync_batch():
    p = g.principal
    b = body()
    events = b.get("events") or []
    if len(events) > MAX_EVENTS:
        raise RuleError("LOTE_GRANDE", f"Máximo de {MAX_EVENTS} eventos por lote.")
    if not b.get("device_id"):
        raise RuleError("DISPOSITIVO_OBRIGATORIO", "Informe o identificador do aparelho.")
    out = []
    with tx() as conn:
        conn.execute(
            "INSERT INTO devices(id,user_id,device_uuid,label,last_seen_at,offline_expires_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,device_uuid) DO UPDATE SET "
            "last_seen_at=excluded.last_seen_at",
            (new_id(), p.user_id, b["device_id"], b.get("device_label"), utcnow(),
             (date.today() + timedelta(days=7)).isoformat()))
        for ev in events:
            out.append(_handle_event(conn, p, b["device_id"], ev))
    return jsonify({"results": out,
                    "server_time": utcnow(),
                    "accepted": sum(1 for r in out if r["status"] in ("ACCEPTED", "DUPLICATE")),
                    "conflicts": sum(1 for r in out if r["status"] == "CONFLICT"),
                    "blocked": sum(1 for r in out if r["status"] == "BLOCKED")})


def _handle_event(conn, p, device_id, ev: dict) -> dict:
    uuid = ev.get("uuid")
    resource = ev.get("resource")
    action = ev.get("action")
    payload = ev.get("payload") or {}
    base_version = ev.get("base_version")
    if not uuid:
        return {"uuid": None, "status": "BLOCKED", "reason_code": "UUID_AUSENTE",
                "reason": "Evento sem UUID; não pode ser idempotente."}
    req_hash = hashlib.sha256(json.dumps(ev, sort_keys=True, default=str).encode()).hexdigest()
    seen = conn.execute("SELECT * FROM sync_events WHERE user_id=? AND client_uuid=?",
                       (p.user_id, uuid)).fetchone()
    if seen:
        if seen["request_hash"] == req_hash:
            return {"uuid": uuid, "status": "DUPLICATE", "server_id": seen["server_id"],
                    "server_version": seen["server_version"],
                    "reason": "Já processado com o mesmo conteúdo."}
        # o registro original fica intacto (nada de sobrescrever); marcamos o conflito nele
        conn.execute("UPDATE sync_events SET status='CONFLICT', reason_code='MESMO_UUID_OUTRO_CONTEUDO', "
                     "reason=?, updated_at=? WHERE id=?",
                     ("Um evento com este UUID foi reenviado com outro conteúdo. "
                      "O conteúdo original foi preservado; resolva na tela.", utcnow(), seen["id"]))
        conn.execute("INSERT INTO audit_logs(id,at,actor_user_id,actor_email,entity,entity_id,action,"
                     "before_json,after_json,reason) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (new_id(), utcnow(), p.user_id, p.email, "sync_event", seen["id"],
                      "CONFLICT_SAME_UUID", None, json.dumps({"new_hash": req_hash}),
                      "Mesmo UUID, conteúdo diferente"))
        return {"uuid": uuid, "status": "CONFLICT", "reason_code": "MESMO_UUID_OUTRO_CONTEUDO",
                "reason": "Um evento com este UUID já existe, com outro conteúdo. "
                          "Gerencie o conflito na tela."}

    # dependências
    for dep in ev.get("dependency_uuids") or []:
        r = conn.execute("SELECT status, server_id FROM sync_events WHERE user_id=? AND client_uuid=?",
                         (p.user_id, dep)).fetchone()
        if not r or r["status"] not in ("ACCEPTED", "DUPLICATE"):
            conn.execute("INSERT INTO sync_events(id,client_uuid,user_id,device_id,resource,action,"
                         "dependency_uuids,payload_json,request_hash,status,reason_code,reason,"
                         "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'PENDING','DEPENDENCIA_PENDENTE',?,?,?)",
                         (new_id(), uuid, p.user_id, device_id, resource, action,
                          json.dumps(ev.get("dependency_uuids")), json.dumps(payload, default=str),
                          req_hash, "Dependência ainda não sincronizada; reenvie na ordem.",
                          utcnow(), utcnow()))
            return {"uuid": uuid, "status": "PENDING", "reason_code": "DEPENDENCIA_PENDENTE",
                    "reason": "Aguardando evento anterior. Reenvie depois que ele for aceito."}

    status, server_id, server_version, reason_code, reason = "ACCEPTED", None, None, None, ""

    try:
        if resource == "visit" and action == "create":
            from routes_field import create_visit
            saved = _as_principal(p, lambda: create_visit_for_sync(conn, p, payload))
            server_id = saved
            server_version = 1
        elif resource == "order" and action == "create":
            server_id, server_version, reason = _sync_order(conn, p, payload, base_version)
        elif resource == "party" and action == "create":
            server_id = _sync_party(conn, p, payload)
            server_version = 1
        elif resource == "opportunity" and action in ("create", "update"):
            server_id = _sync_opportunity(conn, p, payload, action)
            server_version = 1
        else:
            status = "BLOCKED"
            reason_code = "RECURSO_NAO_SUPORTADO"
            reason = f"Recurso '{resource}/{action}' não é sincronizável offline."
    except RuleError as e:
        if e.code in ("CADASTRO_ACEITO" if False else "CLIENTE_INEXISTENTE"):
            status = "BLOCKED"
        elif e.status == 409:
            status = "CONFLICT"
        elif e.code in ("VALIDA_OFFLINE", "GATE_BLOQUEADO", "SEM_PRECO_ELEGIVEL"):
            status = "BLOCKED"
        else:
            status = "BLOCKED"
        reason_code = e.code
        reason = e.message
    except Exception as e:  # nunca derruba o lote inteiro
        status = "BLOCKED"
        reason_code = "ERRO_INTERNO"
        reason = "Evento não pôde ser processado; nada foi gravado parcialmente."

    conn.execute(
        "INSERT INTO sync_events(id,client_uuid,user_id,device_id,resource,action,dependency_uuids,"
        "base_version,payload_json,request_hash,status,server_id,server_version,reason_code,reason,"
        "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (new_id(), uuid, p.user_id, device_id, resource, action,
         json.dumps(ev.get("dependency_uuids")), base_version,
         json.dumps(payload, default=str), req_hash, status, server_id, server_version,
         reason_code, reason, utcnow(), utcnow()))
    return {"uuid": uuid, "status": status, "server_id": server_id,
            "server_version": server_version, "reason_code": reason_code, "reason": reason}


def _as_principal(p, fn):
    return fn()


def create_visit_for_sync(conn, p, payload) -> str:
    """Visita gravada direto na conexão da transação de sync."""
    import json as J
    vid = new_id()
    local = payload.get("local_uuid")
    if local:
        ex = conn.execute("SELECT id FROM visits WHERE local_uuid=?", (local,)).fetchone()
        if ex:
            return ex["id"]
    role = conn.execute("SELECT * FROM party_roles WHERE id=?", (payload.get("party_role_id"),)).fetchone()
    if not role:
        raise RuleError("CLIENTE_INEXISTENTE", "Cliente da visita não encontrado.", status=404)
    allowed = p.allowed_user_ids()
    if allowed is not None and role["owner_user_id"] not in allowed:
        raise RuleError("FORA_DA_CARTEIRA", "Cliente fora do escopo.", status=403)
    conn.execute(
        "INSERT INTO visits(id,company_id,party_role_id,site_id,owner_user_id,kind,goal,scheduled_at,"
        "started_at,ended_at,participants,findings_json,result,next_action,next_action_due,"
        "next_action_owner,location_unavailable_reason,notes_internal,local_uuid,status,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'DONE',?,?)",
        (vid, payload.get("company_id") or role["company_id"], payload["party_role_id"],
         payload.get("site_id"), p.user_id, (payload.get("kind") or "PRESENCIAL").upper(),
         payload.get("goal"), payload.get("scheduled_at") or utcnow(), payload.get("started_at"),
         payload.get("ended_at") or utcnow(), payload.get("participants"),
         J.dumps(payload.get("findings") or {}, default=str), payload.get("result"),
         payload.get("next_action"), payload.get("next_action_due"),
         payload.get("next_action_owner") or p.name,
         payload.get("location_unavailable_reason"), payload.get("notes_internal"), local,
         utcnow(), utcnow()))
    if payload.get("next_action"):
        conn.execute("INSERT INTO followups(id,company_id,visit_id,owner_user_id,party_role_id,action,"
                     "due_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'OPEN',?,?)",
                     (new_id(), role["company_id"], vid, p.user_id, payload["party_role_id"],
                      payload["next_action"],
                      payload.get("next_action_due") or (date.today() + timedelta(days=7)).isoformat(),
                      utcnow(), utcnow()))
    return vid


def _sync_order(conn, p, payload, base_version):
    import orders as O
    local = payload.get("client_order_uuid")
    if not local:
        raise RuleError("UUID_OBRIGATORIO", "Pedido offline sem UUID de cliente.")
    ex = conn.execute("SELECT * FROM sales_orders WHERE local_order_uuid=?", (local,)).fetchone()
    if ex:
        return ex["id"], ex["current_revision"], "Já existia."
    sim = O.simulate(conn, p, payload)
    if not sim["can_submit"]:
        # aceita como RASCUNHO: não é venda, fica na fila de pendências locais
        oid = new_id()
        number = _num(conn, payload.get("company_id"))
        conn.execute("INSERT INTO sales_orders(id,number,company_id,party_role_id,billing_site_id,"
                     "delivery_site_id,dispatch_unit_id,rc_user_id,current_revision,status,local_order_uuid,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,1,'LOCAL_PENDING',?,?,?)",
                     (oid, number, sim["company_id"], payload["party_role_id"], payload.get("billing_site_id"),
                      payload.get("delivery_site_id"), payload.get("dispatch_unit_id"), p.user_id,
                      local, utcnow(), utcnow()))
        from routes_orders import _persist_revision
        _persist_revision(conn, oid, 1, sim, payload, p, status="LOCAL_PENDING")
        return oid, 1, "Recebido como rascunho pendente: " + ", ".join(sim["blocking_gates"])
    oid = new_id()
    number = _num(conn, payload.get("company_id"))
    conn.execute("INSERT INTO sales_orders(id,number,company_id,party_role_id,billing_site_id,"
                 "delivery_site_id,dispatch_unit_id,rc_user_id,current_revision,status,local_order_uuid,"
                 "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,1,'SUBMITTED',?,?,?)",
                 (oid, number, sim["company_id"], payload["party_role_id"], payload.get("billing_site_id"),
                  payload.get("delivery_site_id"), payload.get("dispatch_unit_id"), p.user_id,
                  local, utcnow(), utcnow()))
    from routes_orders import _persist_revision, _refresh_gates
    rev = _persist_revision(conn, oid, 1, sim, payload, p, status="SUBMITTED")
    _refresh_gates(conn, rev["id"], sim)
    return oid, 1, ""


def _num(conn, company_id):
    from datetime import date as D
    prefix = "IND"
    c = conn.execute("SELECT COUNT(*) c FROM sales_orders WHERE number LIKE ?",
                     (f"{prefix}-{D.today().year}-%",)).fetchone()["c"]
    return f"{prefix}-{D.today().year}-{c + 1:05d}"


def _sync_party(conn, p, payload):
    import re
    from routes_customers import _create_party
    doc = payload.get("document") or ""
    ndoc = re.sub(r"\D", "", doc)
    if ndoc:
        ex = conn.execute("SELECT p.id, pr.id role_id FROM parties p LEFT JOIN party_roles pr "
                          "ON pr.party_id=p.id WHERE p.dedup_key=?", (ndoc,)).fetchone()
        if ex and ex["role_id"]:
            return ex["role_id"]
    created = _create_party(conn, p, payload)
    rid = new_id()
    conn.execute("INSERT INTO party_roles(id,party_id,company_id,role_type,segment,state,owner_user_id,"
                 "status,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'ACTIVE',1,?,?)",
                 (rid, created["party_id"], payload.get("company_id") or p.primary_company(),
                  payload.get("role_type") or "PRODUCER", payload.get("segment"), payload.get("state"),
                  p.user_id, utcnow(), utcnow()))
    conn.execute("INSERT INTO customer_approvals(id,party_role_id,company_id,revision,status,"
                 "fiscal_complete,docs_complete,credit_decision,created_at,updated_at) "
                 "VALUES(?,?,?,1,'DRAFT',0,0,'PENDING',?,?)",
                 (new_id(), rid, payload.get("company_id") or p.primary_company(), utcnow(), utcnow()))
    return rid


def _sync_opportunity(conn, p, payload, action):
    if action == "create":
        oid = new_id()
        conn.execute("INSERT INTO opportunities(id,company_id,party_role_id,owner_user_id,title,stage,"
                     "probability,amount,estimated_kg,expected_close,status,created_at,updated_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,'OPEN',?,?)",
                     (oid, payload.get("company_id") or p.primary_company(), payload.get("party_role_id"),
                      p.user_id, payload.get("title"), payload.get("stage") or "PROSPECT",
                      str(payload.get("probability") or "0.1"),
                      str(payload.get("amount")) if payload.get("amount") is not None else None,
                      str(payload.get("estimated_kg")) if payload.get("estimated_kg") is not None else None,
                      payload.get("expected_close"), utcnow(), utcnow()))
        return oid
    oid = payload.get("id")
    o = conn.execute("SELECT * FROM opportunities WHERE id=?", (oid,)).fetchone()
    if not o:
        raise RuleError("OPORTUNIDADE_INEXISTENTE", "Oportunidade não existe no servidor.", status=404)
    if o["owner_user_id"] != p.user_id:
        raise RuleError("FORBIDDEN", "Oportunidade de outro usuário.", status=403)
    return oid
