"""Catálogo, tabelas de preço, versões de política e simulação de frete."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, g, jsonify, request

import auth as A
from db import get_conn, money, new_id, s, tx, utcnow
from engines import RuleError, estimate_route, resolve_price
from guard import auth_required, body

bp = Blueprint("catalog", __name__, url_prefix="/api/v1")


@bp.get("/catalog/skus")
@auth_required("catalog.read", "sku.read", "price.read", "catalog.write")
def skus():
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT sk.id, sk.code, sk.sales_unit, sk.kg_per_pack, sk.min_quantity, "
            "sk.multiple_quantity, sk.weight_confirmed, sk.active, p.presentation, p.name product_name, "
            "pk.name packaging_name, pk.kg_per_pack packaging_kg "
            "FROM skus sk JOIN products p ON p.id=sk.product_id "
            "JOIN packagings pk ON pk.id=sk.packaging_id ORDER BY p.presentation, sk.code").fetchall()]
        company = request.args.get("company_id") or g.principal.primary_company()
        prices = {}
        if company:
            t = conn.execute("SELECT * FROM price_tables WHERE company_id=? AND status='PUBLISHED' "
                             "AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) "
                             "ORDER BY version DESC LIMIT 1",
                             (company, date.today().isoformat(), date.today().isoformat())).fetchone()
            if t:
                for r in conn.execute("SELECT * FROM price_rules WHERE price_table_id=?", (t["id"],)):
                    if r["scope_party_role_id"] or r["scope_channel"] or r["scope_state"] \
                            or r["scope_unit_id"] or r["min_kg"]:
                        continue
                    prices[r["sku_id"]] = {"price": r["price_per_ton"],
                                           "includes_tax": bool(r["price_includes_tax"]),
                                           "includes_freight": bool(r["price_includes_freight"]),
                                           "version": t["version"], "table_id": t["id"]}
    finally:
        conn.close()
    for r in rows:
        r["price_per_ton"] = prices.get(r["id"], {}).get("price")
        r["price_version"] = prices.get(r["id"], {}).get("version")
        r["sellable"] = bool(r["active"]) and (r["sales_unit"] != "BIGBAG" or bool(r["weight_confirmed"]))
    return jsonify({"items": rows,
                    "notes": "Preços em R$/t. Big bag sem peso confirmado não é vendável."})


# ------------------------------------------------------------------ tabelas
@bp.get("/price-tables")
@auth_required("price.read", "catalog.read", "catalog.write", "price.write")
def price_tables():
    company = request.args.get("company_id") or g.principal.primary_company()
    conn = get_conn()
    try:
        tables = [dict(r) for r in conn.execute(
            "SELECT * FROM price_tables WHERE company_id=? ORDER BY version DESC", (company,))]
        for t in tables:
            t["rules_count"] = conn.execute(
                "SELECT COUNT(*) c FROM price_rules WHERE price_table_id=?", (t["id"],)).fetchone()["c"]
            t["total_skus"] = conn.execute(
                "SELECT COUNT(DISTINCT sku_id) c FROM price_rules WHERE price_table_id=?",
                (t["id"],)).fetchone()["c"]
    finally:
        conn.close()
    return jsonify({"items": tables})


@bp.get("/price-tables/<table_id>")
@auth_required("price.read", "catalog.read", "catalog.write", "price.write")
def price_table_detail(table_id):
    conn = get_conn()
    try:
        t = conn.execute("SELECT * FROM price_tables WHERE id=?", (table_id,)).fetchone()
        if not t:
            raise RuleError("TABELA_INEXISTENTE", "Tabela não encontrada.", status=404)
        rules = [dict(r) for r in conn.execute(
            "SELECT r.*, sk.code sku_code, p.presentation FROM price_rules r "
            "JOIN skus sk ON sk.id=r.sku_id JOIN products p ON p.id=sk.product_id "
            "WHERE r.price_table_id=? ORDER BY p.presentation, sk.code", (table_id,)).fetchall()]
        prev = conn.execute("SELECT id, version FROM price_tables WHERE company_id=? AND version<? "
                            "ORDER BY version DESC LIMIT 1", (t["company_id"], t["version"])).fetchone()
        prev_map = {}
        if prev:
            for r in conn.execute("SELECT sku_id, price_per_ton FROM price_rules WHERE price_table_id=?",
                                  (prev["id"],)):
                prev_map[r["sku_id"]] = r["price_per_ton"]
    finally:
        conn.close()
    for r in rules:
        old = prev_map.get(r["sku_id"])
        r["previous_price"] = old
        if old:
            r["delta_pct"] = str(((Decimal(r["price_per_ton"]) - Decimal(old)) / Decimal(old) * 100
                                  ).quantize(Decimal("0.01")))
    return jsonify({"table": dict(t), "rules": rules,
                    "previous_version": prev["version"] if prev else None})


@bp.post("/price-tables/draft")
@auth_required("price.write")
def create_draft():
    p = g.principal
    b = body()
    company = b.get("company_id") or p.primary_company()
    with tx() as conn:
        last = conn.execute("SELECT MAX(version) v FROM price_tables WHERE company_id=?",
                            (company,)).fetchone()["v"] or 0
        tid = new_id()
        conn.execute("INSERT INTO price_tables(id,company_id,version,label,status,valid_from,"
                     "created_by,created_at) VALUES(?,?,?,?,'DRAFT',?,?,?)",
                     (tid, company, last + 1, b.get("label") or f"Tabela {last + 1}",
                      b.get("valid_from") or date.today().isoformat(), p.user_id, utcnow()))
        if b.get("clone_from"):
            for r in conn.execute("SELECT * FROM price_rules WHERE price_table_id=?", (b["clone_from"],)):
                conn.execute("INSERT INTO price_rules(id,price_table_id,sku_id,scope_channel,scope_state,"
                             "scope_segment,scope_party_role_id,scope_unit_id,min_kg,max_kg,price_per_ton,"
                             "currency,price_includes_freight,price_includes_tax,priority,active,created_at) "
                             "VALUES(?,?,?,?,?,?,?,?,?,?,?,'BRL',?,?,?,1,?)",
                             (new_id(), tid, r["sku_id"], r["scope_channel"], r["scope_state"],
                              r["scope_segment"], r["scope_party_role_id"], r["scope_unit_id"],
                              r["min_kg"], r["max_kg"], r["price_per_ton"],
                              r["price_includes_freight"], r["price_includes_tax"], r["priority"], utcnow()))
        A.audit(conn, p, company, "price_table", tid, "CREATE_DRAFT", after={"version": last + 1},
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": tid, "version": last + 1}), 201


@bp.post("/price-tables/<table_id>/rules")
@auth_required("price.write")
def upsert_rule(table_id):
    p = g.principal
    b = body()
    with tx() as conn:
        t = conn.execute("SELECT * FROM price_tables WHERE id=?", (table_id,)).fetchone()
        if not t:
            raise RuleError("TABELA_INEXISTENTE", "Tabela não encontrada.", status=404)
        if t["status"] != "DRAFT":
            raise RuleError("TABELA_PUBLICADA",
                            "Tabela publicada é imutável. Crie uma nova versão para alterar preços.",
                            status=409)
        try:
            price = money(b["price_per_ton"])
        except Exception:
            raise RuleError("PRECO_INVALIDO", "Preço por tonelada inválido.")
        if price < 0:
            raise RuleError("PRECO_INVALIDO", "Preço não pode ser negativo.")
        rid = b.get("rule_id") or new_id()
        if b.get("rule_id"):
            conn.execute("UPDATE price_rules SET price_per_ton=?, priority=?, scope_channel=?, "
                         "scope_state=?, min_kg=?, max_kg=?, price_includes_tax=?, price_includes_freight=? "
                         "WHERE id=? AND price_table_id=?",
                         (str(price), b.get("priority") or 100, b.get("scope_channel"),
                          b.get("scope_state"), b.get("min_kg"), b.get("max_kg"),
                          1 if b.get("includes_tax") else 0, 1 if b.get("includes_freight") else 0,
                          rid, table_id))
        else:
            conn.execute("INSERT INTO price_rules(id,price_table_id,sku_id,scope_channel,scope_state,"
                         "scope_segment,scope_party_role_id,scope_unit_id,min_kg,max_kg,price_per_ton,"
                         "currency,price_includes_freight,price_includes_tax,priority,active,created_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,?,'BRL',?,?,?,1,?)",
                         (rid, table_id, b["sku_id"], b.get("scope_channel"), b.get("scope_state"),
                          b.get("scope_segment"), b.get("scope_party_role_id"), b.get("scope_unit_id"),
                          b.get("min_kg"), b.get("max_kg"), str(price),
                          1 if b.get("includes_freight") else 0, 1 if b.get("includes_tax") else 0,
                          b.get("priority") or 100, utcnow()))
        A.audit(conn, p, t["company_id"], "price_rule", rid, "UPSERT", after=b,
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "rule_id": rid})


@bp.post("/price-tables/<table_id>/import")
@auth_required("price.write")
def import_csv(table_id):
    """Importação CSV com PRÉVIA: nada é gravado sem confirm=true."""
    p = g.principal
    b = body()
    content = b.get("csv") or ""
    confirm = bool(b.get("confirm"))
    conn = get_conn()
    try:
        t = conn.execute("SELECT * FROM price_tables WHERE id=?", (table_id,)).fetchone()
        if not t:
            raise RuleError("TABELA_INEXISTENTE", "Tabela não encontrada.", status=404)
        if t["status"] != "DRAFT":
            raise RuleError("TABELA_PUBLICADA", "Só rascunho aceita importação.", status=409)
        sku_map = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM skus").fetchall()}
        reader = csv.DictReader(io.StringIO(content))
        preview, errors = [], []
        seen = set()
        for i, row in enumerate(reader, start=2):
            code = (row.get("sku") or "").strip()
            raw = (row.get("preco_t") or "").strip().replace(".", "").replace(",", ".") if "," in (row.get("preco_t") or "") \
                else (row.get("preco_t") or "").strip()
            if code not in sku_map:
                errors.append({"line": i, "error": f"SKU '{code}' não existe"})
                continue
            try:
                price = money(raw)
            except Exception:
                errors.append({"line": i, "error": f"Preço inválido: '{raw}'"})
                continue
            if code in seen:
                errors.append({"line": i, "error": f"SKU {code} repetido no arquivo"})
                continue
            seen.add(code)
            preview.append({"sku": code, "sku_id": sku_map[code], "price_per_ton": str(price)})
    finally:
        conn.close()
    if not confirm:
        return jsonify({"preview": preview, "errors": errors,
                        "message": "Prévia. Envie confirm=true para gravar (substitui o preço dos SKUs listados)."})
    if errors:
        raise RuleError("IMPORTACAO_COM_ERROS",
                        "Corrija as linhas com erro antes de importar. Nada foi gravado.",
                        {"errors": errors})
    with tx() as conn:
        for row in preview:
            ex = conn.execute("SELECT id FROM price_rules WHERE price_table_id=? AND sku_id=? "
                              "AND scope_party_role_id IS NULL AND scope_channel IS NULL "
                              "AND scope_state IS NULL AND min_kg IS NULL",
                              (table_id, row["sku_id"])).fetchone()
            if ex:
                conn.execute("UPDATE price_rules SET price_per_ton=? WHERE id=?", (row["price_per_ton"], ex["id"]))
            else:
                conn.execute("INSERT INTO price_rules(id,price_table_id,sku_id,price_per_ton,currency,"
                             "price_includes_tax,priority,active,created_at) "
                             "VALUES(?,?,?,?,'BRL',1,100,1,?)",
                             (new_id(), table_id, row["sku_id"], row["price_per_ton"], utcnow()))
        A.audit(conn, p, t["company_id"], "price_table", table_id, "IMPORT_CSV",
                after={"rows": len(preview)}, ip=request.remote_addr or "")
    return jsonify({"ok": True, "imported": len(preview)})


@bp.post("/price-tables/<table_id>/publish")
@auth_required("price.write")
def publish_table(table_id):
    p = g.principal
    b = body()
    with tx() as conn:
        t = conn.execute("SELECT * FROM price_tables WHERE id=?", (table_id,)).fetchone()
        if not t:
            raise RuleError("TABELA_INEXISTENTE", "Tabela não encontrada.", status=404)
        if t["status"] != "DRAFT":
            raise RuleError("JA_PUBLICADA", "Tabela já publicada.", status=409)
        n = conn.execute("SELECT COUNT(*) c FROM price_rules WHERE price_table_id=?", (table_id,)).fetchone()["c"]
        if not n:
            raise RuleError("TABELA_VAZIA", "Não é possível publicar uma tabela sem preços.")
        # valida empate de prioridade dentro do mesmo escopo (E08)
        rows = conn.execute("SELECT * FROM price_rules WHERE price_table_id=? ORDER BY sku_id, priority",
                            (table_id,)).fetchall()
        seen = {}
        for r in rows:
            key = (r["sku_id"], r["scope_channel"], r["scope_state"], r["scope_segment"],
                   r["scope_party_role_id"], r["scope_unit_id"], r["min_kg"], r["max_kg"], r["priority"])
            if key in seen:
                raise RuleError("REGRA_AMBIGUA_PUBLICACAO",
                                "Há duas regras idênticas em escopo e prioridade. "
                                "Corrija antes de publicar — o motor não escolhe no chute.",
                                {"sku_id": r["sku_id"], "priority": r["priority"]})
            seen[key] = True
        # a versão anterior deixa de valer no mesmo dia, sem apagar histórico
        conn.execute("UPDATE price_tables SET valid_to=?, status='RETIRED' WHERE company_id=? "
                     "AND status='PUBLISHED' AND id<>?",
                     ((date.fromisoformat(b.get("valid_from") or t["valid_from"])
                       - timedelta(days=1)).isoformat(), t["company_id"], table_id))
        conn.execute("UPDATE price_tables SET status='PUBLISHED', valid_from=?, valid_to=?, "
                     "published_at=?, published_by=? WHERE id=?",
                     (b.get("valid_from") or t["valid_from"], b.get("valid_to"), utcnow(), p.user_id, table_id))
        A.audit(conn, p, t["company_id"], "price_table", table_id, "PUBLISH",
                before={"status": t["status"]}, after={"status": "PUBLISHED", "version": t["version"]},
                ip=request.remote_addr or "")
    return jsonify({"ok": True})


# ------------------------------------------------------------ outras versões
def _policy_table(kind: str) -> str:
    return {"payment": "payment_policies", "authority": "authority_policies",
            "commission": "commission_policies", "freight": "freight_tariffs",
            "fiscal": "fiscal_configs"}[kind]


@bp.get("/policies/<kind>")
@auth_required("price.read", "catalog.read", "param.manage", "authority.read", "quote.simulate")
def list_policies(kind):
    if kind not in ("payment", "authority", "commission", "freight", "fiscal"):
        raise RuleError("TIPO_INVALIDO", "Tipo de política inválido.")
    company = request.args.get("company_id") or g.principal.primary_company()
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            f"SELECT * FROM {_policy_table(kind)} WHERE company_id=? ORDER BY version DESC",
            (company,)).fetchall()]
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.get("/policies/authority/effective")
@auth_required("price.read", "quote.simulate", "authority.read", "order.create")
def authority_effective():
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    conn = get_conn()
    try:
        t = conn.execute("SELECT * FROM authority_policies WHERE company_id=? AND status='PUBLISHED' "
                         "ORDER BY version DESC LIMIT 1", (company,)).fetchone()
        if not t:
            return jsonify({"policy": None, "rules": []})
        rules = [dict(r) for r in conn.execute(
            "SELECT * FROM authority_rules WHERE authority_policy_id=? ORDER BY role_code", (t["id"],))]
    finally:
        conn.close()
    return jsonify({"policy": dict(t), "rules": rules})


# ------------------------------------------------------------------ frete
@bp.post("/quotes/freight")
@auth_required("quote.simulate", "order.create", "freight.read")
def quote_freight():
    p = g.principal
    b = body()
    company = b.get("company_id") or p.primary_company()
    conn = get_conn()
    try:
        origin = None
        if b.get("origin_unit_id"):
            origin = conn.execute("SELECT * FROM business_units WHERE id=?", (b["origin_unit_id"],)).fetchone()
        dest = None
        if b.get("delivery_site_id"):
            dest = conn.execute("SELECT * FROM sites WHERE id=?", (b["delivery_site_id"],)).fetchone()
        if dest is None and b.get("lat") and b.get("lng"):
            dest = {"lat": b["lat"], "lng": b["lng"]}
        if origin is None:
            raise RuleError("ORIGEM_OBRIGATORIA", "Selecione a unidade expedidora.")
        if dest is None:
            raise RuleError("DESTINO_OBRIGATORIO", "Selecione o endereço de entrega.")
        est = estimate_route(dict(origin), dict(dest))
        if est["status"] != "OK":
            return jsonify({"status": "PENDING", "reason": est["reason"],
                            "source": est.get("source"), "km": None, "total": None})
        tariff = conn.execute("SELECT * FROM freight_tariffs WHERE company_id=? AND status='PUBLISHED' "
                              "ORDER BY version DESC LIMIT 1", (company,)).fetchone()
        if not tariff:
            return jsonify({"status": "PENDING", "reason": "Sem tarifário publicado.",
                            "source": est.get("source"), "km": None, "total": None})
        from engines import freight_calc
        cap = Decimal(str(tariff["capacity_t"])) if tariff["capacity_t"] else None
        qty = Decimal(str(b.get("quantity_kg") or 0)) / 1000
        fc = freight_calc(dict(tariff), est["km"], "CIF", cap or qty)
        return jsonify({"status": "OK", "km": str(est["km"]), "rate": str(fc["rate"]),
                        "trips": fc["trips"], "total": str(fc["charged"]),
                        "source": est.get("source"), "homologated": est.get("homologated"),
                        "note": est.get("reason"), "tariff_version": tariff["version"]})
    finally:
        conn.close()
