"""
Cada perfil abre TODAS as telas que o menu lhe mostra, sem erro de JS e sem
tela vazia. Foi este teste que faltava: a diretoria não tinha "Novo pedido".
"""
import os, sys, tempfile
import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

PERFIS = ["roberto", "rc", "coord", "originador", "admvendas", "fiscal", "operacao", "admin"]
TELAS = ["home", "industrial", "order", "orders", "clients", "catalog", "commission",
         "visits", "opportunities", "sync", "integrated", "admin", "services", "tanners",
         "collections", "approvals"]


@pytest.fixture(scope="module")
def client():
    import app
    return app.create_app().test_client()


def login(c, email):
    return {"Authorization": "Bearer " +
            c.post("/api/v1/login", json={"email": email, "password": "itl2026"}).get_json()["token"]}


def test_diretoria_pode_iniciar_pedido(client):
    h = login(client, "roberto@itlbio.com.br")
    s = client.get("/api/v1/session", headers=h).get_json()
    assert "order.create" in s["permissions"], "diretoria precisa iniciar pedido"
    assert "quote.simulate" in s["permissions"]
    # e consegue simular de fato
    cli = client.get("/api/v1/parties?company_id=c0000000-0000-4000-8000-000000000001",
                     headers=h).get_json()["items"][0]
    d = client.get("/api/v1/parties/" + cli["party_role_id"], headers=h).get_json()
    u = client.get("/api/v1/companies", headers=h).get_json()
    unit = [x for x in u["units"] if x["kind"] == "DISPATCH" and x["company"].startswith("ITL Bio Industrial")][0]
    r = client.post("/api/v1/quotes/simulate", headers=h, json={
        "company_id": cli["company_id"], "party_role_id": cli["party_role_id"],
        "billing_site_id": d["sites"][0]["id"], "delivery_site_id": d["sites"][0]["id"],
        "dispatch_unit_id": unit["id"], "modality": "CIF",
        "items": [{"sku": "GRA-S25", "packs": 80}], "payment_days": 30})
    assert r.status_code == 200, r.get_json()
    assert float(r.get_json()["totals"]["grand_total"]) > 0


@pytest.mark.parametrize("perfil", PERFIS)
def test_nenhuma_tela_do_perfil_quebra(client, perfil):
    """Cada endpoint de leitura que a tela usa responde 200 para o próprio perfil."""
    h = login(client, f"{perfil}@itlbio.com.br")
    s = client.get("/api/v1/session", headers=h).get_json()
    perms = set(s["permissions"])
    cid = s["companies"][0]["id"]
    svc = next((c["id"] for c in s["companies"] if c["business_type"] == "SERVICE"), cid)
    alvos = [
        ("/api/v1/notifications", None, None),
        ("/api/v1/companies", None, None),
        ("/api/v1/sync/bootstrap?company_id=" + cid, "sync.use", None),
    ]
    if perms & {"dashboard.seller", "dashboard.coord", "dashboard.director", "dashboard.admin"}:
        alvos.append(("/api/v1/dashboard/industrial?company_id=" + cid, None, None))
    if perms & {"dashboard.originador", "dashboard.director.service", "dashboard.integrated"}:
        alvos.append(("/api/v1/services/dashboard?company_id=" + svc, None, None))
    if "dashboard.integrated" in perms or "dashboard.director" in perms:
        alvos.append(("/api/v1/dashboard/integrated?company_id=" + cid, None, None))
    if perms & {"order.read.own", "order.read.team", "order.read.all", "order.read.operational"}:
        alvos.append(("/api/v1/orders?company_id=" + cid, None, None))
    if perms & {"party.read.own", "party.read.team", "party.read.all"}:
        alvos.append(("/api/v1/parties?company_id=" + cid, None, None))
    if perms & {"catalog.read", "price.read", "price.write"}:
        alvos.append(("/api/v1/catalog/skus?company_id=" + cid, None, None))
        alvos.append(("/api/v1/price-tables?company_id=" + cid, None, None))
    if perms & {"commission.read.own", "commission.read.team", "commission.read.all"}:
        alvos.append(("/api/v1/commission/statement", None, None))
    if perms & {"visit.read.own", "visit.read.team", "visit.read.all"}:
        alvos.append(("/api/v1/visits?company_id=" + cid, None, None))
        alvos.append(("/api/v1/agenda?company_id=" + cid, None, None))
    if perms & {"opportunity.read.own", "opportunity.read.team", "opportunity.read.all"}:
        alvos.append(("/api/v1/opportunities?company_id=" + cid, None, None))
    if perms & {"generator.read.own", "generator.read.team", "generator.read.all"}:
        alvos.append(("/api/v1/generator-profiles?company_id=" + svc, None, None))
    if perms & {"collection.read.own", "collection.read.team", "collection.read.all"}:
        alvos.append(("/api/v1/collections?company_id=" + svc, None, None))
    if perms & {"admin.read", "user.manage", "param.manage"} or perfil == "admin":
        alvos.append(("/api/v1/admin/pendencias", None, None))
    if perms & {"audit.read.all", "audit.read.scope"}:
        alvos.append(("/api/v1/admin/audit", None, None))
    if perms & {"customer_approval.read.all", "customer_approval.decide", "party.read.all"}:
        alvos.append(("/api/v1/customer-approvals?company_id=" + cid, None, None))
    falhas = []
    for url, _p, _x in alvos:
        r = client.get(url, headers=h)
        if r.status_code != 200:
            falhas.append(f"{url} -> {r.status_code} {r.get_json()}")
    assert not falhas, f"{perfil}: " + " | ".join(falhas)


