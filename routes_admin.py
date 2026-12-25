"""Administração: usuários, parâmetros, integrações, auditoria, ERP, pendências."""
from __future__ import annotations

import json
import os
from datetime import date

from flask import Blueprint, g, jsonify, request

import auth as A
from db import get_conn, new_id, set_parametro, tx, utcnow
from engines import RuleError
from guard import auth_required, body

bp = Blueprint("admin", __name__, url_prefix="/api/v1")


@bp.get("/admin/users")
@auth_required("user.manage")
def list_users():
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT u.id,u.email,u.name,u.active,u.mfa_required,u.last_login_at,u.must_change_password, "
            "group_concat(ur.role_code) roles FROM users u LEFT JOIN user_roles ur ON ur.user_id=u.id "
            "AND ur.active=1 GROUP BY u.id ORDER BY u.name").fetchall()]
    finally:
        conn.close()
    for r in rows:
        r["roles"] = sorted(set((r["roles"] or "").split(","))) if r["roles"] else []
        r["permissions"] = sorted(set(p for role in r["roles"] for p in A.PERMS.get(role, set())))
    return jsonify({"items": rows, "roles": [{"code": k, "name": v} for k, v in A.ROLES.items()]})


@bp.post("/admin/users")
@auth_required("user.manage")
def create_user():
    p = g.principal
    b = body()
    email = (b.get("email") or "").strip().lower()
    if not email or "@" not in email:
        raise RuleError("EMAIL_INVALIDO", "Informe um e-mail válido.")
    if not (b.get("name") or "").strip():
        raise RuleError("NOME_OBRIGATORIO", "Informe o nome.")
    roles = b.get("roles") or []
    if not roles:
        raise RuleError("PAPEL_OBRIGATORIO", "Atribua ao menos um papel.")
    for r in roles:
        if r.get("code") not in A.ROLES:
            raise RuleError("PAPEL_INVALIDO", f"Papel desconhecido: {r.get('code')}")
    with tx() as conn:
        if conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone():
            raise RuleError("EMAIL_EXISTENTE", "Já existe usuário com este e-mail.", status=409)
        uid = new_id()
        pwd = b.get("password") or _temp_password()
        conn.execute("INSERT INTO users(id,email,name,password_hash,mfa_required,active,must_change_password,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,1,1,?,?)",
                     (uid, email, b["name"], A.hash_password(pwd), 1 if b.get("mfa") else 0,
                      utcnow(), utcnow()))
        for r in roles:
            conn.execute("INSERT INTO user_roles(id,user_id,role_code,company_id,business_unit_id,team_id,"
                         "active,created_at) VALUES(?,?,?,?,?,?,1,?)",
                         (new_id(), uid, r["code"], r.get("company_id"), r.get("business_unit_id"),
                          r.get("team_id"), utcnow()))
        for s in b.get("scopes") or []:
            conn.execute("INSERT INTO user_scopes(id,user_id,scope_type,scope_value,company_id,created_at) "
                         "VALUES(?,?,?,?,?,?)",
                         (new_id(), uid, s["type"], s["value"], s.get("company_id"), utcnow()))
        A.audit(conn, p, None, "user", uid, "CREATE",
                after={"email": email, "roles": [r["code"] for r in roles]},
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": uid, "temporary_password": pwd,
                    "note": "Troca de senha obrigatória no primeiro acesso."}), 201


def _temp_password() -> str:
    import secrets
    return "Itl" + secrets.token_urlsafe(6) + "!"


