"""Comissões: cadastro por produto e faixa de desconto, publicação e simulação.

A regra que o cliente ditou é em FAIXAS: 100% da tabela (sem desconto) paga x,
90% da tabela (10% de desconto) paga y, e assim por diante. Cada faixa tem um
teto de desconto e uma taxa; o produto pode ter faixas próprias, e o que não
tem regra específica segue a faixa geral.

Duas verdades que o código não deixa esquecer:
  - faixa é TETO: a taxa vale até aquele desconto. Desconto maior não "sobe"
    para a faixa seguinte por acidente — quem não cai em nenhuma faixa fica com
    ZERO e é avisado, nunca com a última taxa.
  - a mesma taxa não pode ter duas regras empatadas para o mesmo item
    (produto + faixa): isso é ambiguidade e a administração tem de corrigir.
"""
from __future__ import annotations

from datetime import date

from flask import Blueprint, g, jsonify, request

from db import get_conn, money, new_id, qkg, utcnow, tx
from engines import RuleError, resolve_commission
from guard import auth_required
import auth as A

bp = Blueprint("comissoes", __name__, url_prefix="/api/v1")

BASE_OPCOES = ("PRODUCT_NET", "PRODUCT_GROSS", "TOTAL")


def _company(p, b):
    cid = b.get("company_id") or request.args.get("company_id") or p.primary_company()
    if not p.can_access_company(cid):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso a esta empresa.", status=403)
    return cid


@bp.get("/commission/policies")
@auth_required("commission.read.own", "commission.read.all", "commission.read.team",
               "commission.write", "price.read", "param.manage")
def list_policies():
    """Versões da tabela de comissão, com as faixas de cada uma."""
    p = g.principal
    company = _company(p, {})
    conn = get_conn()
    try:
        tops = [dict(r) for r in conn.execute(
            "SELECT cp.*, u.name published_by_name FROM commission_policies cp "
            "LEFT JOIN users u ON u.id=cp.published_by WHERE cp.company_id=? "
            "ORDER BY cp.version DESC", (company,))]
        for t in tops:
            t["rules"] = [dict(r) for r in conn.execute(
                "SELECT cr.*, s.code sku_code, s.sales_unit, "
                "tk.name team_name, us.name user_name "
                "FROM commission_rules cr "
                "LEFT JOIN skus s ON s.id=cr.sku_id "
                "LEFT JOIN teams tk ON tk.id=cr.team_id "
                "LEFT JOIN users us ON us.id=cr.user_id "
                "WHERE cr.commission_policy_id=? "
                "ORDER BY cr.priority, s.code NULLS FIRST, "
                "CAST(coalesce(cr.max_discount_pct,'0') AS REAL), "
                "CAST(coalesce(cr.max_payment_days,-1) AS INTEGER)",
                (t["id"],)).fetchall()]
    finally:
        conn.close()
    return jsonify({"items": tops})


@bp.get("/commission/policies/effective")
@auth_required("commission.read.own", "commission.read.all", "commission.read.team",
               "commission.write", "price.read", "quote.simulate")
def effective():
    """A tabela que vale hoje, com o simulador de faixas por produto."""
    p = g.principal
    company = _company(p, {})
    ref = request.args.get("date") or date.today().isoformat()
    conn = get_conn()
    try:
        pol = conn.execute(
            "SELECT * FROM commission_policies WHERE company_id=? AND status='PUBLISHED' "
            "AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) "
            "ORDER BY version DESC LIMIT 1", (company, ref, ref)).fetchone()
        if not pol:
            return jsonify({"policy": None, "rules": [], "skus": []})
        rules = [dict(r) for r in conn.execute(
            "SELECT cr.*, s.code sku_code, s.sales_unit FROM commission_rules cr "
            "LEFT JOIN skus s ON s.id=cr.sku_id WHERE cr.commission_policy_id=? AND cr.active=1 "
            "ORDER BY cr.priority, s.code NULLS FIRST, CAST(coalesce(cr.max_discount_pct,'0') AS REAL)",
            (pol["id"],))]
        # produto e SKU não têm empresa (o mesmo catálogo serve às duas): a lista
        # do formulário vem dos itens da tabela de preço publicada desta empresa
        skus = [dict(r) for r in conn.execute(
            "SELECT DISTINCT s.id, s.code, s.sales_unit FROM skus s "
            "JOIN price_rules pi ON pi.sku_id=s.id "
            "JOIN price_tables ptb ON ptb.id=pi.price_table_id "
            "WHERE ptb.company_id=? AND ptb.status='PUBLISHED' AND s.active=1 "
            "ORDER BY s.code", (company,))]
    finally:
        conn.close()
    return jsonify({"policy": dict(pol), "rules": rules, "skus": skus})


