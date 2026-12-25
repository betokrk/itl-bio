"""Clientes, locais, contatos e aprovação de cadastro (gate CUSTOMER)."""
from __future__ import annotations

import re
from datetime import date, timedelta

from flask import Blueprint, g, jsonify, request

import auth as A
from db import get_conn, new_id, tx, utcnow
from engines import RuleError, customer_state
from guard import auth_required, body

bp = Blueprint("customers", __name__, url_prefix="/api/v1")


def _norm_doc(doc: str) -> str:
    return re.sub(r"\D", "", doc or "")


def _scope_clause(principal, alias="pr", owner_field="owner_user_id"):
    """Recorte de carteira aplicado no SQL, nunca no cliente."""
    allowed = principal.allowed_user_ids()
    if allowed is None:
        return "", []
    q = ",".join("?" * len(allowed))
    return f" AND {alias}.{owner_field} IN ({q})", list(allowed)


@bp.get("/parties")
@auth_required("party.read.own", "party.read.team", "party.read.all", "party.read.all.service")
def list_parties():
    p = g.principal
    q = (request.args.get("q") or "").strip()
    state = request.args.get("state")
    status = request.args.get("status")
    company = request.args.get("company_id") or p.primary_company()
    role_type = request.args.get("role_type")
    conn = get_conn()
    try:
        sql = ("SELECT pr.id party_role_id, pr.role_type, pr.segment, pr.status role_status, "
               "pr.owner_user_id, pr.company_id, pr.state, pr.revision, "
               "p.id party_id, p.legal_name, p.trade_name, p.kind, p.document, p.is_demo, "
               "u.name owner_name, "
               "(SELECT status FROM customer_approvals ca WHERE ca.party_role_id=pr.id "
               " AND ca.company_id=pr.company_id ORDER BY revision DESC LIMIT 1) approval_status, "
               "(SELECT valid_until FROM customer_approvals ca WHERE ca.party_role_id=pr.id "
               " AND ca.company_id=pr.company_id ORDER BY revision DESC LIMIT 1) approval_valid "
               "FROM party_roles pr JOIN parties p ON p.id=pr.party_id "
               "LEFT JOIN users u ON u.id=pr.owner_user_id WHERE pr.company_id=?")
        params = [company]
        sc, sp = _scope_clause(p)
        sql += sc
        params += sp
        if q:
            sql += " AND (lower(p.legal_name) LIKE ? OR lower(coalesce(p.trade_name,'')) LIKE ? OR p.document LIKE ?)"
            like = f"%{q.lower()}%"
            params += [like, like, f"%{q}%"]
        if state:
            sql += " AND coalesce(pr.state,p.state)=?"
            params.append(state)
        if status:
            sql += " AND pr.status=?"
            params.append(status)
        if role_type:
            sql += " AND pr.role_type=?"
            params.append(role_type)
        sql += " ORDER BY p.legal_name LIMIT 300"
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()
    for r in rows:
        r["document"] = _mask_doc(r["document"])
    return jsonify({"items": rows, "scope": p.scope_kind(p.primary_company())})


def _mask_doc(doc):
    if not doc:
        return None
    d = _norm_doc(doc)
    if len(d) == 11:
        return f"***.{d[3:6]}.{d[6:9]}-**"
    if len(d) == 14:
        return f"**.***.***/{d[8:12]}-**"
    return doc


