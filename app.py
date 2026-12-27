"""
ITL Bio — aplicação HTTP.

Autenticação por token (Bearer) emitido no login; o token é o único insumo de
identidade. Toda rota passa por `auth_required` e declara a permissão exigida.
Erros de regra voltam 422, conflito 409, autorização 403 — sempre com código
máquina-legível para a interface reagir.
"""
from __future__ import annotations

import json
import os
import traceback
from datetime import datetime, timedelta

from flask import Flask, g, jsonify, request, send_from_directory, session

import auth as A
from db import get_conn, init_db, utcnow, _corrigir_dados, tx
from engines import RuleError

BASE = os.path.dirname(os.path.abspath(__file__))


def create_app() -> Flask:
    app = Flask(__name__, static_folder=os.path.join(BASE, "static"),
                static_url_path="/static", template_folder=os.path.join(BASE, "templates"))
    app.config["SECRET_KEY"] = os.environ.get("ITL_SECRET", os.urandom(32).hex())
    app.config["MAX_CONTENT_LENGTH"] = 24 * 1024 * 1024
    init_db()

    # ---------------------------------------------------------- identidade
    def _token() -> str:
        h = request.headers.get("Authorization", "")
        if h.startswith("Bearer "):
            return h[7:].strip()
        return request.cookies.get("itl_token", "")

    @app.before_request
    def _attach_principal():
        g.principal = None
        g.token = _token()
        if not g.token:
            return
        sess = A.session_from_token(g.token, allow_expired_offline=False)
        if not sess:
            return
        g.principal = A.Principal(sess["user_id"], sess["email"], sess["name"])
        g.session = sess

    def auth_required(*perms: str):
        from functools import wraps

        def deco(fn):
            @wraps(fn)
            def inner(*a, **kw):
                if not g.principal:
                    return jsonify({"error": {"code": "NAO_AUTENTICADO",
                                              "message": "Sessão expirada ou inexistente."}}), 401
                if g.session.get("must_change_password") and request.path not in ("/api/v1/senha",
                                                                                  "/api/v1/session"):
                    return jsonify({"error": {"code": "TROCA_SENHA_OBRIGATORIA",
                                              "message": "Troque a senha para continuar."}}), 403
                if perms:
                    try:
                        g.principal.require(*perms)
                    except A.AuthError as e:
                        return jsonify({"error": {"code": e.code, "message": e.message}}), e.status
                return fn(*a, **kw)
            return inner
        return deco

    def body() -> dict:
        if not request.data:
            return {}
        try:
            return json.loads(request.data.decode("utf-8"))
        except Exception:
            return {}

    # ------------------------------------------------------------- erros
    @app.errorhandler(RuleError)
    def _rule_error(e: RuleError):
        return jsonify({"error": {"code": e.code, "message": e.message, "details": e.details}}), e.status

    from engines import Conflict

    @app.errorhandler(Conflict)
    def _conflict(e: Conflict):
        return jsonify({"error": {"code": getattr(e, "code", "CONFLITO"),
                                  "message": str(e)}}), 409

    @app.errorhandler(A.AuthError)
    def _auth_error(e: A.AuthError):
        return jsonify({"error": {"code": e.code, "message": e.message}}), e.status

    @app.errorhandler(404)
    def _nf(e):
        if request.path.startswith("/api/"):
            return jsonify({"error": {"code": "NAO_ENCONTRADO", "message": "Rota inexistente."}}), 404
        return send_from_directory(app.template_folder, "index.html")

    from db import ValorInvalido

    @app.errorhandler(ValorInvalido)
    def _valor_negocio(e: ValorInvalido):
        return jsonify({"error": {"code": "VALOR_INVALIDO",
                                  "message": str(e),
                                  "details": {"campo": e.campo}}}), 422

    @app.errorhandler(KeyError)
    def _campo_faltando(e: KeyError):
        """Campo obrigatório ausente é pedido inválido, não pane."""
        campo = str(e).strip("'\"")
        return jsonify({"error": {"code": "CAMPO_OBRIGATORIO",
                                  "message": f"Falta o campo obrigatório: {campo}.",
                                  "details": {"campo": campo}}}), 422

    @app.errorhandler(ValueError)
    def _valor_invalido(e: ValueError):
        """Valor que não converte (texto onde se espera número) é culpa do PEDIDO,
        não do servidor: devolve 422 dizendo qual campo, em vez de 500 opaco."""
        msg = str(e)
        campo = ""
        import re as _re
        m = _re.search(r"'([^']+)'", msg)
        if m:
            campo = " (campo: " + m.group(1) + ")"
        return jsonify({"error": {"code": "VALOR_INVALIDO",
                                  "message": "Valor inválido" + campo + ". Verifique o que foi informado.",
                                  "details": {"tecnico": msg}}}), 422

    @app.errorhandler(TypeError)
    def _tipo_invalido(e: TypeError):
        """Argumento com o tipo errado (lista onde se espera texto, etc.)."""
        return jsonify({"error": {"code": "TIPO_INVALIDO",
                                  "message": "Um campo veio com o tipo errado. Verifique o formulário.",
                                  "details": {"tecnico": str(e)}}}), 422

    import sqlite3 as _sq
    @app.errorhandler(_sq.IntegrityError)
    def _integridade(e):
        """Viola chave única ou referência: é regra de negócio, não pane."""
        txt = str(e)
        if "UNIQUE" in txt:
            msg = "Já existe um registro com este dado (duplicidade)."
            code = "DUPLICADO"
        elif "FOREIGN KEY" in txt:
            msg = "O registro referenciado não existe."
            code = "REFERENCIA_INVALIDA"
        elif "CHECK" in txt:
            msg = "Valor fora do permitido para este campo."
            code = "VALOR_FORA_DA_FAIXA"
        elif "NOT NULL" in txt:
            msg = "Um campo obrigatório ficou vazio."
            code = "CAMPO_OBRIGATORIO"
        else:
            msg = "O registro viola uma regra de integridade."
            code = "INTEGRIDADE"
        return jsonify({"error": {"code": code, "message": msg,
                                  "details": {"tecnico": txt}}}), 422

    @app.errorhandler(500)
    def _ise(e):
        return jsonify({"error": {"code": "ERRO_INTERNO",
                                  "message": "Erro interno registrado. Tente novamente."}}), 500

    # ------------------------------------------------------------ registro
    from routes_auth import bp as auth_bp
    from routes_customers import bp as customers_bp
    from routes_catalog import bp as catalog_bp
    from routes_orders import bp as orders_bp
    from routes_field import bp as field_bp
    from routes_services import bp as services_bp
    from routes_dashboard import bp as dashboard_bp
    from routes_admin import bp as admin_bp
    from routes_sync import bp as sync_bp
    from routes_comissoes import bp as comissoes_bp

    for bp in (auth_bp, customers_bp, catalog_bp, orders_bp, field_bp, services_bp,
               dashboard_bp, admin_bp, sync_bp, comissoes_bp):
        app.register_blueprint(bp)

    # expõe helpers ao blueprints
    app.auth_required = auth_required
    app.body = body

    @app.get("/health")
    def health():
        try:
            conn = get_conn()
            conn.execute("SELECT 1").fetchone()
            import sqlite3 as _s
            info = {"ok": True, "at": utcnow(),
                    "ambiente": os.environ.get("ITL_AMBIENTE", "DEMO"),
                    "sqlite": _s.sqlite_version,
                    "db": conn.execute("PRAGMA database_list").fetchone()[2] if conn else None}
            try:
                conn.execute("SELECT json_extract('{\"a\":1}','$.a')").fetchone()
                info["json1"] = True
            except Exception:
                info["json1"] = False
            try:
                info["colunas_invoice"] = "invoice_number" in [
                    x[1] for x in conn.execute("PRAGMA table_info(sales_orders)").fetchall()]
                info["faturados_sem_nota"] = conn.execute(
                    "SELECT COUNT(*) c FROM sales_orders WHERE status='INVOICED' "
                    "AND (invoice_number IS NULL OR invoice_number='')").fetchone()["c"]
            except Exception as e:
                info["erro_schema"] = str(e)
            finally:
                conn.close()
            return jsonify(info)
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)}), 503

    @app.get("/manifest.webmanifest")
    def manifest():
        return jsonify({
            "name": "ITL Bio — Gestão Comercial", "short_name": "ITL Bio",
            "start_url": "/", "display": "standalone", "background_color": "#f3f6f1",
            "theme_color": "#145c43", "lang": "pt-BR",
            "icons": [{"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"}],
        })

    @app.get("/sw.js")
    def sw():
        resp = send_from_directory(app.static_folder, "sw.js")
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["Cache-Control"] = "no-cache"
        resp.headers["Service-Worker-Allowed"] = "/"
        return resp

    # ---------------------------------------------------------- versionamento
    # O celular guardava core.js velho e carregava tela nova: metade-nova,
    # metade-velha, e a tela caía com "count is not a function". Cada arquivo
    # recebe um carimbo do próprio conteúdo, e o HTML nunca é cacheado.
    import hashlib
    import re as _re

    def _carimbo(caminho: str) -> str:
        try:
            with open(caminho, "rb") as f:
                return hashlib.sha1(f.read()).hexdigest()[:10]
        except OSError:
            return "0"

    def _html_versionado() -> str:
        base = app.template_folder
        with open(os.path.join(base, "index.html"), encoding="utf-8") as f:
            html = f.read()
        for m in set(_re.findall(r'/static/(?:js|css)/[\w.-]+', html)):
            alvo = os.path.join(app.static_folder, m[len("/static/"):])
            html = html.replace(m + '"', m + "?v=" + _carimbo(alvo) + '"')
            html = html.replace(m + "'", m + "?v=" + _carimbo(alvo) + "'")
        return html

    @app.get("/")
    @app.get("/app")
    @app.get("/app/<path:any>")
    def index(any=None):
        resp = app.response_class(_html_versionado(), mimetype="text/html")
        resp.headers["Cache-Control"] = "no-store, must-revalidate"
        return resp

    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app = create_app()
    if os.environ.get("ITL_SEED") == "1":
        import seed
        print(seed.seed_all(force=os.environ.get("ITL_SEED_FORCE") == "1"))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("ITL_DEBUG") == "1")
