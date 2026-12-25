"""
Comissão em faixas: produto x desconto x prazo.

A regra ditada pelo cliente: 100% da tabela paga x, 90% paga y, e assim por
diante. Além do desconto, o PRAZO é gatilho: à vista paga mais que 60 dias.
Faixa é TETO — sem faixa aplicável, comissão zero.
"""
import pytest


@pytest.fixture(scope="module")
def client():
    import app
    return app.create_app().test_client()


def tok(client, email):
    return {"Authorization": "Bearer " + client.post(
        "/api/v1/login", json={"email": email, "password": "itl2026"}).get_json()["token"]}


IN = "c0000000-0000-4000-8000-000000000001"
SV = "c0000000-0000-4000-8000-000000000002"


def test_matriz_de_faixas_por_desconto_e_prazo(client):
    h = tok(client, "admvendas@itlbio.com.br")
    r = client.post("/api/v1/commission/simulate", headers=h, json={
        "company_id": IN, "sku": "GRA-S25", "kg": 2000, "payment_days": 30,
        "discounts": [0, 3, 5, 8, 10, 12]}).get_json()
    taxas = {i["discount_pct"]: i["rate_pct"] for i in r["itens"]}
    # dentro de 100% da tabela à vista paga mais que 60 dias, e o desconto reduz
    assert taxas[0] == 2.5          # 0% de desconto, 30 dias
    assert taxas[3] == 2.3          # até 3% de desconto
    assert taxas[5] == 2.0
    assert taxas[8] == 1.7
    assert taxas[10] == 1.3
    assert taxas[12] == 0           # acima da última faixa: ZERO, nunca a última
    # a taxa nunca sobe quando o desconto aumenta
    valores = [taxas[d] for d in sorted(taxas)]
    assert valores == sorted(valores, reverse=True)


def test_prazo_muda_a_comissao(client):
    """À vista paga mais que 30 dias, que paga mais que 60."""
    h = tok(client, "admvendas@itlbio.com.br")
    taxa = {}
    for d in (0, 30, 60):
        r = client.post("/api/v1/commission/simulate", headers=h, json={
            "company_id": IN, "sku": "GRA-S25", "kg": 2000, "payment_days": d,
            "discounts": [0]}).get_json()
        taxa[d] = r["itens"][0]["rate_pct"]
    assert taxa[0] > taxa[30] > taxa[60], taxa


def test_tabela_publicada_nao_e_editada_e_versao_nova_copia(client):
    h = tok(client, "admvendas@itlbio.com.br")
    lista = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h).get_json()
    vigente = [v for v in lista["items"] if v["status"] == "PUBLISHED"][0]
    regra = vigente["rules"][0]["id"]

    # editar faixa de versão publicada é recusado
    ed = client.patch(f"/api/v1/commission/rules/{regra}", headers=h,
                      json={"rate_pct": 9, "company_id": IN})
    assert ed.status_code == 422
    assert ed.get_json()["error"]["code"] == "TABELA_PUBLICADA"

    # nova versão copia as faixas e nasce rascunho
    nova = client.post("/api/v1/commission/policies", headers=h, json={"company_id": IN})
    assert nova.status_code == 201, nova.get_json()
    pid = nova.get_json()["id"]
    rasc = [v for v in client.get(f"/api/v1/commission/policies?company_id={IN}",
                                  headers=h).get_json()["items"] if v["id"] == pid][0]
    assert rasc["status"] == "DRAFT"
    assert len(rasc["rules"]) == len(vigente["rules"])


def test_faixa_duplicada_e_recusada(client):
    h = tok(client, "admvendas@itlbio.com.br")
    lista = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h).get_json()
    rasc = [v for v in lista["items"] if v["status"] == "DRAFT"][0]
    # mesma chave: produto geral, mesmo teto de desconto, mesmo prazo
    uma = [r for r in rasc["rules"] if r["sku_id"] is None][0]
    r = client.post(f"/api/v1/commission/policies/{rasc['id']}/rules", headers=h, json={
        "max_discount_pct": uma["max_discount_pct"],
        "max_payment_days": uma["max_payment_days"],
        "rate_pct": 1, "company_id": IN})
    assert r.status_code == 422
    assert r.get_json()["error"]["code"] == "FAIXA_DUPLICADA"


