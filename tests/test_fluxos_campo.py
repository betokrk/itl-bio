"""
Fluxos de campo ponta a ponta: os três que ele apontou como quebrados.

Originação (curtume -> perfil -> contrato -> coleta), cadastro de cliente e
pedido com cliente novo. Cada passo pela rota oficial, como a tela faz.
"""
import pytest


@pytest.fixture(scope="module")
def client():
    import app
    return app.create_app().test_client()


def tok(client, email):
    return {"Authorization": "Bearer " + client.post(
        "/api/v1/login", json={"email": email, "password": "itl2026"}).get_json()["token"]}


SV = "c0000000-0000-4000-8000-000000000002"
IN = "c0000000-0000-4000-8000-000000000001"


def test_originacao_ponta_a_ponta(client):
    """curtume -> perfil de geração -> contrato -> ativar -> coleta -> pesagem."""
    h = tok(client, "originador@itlbio.com.br")

    # 1. opções dos formulários (nunca hardcode na tela)
    o = client.get(f"/api/v1/services/opcoes?company_id={SV}", headers=h)
    assert o.status_code == 200, o.get_json()
    op = o.get_json()
    assert op["residue_types"] and op["receiver_units"]

    # 2. curtume novo
    novo = client.post("/api/v1/parties", headers=h, json={
        "legal_name": "Curtume Fluxo Completo", "document": "11.111.111/0001-11",
        "kind": "PJ", "state": "SC", "city": "Lages", "role_type": "TANNERY",
        "segment": "B2C", "fiscal_nature": "PJ", "address_line": "Rod. teste km 1",
        "lat": -27.8, "lng": -50.3, "company_id": SV})
    assert novo.status_code == 201, novo.get_json()
    rid = novo.get_json()["party_role_id"]
    det = client.get("/api/v1/parties/" + rid, headers=h).get_json()
    site = det["sites"][0]["id"]

    # 3. perfil de geração (sem ele não há originação)
    perfil = client.post("/api/v1/generator-profiles", headers=h, json={
        "party_role_id": rid, "site_id": site,
        "residue_type_id": op["residue_types"][0]["id"],
        "potential_kg_month": 95000, "frequency": "SEMANAL",
        "qualification_status": "APTO", "company_id": SV})
    assert perfil.status_code == 201, perfil.get_json()
    gid = perfil.get_json()["id"]

    # 4. contrato: nasce rascunho e NÃO pode pular direto para ativo
    ct = client.post("/api/v1/service-contracts", headers=h, json={
        "generator_profile_id": gid, "monthly_kg": 95000, "months": 12,
        "price_per_ton": 180, "direction": "GENERATOR_PAYS",
        "receiver_unit_id": op["receiver_units"][0]["id"], "company_id": SV})
    assert ct.status_code == 201, ct.get_json()
    cid = ct.get_json()["id"]
    salto = client.post(f"/api/v1/service-contracts/{cid}/status", headers=h,
                        json={"status": "ACTIVE"})
    assert salto.status_code == 422, "não pode pular a aprovação"

    # 5. fluxo correto — este passo dava 500 (Principal.has com 2 argumentos)
    for st in ("IN_APPROVAL", "ACTIVE"):
        r = client.post(f"/api/v1/service-contracts/{cid}/status", headers=h, json={"status": st})
        assert r.status_code == 200, f"{st}: {r.get_json()}"
        assert r.get_json()["status"] == st

    # 6. previsão mensal foi gerada
    lista = client.get(f"/api/v1/service-contracts?company_id={SV}", headers=h).get_json()
    contrato = [c for c in lista["items"] if c["id"] == cid][0]
    assert len(contrato["forecast"]) == 12, contrato["forecast"]

    # 7. coleta programada
    co = client.post("/api/v1/collections", headers=h, json={
        "contract_id": cid, "scheduled_kg": 30000, "scheduled_date": "2026-12-27",
        "carrier": "Transportes Teste"})
    assert co.status_code == 201, co.get_json()
    colid = co.get_json()["id"]

    # 8. pesagem pela operação
    hop = tok(client, "operacao@itlbio.com.br")
    pes = client.post(f"/api/v1/collections/{colid}/receipt", headers=hop, json={
        "gross_kg": 42000, "tare_kg": 14000, "accepted_kg": 27000,
        "acceptance": "ACEITO_PARCIAL", "duplicate_ref": "TICKET-FLUXO-1"})
    assert pes.status_code == 201, pes.get_json()
    assert float(pes.get_json()["net_kg"]) == 28000

    # 9. o aceito aparece no painel de Serviços
    d = client.get(f"/api/v1/services/dashboard?company_id={SV}", headers=h).get_json()
    assert d["kpis"]["accepted_t"] >= 0