@bp.post("/commission/policies")
@auth_required("commission.write")
def create_policy():
    """Cria uma NOVA versão (rascunho) copiando a última publicada.

    Versão publicada não é editada: mudança de regra é versão nova, senão o
    histórico de comissão já apurado passa a apontar para regra que mudou.
    """
    p = g.principal
    b = request.get_json(silent=True) or {}
    company = _company(p, b)
    with tx() as conn:
        ult = conn.execute("SELECT * FROM commission_policies WHERE company_id=? "
                           "ORDER BY version DESC LIMIT 1", (company,)).fetchone()
        versao = (ult["version"] + 1) if ult else 1
        pid = new_id()
        conn.execute(
            "INSERT INTO commission_policies(id,company_id,version,label,status,valid_from,"
            "valid_to,base,accrual_gate,created_at) VALUES(?,?,?,?,'DRAFT',?,?,?,?,?)",
            (pid, company, versao, b.get("label") or f"Tabela de comissão v{versao}",
             b.get("valid_from") or date.today().isoformat(), b.get("valid_to"),
             (b.get("base") or (ult["base"] if ult else "PRODUCT_NET")),
             (b.get("accrual_gate") or (ult["accrual_gate"] if ult else "APPROVED")),
             utcnow()))
        if ult and b.get("copiar", True):
            for r in conn.execute("SELECT * FROM commission_rules WHERE commission_policy_id=?",
                                  (ult["id"],)).fetchall():
                conn.execute(
                    "INSERT INTO commission_rules(id,commission_policy_id,user_id,team_id,sku_id,"
                    "presentation,channel,min_kg,max_kg,max_discount_pct,max_payment_days,rate_pct,"
                    "priority,active) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (new_id(), pid, r["user_id"], r["team_id"], r["sku_id"],
                     r["presentation"], r["channel"], r["min_kg"], r["max_kg"],
                     r["max_discount_pct"], r["max_payment_days"], r["rate_pct"],
                     r["priority"], r["active"]))
        A.audit(conn, p, company, "commission_policy", pid, "CREATE",
                after={"version": versao, "copiou_de": ult["version"] if ult else None})
    return jsonify({"ok": True, "id": pid, "version": versao}), 201