def test_faixa_por_produto_especifico_tem_prioridade(client):
    """Regra de produto vence a geral, e o desconto continua dentro do teto."""
    h = tok(client, "admvendas@itlbio.com.br")
    lista = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h).get_json()
    rasc = [v for v in lista["items"] if v["status"] == "DRAFT"][0]
    skus = client.get(f"/api/v1/commission/policies/effective?company_id={IN}",
                      headers=h).get_json()["skus"]
    sku = skus[0]["id"]
    # prioridade menor = mais específica
    r = client.post(f"/api/v1/commission/policies/{rasc['id']}/rules", headers=h, json={
        "sku_id": sku, "max_discount_pct": 0, "max_payment_days": 30,
        "rate_pct": 5, "priority": 10, "company_id": IN})
    assert r.status_code == 201, r.get_json()


def test_publicar_exige_faixa_e_encerra_a_anterior(client):
    h = tok(client, "admvendas@itlbio.com.br")
    lista = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h).get_json()
    rasc = [v for v in lista["items"] if v["status"] == "DRAFT"]
    if not rasc:
        pytest.skip("sem rascunho")
    pid = rasc[0]["id"]
    r = client.post(f"/api/v1/commission/policies/{pid}/publish", headers=h,
                    json={"company_id": IN})
    assert r.status_code == 200, r.get_json()
    depois = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h).get_json()
    publicadas = [v for v in depois["items"] if v["status"] == "PUBLISHED"]
    assert len(publicadas) == 1, "só uma tabela vigente por vez"
    assert publicadas[0]["id"] == pid


def test_adm_vendas_opera_originacao_e_comissoes(client):
    """Os dois perfis que ele apontou precisam operar, não só olhar."""
    for email in ("roberto@itlbio.com.br", "admvendas@itlbio.com.br"):
        h = tok(client, email)
        s = client.get("/api/v1/session", headers=h).get_json()
        p = set(s["permissions"])
        for perm in ("generator.write", "contract.propose", "collection.write",
                     "destination_proposal.write", "commission.read.all", "commission.write"):
            assert perm in p, f"{email} sem {perm}"
        # e o painel de Serviços responde com número
        d = client.get(f"/api/v1/services/dashboard?company_id={SV}", headers=h)
        assert d.status_code == 200, (email, d.get_json())
        assert d.get_json()["kpis"]["receita_t"] is not None


def test_tela_edita_o_rascunho_e_nao_a_publicada(client):
    """
    Depois de criar uma versão nova, a tela tem de abrir o RASCUNHO.
    Antes ela voltava para a publicada e o botão de cadastrar faixa sumia —
    o usuário criava versão e não conseguia cadastrar nada.
    """
    h = tok(client, "roberto@itlbio.com.br")
    # cria um rascunho próprio: o teste anterior pode ter publicado o dele
    nova = client.post("/api/v1/commission/policies", headers=h, json={"company_id": IN})
    assert nova.status_code == 201, nova.get_json()
    lista = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h).get_json()
    rasc = [v for v in lista["items"] if v["id"] == nova.get_json()["id"]][0]
    assert rasc["status"] == "DRAFT"
    # a versão em edição é o rascunho, e é editável
    r = client.post(f"/api/v1/commission/policies/{rasc['id']}/rules", headers=h, json={
        "max_discount_pct": 0, "max_payment_days": 120, "rate_pct": 1.5, "company_id": IN})
    assert r.status_code == 201, r.get_json()
    # e a publicada continua intocada
    vig = [v for v in lista["items"] if v["status"] == "PUBLISHED"]
    if vig:
        regra_vig = vig[0]["rules"][0]["id"]
        ed = client.patch(f"/api/v1/commission/rules/{regra_vig}", headers=h,
                          json={"rate_pct": 7, "company_id": IN})
        assert ed.status_code == 422


def test_rascunho_pode_ser_descartado_e_publicada_nao(client):
    h = tok(client, "roberto@itlbio.com.br")
    nova = client.post("/api/v1/commission/policies", headers=h, json={"company_id": IN})
    pid = nova.get_json()["id"]
    r = client.delete(f"/api/v1/commission/policies/{pid}", headers=h,
                      json={"company_id": IN})
    assert r.status_code == 200, r.get_json()
    lista = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h).get_json()
    assert pid not in [v["id"] for v in lista["items"]]
    vig = [v for v in lista["items"] if v["status"] == "PUBLISHED"]
    if vig:
        r2 = client.delete(f"/api/v1/commission/policies/{vig[0]['id']}", headers=h,
                           json={"company_id": IN})
        assert r2.status_code == 422
        assert r2.get_json()["error"]["code"] == "NAO_E_RASCUNHO"