@bp.get("/parties/<party_role_id>")
@auth_required("party.read.own", "party.read.team", "party.read.all", "party.read.all.service")
def party_detail(party_role_id):
    p = g.principal
    conn = get_conn()
    try:
        r = conn.execute(
            "SELECT pr.*, p.legal_name, p.trade_name, p.kind, p.document, p.city, p.state, p.is_demo, p.notes "
            "FROM party_roles pr JOIN parties p ON p.id=pr.party_id WHERE pr.id=?",
            (party_role_id,)).fetchone()
        if not r:
            raise RuleError("CLIENTE_INEXISTENTE", "Cliente não encontrado.", status=404)
        role = dict(r)
        allowed = p.allowed_user_ids()
        if allowed is not None and role["owner_user_id"] not in allowed:
            raise RuleError("FORA_DA_CARTEIRA", "Cliente fora do seu escopo.", status=403)
        sites = [dict(x) for x in conn.execute(
            "SELECT * FROM sites WHERE party_id=? ORDER BY active DESC, created_at", (role["party_id"],))]
        contacts = [dict(x) for x in conn.execute(
            "SELECT * FROM contacts WHERE party_id=? ORDER BY is_decision_maker DESC", (role["party_id"],))]
        approvals = [dict(x) for x in conn.execute(
            "SELECT * FROM customer_approvals WHERE party_role_id=? ORDER BY revision DESC",
            (party_role_id,))]
        visits = [dict(x) for x in conn.execute(
            "SELECT id,scheduled_at,kind,goal,result,next_action,next_action_due FROM visits "
            "WHERE party_role_id=? ORDER BY scheduled_at DESC LIMIT 20", (party_role_id,))]
        orders = [dict(x) for x in conn.execute(
            "SELECT so.id,so.number,so.status,so.created_at,r.total_kg,r.grand_total FROM sales_orders so "
            "LEFT JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
            "WHERE so.party_role_id=? ORDER BY so.created_at DESC LIMIT 20", (party_role_id,))]
        gen = [dict(x) for x in conn.execute(
            "SELECT gp.*, rt.commercial_code FROM generator_profiles gp "
            "LEFT JOIN residue_types rt ON rt.id=gp.residue_type_id WHERE gp.party_role_id=?",
            (party_role_id,))]
    finally:
        conn.close()
    role["document_full"] = None
    role["document"] = _mask_doc(role["document"])
    return jsonify({"party_role": role, "sites": sites, "contacts": contacts,
                    "approvals": approvals, "visits": visits, "orders": orders,
                    "generator_profiles": gen,
                    "approval_state": _safe_state(party_role_id, role["company_id"])})


def _safe_state(role_id, company_id):
    conn = get_conn()
    try:
        return customer_state(conn, role_id, company_id)
    finally:
        conn.close()


@bp.get("/parties/<party_role_id>/approval")
@auth_required("party.read.own", "party.read.team", "party.read.all", "party.read.all.service",
               "customer_approval.read.all")
def approval_view(party_role_id):
    p = g.principal
    conn = get_conn()
    try:
        role = conn.execute("SELECT * FROM party_roles WHERE id=?", (party_role_id,)).fetchone()
        if not role:
            raise RuleError("CLIENTE_INEXISTENTE", "Cliente não encontrado.", status=404)
        allowed = p.allowed_user_ids()
        if allowed is not None and role["owner_user_id"] not in allowed:
            raise RuleError("FORA_DA_CARTEIRA", "Fora do escopo.", status=403)
        apps = [dict(x) for x in conn.execute(
            "SELECT ca.*, u.name submitted_by_name, d.name decided_by_name "
            "FROM customer_approvals ca LEFT JOIN users u ON u.id=ca.submitted_by "
            "LEFT JOIN users d ON d.id=ca.decided_by WHERE ca.party_role_id=? "
            "ORDER BY ca.revision DESC", (party_role_id,))]
    finally:
        conn.close()
    return jsonify({"approvals": apps, "state": _safe_state(party_role_id, role["company_id"])})


def _create_party(conn, p, b: dict) -> dict:
    doc = b.get("document") or ""
    ndoc = _norm_doc(doc)
    dedup = f"{ndoc}" if ndoc else None
    if dedup:
        ex = conn.execute("SELECT id, legal_name FROM parties WHERE dedup_key=?", (dedup,)).fetchone()
        if ex:
            raise RuleError("DUPLICIDADE",
                            f"Já existe cadastro com este documento: {ex['legal_name']}. "
                            "Não criamos dois cadastros para o mesmo CNPJ/CPF.",
                            {"party_id": ex["id"]}, status=409)
    pid = new_id()
    conn.execute("INSERT INTO parties(id,kind,legal_name,trade_name,document,document_normalized,"
                 "city,state,dedup_key,is_demo,status,created_by,created_at,updated_at) "
                 "VALUES(?,?,?,?,?,?,?,?,?,1,'ACTIVE',?,?,?)",
                 (pid, b.get("kind") or "PJ", b["legal_name"], b.get("trade_name"), doc, ndoc,
                  b.get("city"), b.get("state"), dedup, p.user_id, utcnow(), utcnow()))
    return {"party_id": pid}