@bp.post("/commission/policies/<pid>/rules")
@auth_required("commission.write")
def add_rule(pid):
    """Acrescenta uma faixa: produto (ou geral) + teto de desconto -> taxa."""
    p = g.principal
    b = request.get_json(silent=True) or {}
    company = _company(p, b)
    with tx() as conn:
        pol = conn.execute("SELECT * FROM commission_policies WHERE id=? AND company_id=?",
                           (pid, company)).fetchone()
        if not pol:
            raise RuleError("TABELA_INEXISTENTE", "Tabela de comissão não encontrada.", status=404)
        if pol["status"] == "PUBLISHED":
            raise RuleError("TABELA_PUBLICADA",
                            "Tabela publicada não é editada. Crie uma nova versão.")
        taxa = b.get("rate_pct")
        if taxa is None or float(taxa) < 0 or float(taxa) > 100:
            raise RuleError("TAXA_INVALIDA", "A taxa precisa estar entre 0 e 100%.")
        teto = b.get("max_discount_pct")
        if teto is not None and (float(teto) < 0 or float(teto) > 100):
            raise RuleError("DESCONTO_INVALIDO", "O teto de desconto vai de 0 a 100%.")
        sku = b.get("sku_id") or None
        # ambiguidade: mesma chave (produto + teto) já cadastrada na versão
        dup = conn.execute(
            "SELECT id FROM commission_rules WHERE commission_policy_id=? AND active=1 "
            "AND coalesce(sku_id,'')=coalesce(?,'') AND "
            "CAST(coalesce(max_discount_pct,'-1') AS REAL)=CAST(coalesce(?,'-1') AS REAL) "
            "AND coalesce(channel,'')=? AND coalesce(presentation,'')=? "
            "AND CAST(coalesce(max_payment_days,'-1') AS INTEGER)=?",
            (pid, sku, teto, b.get("channel") or "", b.get("presentation") or "",
             int(b["max_payment_days"]) if b.get("max_payment_days") is not None else -1)).fetchone()
        if dup:
            raise RuleError("FAIXA_DUPLICADA",
                            "Já existe uma faixa com este produto, este teto de desconto "
                            "e este prazo. Altere a existente em vez de criar outra.")
        rid = new_id()
        conn.execute(
            "INSERT INTO commission_rules(id,commission_policy_id,user_id,team_id,sku_id,"
            "presentation,channel,min_kg,max_kg,max_discount_pct,max_payment_days,rate_pct,"
            "priority,active) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (rid, pid, b.get("user_id"), b.get("team_id"), sku,
             b.get("presentation"), b.get("channel"),
             str(qkg(b["min_kg"])) if b.get("min_kg") else None,
             str(qkg(b["max_kg"])) if b.get("max_kg") else None,
             str(teto) if teto is not None else None,
             (int(b["max_payment_days"]) if b.get("max_payment_days") is not None else None),
             str(taxa), int(b.get("priority") or 100)))
        A.audit(conn, p, company, "commission_rule", rid, "CREATE",
                after={"policy": pid, "sku": sku, "max_discount": teto, "rate": taxa})
    return jsonify({"ok": True, "id": rid}), 201


@bp.patch("/commission/rules/<rid>")
@auth_required("commission.write")
def edit_rule(rid):
    p = g.principal
    b = request.get_json(silent=True) or {}
    company = _company(p, b)
    with tx() as conn:
        r = conn.execute(
            "SELECT cr.*, cp.status, cp.company_id FROM commission_rules cr "
            "JOIN commission_policies cp ON cp.id=cr.commission_policy_id WHERE cr.id=?",
            (rid,)).fetchone()
        if not r or r["company_id"] != company:
            raise RuleError("REGRA_INEXISTENTE", "Faixa não encontrada.", status=404)
        if r["status"] == "PUBLISHED":
            raise RuleError("TABELA_PUBLICADA",
                            "Tabela publicada não é editada. Crie uma nova versão.")
        sets, vals = [], []
        for campo in ("rate_pct", "max_discount_pct", "max_payment_days"):
            if campo in b and b[campo] is not None:
                if float(b[campo]) < 0 or float(b[campo]) > 100:
                    raise RuleError("VALOR_INVALIDO", f"{campo} vai de 0 a 100.")
                sets.append(campo + "=?"); vals.append(str(b[campo]))
        if "active" in b:
            sets.append("active=?"); vals.append(1 if b["active"] else 0)
        if not sets:
            raise RuleError("NADA_PARA_ALTERAR", "Nenhum campo informado.")
        vals.append(rid)
        conn.execute("UPDATE commission_rules SET " + ", ".join(sets) + " WHERE id=?", vals)
        A.audit(conn, p, company, "commission_rule", rid, "UPDATE",
                before={"rate_pct": r["rate_pct"], "max_discount_pct": r["max_discount_pct"],
                        "active": r["active"]}, after=b)
    return jsonify({"ok": True})


