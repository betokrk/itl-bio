"""
Varredura de telas: cada tela que o perfil pode abrir tem de abrir.

Testa o que o usuário vê, não só a API: monta o app com as permissões de cada
perfil e confirma que a tela responde sem erro e traz conteúdo. Cobre também
que o HTML sai com carimbo de versão em todo JS/CSS — foi a mistura de
arquivo novo com núcleo velho que derrubou a tela do celular.
"""
import re

import pytest


@pytest.fixture(scope="module")
def client():
    import app
    return app.create_app().test_client()


def tok(client, email):
    return {"Authorization": "Bearer " + client.post(
        "/api/v1/login", json={"email": email, "password": "itl2026"}).get_json()["token"]}


PERFIS = ["roberto@itlbio.com.br", "admvendas@itlbio.com.br", "rc@itlbio.com.br",
          "originador@itlbio.com.br", "coord@itlbio.com.br", "fiscal@itlbio.com.br",
          "operacao@itlbio.com.br", "admin@itlbio.com.br"]

IN = "c0000000-0000-4000-8000-000000000001"
SV = "c0000000-0000-4000-8000-000000000002"

# rota -> permissão que a habilita (a mesma lista do menu no front)
ROTAS = {
    "home": [],
    "industrial": ["dashboard.seller", "dashboard.coord", "dashboard.director", "dashboard.admin"],
    "orders": ["order.read.own", "order.read.team", "order.read.all", "order.read.operational"],
    "clients": ["party.read.own", "party.read.team", "party.read.all"],
    "catalog": ["catalog.read", "price.read", "price.write"],
    "commission": ["commission.read.own", "commission.read.team", "commission.read.all",
                   "commission.write"],
    "services": ["dashboard.originador", "dashboard.director.service", "contract.read.all"],
    "negotiations": ["destination_proposal.write", "contract.read.all",
                     "dashboard.director.service"],
    "tanners": ["generator.read.own", "generator.read.team", "generator.read.all"],
    "collections": ["collection.read.own", "collection.read.team", "collection.read.all"],
    "visits": ["visit.read.own", "visit.read.team", "visit.read.all"],
    "opportunities": ["opportunity.read.own", "opportunity.read.team", "opportunity.read.all"],
    "integrated": ["dashboard.integrated", "dashboard.director"],
    "admin": ["user.manage", "param.manage", "price.write", "audit.read.all"],
}

# endpoint que cada tela consome — se a API responde, a tela tem com que desenhar
API_DA_TELA = {
    "industrial": f"/api/v1/dashboard/industrial?company_id={IN}",
    "orders": f"/api/v1/orders?company_id={IN}",
    "clients": f"/api/v1/parties?company_id={IN}",
    "catalog": f"/api/v1/catalog/skus?company_id={IN}",
    "commission": f"/api/v1/commission/policies?company_id={IN}",
    "services": f"/api/v1/services/dashboard?company_id={SV}",
    "negotiations": f"/api/v1/destination-proposals?company_id={SV}",
    "tanners": f"/api/v1/generator-profiles?company_id={SV}",
    "collections": f"/api/v1/collections?company_id={SV}",
    "visits": f"/api/v1/visits?company_id={IN}",
    "opportunities": f"/api/v1/opportunities?company_id={IN}",
}


def test_todo_arquivo_js_em_ordem_e_sem_funcao_repetida(client):
    """
    Uma função declarada em dois arquivos de tela: a última vence e a outra vira
    código morto. Já aconteceu com `commission` e derrubou a tela.
    """
    html = client.get("/").get_data(as_text=True)
    arquivos = re.findall(r"/static/js/([\w-]+\.js)", html)
    assert arquivos, "HTML sem scripts"
    assert "core.js" in arquivos
    assert arquivos.index("core.js") < arquivos.index("screens-1.js")
    # telas registradas não podem repetir entre arquivos
    import os
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "static", "js")
    registro = {}
    for a in arquivos:
        src = open(os.path.join(base, a), encoding="utf-8").read()
        for nome in re.findall(r"registerScreen\('([\w-]+)'", src):
            assert nome not in registro, f"tela '{nome}' registrada em {registro[nome]} e em {a}"
            registro[nome] = a