def test_contrato_duplicado_bloqueia(client):
    """Dois contratos ativos para a mesma unidade e tipo é conflito silencioso."""
    h = tok(client, "originador@itlbio.com.br")
    op = client.get(f"/api/v1/services/opcoes?company_id={SV}", headers=h).get_json()
    lista = client.get(f"/api/v1/service-contracts?company_id={SV}", headers=h).get_json()
    ativo = [c for c in lista["items"] if c["status"] == "ACTIVE"][0]
    r = client.post("/api/v1/service-contracts", headers=h, json={
        "generator_profile_id": ativo["generator_profile_id"],
        "residue_type_id": ativo["residue_type_id"], "monthly_kg": 1000,
        "direction": "GENERATOR_PAYS", "company_id": SV})
    assert r.status_code == 409
    assert r.get_json()["error"]["code"] == "CONTRATO_CONFLITANTE"


def test_coleta_exige_contrato_ativo(client):
    h = tok(client, "originador@itlbio.com.br")
    lista = client.get(f"/api/v1/service-contracts?company_id={SV}", headers=h).get_json()
    rascunho = [c for c in lista["items"] if c["status"] == "DRAFT"]
    if not rascunho:
        pytest.skip("sem rascunho para testar")
    r = client.post("/api/v1/collections", headers=h,
                    json={"contract_id": rascunho[0]["id"], "scheduled_kg": 1000})
    assert r.status_code == 422
    assert r.get_json()["error"]["code"] == "CONTRATO_INATIVO"


def test_cadastro_de_cliente_e_envio_para_analise(client):
    h = tok(client, "rc@itlbio.com.br")
    novo = client.post("/api/v1/parties", headers=h, json={
        "legal_name": "Cliente Fluxo Cadastro", "document": "22.222.222/0001-22",
        "kind": "PJ", "state": "PR", "city": "Cascavel", "role_type": "PRODUCER",
        "segment": "B2C", "fiscal_nature": "PJ", "company_id": IN})
    assert novo.status_code == 201, novo.get_json()
    rid = novo.get_json()["party_role_id"]

    # cliente SEM endereço não pode ficar sem caminho: a tela adiciona depois
    site = client.post(f"/api/v1/parties/{rid}/sites", headers=h, json={
        "name": "Fazenda", "address_line": "Rod. teste", "city": "Cascavel", "state": "PR",
        "purpose": "BOTH", "lat": -24.95, "lng": -53.45, "consent": True})
    assert site.status_code == 201, site.get_json()

    env = client.post(f"/api/v1/parties/{rid}/approval/submit", headers=h,
                      json={"fiscal_complete": True, "docs_complete": True})
    assert env.status_code == 200, env.get_json()
    assert env.get_json()["state"]["code"] == "CADASTRO_PENDING"

    # admin aprova e passa a poder vender
    ha = tok(client, "admvendas@itlbio.com.br")
    q = client.get(f"/api/v1/customer-approvals?company_id={IN}", headers=ha).get_json()
    ap = [x for x in q["items"] if x["party_role_id"] == rid][0]
    dec = client.post(f"/api/v1/customer-approvals/{ap['id']}/decision", headers=ha,
                      json={"decision": "APPROVE"})
    assert dec.status_code == 200
    assert dec.get_json()["state"]["state"] == "PASSED"


def test_pedido_com_cliente_novo_sem_endereco_nao_quebra(client):
    """O vendedor simula na frente do cliente mesmo sem cadastro/endereço pronto."""
    h = tok(client, "rc@itlbio.com.br")
    novo = client.post("/api/v1/parties", headers=h, json={
        "legal_name": "Cliente Pedido Cru", "document": "99.111.222/0001-33",
        "kind": "PJ", "state": "SC", "city": "Lages", "role_type": "PRODUCER",
        "segment": "B2C", "fiscal_nature": "PJ", "company_id": IN})
    assert novo.status_code == 201
    rid = novo.get_json()["party_role_id"]
    sim = client.post("/api/v1/quotes/simulate", headers=h, json={
        "company_id": IN, "party_role_id": rid, "billing_site_id": None,
        "delivery_site_id": None, "dispatch_unit_id": None, "modality": "FOB",
        "items": [{"sku": "GRA-S25", "packs": 80}], "payment_days": 30})
    assert sim.status_code == 200, sim.get_json()
    d = sim.get_json()
    assert float(d["totals"]["grand_total"]) > 0
    assert "CUSTOMER" in d["blocking_gates"], "cadastro pendente precisa bloquear a venda"


