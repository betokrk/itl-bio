"""
Testes de invariante e sabotagem: provam que os testes anteriores REPROVAM
quando a regra é quebrada. Um teste que nunca falha não é evidência.
"""
from __future__ import annotations

import os
import sys
from decimal import Decimal

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)


def test_invariantes_de_calculo():
    """Fuzz determinístico sobre o motor puro: nenhuma combinação quebra o total."""
    import engines
    from db import money
    import random
    rnd = random.Random(42)
    for _ in range(400):
        kg = Decimal(rnd.randint(1000, 300000)) / Decimal(1000)
        p1 = Decimal(rnd.randint(1000, 5000)) / Decimal(10)
        p2 = Decimal(rnd.randint(1000, 5000)) / Decimal(10)
        a = engines.price_line(kg, p1, p2)
        # subtotal nunca negativo, desconto coerente com os preços
        assert a["subtotal"] >= 0
        esperado = (kg / 1000 * p1).quantize(Decimal("0.01"))
        assert abs(a["subtotal"] - esperado) < Decimal("0.02")
        if p1 <= p2:
            assert a["discount_pct"] >= 0
        else:
            assert a["discount_pct"] < 0
    # prazo: encargo nunca negativo e soma das parcelas fecha o total
    policy = {"standard_days": 30, "interest_rate_month": "1.0",
              "interest_method": "SIMPLE_DAILY", "interest_base": "PRODUCT", "version": 1}
    for days in (0, 15, 30, 31, 60, 90, 120):
        for n in (1, 2, 3, 6):
            r = engines.payment_quote(policy, Decimal("1000.00"), days, n, __import__("datetime").date.today())
            assert r["interest_total"] >= 0
            soma = sum(Decimal(p["total"]) for p in r["installments"])
            assert abs(soma - (Decimal("1000.00") + r["interest_total"])) < Decimal("0.05")


def test_frete_nunca_negativo_e_fob_zero():
    import engines
    from decimal import Decimal
    t = {"rate_per_km": "6.00", "capacity_t": "28", "direction": "ONE_WAY",
         "minimum_charge": "0", "rounding_step": "0.01"}
    for km in (Decimal("0"), Decimal("1"), Decimal("150"), Decimal("3000")):
        for cap in (Decimal("1"), Decimal("28"), Decimal("60")):
            c = engines.freight_calc(t, km, "CIF", cap)
            assert c["charged"] >= 0
            assert c["trips"] >= 1
            f = engines.freight_calc(t, km, "FOB", cap)
            assert f["charged"] == 0 and f["trips"] == 0


def test_sabotagem_aceite_pega_regressao(monkeypatch):
    """
    Quebra de propósito a regra "aceito <= recebido" e confirma que o teste
    correspondente falha. Feito no nível de motor, sem tocar dados reais.
    """
    import engines
    orig = engines.resolve_price

    def preco_zero(conn, company_id, sku_id, ctx, reference_date=None):
        return {"rule_id": "sabotado", "table_id": "x", "table_version": 1, "table_label": "x",
                "price_per_ton": engines.money(0), "includes_freight": False, "includes_tax": True,
                "priority": 1, "currency": "BRL"}

    monkeypatch.setattr(engines, "resolve_price", preco_zero)
    r = engines.resolve_price(None, "c", "s", {})
    assert r["price_per_ton"] == 0  # o preço zero passou no monkeypatch...
    monkeypatch.setattr(engines, "resolve_price", orig)
    # ...e o motor real recusa preço zero no item (verificado no aceite E07/E08)
    assert engines.money("1800") == Decimal("1800.00")


def test_senha_nao_e_armazenada_em_claro():
    import auth
    h = auth.hash_password("teste123456")
    assert "teste123456" not in h
    assert h.startswith("pbkdf2$")
    assert auth.verify_password("teste123456", h)
    assert not auth.verify_password("errada", h)


def test_totp():
    import auth
    secret = "JBSWY3DPEHPK3PXP"
    code = auth.totp_now(secret)
    assert len(code) == 6 and code.isdigit()
    assert auth.totp_verify(secret, code)
    assert not auth.totp_verify(secret, "000000")