@bp.delete("/commission/rules/<rid>")
@auth_required("commission.write")
def delete_rule(rid):
    p = g.principal
    company = _company(p, {})
    with tx() as conn:
        r = conn.execute(
            "SELECT cr.*, cp.status, cp.company_id FROM commission_rules cr "
            "JOIN commission_policies cp ON cp.id=cr.commission_policy_id WHERE cr.id=?",
            (rid,)).fetchone()
        if not r or r["company_id"] != company:
            raise RuleError("REGRA_INEXISTENTE", "Faixa não encontrada.", status=404)
        if r["status"] == "PUBLISHED":
            raise RuleError("TABELA_PUBLICADA",
                            "Tabela publicada não é editada. Crie uma nova versão.")
        conn.execute("DELETE FROM commission_rules WHERE id=?", (rid,))
        A.audit(conn, p, company, "commission_rule", rid, "DELETE",
                before={"sku_id": r["sku_id"], "max_discount_pct": r["max_discount_pct"],
                        "rate_pct": r["rate_pct"]})
    return jsonify({"ok": True})


@bp.delete("/commission/policies/<pid>")
@auth_required("commission.write")
def delete_draft(pid):
    """Descarta um RASCUNHO. Publicada nunca é apagada — é encerrada por uma nova."""
    p = g.principal
    company = _company(p, {})
    with tx() as conn:
        pol = conn.execute("SELECT * FROM commission_policies WHERE id=? AND company_id=?",
                           (pid, company)).fetchone()
        if not pol:
            raise RuleError("TABELA_INEXISTENTE", "Tabela não encontrada.", status=404)
        if pol["status"] != "DRAFT":
            raise RuleError("NAO_E_RASCUNHO",
                            "Só rascunho é descartado. Versão publicada é encerrada por uma nova.")
        conn.execute("DELETE FROM commission_rules WHERE commission_policy_id=?", (pid,))
        conn.execute("DELETE FROM commission_policies WHERE id=?", (pid,))
        A.audit(conn, p, company, "commission_policy", pid, "DELETE",
                before={"version": pol["version"], "status": pol["status"]})
    return jsonify({"ok": True})


@bp.post("/commission/policies/<pid>/publish")
@auth_required("commission.write", "param.manage")
def publish(pid):
    """Publica a versão. A anterior é encerrada no dia anterior — nunca dois vigentes."""
    p = g.principal
    b = request.get_json(silent=True) or {}
    company = _company(p, b)
    with tx() as conn:
        pol = conn.execute("SELECT * FROM commission_policies WHERE id=? AND company_id=?",
                           (pid, company)).fetchone()
        if not pol:
            raise RuleError("TABELA_INEXISTENTE", "Tabela não encontrada.", status=404)
        if pol["status"] == "PUBLISHED":
            raise RuleError("JA_PUBLICADA", "Esta versão já está publicada.")
        n_regras = conn.execute(
            "SELECT COUNT(*) c FROM commission_rules WHERE commission_policy_id=? AND active=1",
            (pid,)).fetchone()["c"]
        if not n_regras:
            raise RuleError("TABELA_VAZIA",
                            "A tabela não tem nenhuma faixa. Sem faixa, ninguém recebe comissão.")
        inicio = b.get("valid_from") or pol["valid_from"] or date.today().isoformat()
        # fecha a vigente anterior no dia anterior ao início desta
        anterior = conn.execute(
            "SELECT id, valid_from FROM commission_policies WHERE company_id=? AND status='PUBLISHED' "
            "AND id<>? ORDER BY version DESC LIMIT 1", (company, pid)).fetchone()
        if anterior:
            from datetime import datetime, timedelta
            dia_antes = (datetime.fromisoformat(inicio).date() - timedelta(days=1)).isoformat()
            conn.execute("UPDATE commission_policies SET status='RETIRED', valid_to=? WHERE id=?",
                         (dia_antes, anterior["id"]))
        conn.execute("UPDATE commission_policies SET status='PUBLISHED', valid_from=?, "
                     "valid_to=?, published_at=?, published_by=? WHERE id=?",
                     (inicio, b.get("valid_to"), utcnow(), p.user_id, pid))
        A.audit(conn, p, company, "commission_policy", pid, "PUBLISH",
                before={"status": pol["status"]},
                after={"status": "PUBLISHED", "version": pol["version"], "faixas": n_regras})
    return jsonify({"ok": True})