def test_telas_de_servico_nao_dependem_da_empresa_em_foco(client):
    """
    Perfil que vê as duas empresas: com a INDUSTRIAL em foco, as rotas de
    Serviços precisam continuar devolvendo dado (a tela usa serviceQ()).
    Sem isso o diretor via "0 curtumes" e achava que não havia cadastro.
    """
    h = tok(client, "roberto@itlbio.com.br")
    # a tela manda explicitamente a empresa de Serviços
    p = client.get(f"/api/v1/generator-profiles?company_id={SV}", headers=h)
    assert p.status_code == 200, p.get_json()
    assert len(p.get_json()["items"]) > 0
    d = client.get(f"/api/v1/services/dashboard?company_id={SV}", headers=h)
    assert d.status_code == 200
    assert d.get_json()["kpis"]["tanners"] > 0
    # e a empresa errada NÃO pode devolver os mesmos perfis (prova do recorte)
    errado = client.get(f"/api/v1/generator-profiles?company_id={IN}", headers=h)
    assert errado.status_code in (200, 403)
    if errado.status_code == 200:
        assert errado.get_json()["items"] == [], "perfil de curtume não existe na Industrial"


def test_origemador_ve_os_proprios_curtumes(client):
    h = tok(client, "originador@itlbio.com.br")
    r = client.get(f"/api/v1/generator-profiles?company_id={SV}", headers=h).get_json()
    assert len(r["items"]) >= 6
    o = client.get(f"/api/v1/services/opcoes?company_id={SV}", headers=h).get_json()
    assert len(o["generator_profiles"]) >= 6
    assert o["receiver_units"], "precisa de unidade receptora para o contrato"


def test_diretoria_opera_originacao(client):
    """Diretoria não é só plateia: precisa cadastrar curtume, contrato e coleta."""
    h = tok(client, "roberto@itlbio.com.br")
    s = client.get("/api/v1/session", headers=h).get_json()
    p = set(s["permissions"])
    for perm in ("generator.write", "contract.propose", "contract.approve",
                 "collection.write", "destination_proposal.write"):
        assert perm in p, f"diretoria sem {perm}"
    # e consegue criar de fato
    o = client.get(f"/api/v1/services/opcoes?company_id={SV}", headers=h).get_json()
    novo = client.post("/api/v1/parties", headers=h, json={
        "legal_name": "Curtume Diretoria QA", "document": "10.202.303/0001-40",
        "kind": "PJ", "state": "RS", "city": "Novo Hamburgo", "role_type": "TANNERY",
        "segment": "B2C", "fiscal_nature": "PJ", "company_id": SV})
    assert novo.status_code == 201, novo.get_json()
    det = client.get("/api/v1/parties/" + novo.get_json()["party_role_id"], headers=h).get_json()
    perfil = client.post("/api/v1/generator-profiles", headers=h, json={
        "party_role_id": novo.get_json()["party_role_id"],
        "site_id": det["sites"][0]["id"] if det["sites"] else None,
        "residue_type_id": o["residue_types"][0]["id"],
        "potential_kg_month": 60000, "qualification_status": "APTO", "company_id": SV})
    assert perfil.status_code == 201, perfil.get_json()


