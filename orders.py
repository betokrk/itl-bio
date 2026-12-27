"""
ITL Bio — serviço de simulação e pedido.

O servidor calcula tudo. O cliente manda intenção (cliente, itens, modalidade,
prazo) e recebe números, versões de política e estado de cada gate. Nenhum
total vindo do navegador é aceito.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from db import CENT, dec, get_conn, money, new_id, qkg, s, tx, utcnow
from engines import (Conflict, RuleError, commission_on, customer_state, evaluate_authority,
                     requester_role,
                     estimate_route, fiscal_quote, freight_calc, normalize_item,
                     payment_quote, price_line, resolve_commission, resolve_price)


# ------------------------------------------------------------------ helpers
def _sku(conn, code_or_id: str) -> dict:
    r = conn.execute(
        "SELECT sku.*, p.name product_name, p.presentation, p.id product_id, "
        "pk.name packaging_name, pk.code packaging_code "
        "FROM skus sku JOIN products p ON p.id=sku.product_id "
        "JOIN packagings pk ON pk.id=sku.packaging_id "
        "WHERE sku.code=? OR sku.id=?", (code_or_id, code_or_id)).fetchone()
    if not r:
        raise RuleError("SKU_INEXISTENTE", f"SKU {code_or_id} não encontrado.", status=404)
    return dict(r)


def _published(conn, table: str, company_id: str, ref: date | None = None) -> dict | None:
    ref = ref or date.today()
    r = conn.execute(
        f"SELECT * FROM {table} WHERE company_id=? AND status='PUBLISHED' "
        "AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) ORDER BY version DESC LIMIT 1",
        (company_id, ref.isoformat(), ref.isoformat())).fetchone()
    return dict(r) if r else None


def _site(conn, site_id: str) -> dict:
    r = conn.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
    if not r:
        raise RuleError("LOCAL_INEXISTENTE", "Local (endereço) não encontrado.", status=404)
    return dict(r)


def _role(conn, party_role_id: str) -> dict:
    r = conn.execute(
        "SELECT pr.*, p.legal_name, p.trade_name, p.kind, p.document, p.is_demo "
        "FROM party_roles pr JOIN parties p ON p.id=pr.party_id WHERE pr.id=?",
        (party_role_id,)).fetchone()
    if not r:
        raise RuleError("CLIENTE_INEXISTENTE", "Cliente não encontrado.", status=404)
    return dict(r)


# ------------------------------------------------------------- simulação
def _gate_frete(freight: dict) -> dict:
    """O texto do gate não pode chamar estimativa de "rota validada".

    Distância em linha reta é ESTIMATIVA. Dizer que é rota homologada esconde
    do aprovador que o frete pode estar errado — e ele aprova achando que houve
    validação de provedor.
    """
    if freight["status"] != "OK":
        return {"state": "BLOCKED",
                "message": freight.get("reason") or "Frete não calculado.",
                "code": "FRETE_" + freight["status"]}
    homolog = freight.get("homologated")
    km = freight.get("km")
    valor = freight.get("charged")
    if homolog:
        return {"state": "PASSED",
                "message": f"Frete por rota homologada: {km} km, R$ {valor}.",
                "code": "FRETE_OK"}
    return {"state": "PASSED", "warning": True,
            "code": "FRETE_ESTIMADO",
            "message": (f"Frete por ESTIMATIVA de distância ({km} km em linha reta, "
                        f"R$ {valor}), não por rota rodoviária validada. "
                        "Valide a rota antes de fechar se o valor for decisivo.")}


def simulate(conn, principal, payload: dict) -> dict:
    """
    payload:
      company_id, party_role_id, billing_site_id, delivery_site_id,
      dispatch_unit_id, modality CIF|FOB, items[{sku, packs|kg, price_per_ton?}],
      payment_days, installments, channel, customer_ack?
    """
    company_id = payload.get("company_id")
    if not company_id:
        cids = principal.company_ids()
        if not cids:
            raise RuleError("SEM_EMPRESA", "Usuário sem empresa vinculada.", status=403)
        company_id = cids[0]
    if not principal.can_access_company(company_id):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso a esta empresa.", status=403)
    principal.require("quote.simulate", "order.create", "dashboard.seller")

    role = _role(conn, payload["party_role_id"])
    if role["company_id"] != company_id:
        raise RuleError("CLIENTE_OUTRA_EMPRESA", "Cliente pertence a outra empresa.")
    if role["owner_user_id"] and role["owner_user_id"] != principal.user_id:
        allowed = principal.allowed_user_ids()
        if allowed is not None and role["owner_user_id"] not in allowed:
            raise RuleError("FORA_DA_CARTEIRA", "Cliente fora da sua carteira.", status=403)

    billing = _site(conn, payload["billing_site_id"]) if payload.get("billing_site_id") else None
    delivery = _site(conn, payload["delivery_site_id"]) if payload.get("delivery_site_id") else None
    unit = conn.execute("SELECT * FROM business_units WHERE id=?",
                        (payload.get("dispatch_unit_id") or "",)).fetchone()
    unit = dict(unit) if unit else None

    modality = payload.get("modality") or "CIF"
    if modality not in ("CIF", "FOB"):
        raise RuleError("MODALIDADE_INVALIDA", "Modalidade deve ser CIF ou FOB.")
    try:
        payment_days = int(payload.get("payment_days") or 0)
    except (TypeError, ValueError):
        raise RuleError("PRAZO_INVALIDO",
                        "O prazo de pagamento precisa ser um número de dias (0 = à vista).")
    installments = int(payload.get("installments") or 1)
    channel = payload.get("channel") or _infer_channel(role)
    ctx_base = {"channel": channel, "state": role.get("state") or (delivery or {}).get("state"),
                "segment": role.get("segment"), "party_role_id": role["id"],
                "dispatch_unit_id": payload.get("dispatch_unit_id")}
    ref_date = date.today()

    # ---------------- itens
    lines = []
    any_includes_freight = False
    itens_brutos = payload.get("items")
    if itens_brutos is not None and not isinstance(itens_brutos, list):
        raise RuleError("ITENS_INVALIDOS", "A lista de itens está malformada.")
    for raw in (itens_brutos or []):
        if not isinstance(raw, dict):
            raise RuleError("ITEM_INVALIDO", "Cada item do pedido precisa ser um objeto com produto e quantidade.")
        sku = _sku(conn, raw.get("sku") or raw.get("sku_id") or "")
        norm = normalize_item(sku, packs=raw.get("packs"), kg=raw.get("kg"))
        qty = Decimal(norm["quantity_kg"])
        ctx = dict(ctx_base, sku_id=sku["id"], kg=str(qty))
        pr = resolve_price(conn, company_id, sku["id"], ctx, ref_date)
        ref_ton = pr["price_per_ton"]
        proposed = raw.get("price_per_ton")
        price_ton = money(proposed) if proposed not in (None, "") else ref_ton
        if price_ton <= 0:
            raise RuleError("PRECO_INVALIDO", "Preço por tonelada precisa ser maior que zero.")
        if price_ton > ref_ton + Decimal("0.01"):
            # preço acima da tabela é permitido, mas fica registrado (não é desconto)
            pass
        calc = price_line(qty, price_ton, ref_ton)
        any_includes_freight = any_includes_freight or pr["includes_freight"]
        lines.append({
            "sku": sku["code"], "sku_id": sku["id"], "product": sku["product_name"],
            "presentation": sku["presentation"], "packaging": sku["packaging_name"],
            "sales_unit": sku["sales_unit"], "packs": norm["packs"],
            "kg_per_pack": norm["kg_per_pack"], "quantity_kg": str(qty),
            "price_per_ton": str(price_ton), "reference_price_per_ton": str(ref_ton),
            "subtotal": str(calc["subtotal"]), "reference_total": str(calc["reference_total"]),
            "discount_pct": str(calc["discount_pct"]), "discount_value": str(calc["discount_value"]),
            "price_rule_id": pr["rule_id"], "price_table_version": pr["table_version"],
            "price_table_id": pr["table_id"], "includes_tax": pr["includes_tax"],
            "includes_freight": pr["includes_freight"],
        })
    if not lines:
        raise RuleError("SEM_ITENS", "Inclua ao menos um item no pedido.")

    product_subtotal = money(sum(Decimal(l["subtotal"]) for l in lines))
    total_kg = qkg(sum(Decimal(l["quantity_kg"]) for l in lines))
    max_discount = max(Decimal(l["discount_pct"]) for l in lines)
    # desconto ponderado (para o gate e para relatório)
    ref_total = money(sum(Decimal(l["reference_total"]) for l in lines))
    weighted_discount = (Decimal("0") if ref_total <= 0 else
                         ((ref_total - product_subtotal) / ref_total * 100).quantize(
                             Decimal("0.0001")))

    # ---------------- frete
    freight = {"status": "PENDING", "charged": money(0), "component": money(0),
               "trips": 0, "km": None, "rate": None, "source": None, "reason": None,
               "composition": "NOT_APPLICABLE"}
    quote_id = None
    if modality == "FOB":
        freight = {"status": "OK", "charged": money(0), "component": money(0), "trips": 0,
                   "km": None, "rate": None, "source": "FOB",
                   "reason": "FOB: retirada pelo cliente. Frete ITL zero por padrão.",
                   "composition": "NOT_APPLICABLE", "note": "Permitir exceção contratual autorizada."}
    else:
        if not delivery or delivery.get("lat") is None:
            freight["reason"] = ("Endereço de entrega sem coordenadas confirmadas. "
                                 "Confirme o pin no mapa para calcular a rota.")
        elif not unit:
            freight["reason"] = "Unidade expedidora não selecionada."
        else:
            est = estimate_route(unit, delivery)
            if est["status"] != "OK":
                freight.update({"status": "PENDING", "source": est.get("source"),
                                "reason": est["reason"]})
            else:
                tariff = _published(conn, "freight_tariffs", company_id, ref_date)
                if not tariff:
                    freight.update({"status": "PENDING", "source": est.get("source"),
                                    "reason": "Sem tarifário de frete publicado."})
                else:
                    cap = Decimal(str(tariff["capacity_t"])) if tariff.get("capacity_t") else total_kg / 1000
                    fc = freight_calc(tariff, est["km"], modality, cap or total_kg / 1000)
                    composition = "INCLUDED_IN_PRICE" if any_includes_freight else "SEPARATE"
                    freight = {"status": "OK" if est.get("homologated") else "OK",
                               "km": str(est["km"]), "rate": str(fc["rate"]),
                               "trips": fc["trips"], "source": est.get("source"),
                               "homologated": est.get("homologated", False),
                               "component": fc["component"],
                               "charged": money(0) if composition == "INCLUDED_IN_PRICE" else fc["charged"],
                               "composition": composition,
                               "reason": ("Frete incluído no preço do produto — não somado de novo."
                                          if composition == "INCLUDED_IN_PRICE" else ""),
                               "note": est.get("reason", ""),
                               "tariff_id": tariff["id"], "tariff_version": tariff["version"],
                               "origin_unit_id": unit["id"], "delivery_site_id": delivery["id"]}
                    quote_id = new_id()

    # ---------------- fiscal
    fiscal = fiscal_quote(conn, company_id, lines, Decimal(str(freight["charged"])),
                          {"modality": modality})
    tax_added = Decimal(str(fiscal["added_total"]))

    # ---------------- prazo / juros
    policy = _published(conn, "payment_policies", company_id, ref_date)
    if not policy:
        pay = {"installments": [], "interest_total": money(0), "max_days": payment_days,
               "standard_days": 0, "policy_version": None,
               "reason": "Nenhuma política de prazo publicada."}
    else:
        base_kind = policy.get("interest_base") or "PRODUCT"
        base_amount = product_subtotal if base_kind == "PRODUCT" else product_subtotal + tax_added
        pay = payment_quote(policy, base_amount, payment_days, installments, ref_date)
    interest_total = Decimal(str(pay["interest_total"]))

    grand = (product_subtotal + Decimal(str(freight["charged"])) + tax_added + interest_total)

    # ---------------- comissão (só para quem pode ver)
    can_see_commission = principal.has("commission.read.own") or principal.has("commission.read.team") \
        or principal.has("commission.read.all")
    comm_lines = []
    comm_total = Decimal(0)
    if can_see_commission:
        for l in lines:
            c = resolve_commission(conn, company_id, role["owner_user_id"] or principal.user_id,
                                   {"sku_id": l["sku_id"], "presentation": l["presentation"],
                                    "kg": l["quantity_kg"], "discount_pct": l["discount_pct"],
                                    # o PRAZO entra na faixa: à vista paga mais que 60 dias
                                    "payment_days": payment_days,
                                    "channel": channel}, ref_date)
            base = Decimal(l["subtotal"])
            rate = c["rate_pct"] if c else Decimal(0)
            amount = commission_on(base, rate)
            comm_total += amount
            comm_lines.append({"sku": l["sku"], "base": str(money(base)),
                               "rate_pct": str(rate), "amount": str(amount),
                               "rule_id": c["rule_id"] if c else None,
                               "policy_version": c["policy_version"] if c else None})
    else:
        comm_lines = None

    # ---------------- gates
    cust = customer_state(conn, role["id"], company_id)
    auth = evaluate_authority(conn, company_id, ctx_base, max_discount, payment_days, grand,
                              freight["status"], requester=requester_role(principal))
    gates = {
        "CUSTOMER": {"state": "PASSED" if cust["state"] == "PASSED" else "BLOCKED",
                     "message": cust["message"], "code": cust["code"],
                     "snapshot": {"approval_id": cust.get("approval_id")},
                     "owner": "ADMIN_VENDAS"},
        "FISCAL": (
            {"state": "PASSED", "message": "Regras fiscais homologadas.", "code": "FISCAL_OK"}
            if fiscal["status"] == "OK" else
            {"state": "PASSED", "message": fiscal.get("reason"), "code": "FISCAL_DEMO",
             "warning": True}
            if fiscal["status"] == "OK_DEMO" else
            {"state": "BLOCKED", "message": fiscal.get("reason") or "Regra fiscal não homologada.",
             "code": "FISCAL_" + fiscal["status"]}),
        "FREIGHT": _gate_frete(freight),
        "CREDIT": {"state": "PENDING", "code": "CREDITO_PENDENTE",
                   "message": "Limite e situação de crédito são validados pela Administração/Financeiro."},
        "DIRECTOR": ({"state": "BLOCKED", "code": "ALCADA_BLOQUEADA",
                      "message": "; ".join(b["message"] for b in auth["blocked"])}
                     if auth["blocked"] else
                     {"state": "PENDING" if auth["needs_director"] else "PASSED",
                      "code": "EXCECAO_DIRETOR" if auth["needs_director"] else "DENTRO_DA_ALCADA",
                      "message": ("Exceção exige aprovação do diretor." if auth["needs_director"]
                                  else f"Condição dentro da alçada de "
                                       f"{'diretoria' if auth['requester'] == 'DIRETOR_INDUSTRIAL' else 'coordenação' if auth['requester'] == 'COORD_INDUSTRIAL' else 'RC'}.")}),
        "ADMIN": {"state": "PENDING", "code": "LIBERACAO_ADMIN",
                  "message": "Liberação final da Administração de Vendas."},
    }
    blocking = [k for k, v in gates.items() if v["state"] == "BLOCKED"]
    can_submit = not blocking

    out = {
        "company_id": company_id,
        "customer": {"party_role_id": role["id"], "name": role["trade_name"] or role["legal_name"],
                     "document": role["document"], "status": role["status"],
                     "owner_user_id": role["owner_user_id"]},
        "billing_site": billing and {"id": billing["id"], "city": billing["city"], "state": billing["state"]},
        "delivery_site": delivery and {"id": delivery["id"], "city": delivery["city"],
                                       "state": delivery["state"], "lat": delivery["lat"],
                                       "lng": delivery["lng"]},
        "dispatch_unit": unit and {"id": unit["id"], "name": unit["name"]},
        "modality": modality, "channel": channel,
        "items": lines,
        "totals": {"product_subtotal": str(product_subtotal), "freight": str(freight["charged"]),
                   "tax_added": str(money(tax_added)), "interest": str(interest_total),
                   "grand_total": str(money(grand)), "total_kg": str(total_kg),
                   "per_ton_effective": str(money(grand / (total_kg / 1000)) if total_kg else money(0)),
                   "total_tons": str((total_kg / 1000).quantize(Decimal("0.001")))},
        "freight_detail": {k: (str(v) if isinstance(v, Decimal) else v)
                           for k, v in freight.items()},
        "fiscal": fiscal,
        "payment": {"installments": [{"seq": p["seq"], "due_date": p["due_date"],
                                      "days": p["days"], "base": str(p["base"]),
                                      "charge": str(p["charge"]), "total": str(p["total"])}
                                     for p in pay["installments"]],
                    "interest_total": str(interest_total),
                    "max_days": pay.get("max_days"),
                    "standard_days": pay.get("standard_days"),
                    "policy_version": pay.get("policy_version"),
                    "requested_days": payment_days},
        "commission": ({"lines": comm_lines, "total": str(comm_total),
                        "note": "Previsão. Não apurada."} if can_see_commission else None),
        "authority": {"status": auth["status"], "reasons": auth["reasons"],
                      "blocked": auth["blocked"], "requester": auth.get("requester"),
                      "rc": _pub_auth(auth["rc"]), "rc_declared": _pub_auth(auth.get("rc_declared")),
                      "director": _pub_auth(auth["diretor"]),
                      "absolute": _pub_auth(auth["absolute"]),
                      "max_discount_pct": str(max_discount),
                      "weighted_discount_pct": str(weighted_discount)},
        "gates": gates,
        "blocking_gates": blocking,
        "can_submit": can_submit,
        "policy_bundle": {
            "price_table_id": lines[0]["price_table_id"],
            "price_table_versions": sorted({l["price_table_version"] for l in lines}),
            "payment_policy_version": policy["version"] if policy else None,
            "authority_policy_version": auth["rc"]["policy_version"] if auth["rc"] else None,
            "commission_policy_version": comm_lines[0]["policy_version"] if comm_lines else None,
            "fiscal_config_version": fiscal.get("config_version"),
            "freight_tariff_id": freight.get("tariff_id"),
            "as_of": utcnow(),
            "environment": "DEMO",
        },
        "quote_id": quote_id,
        "simulated_at": utcnow(),
        "expires_hint": (date.today() + timedelta(days=7)).isoformat(),
    }
    return out


def _pub_auth(a: dict | None) -> dict | None:
    if not a:
        return None
    return {"policy_version": a["policy_version"], "rule_id": a["rule_id"],
            "max_discount_pct": str(a["max_discount_pct"]),
            "max_days": a["max_days"], "max_order_value": str(a["max_order_value"]) if a["max_order_value"] else None,
            "absolute": a["absolute"]}


def _infer_channel(role: dict) -> str:
    seg = role.get("segment")
    return {"B2C": "B2C", "B2B": "B2B"}.get(seg or "", "B2C")