@bp.post("/parties")
@auth_required("party.write.draft", "party.write.all")
def create_party():
    p = g.principal
    b = body()
    if not (b.get("legal_name") or "").strip():
        raise RuleError("NOME_OBRIGATORIO", "Informe a razão social ou nome.")
    company_id = b.get("company_id") or p.primary_company()
    if not p.can_access_company(company_id):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso a esta empresa.", status=403)
    with tx() as conn:
        created = _create_party(conn, p, b)
        role_id = new_id()
        conn.execute("INSERT INTO party_roles(id,party_id,company_id,role_type,segment,fiscal_nature,"
                     "owner_user_id,team_id,state,status,revision,created_at,updated_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?,'ACTIVE',1,?,?)",
                     (role_id, created["party_id"], company_id, b.get("role_type") or "PRODUCER",
                      b.get("segment"), b.get("fiscal_nature"), p.user_id, b.get("team_id"),
                      b.get("state") or (b.get("city") and None), utcnow(), utcnow()))
        site_id = None
        if b.get("address_line"):
            site_id = new_id()
            conn.execute("INSERT INTO sites(id,party_id,name,purpose,address_line,city,state,zip,"
                         "lat,lng,active,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,1,?,?)",
                         (site_id, created["party_id"], b.get("site_name") or "Sede",
                          b.get("site_purpose") or "FISCAL", b["address_line"], b.get("city"),
                          b.get("state"), b.get("zip"), b.get("lat"), b.get("lng"),
                          utcnow(), utcnow()))
        for c in b.get("contacts") or []:
            if c.get("name"):
                conn.execute("INSERT INTO contacts(id,party_id,site_id,name,role,phone,email,"
                             "is_decision_maker,active,created_at) VALUES(?,?,?,?,?,?,?,?,1,?)",
                             (new_id(), created["party_id"], site_id, c["name"], c.get("role"),
                              c.get("phone"), c.get("email"), 1 if c.get("decision_maker") else 0,
                              utcnow()))
        ap_id = new_id()
        conn.execute("INSERT INTO customer_approvals(id,party_role_id,company_id,revision,status,"
                     "fiscal_complete,docs_complete,credit_decision,created_at,updated_at) "
                     "VALUES(?,?,?,1,'DRAFT',?,?, 'PENDING',?,?)",
                     (ap_id, role_id, company_id, 1 if b.get("fiscal_complete") else 0,
                      1 if b.get("docs_complete") else 0, utcnow(), utcnow()))
        A.audit(conn, p, company_id, "party_role", role_id, "CREATE",
                after={"legal_name": b["legal_name"], "document": b.get("document"), "approval_id": ap_id},
                ip=request.remote_addr or "")
        conn.execute("INSERT INTO notifications(id,user_id,company_id,kind,title,body,ref_entity,ref_id,"
                     "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                     (new_id(), p.user_id, company_id, "CADASTRO", "Cadastro criado",
                      f"{b['legal_name']} aguarda envio para análise.",
                      "party_role", role_id, utcnow()))
    return jsonify({"ok": True, "party_role_id": role_id, "approval_id": ap_id,
                    "approval_state": _safe_state(role_id, company_id),
                    "message": "Cadastro em rascunho. A venda só é liberada após aprovação."}), 201


@bp.put("/parties/<party_role_id>")
@auth_required("party.write.draft", "party.write.all")
def update_party(party_role_id):
    p = g.principal
    b = body()
    conn = get_conn()
    try:
        role = conn.execute("SELECT * FROM party_roles WHERE id=?", (party_role_id,)).fetchone()
    finally:
        conn.close()
    if not role:
        raise RuleError("CLIENTE_INEXISTENTE", "Cliente não encontrado.", status=404)
    allowed = p.allowed_user_ids()
    if allowed is not None and role["owner_user_id"] not in allowed:
        raise RuleError("FORA_DA_CARTEIRA", "Fora do escopo.", status=403)
    with tx() as conn:
        before = dict(role)
        conn.execute("UPDATE parties SET legal_name=coalesce(?,legal_name), trade_name=coalesce(?,trade_name),"
                     " city=coalesce(?,city), state=coalesce(?,state), updated_at=? WHERE id=?",
                     (b.get("legal_name"), b.get("trade_name"), b.get("city"), b.get("state"),
                      utcnow(), role["party_id"]))
        conn.execute("UPDATE party_roles SET segment=coalesce(?,segment), fiscal_nature=coalesce(?,fiscal_nature),"
                     " state=coalesce(?,state), revision=revision+1, updated_at=? WHERE id=?",
                     (b.get("segment"), b.get("fiscal_nature"), b.get("state"), utcnow(), party_role_id))
        A.audit(conn, p, role["company_id"], "party_role", party_role_id, "UPDATE",
                before=before, after=b, ip=request.remote_addr or "")
    return jsonify({"ok": True})