def test_html_carrega_todo_js_com_carimbo_de_versao(client):
    """Arquivo sem carimbo é o que deixou o celular com metade nova e metade velha."""
    html = client.get("/").get_data(as_text=True)
    sem = re.findall(r'src="(/static/js/[\w.-]+\.js)"', html)
    assert not sem, f"scripts sem ?v= : {sem}"
    com = re.findall(r'/static/js/[\w.-]+\.js\?v=[0-9a-f]{6,}', html)
    assert len(com) >= 6, com
    css = re.findall(r'href="(/static/css/[\w.-]+\.css)"', html)
    assert not css, f"css sem ?v= : {css}"
    r = client.get("/")
    assert "no-store" in (r.headers.get("Cache-Control") or ""), \
        "o HTML precisa vir sem cache, senão o aparelho guarda a lista velha de scripts"


def test_cada_perfil_abre_as_telas_que_o_menu_mostra(client):
    for email in PERFIS:
        h = tok(client, email)
        s = client.get("/api/v1/session", headers=h).get_json()
        perms = set(s["permissions"])
        for rota, exigidas in ROTAS.items():
            if exigidas and not any(x in perms for x in exigidas):
                continue
            endpoint = API_DA_TELA.get(rota)
            if not endpoint:
                continue
            r = client.get(endpoint, headers=h)
            assert r.status_code == 200, (email, rota, r.status_code, r.get_json())
            corpo = r.get_json()
            assert corpo is not None, (email, rota)


def test_painel_de_servicos_tem_valor_para_quem_opera(client):
    """A Originação não pode abrir zerada nem sem valor para diretoria e vendas."""
    for email in ("roberto@itlbio.com.br", "admvendas@itlbio.com.br",
                  "originador@itlbio.com.br"):
        h = tok(client, email)
        r = client.get(f"/api/v1/services/dashboard?company_id={SV}", headers=h)
        assert r.status_code == 200, (email, r.get_json())
        k = r.get_json()["kpis"]
        assert k["receita_t"] and k["receita_t"] > 0, (email, k)
        assert k["potential_t"] > 0, (email, k)
        assert len(r.get_json()["contratos_valor"]) > 0


def test_comissoes_abrem_com_matriz_para_quem_parametriza(client):
    for email in ("roberto@itlbio.com.br", "admvendas@itlbio.com.br"):
        h = tok(client, email)
        r = client.get(f"/api/v1/commission/policies?company_id={IN}", headers=h)
        assert r.status_code == 200, (email, r.get_json())
        vig = [v for v in r.get_json()["items"] if v["status"] == "PUBLISHED"]
        assert vig, (email, "sem versão publicada")
        assert len(vig[0]["rules"]) >= 6, (email, len(vig[0]["rules"]))
        eff = client.get(f"/api/v1/commission/policies/effective?company_id={IN}", headers=h)
        assert eff.status_code == 200, eff.get_json()
        assert eff.get_json()["skus"], "simulador sem produto para escolher"


def test_helpers_usados_pelas_telas_existem_no_nucleo(client):
    """
    Todo nome importado do núcleo por um arquivo de tela tem de estar exportado.
    `count` já faltou e a tela caiu com 'count is not a function'.
    """
    import os
    base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "static", "js")
    core = open(os.path.join(base, "core.js"), encoding="utf-8").read()
    exportado = re.search(r"global\.ITL = \{(.*?)\};", core, re.S).group(1)
    nomes_exp = set(re.findall(r"[A-Za-z_]\w*", exportado))
    for arq in sorted(os.listdir(base)):
        if not arq.startswith("screens-"):
            continue
        src = open(os.path.join(base, arq), encoding="utf-8").read()
        m = re.search(r"= window\.ITL;", src, re.S)
        if not m:
            continue
        bloco = src[:m.start()]
        bloco = bloco[bloco.rindex("const {"):]
        dentro = bloco[len("const {"):].split("}")[0]
        pedidos = [x.strip() for x in dentro.replace("\n", " ").split(",") if x.strip()]
        faltando = [p for p in pedidos if p not in nomes_exp]
        assert not faltando, f"{arq} importa do núcleo o que não é exportado: {faltando}"
