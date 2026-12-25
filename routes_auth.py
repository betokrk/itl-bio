"""Sessão, login e troca de senha."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from flask import Blueprint, current_app, g, jsonify, request
from flask import make_response

import auth as A
from db import get_conn, tx, utcnow

bp = Blueprint("auth", __name__, url_prefix="/api/v1")


def _req_auth(fn):
    from functools import wraps

    @wraps(fn)
    def inner(*a, **kw):
        if not getattr(g, "principal", None):
            return jsonify({"error": {"code": "NAO_AUTENTICADO", "message": "Faça login."}}), 401
        return fn(*a, **kw)
    return inner


@bp.post("/login")
def login():
    b = request.get_json(silent=True) or {}
    email = (b.get("email") or "").strip().lower()
    password = b.get("password") or ""
    otp = b.get("otp") or ""
    if not email or not password:
        return jsonify({"error": {"code": "CAMPOS_OBRIGATORIOS",
                                  "message": "Informe e-mail e senha."}}), 400
    try:
        res = A.login(email, password, ip=request.remote_addr or "",
                      ua=request.headers.get("User-Agent", ""), otp=otp)
    except A.AuthError as e:
        return jsonify({"error": {"code": e.code, "message": e.message,
                                  "mfa_required": e.code == "MFA_REQUIRED"}}), e.status
    resp = make_response(jsonify({"ok": True, "token": res["token"],
                                  "offline_valid_until": res["offline_valid_until"]}))
    secure = os.environ.get("ITL_AMBIENTE", "DEMO") == "PROD"
    resp.set_cookie("itl_token", res["token"], httponly=True, samesite="Lax", secure=secure,
                    max_age=60 * 60 * 12)
    return resp


@bp.post("/logout")
def logout():
    token = ""
    h = request.headers.get("Authorization", "")
    if h.startswith("Bearer "):
        token = h[7:]
    A.logout(token or request.cookies.get("itl_token", ""))
    resp = make_response(jsonify({"ok": True}))
    resp.delete_cookie("itl_token")
    return resp


@bp.get("/session")
def session_info():
    if not g.principal:
        return jsonify({"authenticated": False}), 200
    p: A.Principal = g.principal
    conn = get_conn()
    try:
        companies = [c for c in p.companies if c["id"] in p.company_ids()]
        perms = sorted(p.perms)
        notif = [dict(r) for r in conn.execute(
            "SELECT * FROM notifications WHERE user_id=? AND read_at IS NULL "
            "ORDER BY created_at DESC LIMIT 12", (p.user_id,)).fetchall()]
    finally:
        conn.close()
    return jsonify({
        "authenticated": True,
        "user": {"id": p.user_id, "name": p.name, "email": p.email},
        "roles": [{"code": r["role_code"], "company_id": r["company_id"]} for r in p.roles],
        "permissions": perms,
        "companies": companies,
        "scope": p.scope_kind(p.primary_company()),
        "offline_until": g.session.get("offline_until"),
        "notifications": notif,
        "ambiente": os.environ.get("ITL_AMBIENTE", "DEMO"),
    })


@bp.post("/senha")
@_req_auth
def change_password():
    b = request.get_json(silent=True) or {}
    cur, new = b.get("current") or "", b.get("new") or ""
    if len(new) < 8:
        return jsonify({"error": {"code": "SENHA_CURTA",
                                  "message": "A nova senha precisa de ao menos 8 caracteres."}}), 400
    with tx() as conn:
        u = conn.execute("SELECT * FROM users WHERE id=?", (g.principal.user_id,)).fetchone()
        if not A.verify_password(cur, u["password_hash"]):
            return jsonify({"error": {"code": "SENHA_ATUAL_INVALIDA",
                                      "message": "Senha atual incorreta."}}), 400
        conn.execute("UPDATE users SET password_hash=?, must_change_password=0, updated_at=? WHERE id=?",
                     (A.hash_password(new), utcnow(), g.principal.user_id))
        conn.execute("UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                     (utcnow(), g.principal.user_id))
    return jsonify({"ok": True, "message": "Senha alterada. Entre novamente."})


@bp.get("/health-integrations")
@_req_auth
def integ_health():
    g.principal.require("integration.health", "param.manage")
    from engines import route_provider
    conn = get_conn()
    try:
        fiscal = conn.execute(
            "SELECT * FROM fiscal_configs WHERE status='PUBLISHED' ORDER BY version DESC LIMIT 1").fetchone()
        nf = conn.execute("SELECT COUNT(*) c FROM notifications WHERE read_at IS NULL "
                          "AND user_id=?", (g.principal.user_id,)).fetchone()["c"]
        jobs = [dict(r) for r in conn.execute(
            "SELECT provider,kind,status,attempts,last_error,updated_at FROM integration_jobs "
            "ORDER BY updated_at DESC LIMIT 10").fetchall()]
    finally:
        conn.close()
    return jsonify({
        "rota": {"provider": route_provider(),
                 "status": "DEMO" if route_provider() == "DEMO" else ("NAO_CONFIGURADO" if route_provider() in ("NONE", "") else "OK")},
        "fiscal": {"provider": fiscal["provider"] if fiscal else None,
                   "homologado": bool(fiscal["homologated"]) if fiscal else False},
        "erp": {"status": "NAO_CONECTADO"},
        "notificacoes_nao_lidas": nf,
        "jobs": jobs,
    })