@bp.post("/admin/users/<uid>/status")
@auth_required("user.manage")
def toggle_user(uid):
    p = g.principal
    b = body()
    active = 1 if b.get("active") else 0
    with tx() as conn:
        u = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            raise RuleError("USUARIO_INEXISTENTE", "Usuário não encontrado.", status=404)
        conn.execute("UPDATE users SET active=?, updated_at=? WHERE id=?", (active, utcnow(), uid))
        if not active:
            conn.execute("UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                         (utcnow(), uid))
        A.audit(conn, p, None, "user", uid, "ENABLE" if active else "DISABLE",
                before={"active": u["active"]}, after={"active": active},
                ip=request.remote_addr or "")
    return jsonify({"ok": True})


@bp.post("/admin/users/<uid>/reset")
@auth_required("user.manage")
def reset_password(uid):
    p = g.principal
    with tx() as conn:
        u = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            raise RuleError("USUARIO_INEXISTENTE", "Usuário não encontrado.", status=404)
        pwd = _temp_password()
        conn.execute("UPDATE users SET password_hash=?, must_change_password=1, updated_at=? WHERE id=?",
                     (A.hash_password(pwd), utcnow(), uid))
        conn.execute("UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                     (utcnow(), uid))
        A.audit(conn, p, None, "user", uid, "RESET_PASSWORD", ip=request.remote_addr or "")
    return jsonify({"ok": True, "temporary_password": pwd})


@bp.get("/admin/parametros")
@auth_required("param.manage", "price.read")
def list_params():
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM parametros ORDER BY key").fetchall()]
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.put("/admin/parametros")
@auth_required("param.manage")
def set_params():
    p = g.principal
    b = body()
    with tx() as conn:
        for k, v in (b.get("items") or {}).items():
            set_parametro(conn, k, str(v), p.user_id)
        A.audit(conn, p, None, "parametro", None, "UPDATE", after=b.get("items"),
                ip=request.remote_addr or "")
    return jsonify({"ok": True})


@bp.get("/admin/audit")
@auth_required("audit.read.all", "audit.read.scope")
def audit_list():
    p = g.principal
    entity = request.args.get("entity")
    conn = get_conn()
    try:
        sql = "SELECT * FROM audit_logs WHERE 1=1"
        params = []
        if entity:
            sql += " AND entity=?"
            params.append(entity)
        if request.args.get("entity_id"):
            sql += " AND entity_id=?"
            params.append(request.args["entity_id"])
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY at DESC LIMIT 200", params)]
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.get("/admin/pendencias")
@auth_required("param.manage", "dashboard.admin", "dashboard.director")
def pendencias():
    """Decisões que dependem de informação real da ITL — documento vivo."""
    conn = get_conn()
    try:
        fiscal = conn.execute("SELECT * FROM fiscal_configs WHERE status='PUBLISHED' "
                              "ORDER BY version DESC LIMIT 1").fetchone()
        bigbags = [dict(r) for r in conn.execute(
            "SELECT code, kg_per_pack, weight_confirmed FROM skus WHERE sales_unit='BIGBAG'").fetchall()]
        targets = conn.execute("SELECT COUNT(*) c FROM targets").fetchone()["c"]
    finally:
        conn.close()
    items = [
        {"id": "P01", "tema": "Dados cadastrais", "status": "PENDENTE",
         "decisao": "CNPJs reais, unidades expedidoras e receptoras da ITL.",
         "impacto": "Toda operação usa placeholders de demonstração."},
        {"id": "P02", "tema": "Peso do big bag", "status": "PENDENTE",
         "decisao": "Peso real por SKU de big bag.",
         "impacto": f"{sum(1 for x in bigbags if not x['weight_confirmed'])} SKUs de big bag bloqueados para venda.",
         "dados": bigbags},
        {"id": "P03", "tema": "Preços", "status": "PENDENTE",
         "decisao": "Preço real dos 9 SKUs, MOQ e faixas.",
         "impacto": "Tabela vigente é sintética (marcada DEMO)."},
        {"id": "P04", "tema": "Fiscal", "status": "PENDENTE" if fiscal and not fiscal["homologated"] else "OK",
         "decisao": "Regras fiscais, NCM/CFOP/CST e responsável fiscal habilitado.",
         "impacto": "Gate fiscal bloqueia liberação de venda real."},
        {"id": "P05", "tema": "Frete", "status": "PENDENTE",
         "decisao": "Provedor de rotas, tarifa/km, ida ou ida+volta, capacidade, pedágios.",
         "impacto": "Rota é estimativa em modo demo; frete real fica PENDENTE."},
        {"id": "P06", "tema": "Prazo e crédito", "status": "PENDENTE",
         "decisao": "Prazo padrão, juros por atraso, limites por cliente, política de crédito.",
         "impacto": "Política vigente é sintética."},
        {"id": "P07", "tema": "Alçadas", "status": "PENDENTE",
         "decisao": "Descontos, prazos e limites por papel (RC/coord/diretor/absoluto).",
         "impacto": "Alçadas sintéticas (3/5/8/15%)."},
        {"id": "P08", "tema": "Comissão", "status": "PENDENTE",
         "decisao": "Base, percentual, gatilho de apuração e estorno.",
         "impacto": "Comissão de demonstração não é compromisso."},
        {"id": "P09", "tema": "Metas", "status": "PENDENTE" if not targets else "PARCIAL",
         "decisao": "Metas mensais por vendedor, estado, produto e time.",
         "impacto": "Percentual de meta aparece como 'n/d' sem meta."},
        {"id": "P10", "tema": "ERP / faturamento", "status": "PENDENTE",
         "decisao": "Integração de faturamento/estoque/recebimento.",
         "impacto": "Eventos entram por webhook idempotente; operação manual ativa."},
        {"id": "P11", "tema": "Conversão industrial", "status": "PENDENTE",
         "decisao": "Coeficientes de transformação resíduo → produto, perdas, capacidade.",
         "impacto": "Cobertura industrial aparece como n/d (sem equivalência 1:1)."},
        {"id": "P12", "tema": "Qualidade/ambiental", "status": "PENDENTE",
         "decisao": "Critérios de aceite, classificação técnica A/B, obrigações ambientais.",
         "impacto": "Software não substitui análise do responsável técnico."},
        {"id": "P13", "tema": "LGPD / localização", "status": "PENDENTE",
         "decisao": "Base legal para coleta de localização e retenção de anexos.",
         "impacto": "Check-in é opcional e o motivo de indisponibilidade é registrado."},
    ]
    return jsonify({"items": items, "gerado_em": utcnow()})


@bp.post("/integrations/erp/webhook")
def erp_webhook():
    """
    Recebe evento do ERP. Idempotente por external_id; aceita fora de ordem e
    marca conciliação quando necessário (E41). Exige assinatura simples.
    """
    sig = request.headers.get("X-ITL-Signature", "")
    secret = os.environ.get("ITL_WEBHOOK_SECRET", "")
    if secret:
        import hashlib
        import hmac
        expected = hmac.new(secret.encode(), request.data, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            return jsonify({"error": {"code": "ASSINATURA_INVALIDA",
                                      "message": "Assinatura do webhook inválida."}}), 401
    b = request.get_json(silent=True) or {}
    ext = b.get("external_id")
    if not ext:
        return jsonify({"error": {"code": "EXTERNAL_ID_OBRIGATORIO",
                                  "message": "Evento sem external_id."}}), 400
    with tx() as conn:
        ex = conn.execute("SELECT id FROM erp_events WHERE external_id=?", (ext,)).fetchone()
        if ex:
            return jsonify({"ok": True, "duplicate": True})
        eid = new_id()
        conn.execute("INSERT INTO erp_events(id,external_id,kind,order_number,payload_json,processed,"
                     "received_at) VALUES(?,?,?,?,?,0,?)",
                     (eid, ext, b.get("kind") or "UNKNOWN", b.get("order_number"),
                      json.dumps(b, default=str), utcnow()))
    return jsonify({"ok": True, "queued": True, "id": eid}), 202


@bp.post("/admin/erp/process")
@auth_required("integration.manage", "order.read.all")
def process_erp():
    p = g.principal
    out = []
    with tx() as conn:
        pending = conn.execute("SELECT * FROM erp_events WHERE processed=0 LIMIT 50").fetchall()
        for e in pending:
            payload = json.loads(e["payload_json"] or "{}")
            order = None
            if e["order_number"]:
                order = conn.execute("SELECT * FROM sales_orders WHERE number=?",
                                     (e["order_number"],)).fetchone()
                if not order:
                    order = conn.execute(
                        "SELECT * FROM sales_orders so JOIN parties pt ON pt.id=("
                        "SELECT party_id FROM party_roles WHERE id=so.party_role_id) "
                        "WHERE lower(pt.legal_name)=lower(?) ORDER BY so.created_at DESC LIMIT 1",
                        (payload.get("customer") or "",)).fetchone()
            if not order:
                out.append({"event": e["external_id"], "status": "SEM_PEDIDO"})
                continue
            kind = e["kind"]
            if kind in ("INVOICE", "SHIPMENT"):
                conn.execute("INSERT INTO shipment_events(id,order_id,external_id,kind,value,kg,"
                             "happened_at,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                             (new_id(), order["id"], e["external_id"], kind,
                              str(payload.get("value")) if payload.get("value") else None,
                              str(payload.get("kg")) if payload.get("kg") else None,
                              payload.get("at") or utcnow(), e["payload_json"], utcnow()))
                conn.execute("UPDATE sales_orders SET status=?, updated_at=? WHERE id=?",
                             ("INVOICED" if kind == "INVOICE" else "IN_PROCESS", utcnow(), order["id"]))
            conn.execute("UPDATE erp_events SET processed=1 WHERE id=?", (e["id"],))
            out.append({"event": e["external_id"], "status": "PROCESSADO", "order": order["number"]})
        A.audit(conn, p, None, "erp", None, "PROCESS", after={"count": len(out)},
                ip=request.remote_addr or "")
    return jsonify({"items": out})


@bp.get("/companies")
@auth_required("sync.use")
def my_companies():
    """Empresas e unidades que o usuário acessa — usado pelo seletor e pelo frete."""
    p = g.principal
    ids = p.company_ids()
    conn = get_conn()
    try:
        if ids:
            q = ",".join("?" * len(ids))
            rows = [dict(r) for r in conn.execute(
                f"SELECT * FROM companies WHERE id IN ({q}) ORDER BY business_type DESC", ids).fetchall()]
            units = [dict(r) for r in conn.execute(
                f"SELECT bu.*, c.trade_name company FROM business_units bu "
                f"JOIN companies c ON c.id=bu.company_id WHERE bu.company_id IN ({q}) AND bu.active=1 "
                f"ORDER BY c.trade_name, bu.kind, bu.name", ids).fetchall()]
        else:
            rows, units = [], []
    finally:
        conn.close()
    return jsonify({"items": rows, "units": units})


@bp.get("/admin/companies")
@auth_required("company.manage", "param.manage", "dashboard.integrated")
def list_companies():
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute("SELECT * FROM companies").fetchall()]
        units = [dict(r) for r in conn.execute(
            "SELECT bu.*, c.trade_name company FROM business_units bu JOIN companies c ON c.id=bu.company_id "
            "ORDER BY c.trade_name, bu.name").fetchall()]
    finally:
        conn.close()
    return jsonify({"items": rows, "units": units})


@bp.get("/notifications")
@auth_required("sync.use")
def notifications():
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC LIMIT 40",
            (g.principal.user_id,)).fetchall()]
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.post("/notifications/read")
@auth_required("sync.use")
def read_notifications():
    b = body()
    ids = b.get("ids") or []
    with tx() as conn:
        if ids:
            conn.executemany("UPDATE notifications SET read_at=? WHERE id=? AND user_id=?",
                             [(utcnow(), i, g.principal.user_id) for i in ids])
        else:
            conn.execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL",
                         (utcnow(), g.principal.user_id))
    return jsonify({"ok": True})