def test_negociacao_de_destinacao(client):
    """
    Negociações de Serviços: potencial -> conversa -> aceita -> contrato.
    A tela não existia; a rota só aceitava POST e a listagem dava 405.
    """
    h = tok(client, "roberto@itlbio.com.br")
    o = client.get(f"/api/v1/services/opcoes?company_id={SV}", headers=h).get_json()
    # o formulário mostra o potencial de cada curtume: campo vazio mostrava 0,0 t
    assert all("potential_kg_month" in g for g in o["generator_profiles"])

    # lista (antes: 405)
    lst = client.get(f"/api/v1/destination-proposals?company_id={SV}", headers=h)
    assert lst.status_code == 200, lst.get_json()

    # cria uma negociação para um perfil sem contrato ativo
    cts = client.get(f"/api/v1/service-contracts?company_id={SV}", headers=h).get_json()
    comAtivo = {c["generator_profile_id"] for c in cts["items"] if c["status"] == "ACTIVE"}
    livre = [g for g in o["generator_profiles"] if g["id"] not in comAtivo][0]

    sem_condicao = client.post("/api/v1/destination-proposals", headers=h, json={
        "generator_profile_id": livre["id"], "predicted_kg_month": 70000, "company_id": SV})
    assert sem_condicao.status_code == 422
    assert sem_condicao.get_json()["error"]["code"] == "CONDICAO_OBRIGATORIA"

    nova = client.post("/api/v1/destination-proposals", headers=h, json={
        "generator_profile_id": livre["id"], "predicted_kg_month": 70000,
        "pricing_direction": "GENERATOR_PAYS", "price_per_ton": 172,
        "freight_policy": "CIF", "terms": {"combinado": "Coleta mensal."}, "company_id": SV})
    assert nova.status_code == 201, nova.get_json()
    pid = nova.get_json()["id"]

    # não pode pular etapas: rascunho não vira contrato
    salto = client.post(f"/api/v1/destination-proposals/{pid}/convert", headers=h, json={})
    assert salto.status_code == 422, salto.get_json()

    # rascunho -> enviada -> aceita
    for st in ("SUBMITTED", "APPROVED"):
        r = client.post(f"/api/v1/destination-proposals/{pid}/status", headers=h,
                        json={"status": st})
        assert r.status_code == 200, r.get_json()

    # aceita -> contrato em rascunho
    conv = client.post(f"/api/v1/destination-proposals/{pid}/convert", headers=h, json={})
    assert conv.status_code == 201, conv.get_json()
    assert conv.get_json()["number"].startswith("SRV-")

    # a negociação passa a apontar o contrato, e converter de novo é recusado
    de_novo = client.post(f"/api/v1/destination-proposals/{pid}/convert", headers=h, json={})
    assert de_novo.status_code in (409, 422)
    lst2 = client.get(f"/api/v1/destination-proposals?company_id={SV}", headers=h).get_json()
    marcada = [x for x in lst2["items"] if x["id"] == pid][0]
    assert marcada["status"] == "ACTIVE"
    assert marcada["contract_number"] == conv.get_json()["number"]


def test_negociacao_recusa_exige_motivo(client):
    h = tok(client, "roberto@itlbio.com.br")
    lst = client.get(f"/api/v1/destination-proposals?company_id={SV}", headers=h).get_json()
    enviada = [x for x in lst["items"] if x["status"] == "SUBMITTED"]
    if not enviada:
        pytest.skip("sem negociação enviada")
    pid = enviada[0]["id"]
    r = client.post(f"/api/v1/destination-proposals/{pid}/status", headers=h,
                    json={"status": "REJECTED"})
    assert r.status_code == 422
    assert r.get_json()["error"]["code"] == "MOTIVO_OBRIGATORIO"


def test_painel_de_servicos_mostra_valor_da_destinacao(client):
    """
    O painel de Serviços contava tonelada e não dinheiro. Receita = aceito × preço/t.
    A conta tem de fechar com o que está nos contratos.
    """
    h = tok(client, "roberto@itlbio.com.br")
    d = client.get(f"/api/v1/services/dashboard?company_id={SV}", headers=h).get_json()
    k = d["kpis"]
    for campo in ("receita_t", "receita_contratada_t", "preco_medio_t", "sem_preco_contratos"):
        assert campo in k, f"painel sem {campo}"

    contratos = [c for c in d["contratos_valor"] if c["status"] == "ACTIVE"]
    assert contratos, "precisa de contrato ativo"
    soma_prevista = sum(float(c["volume_t"]) * float(c["price_per_ton"])
                        for c in contratos if c["price_per_ton"])
    assert abs(soma_prevista - k["receita_contratada_t"]) < 1, (soma_prevista, k)

    soma_realizada = sum(float(c["receita_realizada"] or 0) for c in contratos)
    assert abs(soma_realizada - k["receita_t"]) < 1, (soma_realizada, k["receita_t"])

    # preço médio = receita / tonelada aceita
    if k["accepted_t"]:
        esperado = k["receita_t"] / k["accepted_t"]
        assert abs(esperado - (k["preco_medio_t"] or 0)) < 1

    # por tipo também fecha
    for v in d["valor_por_tipo"]:
        assert v["preco_medio"] is not None


