"""Visitas, agenda, follow-ups e oportunidades."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from flask import Blueprint, g, jsonify, request

import auth as A
from db import get_conn, new_id, tx, utcnow
from engines import RuleError
from guard import auth_required, body

bp = Blueprint("field", __name__, url_prefix="/api/v1")


@bp.get("/visits")
@auth_required("visit.read.own", "visit.read.team", "visit.read.all", "visit.read.all.service")
def list_visits():
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    conn = get_conn()
    try:
        sql = ("SELECT v.*, pt.legal_name, pt.trade_name, u.name owner_name FROM visits v "
               "JOIN party_roles pr ON pr.id=v.party_role_id JOIN parties pt ON pt.id=pr.party_id "
               "JOIN users u ON u.id=v.owner_user_id WHERE v.company_id=?")
        params = [company]
        allowed = p.allowed_user_ids()
        if allowed is not None:
            sql += f" AND v.owner_user_id IN ({','.join('?' * len(allowed))})"
            params += allowed
        if request.args.get("from"):
            sql += " AND coalesce(v.scheduled_at,v.created_at)>=?"
            params.append(request.args["from"])
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY coalesce(v.scheduled_at,v.created_at) DESC "
                                                    "LIMIT 200", params)]
        fus = [dict(r) for r in conn.execute(
            "SELECT f.*, pt.legal_name FROM followups f LEFT JOIN party_roles pr ON pr.id=f.party_role_id "
            "LEFT JOIN parties pt ON pt.id=pr.party_id WHERE f.owner_user_id=? AND f.status='OPEN' "
            "ORDER BY f.due_at LIMIT 50", (p.user_id,)).fetchall()]
    finally:
        conn.close()
    for v in rows:
        try:
            v["findings"] = json.loads(v.pop("findings_json") or "{}")
        except Exception:
            v["findings"] = {}
    return jsonify({"items": rows, "followups": fus,
                    "overdue": [f for f in fus if f["due_at"] < date.today().isoformat()]})


@bp.post("/visits")
@auth_required("visit.write")
def create_visit():
    p = g.principal
    b = body()
    company = b.get("company_id") or p.primary_company()
    if not b.get("party_role_id"):
        raise RuleError("CLIENTE_OBRIGATORIO", "Selecione o cliente/curtume da visita.")
    local_uuid = b.get("local_uuid")
    with tx() as conn:
        if local_uuid:
            ex = conn.execute("SELECT id FROM visits WHERE local_uuid=?", (local_uuid,)).fetchone()
            if ex:
                return jsonify({"ok": True, "duplicate": True, "id": ex["id"]})
        role = conn.execute("SELECT * FROM party_roles WHERE id=?", (b["party_role_id"],)).fetchone()
        if not role:
            raise RuleError("CLIENTE_INEXISTENTE", "Cliente não encontrado.", status=404)
        allowed = p.allowed_user_ids()
        if allowed is not None and role["owner_user_id"] not in allowed:
            raise RuleError("FORA_DA_CARTEIRA", "Fora do escopo.", status=403)
        vid = new_id()
        loc = b.get("location") or {}
        if not loc.get("lat") and not (b.get("location_unavailable_reason") or "").strip():
            b["location_unavailable_reason"] = "Localização não fornecida (não é obrigatória)."
        conn.execute(
            "INSERT INTO visits(id,company_id,party_role_id,site_id,owner_user_id,opportunity_id,kind,goal,"
            "scheduled_at,started_at,ended_at,participants,findings_json,result,next_action,next_action_due,"
            "next_action_owner,checkin_lat,checkin_lng,checkin_accuracy,location_unavailable_reason,"
            "notes_internal,local_uuid,status,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'DONE',?,?)",
            (vid, company, b["party_role_id"], b.get("site_id"), p.user_id, b.get("opportunity_id"),
             (b.get("kind") or "PRESENCIAL").upper(), b.get("goal"), b.get("scheduled_at") or utcnow(),
             b.get("started_at"), b.get("ended_at") or utcnow(), b.get("participants"),
             json.dumps(b.get("findings") or {}, default=str), b.get("result"), b.get("next_action"),
             b.get("next_action_due"), b.get("next_action_owner") or p.name,
             loc.get("lat"), loc.get("lng"), loc.get("accuracy"), b.get("location_unavailable_reason"),
             b.get("notes_internal"), local_uuid, utcnow(), utcnow()))
        fu_id = None
        if b.get("next_action"):
            due = b.get("next_action_due") or (date.today() + timedelta(days=7)).isoformat()
            fu_id = new_id()
            conn.execute("INSERT INTO followups(id,company_id,visit_id,owner_user_id,party_role_id,action,"
                         "due_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'OPEN',?,?)",
                         (fu_id, company, vid, p.user_id, b["party_role_id"], b["next_action"], due,
                          utcnow(), utcnow()))
        if b.get("opportunity_id"):
            conn.execute("UPDATE opportunities SET updated_at=? WHERE id=?", (utcnow(), b["opportunity_id"]))
        A.audit(conn, p, company, "visit", vid, "CREATE",
                after={"party_role_id": b["party_role_id"], "result": b.get("result")},
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": vid, "followup_id": fu_id}), 201


@bp.post("/followups/<fu_id>/done")
@auth_required("visit.write")
def complete_followup(fu_id):
    p = g.principal
    with tx() as conn:
        f = conn.execute("SELECT * FROM followups WHERE id=?", (fu_id,)).fetchone()
        if not f:
            raise RuleError("FOLLOWUP_INEXISTENTE", "Follow-up não encontrado.", status=404)
        if f["owner_user_id"] != p.user_id and not p.has("visit.read.all"):
            raise RuleError("FORBIDDEN", "Follow-up de outra pessoa.", status=403)
        conn.execute("UPDATE followups SET status='DONE', updated_at=? WHERE id=?", (utcnow(), fu_id))
    return jsonify({"ok": True})


@bp.get("/opportunities")
@auth_required("opportunity.read.own", "opportunity.read.team", "opportunity.read.all")
def list_opportunities():
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    conn = get_conn()
    try:
        sql = ("SELECT o.*, pt.legal_name, pt.trade_name, u.name owner_name FROM opportunities o "
               "LEFT JOIN party_roles pr ON pr.id=o.party_role_id "
               "LEFT JOIN parties pt ON pt.id=pr.party_id LEFT JOIN users u ON u.id=o.owner_user_id "
               "WHERE o.company_id=?")
        params = [company]
        allowed = p.allowed_user_ids()
        if allowed is not None:
            sql += f" AND o.owner_user_id IN ({','.join('?' * len(allowed))})"
            params += allowed
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY o.updated_at DESC LIMIT 200", params)]
        probs = {r["stage"]: r["probability"] for r in conn.execute(
            "SELECT stage, probability FROM stage_probabilities WHERE company_id=? AND version=1", (company,))}
    finally:
        conn.close()
    stages = ["PROSPECT", "QUALIFICATION", "PROPOSAL", "NEGOTIATION", "WON", "LOST"]
    board = {s: [] for s in stages}
    weighted = 0.0
    for r in rows:
        board.setdefault(r["stage"], []).append(r)
        if r["status"] == "OPEN" and r["amount"]:
            weighted += float(r["amount"]) * float(r.get("probability") or probs.get(r["stage"], 0) or 0)
    return jsonify({"items": rows, "board": board, "stages": stages,
                    "weighted_open": round(weighted, 2),
                    "probabilities": probs})


@bp.post("/opportunities")
@auth_required("opportunity.write")
def create_opportunity():
    p = g.principal
    b = body()
    company = b.get("company_id") or p.primary_company()
    with tx() as conn:
        oid = new_id()
        conn.execute("INSERT INTO opportunities(id,company_id,party_role_id,owner_user_id,title,stage,"
                     "probability,amount,estimated_kg,expected_close,status,created_at,updated_at) "
                     "VALUES(?,?,?,?,?,?,?,?,?,?,'OPEN',?,?)",
                     (oid, company, b.get("party_role_id"), p.user_id, b.get("title"),
                      b.get("stage") or "PROSPECT", str(b.get("probability") or "0.1"),
                      str(b.get("amount")) if b.get("amount") is not None else None,
                      str(b.get("estimated_kg")) if b.get("estimated_kg") is not None else None,
                      b.get("expected_close"), utcnow(), utcnow()))
    return jsonify({"ok": True, "id": oid}), 201


@bp.patch("/opportunities/<oid>")
@auth_required("opportunity.write")
def update_opportunity(oid):
    p = g.principal
    b = body()
    with tx() as conn:
        o = conn.execute("SELECT * FROM opportunities WHERE id=?", (oid,)).fetchone()
        if not o:
            raise RuleError("OPORTUNIDADE_INEXISTENTE", "Oportunidade não encontrada.", status=404)
        if o["owner_user_id"] != p.user_id and p.allowed_user_ids() is not None:
            raise RuleError("FORBIDDEN", "Oportunidade de outra carteira.", status=403)
        fields, params = [], []
        for k in ("stage", "probability", "amount", "estimated_kg", "expected_close", "loss_reason", "title"):
            if k in b:
                fields.append(f"{k}=?")
                params.append(str(b[k]) if b[k] is not None else None)
        if b.get("stage") in ("WON", "LOST"):
            fields.append("status=?")
            params.append(b["stage"])
        if not fields:
            return jsonify({"ok": True})
        params += [utcnow(), oid]
        conn.execute(f"UPDATE opportunities SET {', '.join(fields)}, updated_at=? WHERE id=?", params)
        A.audit(conn, p, o["company_id"], "opportunity", oid, "UPDATE", after=b,
                ip=request.remote_addr or "")
    return jsonify({"ok": True})


@bp.get("/agenda")
@auth_required("visit.read.own", "visit.read.team", "visit.read.all")
def agenda():
    """
    Agenda = visitas do escopo do usuário (não só as dele) dentro da janela.
    Sem nada marcado, devolve também as últimas realizadas, para a tela não
    aparecer vazia num perfil de gestão.
    """
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    start = request.args.get("start") or (date.today() - timedelta(days=7)).isoformat()
    end = request.args.get("end") or (date.today() + timedelta(days=21)).isoformat()
    conn = get_conn()
    try:
        base = ("SELECT v.id, v.scheduled_at, v.kind, v.goal, v.status, v.result, pt.legal_name, "
                "pt.trade_name, pr.state, u.name owner_name FROM visits v "
                "JOIN party_roles pr ON pr.id=v.party_role_id JOIN parties pt ON pt.id=pr.party_id "
                "JOIN users u ON u.id=v.owner_user_id WHERE v.company_id=?")
        params = [company]
        allowed = p.allowed_user_ids()
        if allowed is not None:
            base += f" AND v.owner_user_id IN ({','.join('?' * len(allowed))})"
            params += allowed
        rows = [dict(r) for r in conn.execute(
            base + " AND date(coalesce(v.scheduled_at,v.created_at)) BETWEEN date(?) AND date(?) "
                   "ORDER BY v.scheduled_at", params + [start, end])]
        extra = []
        if not rows:
            extra = [dict(r) for r in conn.execute(
                base + " AND date(coalesce(v.scheduled_at,v.created_at)) < date(?) "
                       "ORDER BY coalesce(v.scheduled_at,v.created_at) DESC LIMIT 8",
                params + [start])]
    finally:
        conn.close()
    return jsonify({"items": rows, "recentes": extra, "start": start, "end": end,
                    "vazio": not rows and not extra})