@bp.post("/parties/<party_role_id>/sites")
@auth_required("party.write.draft", "party.write.all")
def add_site(party_role_id):
    p = g.principal
    b = body()
    conn = get_conn()
    try:
        role = conn.execute("SELECT * FROM party_roles WHERE id=?", (party_role_id,)).fetchone()
    finally:
        conn.close()
    if not role:
        raise RuleError("CLIENTE_INEXISTENTE", "Cliente não encontrado.", status=404)
    allowed = p.allowed_user_ids()
    if allowed is not None and role["owner_user_id"] not in allowed:
        raise RuleError("FORA_DA_CARTEIRA", "Fora do escopo.", status=403)
    if not (b.get("address_line") or "").strip():
        raise RuleError("ENDERECO_OBRIGATORIO", "Informe o endereço.")
    sid = new_id()
    with tx() as conn:
        conn.execute("INSERT INTO sites(id,party_id,name,purpose,address_line,city,state,zip,lat,lng,"
                     "geo_source,geo_quality,geo_confirmed_at,consent_at,active,created_at,updated_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                     (sid, role["party_id"], b.get("name"), b.get("purpose") or "DELIVERY",
                      b["address_line"], b.get("city"), b.get("state"), b.get("zip"),
                      b.get("lat"), b.get("lng"), b.get("geo_source"),
                      b.get("geo_quality"), utcnow() if b.get("lat") else None,
                      utcnow() if b.get("consent") else None, utcnow(), utcnow()))
        A.audit(conn, p, role["company_id"], "site", sid, "CREATE", after=b,
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "site_id": sid}), 201


@bp.post("/parties/<party_role_id>/approval/submit")
@auth_required("customer_approval.submit", "party.write.all")
def submit_approval(party_role_id):
    p = g.principal
    b = body()
    conn = get_conn()
    try:
        role = conn.execute("SELECT * FROM party_roles WHERE id=?", (party_role_id,)).fetchone()
    finally:
        conn.close()
    if not role:
        raise RuleError("CLIENTE_INEXISTENTE", "Cliente não encontrado.", status=404)
    allowed = p.allowed_user_ids()
    if allowed is not None and role["owner_user_id"] not in allowed:
        raise RuleError("FORA_DA_CARTEIRA", "Fora do escopo.", status=403)
    with tx() as conn:
        ap = conn.execute("SELECT * FROM customer_approvals WHERE party_role_id=? "
                          "ORDER BY revision DESC LIMIT 1", (party_role_id,)).fetchone()
        if not ap:
            raise RuleError("SEM_CADASTRO", "Cadastro inexistente.")
        if ap["status"] in ("APPROVED", "PENDING"):
            raise RuleError("JA_ENVIADO", "Cadastro já está aprovado ou em análise.")
        conn.execute("UPDATE customer_approvals SET status='PENDING', submitted_at=?, submitted_by=?,"
                     " fiscal_complete=?, docs_complete=?, updated_at=? WHERE id=?",
                     (utcnow(), p.user_id, 1 if b.get("fiscal_complete", True) else 0,
                      1 if b.get("docs_complete", True) else 0, utcnow(), ap["id"]))
        A.audit(conn, p, role["company_id"], "customer_approval", ap["id"], "SUBMIT",
                before={"status": ap["status"]}, after={"status": "PENDING"},
                ip=request.remote_addr or "")
        for u in conn.execute("SELECT DISTINCT user_id FROM user_roles WHERE role_code='ADMIN_VENDAS' "
                              "AND active=1").fetchall():
            conn.execute("INSERT INTO notifications(id,user_id,company_id,kind,title,body,ref_entity,"
                         "ref_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (new_id(), u["user_id"], role["company_id"], "APROVACAO_CADASTRO",
                          "Cadastro aguardando análise", "Novo cadastro enviado para validação.",
                          "party_role", party_role_id, utcnow()))
    return jsonify({"ok": True, "state": _safe_state(party_role_id, role["company_id"])})


@bp.get("/customer-approvals")
@auth_required("customer_approval.read.all", "customer_approval.decide", "party.read.all")
def approval_queue():
    p = g.principal
    status = request.args.get("status") or "PENDING"
    company = request.args.get("company_id") or p.primary_company()
    if not p.can_access_company(company):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso.", status=403)
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT ca.*, pr.role_type, pr.owner_user_id, pt.legal_name, pt.trade_name, pt.document, "
            "pt.kind, u.name submitted_by_name, pr.state "
            "FROM customer_approvals ca JOIN party_roles pr ON pr.id=ca.party_role_id "
            "JOIN parties pt ON pt.id=pr.party_id LEFT JOIN users u ON u.id=ca.submitted_by "
            "WHERE ca.company_id=? AND ca.status=? ORDER BY ca.submitted_at ASC",
            (company, status)).fetchall()]
    finally:
        conn.close()
    for r in rows:
        r["document"] = _mask_doc(r["document"])
    return jsonify({"items": rows})


