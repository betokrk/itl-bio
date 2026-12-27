"""Simulação, pedido, gates, decisões, liberação administrativa e PDF."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal

from flask import Blueprint, Response, g, jsonify, request

import auth as A
import orders as O
from db import get_conn, money, new_id, qkg, s, tx, utcnow
from engines import Conflict, RuleError, customer_state
from guard import auth_required, body

bp = Blueprint("orders", __name__, url_prefix="/api/v1")


def _can_see(principal, order_row) -> bool:
    allowed = principal.allowed_user_ids()
    if allowed is None:
        return True
    return order_row["rc_user_id"] in allowed


def _order_row(conn, order_id):
    r = conn.execute(
        "SELECT so.*, pt.legal_name, pt.trade_name, pt.document, u.name rc_name, c.trade_name company_name "
        "FROM sales_orders so JOIN party_roles pr ON pr.id=so.party_role_id "
        "JOIN parties pt ON pt.id=pr.party_id JOIN users u ON u.id=so.rc_user_id "
        "JOIN companies c ON c.id=so.company_id WHERE so.id=?", (order_id,)).fetchone()
    return dict(r) if r else None


@bp.post("/quotes/simulate")
@auth_required("quote.simulate", "order.create")
def simulate():
    b = body()
    with tx() as conn:
        out = O.simulate(conn, g.principal, b)
    return jsonify(out)


@bp.post("/orders")
@auth_required("order.create")
def create_order():
    p = g.principal
    b = body()
    local_uuid = b.get("client_order_uuid")
    if not local_uuid:
        raise RuleError("UUID_OBRIGATORIO",
                        "Todo pedido precisa de um identificador de cliente (idempotência).")
    idem = hashlib.sha256(json.dumps(b, sort_keys=True, default=str).encode()).hexdigest()
    with tx() as conn:
        ex = conn.execute("SELECT id, number FROM sales_orders WHERE local_order_uuid=?", (local_uuid,)).fetchone()
        if ex:
            return jsonify({"ok": True, "duplicate": True, "order_id": ex["id"], "number": ex["number"]})
        sim = O.simulate(conn, p, b)
        company_id = sim["company_id"]
        number = _next_number(conn, company_id)
        oid = new_id()
        conn.execute(
            "INSERT INTO sales_orders(id,number,company_id,party_role_id,billing_site_id,delivery_site_id,"
            "dispatch_unit_id,rc_user_id,current_revision,status,local_order_uuid,client_created_at,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,1,'DRAFT',?,?,?,?)",
            (oid, number, company_id, b["party_role_id"], b.get("billing_site_id"),
             b.get("delivery_site_id"), b.get("dispatch_unit_id"), p.user_id, local_uuid,
             b.get("created_at_client"), utcnow(), utcnow()))
        rev = _persist_revision(conn, oid, 1, sim, b, p, status="DRAFT")
        A.audit(conn, p, company_id, "sales_order", oid, "CREATE", after={"number": number},
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "order_id": oid, "number": number, "revision": 1,
                    "revision_id": rev["id"], "status": "DRAFT", "simulation": sim}), 201


def _next_number(conn, company_id) -> str:
    y = date.today().year
    prefix = "IND" if conn.execute("SELECT business_type FROM companies WHERE id=?",
                                   (company_id,)).fetchone()["business_type"] == "INDUSTRIAL" else "SER"
    c = conn.execute("SELECT COUNT(*) c FROM sales_orders WHERE company_id=? AND number LIKE ?",
                     (company_id, f"{prefix}-{y}-%")).fetchone()["c"]
    return f"{prefix}-{y}-{c + 1:05d}"


def _persist_revision(conn, order_id, revision, sim, payload, principal, status="DRAFT") -> dict:
    rid = new_id()
    totals = sim["totals"]
    conn.execute(
        "INSERT INTO order_revisions(id,order_id,revision,input_json,policy_snapshot_json,"
        "freight_quote_id,tax_quote_id,totals_json,product_subtotal,freight_total,tax_total,"
        "charges_total,grand_total,total_kg,commission_total,hash,status,needs_director,"
        "approval_reasons_json,customer_reacceptance,created_by,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'NONE',?,?)",
        (rid, order_id, revision, json.dumps(payload, default=str),
         json.dumps(sim["policy_bundle"], default=str), None, None,
         json.dumps(totals, default=str), totals["product_subtotal"], totals["freight"],
         totals["tax_added"], totals["interest"], totals["grand_total"], totals["total_kg"],
         (sim["commission"] or {}).get("total", "0"),
         hashlib.sha256(json.dumps(totals, sort_keys=True).encode()).hexdigest(), status,
         1 if sim["authority"]["status"] == "EXCEPTION" else 0,
         json.dumps(sim["authority"]["reasons"], default=str), principal.user_id, utcnow()))
    for it in sim["items"]:
        iid = new_id()
        comm = None
        if sim["commission"]:
            for cl in sim["commission"]["lines"]:
                if cl["sku"] == it["sku"]:
                    comm = cl
                    break
        conn.execute(
            "INSERT INTO order_items(id,order_revision_id,sku_id,quantity_kg,pack_count,price_per_ton,"
            "reference_price_per_ton,discount_pct,subtotal,commission_base,commission_rate,"
            "commission_amount,price_rule_id,commission_rule_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (iid, rid, it["sku_id"], it["quantity_kg"], it["packs"], it["price_per_ton"],
             it["reference_price_per_ton"], it["discount_pct"], it["subtotal"],
             comm["base"] if comm else None, comm["rate_pct"] if comm else None,
             comm["amount"] if comm else None, it["price_rule_id"],
             comm["rule_id"] if comm else None, utcnow()))
    for p in sim["payment"]["installments"]:
        conn.execute("INSERT INTO payment_installments(id,order_revision_id,seq,base_amount,charge,total,"
                     "due_date,days) VALUES(?,?,?,?,?,?,?,?)",
                     (new_id(), rid, p["seq"], p["base"], p["charge"], p["total"], p["due_date"], p["days"]))
    for gtype, gv in sim["gates"].items():
        conn.execute("INSERT INTO order_gates(id,order_revision_id,type,state,reasons_json,snapshot_json,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                     (new_id(), rid, gtype, gv["state"], json.dumps(gv.get("message"), default=str),
                      json.dumps(gv, default=str), utcnow(), utcnow()))
    return {"id": rid, "revision": revision}


def _revision(conn, order_id, revision=None):
    r = conn.execute("SELECT * FROM order_revisions WHERE order_id=? AND revision=?",
                     (order_id, revision or 0)).fetchone()
    if r is None:
        r = conn.execute("SELECT * FROM order_revisions WHERE order_id=? ORDER BY revision DESC LIMIT 1",
                         (order_id,)).fetchone()
    return dict(r) if r else None


@bp.get("/orders")
@auth_required("order.read.own", "order.read.team", "order.read.all", "order.read.operational")
def list_orders():
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    status = request.args.get("status")
    q = (request.args.get("q") or "").strip()
    conn = get_conn()
    try:
        sql = ("SELECT so.id, so.number, so.status, so.created_at, so.updated_at, so.current_revision, "
               "so.invoice_number, so.invoiced_at, "
               "pt.legal_name, pt.trade_name, u.name rc_name, "
               "r.grand_total, r.total_kg, r.needs_director, r.approval_reasons_json, "
               "(SELECT COUNT(*) FROM commission_accruals ca WHERE ca.order_id=so.id "
               " AND ca.state='ACCRUED') comissoes_apuradas, "
               "(SELECT COUNT(*) FROM commission_accruals ca WHERE ca.order_id=so.id "
               " AND ca.state='PAID') comissoes_pagas "
               "FROM sales_orders so JOIN party_roles pr ON pr.id=so.party_role_id "
               "JOIN parties pt ON pt.id=pr.party_id JOIN users u ON u.id=so.rc_user_id "
               "LEFT JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
               "WHERE so.company_id=?")
        params = [company]
        allowed = p.allowed_user_ids()
        if allowed is not None:
            sql += f" AND so.rc_user_id IN ({','.join('?' * len(allowed))})"
            params += allowed
        if status:
            sql += " AND so.status=?"
            params.append(status)
        if q:
            sql += " AND (lower(pt.legal_name) LIKE ? OR so.number LIKE ?)"
            params += [f"%{q.lower()}%", f"%{q}%"]
        sql += " ORDER BY so.created_at DESC LIMIT 200"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        for r in rows:
            r["approval_reasons"] = json.loads(r.get("approval_reasons_json") or "[]")
            r.pop("approval_reasons_json", None)
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.get("/orders/<order_id>")
@auth_required("order.read.own", "order.read.team", "order.read.all", "order.read.operational")
def order_detail(order_id):
    p = g.principal
    conn = get_conn()
    try:
        o = _order_row(conn, order_id)
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if not _can_see(p, o):
            raise RuleError("FORA_DA_CARTEIRA", "Pedido de outra carteira.", status=403)
        rev = conn.execute("SELECT * FROM order_revisions WHERE order_id=? ORDER BY revision DESC",
                           (order_id,)).fetchall()
        current = dict(rev[0]) if rev else None
        items = [dict(r) for r in conn.execute(
            "SELECT oi.*, sk.code sku_code, pr.name product_name, pr.presentation FROM order_items oi "
            "JOIN skus sk ON sk.id=oi.sku_id JOIN products pr ON pr.id=sk.product_id "
            "WHERE oi.order_revision_id=?", (current["id"],))] if current else []
        installments = [dict(r) for r in conn.execute(
            "SELECT * FROM payment_installments WHERE order_revision_id=? ORDER BY seq",
            (current["id"],))] if current else []
        gates = [dict(r) for r in conn.execute(
            "SELECT * FROM order_gates WHERE order_revision_id=?", (current["id"],))] if current else []
        decisions = [dict(r) for r in conn.execute(
            "SELECT ad.*, u.name decided_by_name FROM approval_decisions ad JOIN users u ON u.id=ad.decided_by "
            "WHERE ad.order_revision_id=? ORDER BY ad.decided_at", (current["id"],))] if current else []
        events = [dict(r) for r in conn.execute(
            "SELECT * FROM order_events WHERE order_id=? ORDER BY at DESC LIMIT 60", (order_id,))]
        shipments = [dict(r) for r in conn.execute(
            "SELECT * FROM shipment_events WHERE order_id=? ORDER BY happened_at", (order_id,))]
    finally:
        conn.close()

    can_see_internal = p.has("commission.read.own") or p.has("commission.read.team") \
        or p.has("commission.read.all") or p.has("cost.read")
    cur = dict(current)
    payload = json.loads(cur["input_json"] or "{}")
    for it in items:
        if not can_see_internal:
            it.pop("commission_base", None)
            it.pop("commission_rate", None)
            it.pop("commission_amount", None)
    if not can_see_internal:
        cur.pop("commission_total", None)
    return jsonify({
        "order": {**o, "delivery_site_id": o["delivery_site_id"]},
        "current_revision": cur,
        "revisions": [{"revision": r["revision"], "created_at": r["created_at"], "status": r["status"],
                       "grand_total": r["grand_total"]} for r in rev],
        "items": items, "installments": installments,
        "gates": [{"type": x["type"], "state": x["state"],
                   "message": json.loads(x["reasons_json"] or '""') if x["reasons_json"] else ""}
                  for x in gates],
        "decisions": decisions, "events": events, "shipments": shipments,
        "input": payload,
        "can_see_internal": can_see_internal,
    })


@bp.post("/orders/<order_id>/revisions")
@auth_required("order.edit.draft", "order.create")
def new_revision(order_id):
    p = g.principal
    b = body()
    with tx() as conn:
        o = _order_row(conn, order_id)
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if not _can_see(p, o):
            raise RuleError("FORA_DA_CARTEIRA", "Pedido de outra carteira.", status=403)
        if o["status"] in ("APPROVED", "IN_PROCESS", "INVOICED", "DELIVERED", "COMPLETED", "CANCELED"):
            raise RuleError("PEDIDO_FECHADO",
                            f"Pedido {o['number']} está {o['status']}; alteração exigiria novo pedido.",
                            status=409)
        sim = O.simulate(conn, p, {**b, "company_id": o["company_id"],
                                   "party_role_id": o["party_role_id"]})
        nex = o["current_revision"] + 1
        rev = _persist_revision(conn, order_id, nex, sim, b, p, status="DRAFT")
        conn.execute("UPDATE sales_orders SET current_revision=?, status='DRAFT', updated_at=? WHERE id=?",
                     (nex, utcnow(), order_id))
        _event(conn, order_id, nex, "REVISION_CREATED", p.user_id, f"Revisão {nex} criada")
    return jsonify({"ok": True, "revision": nex, "revision_id": rev["id"], "simulation": sim})


def _event(conn, order_id, revision, type_, actor, msg, payload=None, idem=None):
    conn.execute("INSERT INTO order_events(id,order_id,order_revision,type,actor_user_id,source,"
                 "idempotency_key,payload_json,at) VALUES(?,?,?,?,?,'APP',?,?,?)",
                 (new_id(), order_id, revision, type_, actor, idem,
                  json.dumps({"message": msg, **(payload or {})}, default=str), utcnow()))


@bp.post("/orders/<order_id>/submit")
@auth_required("order.create", "order.edit.draft")
def submit_order(order_id):
    """
    Submissão com REVALIDAÇÃO no servidor: releitura de cliente, regras e
    frete. Se algo mudou, cria pendência de revalidação em vez de aprovar
    silenciosamente (E27).
    """
    p = g.principal
    b = body()
    with tx() as conn:
        o = _order_row(conn, order_id)
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if not _can_see(p, o):
            raise RuleError("FORA_DA_CARTEIRA", "Pedido de outra carteira.", status=403)
        if o["status"] not in ("DRAFT", "RETURNED", "PENDING_REVALIDATION", "LOCAL_PENDING"):
            raise RuleError("ESTADO_INVALIDO", f"Pedido em {o['status']} não pode ser submetido.", status=409)
        rev = conn.execute("SELECT * FROM order_revisions WHERE order_id=? AND revision=?",
                           (order_id, o["current_revision"])).fetchone()
        payload = json.loads(rev["input_json"] or "{}")
        previous_totals = json.loads(rev["totals_json"] or "{}")
        sim = O.simulate(conn, p, {**payload, "company_id": o["company_id"],
                                   "party_role_id": o["party_role_id"]})
        diffs = _diff(previous_totals, sim["totals"])
        if diffs:
            # nova revisão com os números revalidados + pendência explícita
            nex = o["current_revision"] + 1
            nrev = _persist_revision(conn, order_id, nex, sim, payload, p, status="PENDING_REVALIDATION")
            conn.execute("UPDATE sales_orders SET current_revision=?, status='PENDING_REVALIDATION',"
                         " updated_at=? WHERE id=?", (nex, utcnow(), order_id))
            _event(conn, order_id, nex, "REVALIDATION_REQUIRED", p.user_id,
                   "As regras mudaram entre a simulação e o envio. Aceite as diferenças para prosseguir.",
                   {"diffs": diffs})
            return jsonify({"ok": False, "status": "PENDING_REVALIDATION", "revision": nex,
                            "diffs": diffs,
                            "message": "Os valores mudaram. Revise as diferenças e confirme — "
                                       "nada foi aprovado com o valor antigo."})

        blocking = [k for k, v in sim["gates"].items() if v["state"] == "BLOCKED"]
        if blocking:
            conn.execute("UPDATE sales_orders SET status='PENDING_GATES', updated_at=? WHERE id=?",
                         (utcnow(), order_id))
            _refresh_gates(conn, rev["id"], sim)
            _event(conn, order_id, o["current_revision"], "SUBMIT_BLOCKED", p.user_id,
                   "Envio bloqueado por gate.", {"blocking": blocking})
            return jsonify({"ok": False, "status": "PENDING_GATES", "blocking_gates": blocking,
                            "gates": sim["gates"],
                            "message": "Pedido não pode ser enviado: há gates bloqueados."})

        needs_director = sim["authority"]["status"] == "EXCEPTION"
        admin_required = bool(b.get("require_admin_release", True))
        status = "IN_APPROVAL" if needs_director else ("AWAITING_ADMIN" if admin_required else "APPROVED")
        # atualiza a revisão em vigor com os snapshots revalidados
        conn.execute("UPDATE order_revisions SET totals_json=?, product_subtotal=?, freight_total=?, "
                     "tax_total=?, charges_total=?, grand_total=?, total_kg=?, commission_total=?, "
                     "policy_snapshot_json=?, needs_director=?, approval_reasons_json=?, status=? "
                     "WHERE id=?",
                     (json.dumps(sim["totals"], default=str), sim["totals"]["product_subtotal"],
                      sim["totals"]["freight"], sim["totals"]["tax_added"], sim["totals"]["interest"],
                      sim["totals"]["grand_total"], sim["totals"]["total_kg"],
                      (sim["commission"] or {}).get("total", "0"),
                      json.dumps(sim["policy_bundle"], default=str), 1 if needs_director else 0,
                      json.dumps(sim["authority"]["reasons"], default=str), "SUBMITTED", rev["id"]))
        _refresh_gates(conn, rev["id"], sim)
        conn.execute("UPDATE sales_orders SET status=?, updated_at=? WHERE id=?", (status, utcnow(), order_id))
        _event(conn, order_id, o["current_revision"], "SUBMITTED", p.user_id,
               "Pedido enviado.", {"status": status, "needs_director": needs_director})
        conn.execute("INSERT INTO commission_accruals(id,rc_user_id,order_id,order_revision,policy_version,"
                     "base_amount,rate_pct,amount,state,created_at,updated_at) "
                     "VALUES(?,?,?,?,?,?,?,?,'ESTIMATED',?,?)",
                     (new_id(), o["rc_user_id"], order_id, o["current_revision"],
                      (sim["policy_bundle"] or {}).get("commission_policy_version"),
                      sim["totals"]["product_subtotal"], "0",
                      (sim["commission"] or {}).get("total", "0"), utcnow(), utcnow()))
        _notify_gate_owners(conn, o, sim, status)
    return jsonify({"ok": True, "status": status, "needs_director": needs_director,
                    "simulation": sim})


def _diff(old: dict, new: dict) -> list[dict]:
    out = []
    for k in ("product_subtotal", "freight", "tax_added", "interest", "grand_total"):
        a, b = old.get(k), new.get(k)
        if a is not None and b is not None and str(Decimal(str(a)).quantize(Decimal("0.01"))) != \
                str(Decimal(str(b)).quantize(Decimal("0.01"))):
            out.append({"field": k, "before": a, "after": b})
    return out


def _refresh_gates(conn, revision_id, sim):
    for gtype, gv in sim["gates"].items():
        conn.execute("UPDATE order_gates SET state=?, reasons_json=?, snapshot_json=?, updated_at=? "
                     "WHERE order_revision_id=? AND type=?",
                     (gv["state"], json.dumps(gv.get("message"), default=str),
                      json.dumps(gv, default=str), utcnow(), revision_id, gtype))


def _notify_gate_owners(conn, order, sim, status):
    targets = []
    if status == "IN_APPROVAL":
        targets = [("DIRETOR_INDUSTRIAL", "Exceção de preço/prazo aguardando você", "Aprovação de exceção")]
    elif status == "AWAITING_ADMIN":
        targets = [("ADMIN_VENDAS", "Pedido aguardando liberação administrativa", "Liberação")]
    for role, title, kind in targets:
        for u in conn.execute("SELECT DISTINCT user_id FROM user_roles WHERE role_code=? AND active=1",
                              (role,)).fetchall():
            if u["user_id"] == order["rc_user_id"]:
                continue
            conn.execute("INSERT INTO notifications(id,user_id,company_id,kind,title,body,ref_entity,"
                         "ref_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (new_id(), u["user_id"], order["company_id"], kind, title,
                          f"{order['number']} • {order['legal_name']}", "sales_order", order["id"], utcnow()))


@bp.post("/orders/<order_id>/credit-check")
@auth_required("credit.decide", "order.release")
def credit_check(order_id):
    """
    Validação de crédito pela Administração/Financeiro. Sem esta decisão o gate
    CREDIT fica PENDING e a liberação é recusada.
    """
    p = g.principal
    b = body()
    ok = b.get("approved")
    if ok is None:
        raise RuleError("DECISAO_OBRIGATORIA", "Informe se o crédito está aprovado.")
    reason = (b.get("reason") or "").strip()
    if not ok and len(reason) < 5:
        raise RuleError("MOTIVO_OBRIGATORIO", "Motivo obrigatório ao recusar crédito.")
    with tx() as conn:
        o = _order_row(conn, order_id)
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        rev = conn.execute("SELECT * FROM order_revisions WHERE order_id=? AND revision=?",
                           (order_id, o["current_revision"])).fetchone()
        gate = conn.execute("SELECT * FROM order_gates WHERE order_revision_id=? AND type='CREDIT'",
                            (rev["id"],)).fetchone()
        if not gate:
            raise RuleError("GATE_INEXISTENTE", "Gate de crédito não existe nesta revisão.", status=404)
        limit = b.get("credit_limit")
        exposed = _exposure(conn, o["party_role_id"], o["company_id"])
        if ok and limit not in (None, "") and Decimal(str(limit)) < exposed:
            raise RuleError("CREDITO_INSUFICIENTE",
                            f"Limite informado ({money(limit)}) é menor que a exposição já em aberto "
                            f"deste cliente ({money(exposed)}).", {"exposure": str(exposed)}, status=422)
        state = "PASSED" if ok else "BLOCKED"
        conn.execute("UPDATE order_gates SET state=?, reasons_json=?, updated_at=? WHERE id=?",
                     (state, json.dumps(reason or
                                        f"Crédito validado por {p.name}. Exposição em aberto: {money(exposed)}."),
                      utcnow(), gate["id"]))
        conn.execute("INSERT INTO approval_decisions(id,order_revision_id,gate_type,decision,reasons_json,"
                     "decided_by,decided_at,notes,revision_at_decision) VALUES(?,?,'CREDIT',?,?,?,?,?,?)",
                     (new_id(), rev["id"], "APPROVE" if ok else "REJECT",
                      json.dumps([reason] if reason else []), p.user_id, utcnow(),
                      f"exposição {money(exposed)}", o["current_revision"]))
        A.audit(conn, p, o["company_id"], "order_gate", gate["id"], "CREDIT_CHECK",
                before={"state": gate["state"]}, after={"state": state, "reason": reason},
                reason=reason, ip=request.remote_addr or "")
        _event(conn, order_id, o["current_revision"],
               "CREDIT_APPROVED" if ok else "CREDIT_REJECTED", p.user_id, reason or "Crédito validado")
        if not ok:
            conn.execute("UPDATE sales_orders SET status='REJECTED', updated_at=? WHERE id=?",
                         (utcnow(), order_id))
    return jsonify({"ok": True, "state": state})


def _exposure(conn, party_role_id: str, company_id: str):
    """Exposição em aberto: pedidos liberados e não faturados do mesmo cliente."""
    r = conn.execute(
        "SELECT coalesce(SUM(CAST(r.grand_total AS REAL)),0) v FROM sales_orders so "
        "JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
        "WHERE so.party_role_id=? AND so.company_id=? AND so.status IN "
        "('APPROVED','IN_PROCESS','AWAITING_ADMIN','IN_APPROVAL')",
        (party_role_id, company_id)).fetchone()
    from db import money as _m
    return _m(r["v"] or 0)


@bp.post("/orders/<order_id>/gates/<gate_type>/decisions")
@auth_required("order.approve.exception", "order.approve.review", "order.release", "customer_approval.decide")
def decide_gate(order_id, gate_type):
    p = g.principal
    b = body()
    decision = (b.get("decision") or "").upper()
    reason = (b.get("reason") or "").strip()
    revision = b.get("revision")
    if decision not in ("APPROVE", "REJECT", "RETURN", "DISMISS"):
        raise RuleError("DECISAO_INVALIDA", "Decisão inválida.")
    if decision in ("REJECT", "RETURN") and len(reason) < 5:
        raise RuleError("MOTIVO_OBRIGATORIO", "Motivo é obrigatório para recusar ou devolver.")
    with tx() as conn:
        o = _order_row(conn, order_id)
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if revision is not None and int(revision) != o["current_revision"]:
            raise Conflict("A revisão mudou desde que você abriu. Recarregue e decida na revisão atual.")
        rev = conn.execute("SELECT * FROM order_revisions WHERE order_id=? AND revision=?",
                           (order_id, o["current_revision"])).fetchone()
        gate = conn.execute("SELECT * FROM order_gates WHERE order_revision_id=? AND type=?",
                            (rev["id"], gate_type)).fetchone()
        if not gate:
            raise RuleError("GATE_INEXISTENTE", "Gate não encontrado nesta revisão.", status=404)

        # permissão por tipo de gate
        if gate_type == "DIRECTOR":
            if not p.has("order.approve.exception"):
                raise RuleError("FORBIDDEN", "Somente a diretoria decide exceções.", status=403)
        elif gate_type == "ADMIN":
            if not p.has("order.release"):
                raise RuleError("FORBIDDEN", "Somente a Administração de Vendas libera o pedido.", status=403)
        elif gate_type in ("CREDIT", "CUSTOMER"):
            if not (p.has("customer_approval.decide") or p.has("order.release")):
                raise RuleError("FORBIDDEN", "Sem permissão para este gate.", status=403)
        if o["rc_user_id"] == p.user_id:
            raise RuleError("AUTOAPROVACAO",
                            "Quem criou o pedido não decide as próprias exceções/liberacao. "
                            "Identidade distinta é obrigatória.", status=403)
        if gate["state"] == "BLOCKED":
            raise RuleError("GATE_BLOQUEADO",
                            "Gate bloqueado por regra absoluta. Aprovação não pode contornar bloqueio.",
                            status=409)

        conn.execute("INSERT INTO approval_decisions(id,order_revision_id,gate_type,decision,reasons_json,"
                     "decided_by,decided_at,notes,revision_at_decision) VALUES(?,?,?,?,?,?,?,?,?)",
                     (new_id(), rev["id"], gate_type, decision, json.dumps([reason]),
                      p.user_id, utcnow(), b.get("notes"), o["current_revision"]))

        if gate_type == "DIRECTOR":
            if decision == "APPROVE":
                # revalida o gate CUSTOMER no momento da decisão (E05)
                cust = customer_state(conn, o["party_role_id"], o["company_id"])
                if cust["state"] != "PASSED":
                    raise RuleError("CADASTRO_INVALIDO_NA_DECISAO",
                                    "O cadastro do cliente deixou de ser válido: " + cust["message"],
                                    status=409)
                conn.execute("UPDATE order_gates SET state='PASSED', updated_at=? "
                             "WHERE order_revision_id=? AND type='DIRECTOR'", (utcnow(), rev["id"]))
                conn.execute("UPDATE sales_orders SET status='AWAITING_ADMIN', updated_at=? WHERE id=?",
                             (utcnow(), order_id))
                _event(conn, order_id, o["current_revision"], "GATE_DIRECTOR_APPROVED", p.user_id,
                       reason or "Exceção aprovada pela diretoria")
        elif gate_type == "ADMIN":
            if decision == "APPROVE":
                _admin_release(conn, o, rev, p, reason)
        else:
            new_state = "PASSED" if decision == "APPROVE" else ("BLOCKED" if decision == "REJECT" else "PENDING")
            conn.execute("UPDATE order_gates SET state=?, updated_at=? WHERE order_revision_id=? AND type=?",
                         (new_state, utcnow(), rev["id"], gate_type))
        if decision == "REJECT":
            conn.execute("UPDATE sales_orders SET status='REJECTED', updated_at=? WHERE id=?",
                         (utcnow(), order_id))
            _event(conn, order_id, o["current_revision"], "REJECTED", p.user_id, reason)
        elif decision == "RETURN":
            conn.execute("UPDATE sales_orders SET status='RETURNED', updated_at=? WHERE id=?",
                         (utcnow(), order_id))
            _event(conn, order_id, o["current_revision"], "RETURNED_FOR_FIX", p.user_id, reason)
        A.audit(conn, p, o["company_id"], "order_gate", gate["id"], decision.upper(),
                before={"state": gate["state"]}, after={"decision": decision, "reason": reason},
                reason=reason, ip=request.remote_addr or "")
        updated = _order_row(conn, order_id)
    return jsonify({"ok": True, "status": updated["status"]})


def _admin_release(conn, order, rev, principal, reason):
    """
    Liberação final: revalida TODOS os gates obrigatórios no servidor e o
    cadastro do cliente naquele instante. Nada de aprovação em cascata antiga.
    """
    cust = customer_state(conn, order["party_role_id"], order["company_id"])
    if cust["state"] != "PASSED":
        raise RuleError("LIBERACAO_IMPEDIDA", "Cadastro do cliente inválido: " + cust["message"],
                        status=409)
    gates = {r["type"]: r["state"] for r in conn.execute(
        "SELECT type,state FROM order_gates WHERE order_revision_id=?", (rev["id"],))}
    # Gate bloqueado nunca libera. Gate de crédito, cadastro, fiscal e frete precisa ter
    # passado — pendente não é "aprovado por omissão".
    hard = [t for t, st in gates.items()
            if t != "ADMIN" and st in ("BLOCKED",)]
    pendentes = [t for t in ("CREDIT", "CUSTOMER", "FISCAL", "FREIGHT")
                 if gates.get(t) != "PASSED"]
    if hard or pendentes:
        raise RuleError(
            "LIBERACAO_IMPEDIDA",
            "A liberação exige todos os gates obrigatórios resolvidos."
            + (" Bloqueados: " + ", ".join(hard) + "." if hard else "")
            + (" Pendentes: " + ", ".join(pendentes) + "." if pendentes else ""),
            {"blocked": hard, "pending": pendentes}, status=409)
    conn.execute("UPDATE order_gates SET state='PASSED', updated_at=? "
                 "WHERE order_revision_id=? AND type='ADMIN'", (utcnow(), rev["id"]))
    conn.execute("UPDATE sales_orders SET status='APPROVED', updated_at=? WHERE id=?",
                 (utcnow(), order["id"]))
    _event(conn, order["id"], order["current_revision"], "RELEASED", principal.user_id,
           reason or "Liberado pela Administração de Vendas")
    conn.execute("UPDATE commission_accruals SET state='ELIGIBLE', updated_at=? WHERE order_id=? "
                 "AND order_revision=?", (utcnow(), order["id"], order["current_revision"]))
    conn.execute("INSERT INTO notifications(id,user_id,company_id,kind,title,body,ref_entity,ref_id,"
                 "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                 (new_id(), order["rc_user_id"], order["company_id"], "PEDIDO_LIBERADO",
                  f"Pedido {order['number']} liberado",
                  "O pedido foi liberado pela administração.", "sales_order", order["id"], utcnow()))


@bp.post("/orders/<order_id>/invoice")
@auth_required("order.release", "order.approve.review", "commission.confirm")
def invoice_order(order_id):
    """Fatura o pedido: fecha o ciclo comercial e APURA a comissão.

    Sem este passo o pedido ficava aprovado para sempre: a comissão existia como
    "elegível" e nunca virava "apurada", então todo painel de comissão pago
    mostrava zero. Faturar é o gatilho; o valor já foi congelado na aprovação.
    """
    p = g.principal
    b = body()
    with tx() as conn:
        o = conn.execute("SELECT * FROM sales_orders WHERE id=?", (order_id,)).fetchone()
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if not p.can_access_company(o["company_id"]):
            raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso a esta empresa.", status=403)
        if o["status"] not in ("APPROVED", "IN_PROCESS"):
            raise RuleError("STATUS_INVALIDO",
                            f"Só pedido aprovado é faturado (está {o['status']}).")
        gates = conn.execute(
            "SELECT type, state FROM order_gates WHERE order_revision_id IN "
            "(SELECT id FROM order_revisions WHERE order_id=?)", (order_id,)).fetchall()
        pendentes = [x["type"] for x in gates if x["state"] == "PENDING"]
        if pendentes:
            raise RuleError("GATES_PENDENTES",
                            "Há gate pendente: " + ", ".join(pendentes) + ".", status=409)
        nf = str(b.get("invoice_number") or "").strip()
        if not nf:
            raise RuleError("NOTA_OBRIGATORIA", "Informe o número da nota fiscal.")
        ja = conn.execute("SELECT number FROM sales_orders WHERE invoice_number=? AND id<>?",
                          (nf, order_id)).fetchone()
        if ja:
            raise RuleError("NOTA_DUPLICADA",
                            f"A nota {nf} já foi usada no pedido {ja['number']}.", status=409)
        conn.execute("UPDATE sales_orders SET status='INVOICED', invoice_number=?, "
                     "invoiced_at=?, updated_at=? WHERE id=?",
                     (nf, utcnow(), utcnow(), order_id))
        # APURA a comissão do pedido aprovado
        apuradas = 0
        for ca in conn.execute(
                "SELECT id FROM commission_accruals WHERE order_id=? AND order_revision=? "
                "AND state='ELIGIBLE'", (order_id, o["current_revision"])).fetchall():
            conn.execute("UPDATE commission_accruals SET state='ACCRUED', updated_at=? WHERE id=?",
                         (utcnow(), ca["id"]))
            apuradas += 1
        _event(conn, order_id, o["current_revision"], "INVOICED", p.user_id,
               "Pedido faturado.", {"nota": nf, "comissoes_apuradas": apuradas})
        A.audit(conn, p, o["company_id"], "sales_order", order_id, "INVOICE",
                before={"status": o["status"]},
                after={"status": "INVOICED", "nota": nf, "comissoes": apuradas})
        conn.execute("INSERT INTO notifications(id,user_id,company_id,kind,title,body,ref_entity,"
                     "ref_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                     (new_id(), o["rc_user_id"], o["company_id"], "PEDIDO_FATURADO",
                      f"Pedido {o['number']} faturado",
                      f"Nota {nf}. Sua comissão foi apurada.", "sales_order", order_id, utcnow()))
    return jsonify({"ok": True, "status": "INVOICED", "comissoes_apuradas": apuradas})


@bp.post("/orders/<order_id>/pay-commission")
@auth_required("commission.confirm")
def pay_commission(order_id):
    """Marca a comissão apurada do pedido como PAGA (liquidada)."""
    p = g.principal
    b = body()
    with tx() as conn:
        o = conn.execute("SELECT * FROM sales_orders WHERE id=?", (order_id,)).fetchone()
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if not p.can_access_company(o["company_id"]):
            raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso a esta empresa.", status=403)
        n = conn.execute("SELECT COUNT(*) c FROM commission_accruals WHERE order_id=? "
                         "AND state='ACCRUED'", (order_id,)).fetchone()["c"]
        if not n:
            raise RuleError("NADA_APURADO", "Não há comissão apurada neste pedido.", status=422)
        conn.execute("UPDATE commission_accruals SET state='PAID', updated_at=? "
                     "WHERE order_id=? AND state='ACCRUED'", (utcnow(), order_id))
        A.audit(conn, p, o["company_id"], "sales_order", order_id, "COMMISSION_PAID",
                after={"linhas": n, "referencia": b.get("reference")})
    return jsonify({"ok": True, "pagas": n})


@bp.post("/orders/<order_id>/cancel")
@auth_required("order.create", "order.release", "order.approve.review")
def cancel_order(order_id):
    p = g.principal
    b = body()
    reason = (b.get("reason") or "").strip()
    if len(reason) < 5:
        raise RuleError("MOTIVO_OBRIGATORIO", "Motivo obrigatório para cancelar.")
    with tx() as conn:
        o = _order_row(conn, order_id)
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if not _can_see(p, o) and not p.has("order.release"):
            raise RuleError("FORA_DA_CARTEIRA", "Sem acesso a este pedido.", status=403)
        if o["status"] in ("INVOICED", "COMPLETED", "CANCELED"):
            raise RuleError("ESTADO_INVALIDO", f"Pedido {o['status']} não pode ser cancelado.", status=409)
        conn.execute("UPDATE sales_orders SET status='CANCELED', updated_at=? WHERE id=?", (utcnow(), order_id))
        conn.execute("UPDATE commission_accruals SET state='REVERSED', reason=?, updated_at=? "
                     "WHERE order_id=?", (reason, utcnow(), order_id))
        _event(conn, order_id, o["current_revision"], "CANCELED", p.user_id, reason)
        A.audit(conn, p, o["company_id"], "sales_order", order_id, "CANCEL", reason=reason,
                ip=request.remote_addr or "")
    return jsonify({"ok": True})


@bp.get("/orders/<order_id>/timeline")
@auth_required("order.read.own", "order.read.team", "order.read.all", "order.read.operational")
def timeline(order_id):
    p = g.principal
    conn = get_conn()
    try:
        o = _order_row(conn, order_id)
        if not o:
            raise RuleError("PEDIDO_INEXISTENTE", "Pedido não encontrado.", status=404)
        if not _can_see(p, o):
            raise RuleError("FORA_DA_CARTEIRA", "Sem acesso a este pedido.", status=403)
        ev = [dict(r) for r in conn.execute(
            "SELECT e.at, e.type, e.order_revision, e.payload_json, u.name actor FROM order_events e "
            "LEFT JOIN users u ON u.id=e.actor_user_id WHERE e.order_id=? ORDER BY e.at", (order_id,))]
    finally:
        conn.close()
    for e in ev:
        e["payload"] = json.loads(e.pop("payload_json") or "{}")
    return jsonify({"items": ev})



def _br(v, dec=2):
    """Formata número no padrão pt-BR para o PDF (reportlab não usa locale)."""
    from decimal import Decimal as _D
    q = _D(str(v)).quantize(_D("1." + "0" * dec)) if dec else _D(str(v)).quantize(_D("1"))
    s_ = f"{q:,.{dec}f}"
    return s_.replace(",", "\x00").replace(".", ",").replace("\x00", ".")

# --------------------------------------------------------------------- PDF
@bp.post("/proposals/render")
@auth_required("proposal.render", "order.create")
def render_proposal():
    """
    Proposta para o cliente: SEM custo interno, margem, comissão ou mensagem de
    alçada (E38). Versão cliente da mesma simulação.
    """
    p = g.principal
    b = body()
    with tx() as conn:
        sim = O.simulate(conn, p, b)
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    import io

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    y = H - 22 * mm
    c.setFillColorRGB(0.08, 0.36, 0.26)
    c.rect(0, H - 34 * mm, W, 34 * mm, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 19)
    c.drawString(18 * mm, H - 18 * mm, "ITL BIO INDUSTRIAL")
    c.setFont("Helvetica", 9)
    c.drawString(18 * mm, H - 24 * mm, "Proposta comercial — documento para o cliente")
    c.drawRightString(W - 18 * mm, H - 18 * mm, date.today().strftime("%d/%m/%Y"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(18 * mm, H - 28 * mm, "AMBIENTE DE DEMONSTRAÇÃO — não é proposta comercial real")
    y = H - 46 * mm
    c.setFillColorRGB(0.09, 0.16, 0.13)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(18 * mm, y, "Cliente")
    y -= 6 * mm
    c.setFont("Helvetica", 10)
    c.drawString(18 * mm, y, sim["customer"]["name"])
    y -= 5 * mm
    if sim["delivery_site"]:
        c.drawString(18 * mm, y, f"Entrega: {sim['delivery_site']['city']}/{sim['delivery_site']['state']}"
                                f" • {sim['modality']}")
        y -= 5 * mm
    y -= 4 * mm
    c.setFont("Helvetica-Bold", 10)
    for h, x in (("Produto", 18), ("Qtd", 100), ("R$/t", 135), ("Total", 168)):
        c.drawString(x * mm, y, h)
    y -= 4 * mm
    c.setLineWidth(0.4)
    c.line(18 * mm, y, W - 18 * mm, y)
    y -= 5 * mm
    c.setFont("Helvetica", 9)
    for it in sim["items"]:
        qty = (Decimal(it["quantity_kg"]) / 1000).quantize(Decimal("0.001"))
        c.drawString(18 * mm, y, f"{it['sku']} — {it['product']} / {it['packaging']}")
        c.drawString(100 * mm, y, f"{_br(qty, 3)} t")
        c.drawString(133 * mm, y, _br(it['price_per_ton'], 2))
        c.drawString(166 * mm, y, _br(it['subtotal'], 2))
        y -= 5 * mm
    y -= 2 * mm
    c.line(18 * mm, y, W - 18 * mm, y)
    y -= 7 * mm
    c.setFont("Helvetica", 9)
    rows = [("Produtos", sim["totals"]["product_subtotal"]),
            ("Frete ITL", sim["totals"]["freight"]),
            ("Encargos de prazo", sim["totals"]["interest"])]
    for label, val in rows:
        c.drawString(120 * mm, y, label)
        c.drawRightString(W - 18 * mm, y, "R$ " + _br(val, 2))
        y -= 4.5 * mm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(120 * mm, y, "Total")
    c.drawRightString(W - 18 * mm, y, "R$ " + _br(sim['totals']['grand_total'], 2))
    y -= 9 * mm
    c.setFont("Helvetica", 8)
    c.setFillColorRGB(0.35, 0.4, 0.37)
    lines = [
        f"Volume total: {_br(sim['totals']['total_tons'], 3)} t   |   "
        f"Preço efetivo: R$ {_br(sim['totals']['per_ton_effective'], 2)}/t",
        "Condições válidas por 7 dias. Sujeita a análise de cadastro, crédito e disponibilidade.",
        "Tributos destacados conforme regra fiscal vigente na emissão.",
        "Documento gerado em ambiente de demonstração; valores sintéticos.",
    ]
    for ln in lines:
        c.drawString(18 * mm, y, ln)
        y -= 3.6 * mm
    c.showPage()
    c.save()
    pdf = buf.getvalue()
    with tx() as conn:
        pid = new_id()
        conn.execute("INSERT INTO proposals(id,company_id,party_role_id,revision,number,snapshot_json,"
                     "valid_until,ack_status,created_by,created_at) VALUES(?,?,?,1,?,'{}',?, 'NONE',?,?)",
                     (pid, sim["company_id"], b.get("party_role_id"), f"PROP-{date.today():%Y%m%d}-{pid[:6]}",
                      (date.today() + timedelta(days=7)).isoformat(), p.user_id, utcnow()))
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition": f'inline; filename="proposta-{pid[:8]}.pdf"',
        "X-Proposal-Id": pid,
    })


@bp.post("/proposals/<proposal_id>/acknowledge")
@auth_required("order.create")
def acknowledge(proposal_id):
    p = g.principal
    b = body()
    with tx() as conn:
        pr = conn.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not pr:
            raise RuleError("PROPOSTA_INEXISTENTE", "Proposta não encontrada.", status=404)
        conn.execute("UPDATE proposals SET ack_status='ACKNOWLEDGED', ack_at=?, ack_evidence=? WHERE id=?",
                     (utcnow(), b.get("evidence") or "aceite registrado pelo RC", proposal_id))
        A.audit(conn, p, pr["company_id"], "proposal", proposal_id, "ACKNOWLEDGE",
                after={"evidence": b.get("evidence")}, ip=request.remote_addr or "")
    return jsonify({"ok": True,
                    "note": "Aceite comercial registrado. Não substitui as aprovações internas."})
