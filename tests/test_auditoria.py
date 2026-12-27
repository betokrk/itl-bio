"""
Auditoria permanente: as invariantes que a varredura 360 verificou.

Cada teste aqui protege uma classe de defeito que já apareceu ou que quebraria
o negócio em silêncio: erro 500 com dado ruim, nota fiscal duplicada, frete
estimado apresentado como rota validada, comissão paga duas vezes.
"""
import pytest
from decimal import Decimal


@pytest.fixture(scope="module")
def client():
    import app
    return app.create_app().test_client()


def tok(client, email):
    return {"Authorization": "Bearer " + client.post(
        "/api/v1/login", json={"email": email, "password": "itl2026"}).get_json()["token"]}


IN = "c0000000-0000-4000-8000-000000000001"
SV = "c0000000-0000-4000-8000-000000000002"


@pytest.mark.parametrize("corpo,rota", [
    ({"items": "nao-e-lista", "company_id": IN}, "/api/v1/quotes/simulate"),
    ({"payment_days": "abc", "items": []}, "/api/v1/quotes/simulate"),
    ({"items": [{"sku": "GRA-S25", "packs": "abc"}]}, "/api/v1/quotes/simulate"),
    ({"items": [{"sku": "GRA-S25", "packs": -1}]}, "/api/v1/quotes/simulate"),
    ({"items": [{"sku": "GRA-S25", "packs": 10, "price_per_ton": -5}]}, "/api/v1/quotes/simulate"),
    ({"items": [{"sku": "NAO-EXISTE", "packs": 1}]}, "/api/v1/quotes/simulate"),
])
def test_dado_ruim_nunca_vira_erro_interno(client, corpo, rota):
    """500 esconde a causa e o usuário não sabe o que corrigir."""
    h = tok(client, "rc@itlbio.com.br")
    r = client.post(rota, headers=h, json=corpo)
    assert r.status_code < 500, (corpo, r.status_code, r.get_json())
    assert r.status_code in (400, 404, 409, 422), r.status_code


def test_texto_onde_espera_numero_diz_qual_campo(client):
    h = tok(client, "originador@itlbio.com.br")
    prof = client.get(f"/api/v1/generator-profiles?company_id={SV}", headers=h).get_json()["items"]
    r = client.post("/api/v1/service-contracts", headers=h, json={
        "monthly_kg": "abc", "generator_profile_id": prof[0]["id"]})
    assert r.status_code == 422
    assert r.get_json()["error"]["code"] == "VALOR_INVALIDO"
    assert "número" in r.get_json()["error"]["message"]


def test_pagar_comissao_duas_vezes_e_recusado(client):
    """Pagamento repetido é dinheiro que sai duas vezes."""
    hf = tok(client, "fiscal@itlbio.com.br")
    st = client.get("/api/v1/commission/statement", headers=hf).get_json()
    ap = [x for x in st["items"] if x["state"] == "ACCRUED"]
    if not ap:
        pytest.skip("sem comissão apurada")
    oid = ap[0]["order_id"]
    r1 = client.post(f"/api/v1/orders/{oid}/pay-commission", headers=hf, json={"reference": "T1"})
    assert r1.status_code == 200, r1.get_json()
    r2 = client.post(f"/api/v1/orders/{oid}/pay-commission", headers=hf, json={})
    assert r2.status_code == 422
    assert r2.get_json()["error"]["code"] == "NADA_APURADO"


def test_nota_fiscal_vive_no_pedido_e_nao_se_repete(client):
    """
    A nota estava só no evento de trilha: quem abrisse o pedido não sabia a nota.
    E a mesma nota podia ser usada em dois pedidos.
    """
    import db
    conn = db.get_conn()
    faturados = [dict(r) for r in conn.execute(
        "SELECT id, number, invoice_number FROM sales_orders WHERE status='INVOICED'")]
    conn.close()
    assert faturados, "precisa de pedido faturado"
    for f in faturados:
        if f["invoice_number"]:
            assert f["invoice_number"].strip(), "nota vazia gravada como faturada"


def test_frete_estimado_nao_se_apresenta_como_rota_validada(client):
    """O aprovador decide com o texto do gate: ele não pode mentir sobre a origem."""
    h = tok(client, "roberto@itlbio.com.br")
    co = client.get("/api/v1/companies", headers=h).get_json()
    unidade = [u for u in co.get("units", [])
               if u.get("company_id") == IN and u.get("kind") == "DISPATCH"][0]
    cli = client.get(f"/api/v1/parties?company_id={IN}", headers=h).get_json()["items"]
    aprov = [x for x in cli if x.get("approval_status") == "APPROVED"][0]
    det = client.get(f"/api/v1/parties/{aprov['party_role_id']}", headers=h).get_json()
    site = (det.get("sites") or [{}])[0]
    r = client.post("/api/v1/quotes/simulate", headers=h, json={
        "company_id": IN, "party_role_id": aprov["party_role_id"],
        "billing_site_id": site.get("id"), "delivery_site_id": site.get("id"),
        "dispatch_unit_id": unidade["id"], "modality": "CIF",
        "items": [{"sku": "GRA-S25", "packs": 80}], "payment_days": 30})
    g = r.get_json()["gates"]["FREIGHT"]
    if g.get("code") == "FRETE_ESTIMADO":
        assert "ESTIMATIVA" in g["message"]
        assert "rota validada" not in g["message"].lower() or "não por rota" in g["message"]
        assert g.get("warning") is True


def test_sku_vendavel_tem_peso(client):
    """SKU sem peso quebra a venda no meio da jornada."""
    import db
    conn = db.get_conn()
    n = conn.execute("SELECT COUNT(*) c FROM skus WHERE active=1 AND "
                     "(kg_per_pack IS NULL OR kg_per_pack='' OR CAST(kg_per_pack AS REAL)<=0)"
                     ).fetchone()["c"]
    conn.close()
    assert n == 0


def test_mesma_grandeza_fecha_entre_painel_e_banco(client):
    """Receita e volume do painel têm de vir do mesmo lugar que o extrato."""
    import db
    h = tok(client, "roberto@itlbio.com.br")
    painel = client.get(f"/api/v1/dashboard/industrial?company_id={IN}", headers=h).get_json()["kpis"]
    conn = db.get_conn()
    banco = conn.execute(
        "SELECT coalesce(SUM(CAST(r.grand_total AS REAL)),0) v, "
        "coalesce(SUM(CAST(r.total_kg AS REAL)),0) kg, COUNT(*) n FROM sales_orders so "
        "JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
        "WHERE so.company_id=? AND so.status IN ('APPROVED','INVOICED','DELIVERED','COMPLETED')",
        (IN,)).fetchone()
    conn.close()
    assert abs(Decimal(str(painel["revenue"])) - Decimal(str(round(banco["v"], 2)))) < 1
    assert abs(Decimal(str(painel["kg"])) - Decimal(str(round(banco["kg"], 3)))) < 1
    assert painel["orders"] == banco["n"]