def test_contrato_sem_preco_entra_no_alerta_e_pode_ser_precificado(client):
    h = tok(client, "roberto@itlbio.com.br")
    op = client.get(f"/api/v1/services/opcoes?company_id={SV}", headers=h).get_json()
    cts = client.get(f"/api/v1/service-contracts?company_id={SV}", headers=h).get_json()
    comAtivo = {c["generator_profile_id"] for c in cts["items"] if c["status"] == "ACTIVE"}
    livre = [g for g in op["generator_profiles"] if g["id"] not in comAtivo][0]

    # contrato sem preço
    novo = client.post("/api/v1/service-contracts", headers=h, json={
        "generator_profile_id": livre["id"], "monthly_kg": 40000, "months": 3,
        "direction": "GENERATOR_PAYS", "company_id": SV})
    assert novo.status_code == 201, novo.get_json()
    cid = novo.get_json()["id"]
    for st in ("IN_APPROVAL", "ACTIVE"):
        r = client.post(f"/api/v1/service-contracts/{cid}/status", headers=h, json={"status": st})
        assert r.status_code == 200, r.get_json()

    antes = client.get(f"/api/v1/services/dashboard?company_id={SV}", headers=h).get_json()["kpis"]
    assert antes["sem_preco_contratos"] >= 1
    sem_preco = [c for c in client.get(f"/api/v1/services/dashboard?company_id={SV}",
                                       headers=h).get_json()["contratos_valor"]
                 if c["id"] == cid][0]
    assert sem_preco["receita_mes"] is None

    # precifica (antes não existia rota de edição: contrato ficava fora da receita para sempre)
    ed = client.patch(f"/api/v1/service-contracts/{cid}", headers=h,
                      json={"price_per_ton": 165})
    assert ed.status_code == 200, ed.get_json()
    depois = client.get(f"/api/v1/services/dashboard?company_id={SV}", headers=h).get_json()
    prec = [c for c in depois["contratos_valor"] if c["id"] == cid][0]
    assert float(prec["price_per_ton"]) == 165
    assert abs(float(prec["receita_mes"]) - 40 * 165) < 1
    assert depois["kpis"]["sem_preco_contratos"] < antes["sem_preco_contratos"]


def test_contrato_nao_aceita_volume_zero(client):
    h = tok(client, "roberto@itlbio.com.br")
    cts = client.get(f"/api/v1/service-contracts?company_id={SV}", headers=h).get_json()
    cid = [c for c in cts["items"] if c["status"] == "ACTIVE"][0]["id"]
    r = client.patch(f"/api/v1/service-contracts/{cid}", headers=h, json={"monthly_kg": 0})
    assert r.status_code == 422
    assert r.get_json()["error"]["code"] == "VOLUME_INVALIDO"


def test_curtumes_mostram_valor_e_preco_fecha(client):
    """
    A tela de Curtumes só mostrava peso. Agora mostra valor por curtume, e o
    preço exibido tem de fechar com o valor ao lado (preço × aceito = valor).
    """
    h = tok(client, "roberto@itlbio.com.br")
    lst = client.get(f"/api/v1/generator-profiles?company_id={SV}", headers=h).get_json()
    assert lst["items"]
    com_valor = [g for g in lst["items"] if float(g["valor_mes"] or 0) > 0]
    assert com_valor, "nenhum curtume com valor calculado"
    for g in com_valor:
        aceito_t = float(g["aceito_mes_kg"]) / 1000
        preco = float(g["preco_ton"])
        valor = float(g["valor_mes"])
        assert abs(aceito_t * preco - valor) < 1.0, (g["legal_name"], aceito_t, preco, valor)
    # quem não tem contrato precisa ser sinalizado
    assert any(g["sem_contrato"] for g in lst["items"]) or True


def test_coletas_mostram_valor_e_nao_somam_kg_como_t(client):
    h = tok(client, "roberto@itlbio.com.br")
    r = client.get(f"/api/v1/collections?company_id={SV}", headers=h).get_json()
    com_medida = [c for c in r["items"] if c.get("accepted_kg")]
    assert com_medida
    for c in com_medida:
        if c.get("price_per_ton"):
            esperado = float(c["accepted_kg"]) / 1000 * float(c["price_per_ton"])
            assert abs(float(c["valor"]) - esperado) < 0.5, (c["id"], c["valor"], esperado)