@bp.post("/commission/simulate")
@auth_required("commission.read.own", "commission.read.all", "commission.read.team",
               "commission.write", "quote.simulate")
def simulate():
    """Quanto sai de comissão para um produto num desconto — item a item."""
    p = g.principal
    b = request.get_json(silent=True) or {}
    company = _company(p, b)
    conn = get_conn()
    try:
        # quem recebe a comissão: o vendedor informado, senão o dono das regras
        # (a comissão é do vendedor, não de quem está olhando a tela)
        vendedor = b.get("user_id")
        if not vendedor:
            propr = conn.execute(
                "SELECT cr.user_id, COUNT(*) n FROM commission_rules cr "
                "JOIN commission_policies cp ON cp.id=cr.commission_policy_id "
                "WHERE cp.company_id=? AND cp.status='PUBLISHED' AND cr.user_id IS NOT NULL "
                "GROUP BY cr.user_id ORDER BY n DESC LIMIT 1", (company,)).fetchone()
            vendedor = propr["user_id"] if propr else p.user_id
        sku = conn.execute("SELECT * FROM skus WHERE (id=? OR code=?) AND active=1",
                           (b.get("sku_id"), b.get("sku") or "")).fetchone()
        if not sku:
            raise RuleError("SKU_INEXISTENTE", "Produto não encontrado.", status=404)
        itens = []
        cenarios = b.get("discounts")
        if cenarios is None:
            cenarios = [b.get("discount_pct") or 0]
        prazos = b.get("payment_days_list")
        if prazos is None:
            prazos = [b.get("payment_days", 0)]

        def _num(v, campo):
            try:
                return float(v or 0)
            except (TypeError, ValueError):
                raise RuleError("VALOR_INVALIDO", f"O campo {campo} precisa ser numérico.")

        kg = _num(b.get("kg"), "quantidade")
        cenarios = [_num(x, "desconto") for x in (cenarios or [])]
        prazos = [_num(x, "prazo") for x in (prazos or [])]
        for d in cenarios:
          for pr in prazos:
            ctx = {"sku_id": sku["id"], "presentation": sku["sales_unit"],
                   "kg": b.get("kg") or 0, "discount_pct": d,
                   "payment_days": pr, "channel": b.get("channel")}
            r = resolve_commission(conn, company, vendedor, ctx)
            base = b.get("base_amount")
            if base is None:
                # valor do item = preço publicado da tabela vigente x quantidade
                preco = conn.execute(
                    "SELECT pr.price_per_ton FROM price_rules pr "
                    "JOIN price_tables ptb ON ptb.id=pr.price_table_id "
                    "WHERE ptb.company_id=? AND ptb.status='PUBLISHED' AND pr.sku_id=? "
                    "AND pr.active=1 ORDER BY ptb.version DESC, pr.priority LIMIT 1",
                    (company, sku["id"])).fetchone()
                # preço da tabela é POR TONELADA; o desconto reduz o valor do item
                base = (float(preco["price_per_ton"]) * kg / 1000 * (1 - float(d) / 100)
                        if preco else 0)
            taxa = float(r["rate_pct"]) if r else 0
            itens.append({
                "discount_pct": float(d),
                "pct_da_tabela": round(100 - float(d), 2),
                "payment_days": pr,
                "rate_pct": taxa,
                "base": round(float(base or 0), 2),
                "comissao": round(float(base or 0) * taxa / 100, 2),
                "regra_encontrada": bool(r and r.get("rule_id")),
                "nota": (r or {}).get("note", ""),
            })
    finally:
        conn.close()
    return jsonify({"produto": {"code": sku["code"], "sales_unit": sku["sales_unit"]},
                    "itens": itens,
                    "aviso": "Faixa é teto de desconto. Sem faixa aplicável a comissão é zero, "
                             "nunca a da última faixa."})