def test_demonstracao_nao_tem_tela_vazia(client):
    """Todo painel que a demo mostra tem número/série — nenhum 'sem dados'."""
    h = login(client, "roberto@itlbio.com.br")
    for cid, tipo in (("c0000000-0000-4000-8000-000000000001", "industrial"),
                      ("c0000000-0000-4000-8000-000000000002", "service")):
        if tipo == "industrial":
            d = client.get(f"/api/v1/dashboard/industrial?company_id={cid}", headers=h).get_json()
            assert d["kpis"]["orders"] > 0, "painel industrial sem pedido"
            assert len(d["series"]) == 6
            assert any(s["revenue"] > 0 for s in d["series"]), "série toda zerada"
            assert d["funnel"], "funil vazio"
            assert d["actions"], "nenhuma ação pendente listada"
        else:
            d = client.get(f"/api/v1/services/dashboard?company_id={cid}", headers=h).get_json()
            assert d["kpis"]["tanners"] > 0
            assert d["by_state"], "captação por estado vazia"
            assert d["recent"], "nenhuma coleta recente"
    v = client.get("/api/v1/visits?company_id=c0000000-0000-4000-8000-000000000001",
                   headers=h).get_json()
    assert len(v["items"]) >= 4, "visitas insuficientes para a demo"
    o = client.get("/api/v1/opportunities?company_id=c0000000-0000-4000-8000-000000000001",
                   headers=h).get_json()
    assert len(o["board"]["PROSPECT"]) >= 1 and len(o["board"]["NEGOTIATION"]) >= 1
    assert o["board"]["LOST"], "pipeline sem nenhuma perda (denominador da conversão)"


def test_alcada_e_de_quem_vende_nao_do_rc(client):
    """
    Diretor que monta o pedido aplica a própria alçada (8%), não os 3% do RC.
    Um desconto de 5,56% não deve virar exceção quando quem vende é a diretoria.
    """
    def token(email):
        return {"Authorization": "Bearer " + client.post(
            "/api/v1/login", json={"email": email, "password": "itl2026"}).get_json()["token"]}

    h_dir = token("roberto@itlbio.com.br")
    h_rc = token("rc@itlbio.com.br")
    cid = "c0000000-0000-4000-8000-000000000001"
    cli = client.get(f"/api/v1/parties?company_id={cid}", headers=h_dir).get_json()["items"][0]
    d = client.get("/api/v1/parties/" + cli["party_role_id"], headers=h_dir).get_json()
    u = client.get("/api/v1/companies", headers=h_dir).get_json()
    unit = [x for x in u["units"] if x["kind"] == "DISPATCH"
            and x["company"].startswith("ITL Bio Industrial")][0]
    base = {"company_id": cid, "party_role_id": cli["party_role_id"],
            "billing_site_id": d["sites"][0]["id"], "delivery_site_id": d["sites"][0]["id"],
            "dispatch_unit_id": unit["id"], "modality": "CIF",
            "items": [{"sku": "GRA-S25", "packs": 80, "price_per_ton": 1700}],
            "payment_days": 30, "installments": 1}

    como_dir = client.post("/api/v1/quotes/simulate", headers=h_dir, json=base).get_json()
    assert como_dir["authority"]["requester"] == "DIRETOR_INDUSTRIAL"
    assert "diretoria" in como_dir["gates"]["DIRECTOR"]["message"].lower()
    assert como_dir["authority"]["status"] == "WITHIN", como_dir["authority"]["reasons"]

    como_rc = client.post("/api/v1/quotes/simulate", headers=h_rc, json=base).get_json()
    assert como_rc["authority"]["requester"] == "RC_INDUSTRIAL"
    assert como_rc["authority"]["status"] == "EXCEPTION"
    assert any("RC" in r["message"] for r in como_rc["authority"]["reasons"])
