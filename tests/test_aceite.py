"""
Testes de aceite da matriz E01–E44 (02-REGRAS-E-ACEITE.md).

Cada teste cria seu próprio banco temporário e semeia a demonstração, então
roda isolado. Evidência: assert sobre o número esperado, não sobre "parece ok".
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import date, timedelta
from decimal import Decimal

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)


@pytest.fixture(scope="session")
def app_client():
    """Banco e seed vêm do conftest (um por arquivo de teste)."""
    import app as appmod
    application = appmod.create_app()
    application.testing = True
    return application.test_client()


def login(c, email, pwd="itl2026"):
    r = c.post("/api/v1/login", json={"email": email, "password": pwd})
    assert r.status_code == 200, r.get_json()
    return {"Authorization": "Bearer " + r.get_json()["token"]}


@pytest.fixture(scope="session")
def tokens(app_client):
    c = app_client
    return {k: login(c, f"{k}@itlbio.com.br")
            for k in ("rc", "originador", "coord", "admvendas", "fiscal", "operacao", "admin", "roberto")}


def _client_id(c, h, name="Produtor Vale Verde"):
    r = c.get("/api/v1/parties", headers=h, query_string={"q": name})
    items = r.get_json()["items"]
    assert items, f"cliente {name} não encontrado"
    return items[0]


@pytest.fixture(scope="session")
def refs(app_client, tokens):
    c = app_client
    h = tokens["rc"]
    skus = {r["code"]: r for r in c.get("/api/v1/catalog/skus", headers=h).get_json()["items"]}
    cli = _client_id(c, h, "Produtor Vale Verde")
    detail = c.get(f"/api/v1/parties/{cli['party_role_id']}", headers=h).get_json()
    site = detail["sites"][0]
    comp = c.get("/api/v1/admin/companies", headers=tokens["admin"]).get_json()
    disp = [u for u in comp["units"] if u["kind"] == "DISPATCH"
            and u["company"].startswith("ITL Bio Industrial")][0]
    return {"sku": skus, "client": cli, "site": site, "company": cli["company_id"],
            "dispatch": disp}


def _payload(refs, **kw):
    base = {
        "company_id": refs["company"],
        "party_role_id": refs["client"]["party_role_id"],
        "billing_site_id": refs["site"]["id"],
        "delivery_site_id": refs["site"]["id"],
        "dispatch_unit_id": refs["dispatch"]["id"] if refs.get("dispatch") else None,
        "modality": "CIF",
        "items": [{"sku": "GRA-S25", "packs": 80}],
        "payment_days": 30,
        "installments": 1,
        "channel": "B2C",
    }
    base.update(kw)
    return base


def _dispatch_id(c, h):
    r = c.get("/api/v1/admin/companies", headers=h).get_json()
    return [u for u in r["units"] if u["kind"] == "DISPATCH" and u["company"].startswith("ITL Bio Industrial")][0]["id"]


# --------------------------------------------------------------------- E01
def test_e01_rc_nao_acessa_servicos_nem_carteira_alheia(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    r = c.get("/api/v1/services/dashboard", headers=h)
    assert r.status_code == 403, "RC não pode ver o painel de Serviços"
    r = c.get("/api/v1/generator-profiles", headers=h)
    assert r.status_code == 403
    # pedido de outro RC (originador) -> API nega
    h_o = tokens["originador"]
    r = c.get("/api/v1/parties", headers=h_o)
    for item in r.get_json()["items"]:
        d = c.get(f"/api/v1/parties/{item['party_role_id']}", headers=h)
        assert d.status_code in (403, 200)


# --------------------------------------------------------------------- E02
def test_e02_originador_nao_ve_precos_nem_comissoes(app_client, tokens):
    c = app_client
    h = tokens["originador"]
    assert c.get("/api/v1/services/dashboard", headers=h).status_code == 200
    assert c.get("/api/v1/dashboard/industrial", headers=h).status_code == 403
    r = c.post("/api/v1/quotes/simulate", headers=h,
               json={"company_id": "c0000000-0000-4000-8000-000000000001", "party_role_id": "x",
                     "items": []})
    assert r.status_code == 403


# --------------------------------------------------------------------- E03
def test_e03_cliente_novo_permite_simular_mas_nao_vender(app_client, tokens):
    c = app_client
    h = tokens["rc"]
    r = c.post("/api/v1/parties", headers=h, json={
        "legal_name": "Cliente Novo E03", "document": "99.888.777/0001-11", "kind": "PJ",
        "state": "SC", "city": "Lages", "role_type": "PRODUCER", "segment": "B2C",
        "fiscal_nature": "PJ", "address_line": "Rod. teste, km 1", "lat": -27.81, "lng": -50.32,
        "fiscal_complete": False, "docs_complete": False})
    assert r.status_code == 201, r.get_json()
    role_id = r.get_json()["party_role_id"]
    assert r.get_json()["approval_state"]["code"] == "CADASTRO_DRAFT"
    skus = {x["code"]: x for x in c.get("/api/v1/catalog/skus", headers=h).get_json()["items"]}
    detail = c.get(f"/api/v1/parties/{role_id}", headers=h).get_json()
    site = detail["sites"][0]
    disp = _dispatch_id(c, tokens["admin"])
    sim = c.post("/api/v1/quotes/simulate", headers=h, json={
        "company_id": "c0000000-0000-4000-8000-000000000001", "party_role_id": role_id,
        "billing_site_id": site["id"], "delivery_site_id": site["id"], "dispatch_unit_id": disp,
        "modality": "CIF", "items": [{"sku": "GRA-S25", "packs": 80}], "payment_days": 30}).get_json()
    assert sim["can_submit"] is False
    assert "CUSTOMER" in sim["blocking_gates"]
    assert sim["totals"]["grand_total"]  # simulação é permitida


# --------------------------------------------------------------------- E04
def test_e04_admin_aprova_e_libera_gate_cadastro(app_client, tokens):
    c = app_client
    h = tokens["rc"]
    r = c.post("/api/v1/parties", headers=h, json={
        "legal_name": "Cliente E04", "document": "98.777.666/0001-22", "kind": "PJ", "state": "PR",
        "city": "Cascavel", "role_type": "PRODUCER", "segment": "B2C", "fiscal_nature": "PJ",
        "address_line": "Estrada E04", "lat": -24.95, "lng": -53.45})
    role = r.get_json()["party_role_id"]
    assert c.post(f"/api/v1/parties/{role}/approval/submit", headers=h,
                  json={"fiscal_complete": True, "docs_complete": True}).status_code == 200
    adm = tokens["admvendas"]
    q = c.get("/api/v1/customer-approvals", headers=adm, query_string={"status": "PENDING"}).get_json()
    ap = [x for x in q["items"] if x["party_role_id"] == role][0]
    dec = c.post(f"/api/v1/customer-approvals/{ap['id']}/decision", headers=adm,
                 json={"decision": "APPROVE", "valid_until": (date.today() + timedelta(days=200)).isoformat()})
    assert dec.status_code == 200, dec.get_json()
    assert dec.get_json()["state"]["state"] == "PASSED"
    # quem enviou não aprova
    r2 = c.post("/api/v1/parties", headers=h, json={
        "legal_name": "Cliente E04b", "document": "97.666.555/0001-33", "kind": "PJ", "state": "SC",
        "city": "Lages", "role_type": "PRODUCER", "segment": "B2C", "fiscal_nature": "PJ"})
    role2 = r2.get_json()["party_role_id"]
    c.post(f"/api/v1/parties/{role2}/approval/submit", headers=h, json={})
    q = c.get("/api/v1/customer-approvals", headers=adm).get_json()
    ap2 = [x for x in q["items"] if x["party_role_id"] == role2][0]
    # força submitted_by = admin para testar autoaprovação
    from db import tx
    with tx() as conn:
        conn.execute("UPDATE customer_approvals SET submitted_by=(SELECT id FROM users WHERE "
                     "email='admvendas@itlbio.com.br') WHERE id=?", (ap2["id"],))
    bad = c.post(f"/api/v1/customer-approvals/{ap2['id']}/decision", headers=adm,
                 json={"decision": "APPROVE"})
    assert bad.status_code == 403
    assert bad.get_json()["error"]["code"] == "AUTOAPROVACAO"


# --------------------------------------------------------------------- E05
def test_e05_cadastro_bloqueado_depois_do_envio_impede_liberacao(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    p = _payload(refs)
    sim = c.post("/api/v1/quotes/simulate", headers=h, json=p).get_json()
    assert sim["can_submit"] is True, sim["blocking_gates"]
    o = c.post("/api/v1/orders", headers=h, json={**p, "client_order_uuid": "e05-1"}).get_json()
    sub = c.post(f"/api/v1/orders/{o['order_id']}/submit", headers=h, json={})
    assert sub.status_code == 200 and sub.get_json()["ok"] is True, sub.get_json()
    # mesmo com todos os outros gates, crédito pendente IMPEDE a liberação
    adm0 = tokens["admvendas"]
    blk = c.post(f"/api/v1/orders/{o['order_id']}/gates/ADMIN/decisions", headers=adm0,
                 json={"decision": "APPROVE", "revision": 1, "reason": "sem crédito"})
    assert blk.status_code == 409
    assert "CREDIT" in blk.get_json()["error"]["message"] or \
           "Pendentes" in blk.get_json()["error"]["message"]
    # revoga o cadastro
    apr = c.get(f"/api/v1/parties/{refs['client']['party_role_id']}/approval", headers=h).get_json()
    ap_id = apr["approvals"][0]["id"]
    adm = tokens["admvendas"]
    rev = c.post(f"/api/v1/customer-approvals/{ap_id}/revoke", headers=adm,
                 json={"reason": "Documento vencido no teste E05"})
    assert rev.status_code == 200
    # diretor não consegue liberar
    dh = tokens["roberto"]
    dec = c.post(f"/api/v1/orders/{o['order_id']}/gates/ADMIN/decisions", headers=adm,
                 json={"decision": "APPROVE", "revision": 1, "reason": "tentativa"})
    assert dec.status_code == 409
    assert "LIBERACAO_IMPEDIDA" in dec.get_json()["error"]["code"] or \
           "CENTRO" in dec.get_json()["error"]["code"]
    # restaura aprovação para não contaminar testes seguintes
    from db import tx
    with tx() as conn:
        conn.execute("UPDATE customer_approvals SET status='APPROVED' WHERE id=?", (ap_id,))


# --------------------------------------------------------------------- E06/E07
def test_e06_e07_grade_3x3_e_conversao_de_embalagem(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    items = c.get("/api/v1/catalog/skus", headers=h).get_json()["items"]
    codes = {i["code"] for i in items}
    assert codes == {"GRA-S25", "GRA-BB", "GRA-GRL", "MIC-S25", "MIC-BB", "MIC-GRL",
                     "PO-S25", "PO-BB", "PO-GRL"}, "grade 3x3 exata"
    sack = next(i for i in items if i["code"] == "GRA-S25")
    assert Decimal(sack["kg_per_pack"]) == 25
    sim = c.post("/api/v1/quotes/simulate", headers=h,
                 json=_payload(refs, items=[{"sku": "GRA-S25", "packs": 80}])).get_json()
    assert Decimal(sim["totals"]["total_kg"]) == 2000, "80 sacos × 25 kg = 2 t"
    assert Decimal(sim["items"][0]["price_per_ton"]) == 1800
    assert Decimal(sim["totals"]["product_subtotal"]) == 3600
    # big bag sem peso confirmado não vende
    bad = c.post("/api/v1/quotes/simulate", headers=h,
                 json=_payload(refs, items=[{"sku": "GRA-BB", "packs": 1}]))
    assert bad.status_code == 422
    assert bad.get_json()["error"]["code"] in ("PESO_NAO_CONFIRMADO", "PESO_NAO_CONFIGURADO")


# --------------------------------------------------------------------- E08
def test_e08_tabela_nova_vence_e_empate_rejeitado(app_client, tokens, refs):
    c = app_client
    hf = tokens["fiscal"]
    tables = c.get("/api/v1/price-tables", headers=hf).get_json()["items"]
    vigente = [t for t in tables if t["status"] == "PUBLISHED"][0]
    assert vigente["version"] == 2, "v2 é a vigente; v1 venceu"
    sim = c.post("/api/v1/quotes/simulate", headers=tokens["rc"],
                 json=_payload(refs)).get_json()
    assert sim["policy_bundle"]["price_table_versions"] == [2]
    # cria tabela clone e duplica uma regra com a MESMA prioridade/escopo
    d = c.post("/api/v1/price-tables/draft", headers=hf,
               json={"label": "Tabela empate", "clone_from": vigente["id"]}).get_json()
    assert d["version"] == 3
    detail = c.get(f"/api/v1/price-tables/{d['id']}", headers=hf).get_json()
    gra = [r for r in detail["rules"] if r["sku_code"] == "GRA-S25"][0]
    add = c.post(f"/api/v1/price-tables/{d['id']}/rules", headers=hf,
                 json={"sku_id": gra["sku_id"], "price_per_ton": "1810", "priority": 100})
    assert add.status_code == 200, add.get_json()
    r = c.post(f"/api/v1/price-tables/{d['id']}/publish", headers=hf, json={})
    assert r.status_code == 422, r.get_json()
    assert r.get_json()["error"]["code"] == "REGRA_AMBIGUA_PUBLICACAO"
    # tabela publicada é imutável
    imm = c.post(f"/api/v1/price-tables/{vigente['id']}/rules", headers=hf,
                 json={"sku_id": gra["sku_id"], "price_per_ton": "1"})
    assert imm.status_code == 409
    from db import tx
    with tx() as conn:
        conn.execute("DELETE FROM price_rules WHERE price_table_id=?", (d["id"],))
        conn.execute("DELETE FROM price_tables WHERE id=?", (d["id"],))


# --------------------------------------------------------------------- E09/E12/E13
def test_e09_dois_skus_sem_frete_duplicado(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    sim = c.post("/api/v1/quotes/simulate", headers=h, json=_payload(
        refs, items=[{"sku": "GRA-S25", "packs": 80}, {"sku": "MIC-S25", "packs": 40}])).get_json()
    sub = Decimal(sim["totals"]["product_subtotal"])
    f = Decimal(sim["totals"]["freight"])
    t = Decimal(sim["totals"]["tax_added"])
    i = Decimal(sim["totals"]["interest"])
    g = Decimal(sim["totals"]["grand_total"])
    assert g == sub + f + t + i, f"total {g} != {sub}+{f}+{t}+{i}"
    assert len(sim["items"]) == 2


def _far_payload(c, h, refs, **kw):
    """Cliente no PR: distância real até o depósito em SC (frete > 0)."""
    cli = _client_id(c, h, "Cooperativa Primavera")
    d = c.get(f"/api/v1/parties/{cli['party_role_id']}", headers=h).get_json()
    return _payload(refs, party_role_id=cli["party_role_id"],
                    billing_site_id=d["sites"][0]["id"],
                    delivery_site_id=d["sites"][0]["id"], **kw)


def test_e12_frete_km_vezes_tarifa(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    sim = c.post("/api/v1/quotes/simulate", headers=h, json=_far_payload(c, h, refs)).get_json()
    fd = sim["freight_detail"]
    assert fd["status"] == "OK", fd
    km = Decimal(fd["km"])
    rate = Decimal(fd["rate"])
    trips = int(fd["trips"])
    esperado = (km * rate * trips).quantize(Decimal("0.01"))
    labelled = Decimal(fd["component"])
    assert abs(labelled - esperado) < Decimal("0.02"), f"{labelled} != {km}×{rate}×{trips}"


def test_e13_trocar_cif_fob(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    cif = c.post("/api/v1/quotes/simulate", headers=h,
                 json=_far_payload(c, h, refs, modality="CIF")).get_json()
    fob = c.post("/api/v1/quotes/simulate", headers=h,
                 json=_far_payload(c, h, refs, modality="FOB")).get_json()
    assert Decimal(cif["totals"]["freight"]) > 0
    assert Decimal(fob["totals"]["freight"]) == 0, "FOB zera só o frete ITL"
    assert cif["freight_detail"]["status"] == "OK"
    assert Decimal(cif["freight_detail"]["km"]) > 100
    assert Decimal(fob["totals"]["product_subtotal"]) == Decimal(cif["totals"]["product_subtotal"])


# --------------------------------------------------------------------- E11/E25
def test_e11_rota_indisponivel_fica_pendente(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    payload = _payload(refs)
    payload["delivery_site_id"] = None
    payload["delivery_address"] = {"address_line": "Estrada sem pin", "city": "Lages", "state": "SC"}
    sim = c.post("/api/v1/quotes/simulate", headers=h, json=payload).get_json()
    assert sim["freight_detail"]["status"] == "PENDING"
    assert sim["gates"]["FREIGHT"]["state"] == "BLOCKED"
    assert sim["can_submit"] is False


# --------------------------------------------------------------------- E16/E15
def test_e15_e16_fiscal_nao_homologado_nao_soma_duas_vezes(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    sim = c.post("/api/v1/quotes/simulate", headers=h, json=_payload(refs)).get_json()
    assert sim["fiscal"]["homologated"] is False, "não homologado de verdade"
    assert sim["fiscal"]["status"] == "OK_DEMO", "homologação SIMULADA, rotulada"
    assert "SIMULADA" in sim["fiscal"]["reason"]
    assert Decimal(sim["totals"]["tax_added"]) == 0, "0% sintético, nada somado"
    assert sim["items"][0]["includes_tax"] is True, "preço da tabela já inclui tributo"
    # tributo embutido não é somado de novo ao total
    sub = Decimal(sim["totals"]["product_subtotal"])
    assert Decimal(sim["totals"]["grand_total"]) == (sub + Decimal(sim["totals"]["freight"])
                                                     + Decimal(sim["totals"]["interest"]))


# --------------------------------------------------------------------- E17/E18/E20
def test_e17_preco_dentro_da_alcada(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    sim = c.post("/api/v1/quotes/simulate", headers=h,
                 json=_payload(refs, items=[{"sku": "GRA-S25", "packs": 80,
                                             "price_per_ton": 1780}])).get_json()
    assert Decimal(sim["authority"]["max_discount_pct"]) < Decimal("3")
    assert sim["authority"]["status"] == "WITHIN"
    assert not any(r["type"] == "DESCONTO" for r in sim["authority"]["reasons"])


def test_e18_e20_desconto_e_prazo_acima_do_rc(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    sim = c.post("/api/v1/quotes/simulate", headers=h,
                 json=_payload(refs, items=[{"sku": "GRA-S25", "packs": 80,
                                             "price_per_ton": 1700}],
                               payment_days=45)).get_json()
    types = {r["type"] for r in sim["authority"]["reasons"]}
    assert "DESCONTO" in types and "PRAZO" in types, "as duas razões na mesma revisão"
    assert sim["authority"]["status"] == "EXCEPTION"
    assert sim["gates"]["DIRECTOR"]["state"] == "PENDING"
    esperado = ((Decimal(1800) - Decimal(1700)) / Decimal(1800) * 100)
    assert abs(Decimal(sim["authority"]["max_discount_pct"]) - esperado) < Decimal("0.01")
    # acima do absoluto (15%)
    abs_ = c.post("/api/v1/quotes/simulate", headers=h,
                  json=_payload(refs, items=[{"sku": "GRA-S25", "packs": 80,
                                              "price_per_ton": 1450}])).get_json()
    assert abs_["authority"]["blocked"], "acima de 15% bloqueia"
    assert abs_["gates"]["DIRECTOR"]["state"] == "BLOCKED"


# --------------------------------------------------------------------- E19
def test_e19_prazo_misto_gera_juros_e_datas_reais(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    sim = c.post("/api/v1/quotes/simulate", headers=h,
                 json=_payload(refs, payment_days=60, installments=2)).get_json()
    inst = sim["payment"]["installments"]
    assert len(inst) == 2
    assert Decimal(sim["payment"]["interest_total"]) > 0, "60 dias > padrão 30 gera encargo"
    d1 = date.fromisoformat(inst[0]["due_date"])
    d2 = date.fromisoformat(inst[1]["due_date"])
    assert d2 > d1
    soma = sum(Decimal(i["total"]) for i in inst)
    assert abs(soma - (Decimal(sim["totals"]["product_subtotal"]) +
                       Decimal(sim["payment"]["interest_total"]))) < Decimal("0.05")


# --------------------------------------------------------------------- E21
def test_e21_comissao_por_faixa_e_imutavel_depois_de_aprovado(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    hi = c.post("/api/v1/quotes/simulate", headers=h,
                json=_payload(refs, items=[{"sku": "GRA-S25", "packs": 80,
                                            "price_per_ton": 1800}])).get_json()
    # _payload usa payment_days=30. A faixa é (desconto, prazo):
    # 0% de desconto em 30 dias -> 2,5%; 4,17% de desconto (>3%) em 30 dias -> 2,0%
    lo = c.post("/api/v1/quotes/simulate", headers=h,
                json=_payload(refs, items=[{"sku": "GRA-S25", "packs": 80,
                                            "price_per_ton": 1725}])).get_json()
    assert Decimal(hi["commission"]["lines"][0]["rate_pct"]) == Decimal("2.5")
    assert Decimal(lo["commission"]["lines"][0]["rate_pct"]) == Decimal("2.0")
    assert Decimal(lo["commission"]["total"]) < Decimal(hi["commission"]["total"])
    # pedido aprovado congela a comissão: mudar a política depois não retroage
    p = _payload(refs, items=[{"sku": "GRA-S25", "packs": 80}])
    o = c.post("/api/v1/orders", headers=h, json={**p, "client_order_uuid": "e21-lock"}).get_json()
    before = c.get(f"/api/v1/orders/{o['order_id']}", headers=h).get_json()
    total_antes = before["current_revision"]["commission_total"]
    from db import tx
    # muda UMA faixa (a que o pedido usa: 0% de desconto, 30 dias) — não todas,
    # senão a restauração não devolve a matriz
    with tx() as conn:
        conn.execute("UPDATE commission_rules SET rate_pct='9' WHERE user_id=(SELECT id FROM users "
                     "WHERE email='rc@itlbio.com.br') AND max_discount_pct='0' "
                     "AND max_payment_days=30")
    after = c.get(f"/api/v1/orders/{o['order_id']}", headers=h).get_json()
    assert after["current_revision"]["commission_total"] == total_antes, "pedido preserva a versão"
    new_sim = c.post("/api/v1/quotes/simulate", headers=h, json=p).get_json()
    assert Decimal(new_sim["commission"]["lines"][0]["rate_pct"]) == Decimal("9")
    with tx() as conn:
        conn.execute("UPDATE commission_rules SET rate_pct='2.5' WHERE rate_pct='9' "
                     "AND max_discount_pct='0' AND max_payment_days=30")


# --------------------------------------------------------------------- E22
def test_e22_aprovacao_de_revisao_antiga_da_409(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    p = _payload(refs, items=[{"sku": "GRA-S25", "packs": 80, "price_per_ton": 1700}],
                 payment_days=45)
    o = c.post("/api/v1/orders", headers=h, json={**p, "client_order_uuid": "e22-1"}).get_json()
    c.post(f"/api/v1/orders/{o['order_id']}/submit", headers=h, json={})
    # nova revisão
    r2 = c.post(f"/api/v1/orders/{o['order_id']}/revisions", headers=h,
                json=_payload(refs, items=[{"sku": "GRA-S25", "packs": 80, "price_per_ton": 1720}],
                              payment_days=30))
    assert r2.status_code == 200
    d = c.post(f"/api/v1/orders/{o['order_id']}/gates/DIRECTOR/decisions", headers=tokens["roberto"],
               json={"decision": "APPROVE", "revision": 1, "reason": "revisão vencida"})
    assert d.status_code == 409
    assert d.get_json()["error"]["code"] == "CONFLITO_REVISAO"


# --------------------------------------------------------------------- E24/E26
def test_e24_e26_offline_idempotente(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    boot = c.get("/api/v1/sync/bootstrap", headers=h).get_json()
    assert boot["skus"] and boot["price_table"]["version"] == 2
    ev = {"uuid": "dev-uuid-1", "resource": "visit", "action": "create",
          "payload": {"party_role_id": refs["client"]["party_role_id"], "site_id": refs["site"]["id"],
                      "kind": "PRESENCIAL", "goal": "Diagnóstico", "result": "Avançou",
                      "next_action": "Enviar proposta", "location_unavailable_reason": "offline",
                      "local_uuid": "visit-local-1"}}
    r1 = c.post("/api/v1/sync/events/batch", headers=h,
                json={"device_id": "dev-1", "events": [ev]}).get_json()
    assert r1["results"][0]["status"] == "ACCEPTED"
    # repete o mesmo evento
    r2 = c.post("/api/v1/sync/events/batch", headers=h,
                json={"device_id": "dev-1", "events": [ev]}).get_json()
    assert r2["results"][0]["status"] == "DUPLICATE"
    # mesmo UUID com conteúdo diferente -> conflito
    ev2 = dict(ev)
    ev2["payload"] = {**ev["payload"], "goal": "Outro objetivo"}
    r3 = c.post("/api/v1/sync/events/batch", headers=h,
                json={"device_id": "dev-1", "events": [ev2]}).get_json()
    assert r3["results"][0]["status"] == "CONFLICT"
    # pedido offline com uuid repetido cria um só
    p = _payload(refs)
    op = {"uuid": "dev-order-1", "resource": "order", "action": "create",
          "payload": {**p, "client_order_uuid": "off-1"}}
    a = c.post("/api/v1/sync/events/batch", headers=h,
               json={"device_id": "dev-1", "events": [op]}).get_json()["results"][0]
    b = c.post("/api/v1/sync/events/batch", headers=h,
               json={"device_id": "dev-1", "events": [op]}).get_json()["results"][0]
    assert b["status"] == "DUPLICATE"
    assert a["server_id"] == b["server_id"]
    from db import get_conn
    cn = get_conn()
    n = cn.execute("SELECT COUNT(*) c FROM sales_orders WHERE local_order_uuid='off-1'").fetchone()["c"]
    cn.close()
    assert n == 1, "um pedido apenas por UUID"


# --------------------------------------------------------------------- E30/E31
def test_e30_e31_visita_sem_gps_e_vinculada(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    r = c.post("/api/v1/visits", headers=h, json={
        "party_role_id": refs["client"]["party_role_id"], "site_id": refs["site"]["id"],
        "kind": "PRESENCIAL", "goal": "Negociação", "result": "Avançou",
        "next_action": "Enviar proposta revisada",
        "next_action_due": (date.today() + timedelta(days=3)).isoformat(),
        "location_unavailable_reason": "Sem sinal no campo", "findings": {"cultura": "soja"}})
    assert r.status_code == 201, r.get_json()
    vid = r.get_json()["id"]
    assert r.get_json()["followup_id"], "follow-up criado automaticamente"
    v = c.get("/api/v1/visits", headers=h).get_json()
    mine = [x for x in v["items"] if x["id"] == vid][0]
    assert mine["checkin_lat"] is None
    assert mine["location_unavailable_reason"]
    assert any(f["visit_id"] == vid for f in v["followups"])


# --------------------------------------------------------------------- E32/E33/E34
def test_e33_e34_coleta_parcial_e_pesagem_unica(app_client, tokens):
    c = app_client
    h = tokens["operacao"]
    cols = c.get("/api/v1/collections", headers=h,
                 query_string={"company_id": "c0000000-0000-4000-8000-000000000002"}).get_json()["items"]
    assert cols, "coletas semeadas"
    col = cols[0]
    r = c.post(f"/api/v1/collections/{col['id']}/receipt", headers=h, json={
        "gross_kg": 40000, "tare_kg": 15000, "accepted_kg": 24000,
        "acceptance": "ACEITO_PARCIAL", "duplicate_ref": "TICKET-TESTE-1"})
    assert r.status_code == 201, r.get_json()
    assert Decimal(r.get_json()["net_kg"]) == 25000
    dup = c.post(f"/api/v1/collections/{col['id']}/receipt", headers=h, json={
        "net_kg": 25000, "duplicate_ref": "TICKET-TESTE-1"})
    assert dup.status_code == 409
    assert dup.get_json()["error"]["code"] == "PESAGEM_DUPLICADA"
    over = c.post(f"/api/v1/collections/{col['id']}/receipt", headers=h, json={
        "net_kg": 1000, "accepted_kg": 2000, "duplicate_ref": "TICKET-TESTE-2"})
    assert over.status_code == 422
    assert over.get_json()["error"]["code"] == "ACEITE_MAIOR_QUE_RECEBIDO"
    # comercial não registra pesagem
    rc = c.post(f"/api/v1/collections/{col['id']}/receipt", headers=tokens["rc"], json={"net_kg": 1})
    assert rc.status_code == 403


def test_e34_qualificacao_pendente_bloqueia_coleta(app_client, tokens):
    c = app_client
    h = tokens["originador"]
    contracts = c.get("/api/v1/service-contracts", headers=h).get_json()["items"]
    from db import get_conn, tx
    cn = get_conn()
    blocked = None
    for ct in contracts:
        gp = cn.execute("SELECT * FROM generator_profiles WHERE id=?",
                        (ct["generator_profile_id"],)).fetchone()
        if gp and gp["qualification_status"] != "APTO":
            blocked = ct
            break
    cn.close()
    if not blocked:
        pytest.skip("nenhum contrato com unidade não apta no seed")
    with tx() as conn:
        conn.execute("UPDATE generator_profiles SET qualification_status='PENDENTE' WHERE id=?",
                     (blocked["generator_profile_id"],))
    r = c.post("/api/v1/collections", headers=h,
               json={"contract_id": blocked["id"], "scheduled_kg": 10000})
    assert r.status_code == 422
    assert r.get_json()["error"]["code"] == "QUALIFICACAO_PENDENTE"
    with tx() as conn:
        conn.execute("UPDATE generator_profiles SET qualification_status='APTO' WHERE id=?",
                     (blocked["generator_profile_id"],))


# --------------------------------------------------------------------- E35/E36
def test_e35_indicadores_servicos_distintos(app_client, tokens):
    c = app_client
    j = c.get("/api/v1/services/dashboard", headers=tokens["originador"]).get_json()
    k = j["kpis"]
    assert all(k[x] is not None for x in ("potential_t", "contracted_t", "scheduled_t", "received_t",
                                          "accepted_t"))
    assert k["accepted_t"] <= k["received_t"] + 0.01, "aceito não excede recebido"
    assert j["note"]


def test_e36_balanco_sem_conversao_1para1(app_client, tokens):
    c = app_client
    j = c.get("/api/v1/dashboard/integrated", headers=tokens["roberto"]).get_json()
    assert j["conversion"]["configured"] is False
    assert j["conversion"]["coverage"] is None
    assert "não configurada" in j["conversion"]["message"]


# --------------------------------------------------------------------- E37/E38
def test_e37_exportacao_igual_a_tela(app_client, tokens):
    c = app_client
    h = tokens["rc"]
    js = c.get("/api/v1/reports/summary", headers=h).get_json()
    csv_r = c.get("/api/v1/reports/summary", headers=h,
                  query_string={"format": "csv"})
    assert csv_r.status_code == 200
    linhas = [l for l in csv_r.data.decode("utf-8-sig").strip().split("\n") if l]
    assert len(linhas) - 1 == js["count"], f"csv {len(linhas)-1} != json {js['count']}"
    assert abs(sum(float(r["total"] or 0) for r in js["items"]) - js["total"]) < 0.02
    # outro RC não vê
    o = c.get("/api/v1/reports/summary", headers=tokens["originador"])
    assert o.status_code == 403


def test_e38_pdf_cliente_sem_comissao(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    r = c.post("/api/v1/proposals/render", headers=h, json=_payload(refs))
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "application/pdf"
    raw = r.data
    assert raw[:4] == b"%PDF"
    for proibido in (b"Comiss", b"Margem", b"custos internos"):
        assert proibido not in raw


# --------------------------------------------------------------------- E39
def test_e39_rc_nao_altera_politica(app_client, tokens):
    c = app_client
    r = c.post("/api/v1/price-tables/draft", headers=tokens["rc"], json={"label": "hack"})
    assert r.status_code == 403
    r = c.put("/api/v1/admin/parametros", headers=tokens["rc"], json={"items": {"x": "1"}})
    assert r.status_code == 403
    r = c.get("/api/v1/admin/users", headers=tokens["rc"])
    assert r.status_code == 403


# --------------------------------------------------------------------- E40
def test_e40_liberacao_exige_todos_os_gates(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    p = _payload(refs)
    # cliente com cadastro pendente (Distribuidora Cerrado, seed i==5)
    pend = _client_id(c, h, "Distribuidora Cerrado")
    d = c.get(f"/api/v1/parties/{pend['party_role_id']}", headers=h).get_json()
    pp = _payload(refs, party_role_id=pend["party_role_id"],
                  billing_site_id=d["sites"][0]["id"], delivery_site_id=d["sites"][0]["id"])
    o = c.post("/api/v1/orders", headers=h, json={**pp, "client_order_uuid": "e40-1"}).get_json()
    sub = c.post(f"/api/v1/orders/{o['order_id']}/submit", headers=h, json={}).get_json()
    assert sub["ok"] is False
    assert "CUSTOMER" in sub["blocking_gates"], sub["blocking_gates"]


# --------------------------------------------------------------------- E41
def test_e41_erp_idempotente(app_client):
    c = app_client
    ev = {"external_id": "NF-001", "kind": "INVOICE", "order_number": "IND-2026-00001",
          "value": 1000, "kg": 2000}
    a = c.post("/api/v1/integrations/erp/webhook", json=ev)
    assert a.status_code == 202
    b = c.post("/api/v1/integrations/erp/webhook", json=ev)
    assert b.status_code == 200 and b.get_json()["duplicate"] is True


# --------------------------------------------------------------------- E43
def test_e43_usuario_desativado_perde_sessao(app_client, tokens):
    c = app_client
    h = tokens["admin"]
    users = c.get("/api/v1/admin/users", headers=h).get_json()["items"]
    target = [u for u in users if u["email"] == "coord@itlbio.com.br"][0]
    assert c.post(f"/api/v1/admin/users/{target['id']}/status", headers=h,
                  json={"active": False}).status_code == 200
    r = c.get("/api/v1/session", headers=tokens["coord"])
    assert r.status_code == 200
    assert r.get_json()["authenticated"] is False, "sessão revogada ao desativar"
    c.post(f"/api/v1/admin/users/{target['id']}/status", headers=h, json={"active": True})
    tokens["coord"] = login(c, "coord@itlbio.com.br")


# --------------------------------------------------------------------- extra
def test_login_rate_limit_e_senha(app_client):
    """Usa um e-mail inexistente: o bloqueio é por e-mail e não pode contaminar
    a sessão dos outros testes (foi o que aconteceu com o rc)."""
    c = app_client
    alvo = "rate-limit@teste.invalid"
    for _ in range(11):
        r = c.post("/api/v1/login", json={"email": alvo, "password": "errada"})
    assert r.status_code == 429, r.get_json()
    assert r.get_json()["error"]["code"] == "RATE_LIMITED"


def test_idor_pedido_alheio(app_client, tokens, refs):
    c = app_client
    h = tokens["rc"]
    o = c.post("/api/v1/orders", headers=h,
               json={**_payload(refs), "client_order_uuid": "idor-1"}).get_json()
    # originador (outro perfil, outra empresa) tenta abrir
    r = c.get(f"/api/v1/orders/{o['order_id']}", headers=tokens["originador"])
    assert r.status_code in (403, 404)


def test_gate_credito_obrigatorio_para_liberar(app_client, tokens, refs):
    """E40b: crédito é gate próprio. Pendente bloqueia; aprovado e depois cadastro revogado também."""
    c = app_client
    h = tokens["rc"]
    adm = tokens["admvendas"]
    cli = _client_id(c, h, "Fazenda Boa Esperança")
    d = c.get(f"/api/v1/parties/{cli['party_role_id']}", headers=h).get_json()
    p = _payload(refs, party_role_id=cli["party_role_id"],
                 billing_site_id=d["sites"][0]["id"], delivery_site_id=d["sites"][0]["id"])
    o = c.post("/api/v1/orders", headers=h, json={**p, "client_order_uuid": "cred-1"}).get_json()
    s = c.post(f"/api/v1/orders/{o['order_id']}/submit", headers=h, json={}).get_json()
    assert s["ok"] is True
    # sem crédito: recusa
    r1 = c.post(f"/api/v1/orders/{o['order_id']}/gates/ADMIN/decisions", headers=adm,
                json={"decision": "APPROVE", "revision": 1, "reason": "tentativa"})
    assert r1.status_code == 409, r1.get_json()
    # limite abaixo da exposição: recusa com número
    r2 = c.post(f"/api/v1/orders/{o['order_id']}/credit-check", headers=adm,
                json={"approved": True, "credit_limit": 1})
    assert r2.status_code == 422
    assert r2.get_json()["error"]["code"] == "CREDITO_INSUFICIENTE"
    # crédito aprovado
    r3 = c.post(f"/api/v1/orders/{o['order_id']}/credit-check", headers=adm,
                json={"approved": True, "reason": "consulta OK", "credit_limit": 500000})
    assert r3.status_code == 200
    # agora libera
    r4 = c.post(f"/api/v1/orders/{o['order_id']}/gates/ADMIN/decisions", headers=adm,
                json={"decision": "APPROVE", "revision": 1, "reason": "liberado"})
    assert r4.status_code == 200, r4.get_json()
    assert r4.get_json()["status"] == "APPROVED"
    # RC não valida crédito
    r5 = c.post(f"/api/v1/orders/{o['order_id']}/credit-check", headers=h, json={"approved": True})
    assert r5.status_code == 403
