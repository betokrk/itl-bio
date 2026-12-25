"""Guarda de autorização compartilhada pelos blueprints."""
from __future__ import annotations
from functools import wraps
from flask import g, jsonify, request


def auth_required(*perms: str):
    def deco(fn):
        @wraps(fn)
        def inner(*a, **kw):
            if not getattr(g, "principal", None):
                return jsonify({"error": {"code": "NAO_AUTENTICADO",
                                          "message": "Sessao expirada ou inexistente."}}), 401
            if g.session.get("must_change_password") and request.path.rstrip("/").split("?")[0] not in (
                    "/api/v1/senha", "/api/v1/session"):
                return jsonify({"error": {"code": "TROCA_SENHA_OBRIGATORIA",
                                          "message": "Troque a senha para continuar."}}), 403
            if perms and not any(g.principal.has(p) for p in perms):
                return jsonify({"error": {"code": "FORBIDDEN",
                                          "message": "Sem permissao para esta operacao."}}), 403
            return fn(*a, **kw)
        return inner
    return deco


def body() -> dict:
    return request.get_json(silent=True) or {}


def allowed_user_ids():
    return g.principal.allowed_user_ids()