@bp.post("/customer-approvals/<approval_id>/decision")
@auth_required("customer_approval.decide")
def decide_approval(approval_id):
    p = g.principal
    b = body()
    decision = (b.get("decision") or "").upper()
    reason = (b.get("reason") or "").strip()
    if decision not in ("APPROVE", "REJECT", "RETURN"):
        raise RuleError("DECISAO_INVALIDA", "Decisão deve ser APPROVE, REJECT ou RETURN.")
    if decision in ("REJECT", "RETURN") and len(reason) < 5:
        raise RuleError("MOTIVO_OBRIGATORIO", "Motivo é obrigatório para recusar ou devolver.")
    with tx() as conn:
        ap = conn.execute("SELECT * FROM customer_approvals WHERE id=?", (approval_id,)).fetchone()
        if not ap:
            raise RuleError("APROVACAO_INEXISTENTE", "Cadastro não encontrado.", status=404)
        if ap["status"] != "PENDING":
            raise RuleError("NAO_PENDENTE", f"Este cadastro está {ap['status']}; não há o que decidir.", status=409)
        if ap["submitted_by"] == p.user_id:
            raise RuleError("AUTOAPROVACAO",
                            "Quem enviou o cadastro não pode aprová-lo. Identidade distinta é obrigatória.",
                            status=403)
        if decision == "APPROVE":
            valid = b.get("valid_until") or (date.today() + timedelta(days=365)).isoformat()
            credit = (b.get("credit_decision") or "APPROVED").upper()
            conn.execute("UPDATE customer_approvals SET status='APPROVED', decided_at=?, decided_by=?,"
                         " decision_reason=?, valid_until=?, credit_decision=?, credit_limit=?, updated_at=? "
                         "WHERE id=?",
                         (utcnow(), p.user_id, reason or "Aprovado", valid, credit,
                          str(b.get("credit_limit")) if b.get("credit_limit") is not None else None,
                          utcnow(), approval_id))
        else:
            st = "REJECTED" if decision == "REJECT" else "RETURNED"
            conn.execute("UPDATE customer_approvals SET status=?, decided_at=?, decided_by=?,"
                         " decision_reason=?, updated_at=? WHERE id=?",
                         (st, utcnow(), p.user_id, reason, utcnow(), approval_id))
        A.audit(conn, p, ap["company_id"], "customer_approval", approval_id, decision,
                before=dict(ap), after={"decision": decision, "reason": reason},
                ip=request.remote_addr or "")
        conn.execute("INSERT INTO notifications(id,user_id,company_id,kind,title,body,ref_entity,ref_id,"
                     "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                     (new_id(), ap["submitted_by"], ap["company_id"], "DECISAO_CADASTRO",
                      f"Cadastro {decision.lower()}d", reason or "Sem observação.",
                      "party_role", ap["party_role_id"], utcnow()))
    return jsonify({"ok": True, "state": _safe_state(ap["party_role_id"], ap["company_id"])})


@bp.post("/customer-approvals/<approval_id>/revoke")
@auth_required("customer_approval.decide")
def revoke_approval(approval_id):
    p = g.principal
    b = body()
    reason = (b.get("reason") or "").strip()
    if len(reason) < 5:
        raise RuleError("MOTIVO_OBRIGATORIO", "Motivo obrigatório para revogar.")
    with tx() as conn:
        ap = conn.execute("SELECT * FROM customer_approvals WHERE id=?", (approval_id,)).fetchone()
        if not ap:
            raise RuleError("APROVACAO_INEXISTENTE", "Cadastro não encontrado.", status=404)
        conn.execute("UPDATE customer_approvals SET status='REVOKED', blocking_reason=?, "
                     "decided_at=?, decided_by=?, updated_at=? WHERE id=?",
                     (reason, utcnow(), p.user_id, utcnow(), approval_id))
        A.audit(conn, p, ap["company_id"], "customer_approval", approval_id, "REVOKE",
                before={"status": ap["status"]}, after={"status": "REVOKED"}, reason=reason,
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "state": _safe_state(ap["party_role_id"], ap["company_id"])})
