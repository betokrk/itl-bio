"""
ITL Bio — motores de cálculo e governança.

Tudo aqui é função pura sobre insumos versionados: o mesmo pedido reproduz o
mesmo número depois (E44). Dinheiro em Decimal, arredondamento HALF_UP, nunca
float. Nenhum total é aceito do cliente: o servidor sempre recalcula.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

import os

from db import CENT, dec, money, qkg, s, utcnow


class RuleError(Exception):
    """Violação de regra de negócio (HTTP 422) com código máquina-legível."""

    def __init__(self, code: str, message: str, details: dict | None = None, status: int = 422):
        self.code = code
        self.message = message
        self.details = details or {}
        self.status = status
        super().__init__(message)


class Conflict(Exception):
    """Concorrência otimista: a revisão mudou (HTTP 409)."""

    def __init__(self, message: str, code: str = "CONFLITO_REVISAO"):
        self.message = message
        self.code = code
        super().__init__(message)


ROLE_LABEL = {"RC_INDUSTRIAL": "RC", "COORD_INDUSTRIAL": "coordenação",
              "DIRETOR_INDUSTRIAL": "diretoria"}


def _pct(v) -> Decimal:
    return Decimal(str(v or 0))


def _today() -> date:
    return date.today()


def _d(v) -> date | None:
    if not v:
        return None
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


# =========================================================== 1. quantidade
def normalize_item(sku: dict, packs=None, kg=None, price_per_ton=None) -> dict:
    """Converte embalagens em kg e valida mínimo/múltiplo. Nunca inventa peso."""
    unit = sku["sales_unit"]
    if unit in ("SACK", "BIGBAG"):
        if packs in (None, ""):
            raise RuleError("QTD_OBRIGATORIA", "Informe o número de embalagens.")
        try:
            packs = int(Decimal(str(packs)))
        except Exception:
            raise RuleError("QTD_INVALIDA", "Quantidade de embalagens inválida.")
        if packs <= 0:
            raise RuleError("QTD_INVALIDA", "A quantidade precisa ser maior que zero.")
        if not sku.get("kg_per_pack"):
            raise RuleError(
                "PESO_NAO_CONFIGURADO",
                f"O peso por embalagem do SKU {sku['code']} não está configurado. "
                "A administração precisa definir o peso real antes da venda.",
                {"sku": sku["code"]})
        if unit == "BIGBAG" and not sku.get("weight_confirmed"):
            raise RuleError(
                "PESO_NAO_CONFIRMADO",
                f"O peso do big bag do SKU {sku['code']} ainda não foi confirmado pela ITL. "
                "Big bag sem peso confirmado não pode ser vendido.",
                {"sku": sku["code"]})
        per_pack = Decimal(str(sku["kg_per_pack"]))
        total_kg = qkg(per_pack * packs)
        minimum = Decimal(str(sku.get("min_quantity") or 1))
        multiple = Decimal(str(sku.get("multiple_quantity") or 1))
        if Decimal(packs) < minimum:
            raise RuleError("MINIMO_NAO_ATINGIDO",
                            f"Mínimo de {minimum.normalize()} embalagens para {sku['code']}.",
                            {"min": str(minimum)})
        if multiple > 1 and Decimal(packs) % multiple != 0:
            raise RuleError("MULTIPLO_INVALIDO",
                            f"A quantidade deve ser múltipla de {multiple.normalize()} embalagens.",
                            {"multiplo": str(multiple)})
        return {"sku_id": sku["id"], "code": sku["code"], "sales_unit": unit,
                "packs": packs, "kg_per_pack": str(per_pack), "quantity_kg": str(total_kg)}

    # granel
    if kg in (None, ""):
        raise RuleError("QTD_OBRIGATORIA", "Informe a quantidade em kg para venda a granel.")
    total_kg = qkg(kg)
    if total_kg <= 0:
        raise RuleError("QTD_INVALIDA", "A quantidade precisa ser maior que zero.")
    minimum = Decimal(str(sku.get("min_quantity") or 0))
    multiple = Decimal(str(sku.get("multiple_quantity") or 1))
    if minimum and total_kg < minimum:
        raise RuleError("MINIMO_NAO_ATINGIDO", f"Mínimo de {minimum.normalize()} kg.", {"min": str(minimum)})
    if multiple > 1 and total_kg % multiple != 0:
        raise RuleError("MULTIPLO_INVALIDO", f"Quantidade deve ser múltipla de {multiple.normalize()} kg.")
    return {"sku_id": sku["id"], "code": sku["code"], "sales_unit": unit,
            "packs": None, "kg_per_pack": None, "quantity_kg": str(total_kg)}


# =============================================================== 2. preço
def _scope_matches(rule: dict, ctx: dict) -> bool:
    if rule.get("scope_channel") and rule["scope_channel"] != ctx.get("channel"):
        return False
    if rule.get("scope_state") and rule["scope_state"] != ctx.get("state"):
        return False
    if rule.get("scope_segment") and rule["scope_segment"] != ctx.get("segment"):
        return False
    if rule.get("scope_party_role_id") and rule["scope_party_role_id"] != ctx.get("party_role_id"):
        return False
    if rule.get("scope_unit_id") and rule["scope_unit_id"] != ctx.get("dispatch_unit_id"):
        return False
    kgv = Decimal(str(ctx.get("kg") or 0))
    if rule.get("min_kg") not in (None, "") and kgv < Decimal(str(rule["min_kg"])):
        return False
    if rule.get("max_kg") not in (None, "") and kgv > Decimal(str(rule["max_kg"])):
        return False
    return True


def resolve_price(conn, company_id: str, sku_id: str, ctx: dict,
                  reference_date: date | None = None) -> dict:
    """
    Seleciona a tabela publicada e vigente e, dentro dela, a regra de melhor
    prioridade que casa com o escopo. Empate de prioridade é REJEITADO (E08),
    nunca resolvido no chute.
    """
    ref = reference_date or _today()
    tables = conn.execute(
        "SELECT * FROM price_tables WHERE company_id=? AND status='PUBLISHED' "
        "AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) ORDER BY version DESC",
        (company_id, ref.isoformat(), ref.isoformat())).fetchall()
    if not tables:
        raise RuleError("SEM_TABELA_VIGENTE",
                        "Nenhuma tabela de preço publicada e vigente para esta empresa.",
                        {"company_id": company_id})

    candidates = []
    for t in tables:
        rules = conn.execute(
            "SELECT * FROM price_rules WHERE price_table_id=? AND sku_id=? AND active=1",
            (t["id"], sku_id)).fetchall()
        for r in rules:
            rd = dict(r)
            if _scope_matches(rd, ctx):
                rd["_table"] = dict(t)
                candidates.append(rd)
    if not candidates:
        raise RuleError(
            "SEM_PRECO_ELEGIVEL",
            "Não existe preço elegível para este SKU e escopo. Envio bloqueado — "
            "não é permitido usar preço zero.",
            {"sku_id": sku_id, "escopo": ctx})

    candidates.sort(key=lambda r: (r["priority"], -r["_table"]["version"]))
    best_priority = candidates[0]["priority"]
    tied = [c for c in candidates if c["priority"] == best_priority]
    # empate só é ambiguidade se as regras não forem idênticas em escopo
    distinct = {(c["_table"]["id"], c["id"]) for c in tied}
    if len(distinct) > 1:
        raise RuleError(
            "REGRA_AMBIGUA",
            "Duas regras de preço com a mesma prioridade casam com este pedido. "
            "A administração precisa corrigir a prioridade — o sistema não escolhe no chute.",
            {"prioridades": [{"tabela": c["_table"]["version"], "regra": c["id"],
                              "preco": c["price_per_ton"]} for c in tied]})
    best = tied[0]
    return {
        "rule_id": best["id"],
        "table_id": best["_table"]["id"],
        "table_version": best["_table"]["version"],
        "table_label": best["_table"]["label"],
        "price_per_ton": money(best["price_per_ton"]),
        "includes_freight": bool(best["price_includes_freight"]),
        "includes_tax": bool(best["price_includes_tax"]),
        "priority": best["priority"],
        "currency": best["currency"],
    }


def price_line(qty_kg: Decimal, price_per_ton: Decimal, reference_per_ton: Decimal) -> dict:
    subtotal = money(qty_kg / Decimal(1000) * price_per_ton)
    ref_total = money(qty_kg / Decimal(1000) * reference_per_ton)
    if reference_per_ton <= 0:
        discount_pct = Decimal("0")
    else:
        discount_pct = ((reference_per_ton - price_per_ton) / reference_per_ton * 100).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return {"subtotal": subtotal, "reference_total": ref_total,
            "discount_pct": discount_pct,
            "discount_value": money(ref_total - subtotal)}


# =============================================================== 3. frete
def route_provider() -> str:
    import os
    return os.environ.get("ITL_ROTA_PROVIDER", "DEMO").upper()


def road_factor() -> Decimal:
    import os
    return Decimal(os.environ.get("ITL_ROTA_FATOR_RODOVIA", "1.28"))


def estimate_route(origin: dict, dest: dict) -> dict:
    """
    Adaptador de rota, substituível. SEM credencial de provedor real, a rota
    NÃO é inventada: fica pendente. O modo DEMO devolve estimativa marcada como
    tal, para permitir demonstração ponta a ponta — nunca como fato.
    """
    provider = route_provider()
    try:
        lat1, lng1 = float(origin["lat"]), float(origin["lng"])
        lat2, lng2 = float(dest["lat"]), float(dest["lng"])
    except (TypeError, ValueError, KeyError):
        return {"status": "PENDING", "source": provider,
                "reason": "Origem ou destino sem coordenadas confirmadas. "
                          "Confirme o endereço/ pin no mapa para calcular a rota."}
    if provider in ("NONE", "", "OFF"):
        return {"status": "PENDING", "source": "NONE",
                "reason": "Provedor de rotas não configurado. Frete pendente de cotação."}

    # distância geodésica (haversine) — não é rota rodoviária, é insumo do modo demo
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    straight = 2 * r * math.asin(math.sqrt(a))
    km = (Decimal(str(straight)) * road_factor()).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return {"status": "OK", "source": "DEMO_ESTIMATIVA", "km": km,
            "homologated": False,
            "reason": "Distância estimada em modo demonstração (linha reta × fator rodoviário "
                      "configurável). Não é rota rodoviária validada por provedor."}


def freight_calc(tariff: dict, km: Decimal, modality: str, capacity_t: Decimal | None) -> dict:
    """
    Frete-base = km faturáveis × R$/km × viagens. FOB zera o frete da ITL por
    padrão; CIF calcula. Quando a tabela de preço já embute o frete, o valor é
    mantido como componente econômico e NÃO somado de novo ao total.
    """
    if modality == "FOB":
        return {"trips": 0, "km_billable": Decimal("0"), "rate": Decimal("0"),
                "charged": money(0), "component": money(0), "composition": "NOT_APPLICABLE",
                "note": "FOB: retirada pelo cliente, frete ITL zero."}

    direction = tariff.get("direction") or "ONE_WAY"
    km_billable = km * 2 if direction == "ROUND_TRIP" else km
    trips = 1
    capacity = tariff.get("capacity_t")
    if capacity_t and capacity_t > 0 and Decimal(str(capacity)) > 0:
        trips = int(math.ceil(capacity_t / Decimal(str(capacity))))
    rate = Decimal(str(tariff.get("rate_per_km") or 0))
    raw = km_billable * rate * trips
    minimum = Decimal(str(tariff.get("minimum_charge") or 0))
    if raw < minimum:
        raw = minimum
    step = Decimal(str(tariff.get("rounding_step") or "0.01"))
    if step > 0:
        raw = (raw / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step
    value = money(raw)
    return {"trips": trips, "km_billable": km_billable, "rate": rate,
            "charged": value, "component": value, "composition": "SEPARATE",
            "note": ""}


# ============================================================== 4. fiscal
def fiscal_quote(conn, company_id: str, lines: list[dict], freight_charged: Decimal,
                 context: dict) -> dict:
    """
    Adaptador fiscal. Retorna decomposição por item e total, com inclusão
    explícita. Sem regra homologada o resultado NÃO é final e a aprovação fica
    vedada — nunca acrescenta tributo já embutido (E16).
    """
    cfg = conn.execute(
        "SELECT * FROM fiscal_configs WHERE company_id=? AND status='PUBLISHED' "
        "ORDER BY version DESC LIMIT 1", (company_id,)).fetchone()
    if not cfg:
        return {"status": "BLOCKED", "homologated": False, "taxes": [],
                "added_total": money(0), "included_total": money(0),
                "reason": "Nenhuma configuração fiscal publicada. Aprovação e faturamento vedados."}

    env_demo = os.environ.get("ITL_AMBIENTE", "DEMO") == "DEMO"
    raw_rules = os.environ.get("ITL_FISCAL_DEMO_REGRAS", "")
    taxes = []
    if cfg["provider"] == "DEMO" and raw_rules:
        try:
            rules = json.loads(raw_rules)
        except Exception:
            rules = []
        for r in rules:
            code = r.get("code")
            rate = Decimal(str(r.get("rate_pct") or 0))
            mode = (r.get("mode") or "INCLUDED").upper()  # INCLUDED | ADDED
            base_kind = (r.get("base") or "PRODUCT").upper()
            include_freight = bool(r.get("aplica_frete"))
            for ln in lines:
                base = ln["subtotal"] if base_kind == "PRODUCT" else freight_charged
                if base_kind == "FREIGHT" and not include_freight:
                    continue
                # quando o preço já embute o tributo, a base é back-calculada
                if mode == "INCLUDED" and ln.get("includes_tax"):
                    gross = Decimal(str(ln["subtotal"]))
                    base_calc = (gross / (1 + rate / 100)).quantize(CENT, rounding=ROUND_HALF_UP)
                    amount = money(gross - base_calc)
                else:
                    base_calc = base
                    amount = money(base_calc * rate / 100)
                taxes.append({"code": code, "line": ln["code"], "mode": mode,
                              "rate_pct": str(rate), "base": str(money(base_calc)),
                              "amount": str(amount),
                              "added": mode == "ADDED"})
    added = money(sum((Decimal(t["amount"]) for t in taxes if t["added"]), Decimal(0)))
    included = money(sum((Decimal(t["amount"]) for t in taxes if not t["added"]), Decimal(0)))
    homologated = bool(cfg["homologated"])
    demo_homolog = (cfg["provider"] == "DEMO" and env_demo
                    and os.environ.get("ITL_DEMO_FISCAL_OK", "1") == "1")
    if homologated:
        status = "OK"
    elif demo_homolog:
        status = "OK_DEMO"
    else:
        status = "BLOCKED"
    reason = ""
    if status == "OK_DEMO":
        reason = ("HOMOLOGAÇÃO SIMULADA PARA DEMONSTRAÇÃO: alíquotas sintéticas, sem valor legal. "
                  "Em produção este gate fica bloqueado até o responsável fiscal homologar.")
    elif status == "BLOCKED":
        reason = ("Regras fiscais sem homologação do responsável fiscal. Aprovação e faturamento vedados.")
    return {"status": status, "homologated": homologated, "demo_homologated": demo_homolog,
            "provider": cfg["provider"], "config_version": cfg["version"], "taxes": taxes,
            "added_total": added, "included_total": included, "reason": reason}


# ==================================================== 5. prazo e juros
def payment_quote(policy: dict, product_base: Decimal, requested_days: int,
                  installments: int, base_date: date, interval_days: int = 30) -> dict:
    """
    Juros apenas sobre dias excedentes ao prazo padrão, por parcela (prazo misto
    é avaliado parcela a parcela). Nunca negativo, nunca oculto.
    """
    if requested_days < 0:
        raise RuleError("PRAZO_INVALIDO", "Prazo não pode ser negativo.")
    if installments < 1 or installments > 24:
        raise RuleError("PARCELAS_INVALIDAS", "Número de parcelas fora do permitido (1 a 24).")
    standard = int(policy["standard_days"])
    rate = Decimal(str(policy["interest_rate_month"] or 0))
    if rate < 0:
        raise RuleError("TAXA_INVALIDA", "Taxa de juros não publicada ou negativa.")
    method = policy["interest_method"]
    base_kind = policy.get("interest_base") or "PRODUCT"

    base_pool = product_base
    parts = []
    rest = base_pool
    each = (base_pool / installments).quantize(CENT, rounding=ROUND_HALF_UP)
    for i in range(installments):
        if i == installments - 1:
            amount = rest
        else:
            amount = each
            rest -= each
        days = requested_days + interval_days * i
        parts.append({"seq": i + 1, "base": money(amount), "days": days,
                      "due_date": (base_date + timedelta(days=days)).isoformat()})

    total_charge = Decimal(0)
    for p in parts:
        extra = max(0, p["days"] - standard)
        if method == "SIMPLE_DAILY":
            charge = money(Decimal(p["base"]) * rate / Decimal(30) * Decimal(extra))
        elif method == "SIMPLE_MONTHLY":
            charge = money(Decimal(p["base"]) * rate / Decimal(100) / Decimal(30) * Decimal(extra))
        else:
            charge = money(Decimal(p["base"]) * rate / Decimal(100) * Decimal(extra) / Decimal(30))
        if charge < 0:
            charge = money(0)
        p["charge"] = charge
        p["total"] = money(Decimal(p["base"]) + charge)
        total_charge += charge

    max_days = max(p["days"] for p in parts)
    return {"installments": parts, "interest_total": money(total_charge),
            "max_days": max_days, "standard_days": standard,
            "policy_version": policy.get("version"),
            "base": base_kind, "rate_month": str(rate), "method": method}


# ========================================================== 6. comissão
def _max_dias_pagamento(v) -> int | None:
    """Prazo em dias; 'À VISTA', '0', '30' e [30,60] viram o MAIOR prazo."""
    if v is None or v == "":
        return None
    if isinstance(v, (list, tuple)):
        vals = [_max_dias_pagamento(x) for x in v]
        vals = [x for x in vals if x is not None]
        return max(vals) if vals else None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip().upper()
    if "VISTA" in s or s in ("0", "A VISTA"):
        return 0
    import re as _re
    nums = _re.findall(r"\d+", s)
    return max(int(n) for n in nums) if nums else None
def resolve_commission(conn, company_id: str, user_id: str, item_ctx: dict,
                       ref_date: date | None = None) -> dict | None:
    ref = ref_date or _today()
    pol = conn.execute(
        "SELECT * FROM commission_policies WHERE company_id=? AND status='PUBLISHED' "
        "AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) ORDER BY version DESC LIMIT 1",
        (company_id, ref.isoformat(), ref.isoformat())).fetchone()
    if not pol:
        return None
    rules = conn.execute(
        "SELECT * FROM commission_rules WHERE commission_policy_id=? AND active=1", (pol["id"],)).fetchall()
    kgv = Decimal(str(item_ctx.get("kg") or 0))
    disc = Decimal(str(item_ctx.get("discount_pct") or 0))
    cands = []
    for r in rules:
        if r["user_id"] and r["user_id"] != user_id:
            continue
        if r["sku_id"] and r["sku_id"] != item_ctx.get("sku_id"):
            continue
        if r["presentation"] and r["presentation"] != item_ctx.get("presentation"):
            continue
        if r["channel"] and r["channel"] != item_ctx.get("channel"):
            continue
        if r["min_kg"] not in (None, "") and kgv < Decimal(str(r["min_kg"])):
            continue
        if r["max_kg"] not in (None, "") and kgv > Decimal(str(r["max_kg"])):
            continue
        if r["max_discount_pct"] not in (None, "") and disc > Decimal(str(r["max_discount_pct"])):
            continue
        # prazo: a faixa vale para pagamento ATÉ aquele número de dias (à vista = 0)
        prazo = _max_dias_pagamento(item_ctx.get("payment_days"))
        if "max_payment_days" in r.keys() and r["max_payment_days"] is not None:
            if prazo is not None and prazo > int(r["max_payment_days"]):
                continue
        cands.append(dict(r))
    if not cands:
        return {"policy_version": pol["version"], "policy_id": pol["id"], "rule_id": None,
                "rate_pct": Decimal(0), "base": pol["base"], "note": "Sem regra de comissão aplicável."}
    # Faixas são TETOS: vence a faixa mais ESTREITA que ainda cobre o item —
    # o menor teto de desconto e, no empate, o menor prazo. Prioridade é o
    # primeiro critério, para uma regra específica poder sobrepor a faixa geral.
    def _teto_desc(r):
        v = r["max_discount_pct"]
        return float(v) if v not in (None, "") else 1e9

    def _teto_prazo(r):
        v = r["max_payment_days"] if "max_payment_days" in r.keys() else None
        return int(v) if v is not None else 10 ** 6

    cands.sort(key=lambda r: (r["priority"], _teto_desc(r), _teto_prazo(r)))
    melhor = cands[0]
    empatadas = [c for c in cands
                 if c["priority"] == melhor["priority"]
                 and _teto_desc(c) == _teto_desc(melhor)
                 and _teto_prazo(c) == _teto_prazo(melhor)]
    if len({c["id"] for c in empatadas}) > 1:
        raise RuleError("COMISSAO_AMBIGUA",
                        "Duas faixas de comissão cobrem exatamente o mesmo item "
                        "(mesmo produto, teto de desconto e prazo). A administração precisa corrigir.",
                        {"regras": [c["id"] for c in empatadas]})
    best = melhor
    return {"policy_version": pol["version"], "policy_id": pol["id"], "rule_id": best["id"],
            "rate_pct": Decimal(str(best["rate_pct"])), "base": pol["base"], "note": ""}


def commission_on(base_amount: Decimal, rate_pct: Decimal) -> Decimal:
    return money(base_amount * rate_pct / 100)


# ============================================================ 7. alçadas
def resolve_authority(conn, company_id: str, role_code: str, ctx: dict,
                      ref_date: date | None = None) -> dict | None:
    ref = ref_date or _today()
    pol = conn.execute(
        "SELECT * FROM authority_policies WHERE company_id=? AND status='PUBLISHED' "
        "AND valid_from<=? AND (valid_to IS NULL OR valid_to>=?) ORDER BY version DESC LIMIT 1",
        (company_id, ref.isoformat(), ref.isoformat())).fetchone()
    if not pol:
        return None
    rules = conn.execute(
        "SELECT * FROM authority_rules WHERE authority_policy_id=? AND role_code=? AND active=1",
        (pol["id"], role_code)).fetchall()
    kgv = Decimal(str(ctx.get("kg") or 0))
    cands = []
    for r in rules:
        if r["sku_id"] and r["sku_id"] != ctx.get("sku_id"):
            continue
        if r["scope_channel"] and r["scope_channel"] != ctx.get("channel"):
            continue
        if r["scope_state"] and r["scope_state"] != ctx.get("state"):
            continue
        if r["min_kg"] not in (None, "") and kgv < Decimal(str(r["min_kg"])):
            continue
        if r["max_kg"] not in (None, "") and kgv > Decimal(str(r["max_kg"])):
            continue
        cands.append(dict(r))
    if not cands:
        return None
    cands.sort(key=lambda r: r["priority"])
    best_p = cands[0]["priority"]
    tied = [c for c in cands if c["priority"] == best_p]
    if len({c["id"] for c in tied}) > 1:
        raise RuleError("ALCADA_AMBIGUA",
                        "Regras de alçada empatadas em prioridade. Configuração precisa ser corrigida.",
                        {"regras": [c["id"] for c in tied]})
    best = tied[0]
    return {"policy_id": pol["id"], "policy_version": pol["version"], "rule_id": best["id"],
            "max_discount_pct": Decimal(str(best["max_discount_pct"] or 0)),
            "max_days": best["max_days"],
            "max_order_value": (Decimal(str(best["max_order_value"]))
                                if best["max_order_value"] not in (None, "") else None),
            "absolute": bool(best["absolute"]),
            "can_approve_freight_exception": bool(best["can_approve_freight_exception"]),
            "can_approve_commission_exception": bool(best["can_approve_commission_exception"])}


def requester_role(principal) -> str:
    """
    Papel de quem está montando o pedido — a alçada é dele, não do RC por padrão.
    Diretor que vende aplica a própria alçada; coordenação, a dela.
    """
    has = getattr(principal, "has_role", None)
    if callable(has):
        for papel in ("DIRETOR_INDUSTRIAL", "COORD_INDUSTRIAL", "RC_INDUSTRIAL"):
            if has(papel):
                return papel
    return "RC_INDUSTRIAL"


def evaluate_authority(conn, company_id: str, ctx: dict, discount_pct: Decimal,
                       days: int, order_value: Decimal, freight_status: str,
                       requester: str = "RC_INDUSTRIAL") -> dict:
    """
    Compara a condição com a alçada de cada papel. Devolve a lista de exceções e
    se algo estoura o limite absoluto (bloqueio, não aprovável).
    """
    rc = resolve_authority(conn, company_id, requester, ctx)
    rc_declared = resolve_authority(conn, company_id, "RC_INDUSTRIAL", ctx)
    diretor = resolve_authority(conn, company_id, "DIRETOR_INDUSTRIAL", ctx)
    absolute = resolve_authority(conn, company_id, "ABSOLUTE", ctx)

    reasons = []
    blocked = []
    if not rc:
        reasons.append({"code": "SEM_ALCADA",
                        "message": f"Nenhuma alçada publicada para {ROLE_LABEL.get(requester, requester)} "
                                   "neste escopo.",
                        "values": {}})
    else:
        if discount_pct > rc["max_discount_pct"] + Decimal("0.0001"):
            reasons.append({"type": "DESCONTO", "code": "DESCONTO_ACIMA_ALCADA",
                            "message": (f"Desconto de {discount_pct.quantize(Decimal('0.01'))}% "
                                        f"acima da alçada de "
                                        f"{ROLE_LABEL.get(requester, requester)} "
                                        f"({rc['max_discount_pct'].quantize(Decimal('0.01'))}%)."),
                            "values": {"solicitado": str(discount_pct),
                                       "rc_max": str(rc["max_discount_pct"])}})
        if rc["max_days"] is not None and days > rc["max_days"]:
            reasons.append({"type": "PRAZO", "code": "PRAZO_ACIMA_ALCADA",
                            "message": (f"Prazo de {days} dias acima do permitido a "
                                        f"{ROLE_LABEL.get(requester, requester)} ({rc['max_days']})."),
                            "values": {"solicitado": days, "max": rc["max_days"]}})
        if rc["max_order_value"] is not None and order_value > rc["max_order_value"]:
            reasons.append({"type": "VALOR", "code": "VALOR_ACIMA_ALCADA",
                            "message": f"Valor do pedido acima da alçada de "
                                       f"{ROLE_LABEL.get(requester, requester)}.",
                            "values": {"solicitado": str(order_value),
                                       "rc_max": str(rc["max_order_value"])}})
    if freight_status in ("PENDING", "MANUAL"):
        reasons.append({"type": "FRETE", "code": "FRETE_NAO_VALIDADO",
                        "message": "Frete sem rota validada (pendente ou estimativa manual).",
                        "values": {"status": freight_status}})

    # limites do diretor
    if diretor:
        if discount_pct > diretor["max_discount_pct"] + Decimal("0.0001"):
            blocked.append({"type": "DESCONTO", "code": "DESCONTO_ACIMA_DIRETOR",
                            "message": (f"Desconto acima do limite do diretor "
                                        f"({diretor['max_discount_pct'].quantize(Decimal('0.01'))}%). "
                                        "Bloqueado."),
                            "values": {"solicitado": str(discount_pct),
                                       "max": str(diretor["max_discount_pct"])}})
        if diretor["max_days"] is not None and days > diretor["max_days"]:
            blocked.append({"type": "PRAZO", "code": "PRAZO_ACIMA_DIRETOR",
                            "message": f"Prazo de {days} dias acima do limite do diretor ({diretor['max_days']}).",
                            "values": {"solicitado": days, "max": diretor["max_days"]}})
    else:
        blocked.append({"type": "ALCADA", "code": "SEM_ALCADA_DIRETOR",
                        "message": "Nenhuma alçada do diretor publicada para este escopo.",
                        "values": {}})

    if absolute:
        if discount_pct > absolute["max_discount_pct"] + Decimal("0.0001"):
            blocked.append({"type": "DESCONTO", "code": "DESCONTO_ACIMA_ABSOLUTO",
                            "message": (f"Desconto acima do limite absoluto "
                                        f"({absolute['max_discount_pct'].quantize(Decimal('0.01'))}%)."),
                            "values": {"solicitado": str(discount_pct),
                                       "max": str(absolute["max_discount_pct"])}})
        if absolute["max_days"] is not None and days > absolute["max_days"]:
            blocked.append({"type": "PRAZO", "code": "PRAZO_ACIMA_ABSOLUTO",
                            "message": f"Prazo acima do máximo absoluto ({absolute['max_days']} dias).",
                            "values": {"solicitado": days, "max": absolute["max_days"]}})
        if absolute["max_order_value"] is not None and order_value > absolute["max_order_value"]:
            blocked.append({"type": "VALOR", "code": "VALOR_ACIMA_ABSOLUTO",
                            "message": "Valor acima do limite absoluto.",
                            "values": {"solicitado": str(order_value),
                                       "max": str(absolute["max_order_value"])}})

    needs_director = bool(reasons)
    return {"reasons": reasons, "blocked": blocked,
            "needs_director": needs_director, "requester": requester,
            "rc": rc, "rc_declared": rc_declared, "diretor": diretor, "absolute": absolute,
            "status": "BLOCKED" if blocked else ("EXCEPTION" if needs_director else "WITHIN")}


# ================================================== 8. cliente (gate)
def customer_state(conn, party_role_id: str, company_id: str) -> dict:
    ap = conn.execute(
        "SELECT * FROM customer_approvals WHERE party_role_id=? AND company_id=? "
        "ORDER BY revision DESC LIMIT 1", (party_role_id, company_id)).fetchone()
    if not ap:
        return {"state": "BLOCKED", "code": "CADASTRO_INEXISTENTE",
                "message": "Cliente sem cadastro aprovado para esta empresa. "
                           "Só é possível simular e salvar rascunho.",
                "approval_id": None}
    a = dict(ap)
    if a["status"] != "APPROVED":
        labels = {"DRAFT": "rascunho", "PENDING": "em análise", "REJECTED": "recusado",
                  "RETURNED": "devolvido para ajuste", "REVOKED": "revogado", "EXPIRED": "vencido"}
        return {"state": "BLOCKED", "code": f"CADASTRO_{a['status']}",
                "message": f"Cadastro do cliente está {labels.get(a['status'], a['status'])}. "
                           "Venda não liberada.",
                "approval_id": a["id"]}
    if a["valid_until"] and _d(a["valid_until"]) < _today():
        return {"state": "BLOCKED", "code": "CADASTRO_VENCIDO",
                "message": f"Cadastro aprovado venceu em {a['valid_until']}. Renovação necessária.",
                "approval_id": a["id"]}
    return {"state": "PASSED", "code": "CADASTRO_VALIDO",
            "message": f"Cadastro pré-aprovado, válido até {a['valid_until'] or 'sem prazo'}.",
            "approval_id": a["id"]}
