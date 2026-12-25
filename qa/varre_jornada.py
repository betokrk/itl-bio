"""Varredura da jornada: cada tela, cada BI, cada fila de aprovação.
Mede o que está zerado e por quê (não só o status HTTP)."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app

IN = "c0000000-0000-4000-8000-000000000001"
SV = "c0000000-0000-4000-8000-000000000002"
c = app.create_app().test_client()

def tok(email):
    return {"Authorization": "Bearer " + c.post("/api/v1/login",
            json={"email": email, "password": "itl2026"}).get_json()["token"]}

def g(url, h):
    r = c.get(url, headers=h)
    try: j = r.get_json()
    except Exception: j = None
    return r.status_code, j

ROTAS_JORNADA = [
    ("Painel",              "home",           lambda h: g(f"/api/v1/dashboard/industrial?company_id={IN}", h)),
    ("Comercial industrial","industrial",     lambda h: g(f"/api/v1/dashboard/industrial?company_id={IN}", h)),
    ("Fila de aprovação",   "approvals",      lambda h: g(f"/api/v1/approvals/queue?company_id={IN}", h)),
    ("Pedidos (lista)",     "orders",         lambda h: g(f"/api/v1/orders?company_id={IN}", h)),
    ("Novo pedido: catálogo","order",         lambda h: g(f"/api/v1/catalog/skus?company_id={IN}", h)),
    ("Novo pedido: clientes","order",         lambda h: g(f"/api/v1/parties?company_id={IN}", h)),
    ("Clientes",            "clients",        lambda h: g(f"/api/v1/parties?company_id={IN}", h)),
    ("Catálogo/preços",     "catalog",        lambda h: g(f"/api/v1/price-tables?company_id={IN}", h)),
    ("Comissões: tabela",   "commission",     lambda h: g(f"/api/v1/commission/policies/effective?company_id={IN}", h)),
    ("Comissões: extrato",  "commission",     lambda h: g(f"/api/v1/commission/statement", h)),
    ("Originação",          "services",       lambda h: g(f"/api/v1/services/dashboard?company_id={SV}", h)),
    ("Negociações",         "negotiations",   lambda h: g(f"/api/v1/destination-proposals?company_id={SV}", h)),
    ("Curtumes",            "tanners",        lambda h: g(f"/api/v1/generator-profiles?company_id={SV}", h)),
    ("Coletas",             "collections",    lambda h: g(f"/api/v1/collections?company_id={SV}", h)),
    ("Visitas",             "visits",         lambda h: g(f"/api/v1/visits?company_id={IN}", h)),
    ("Agenda",              "visits",         lambda h: g(f"/api/v1/agenda?company_id={IN}", h)),
    ("Pipeline",            "opportunities",  lambda h: g(f"/api/v1/opportunities?company_id={IN}", h)),
    ("Aprovações",          "approvals",      lambda h: g(f"/api/v1/customer-approvals?company_id={IN}", h)),
    ("Balanço integrado",   "integrated",     lambda h: g(f"/api/v1/dashboard/integrated?company_id={IN}", h)),
    ("Relatórios",          "integrated",     lambda h: g(f"/api/v1/reports/summary?company_id={IN}", h)),
    ("Admin: pendências",   "admin",          lambda h: g("/api/v1/admin/pendencias", h)),
    ("Admin: usuários",     "admin",          lambda h: g("/api/v1/admin/users", h)),
    ("Admin: auditoria",    "admin",          lambda h: g("/api/v1/admin/audit?limit=5", h)),
    ("Sincronização",       "sync",           lambda h: g("/api/v1/sync/bootstrap", h)),
]

def resumo(j):
    """Quantos registros vieram e os números que importam."""
    if j is None: return "sem JSON"
    if isinstance(j, dict):
        itens = j.get("items")
        if itens is not None:
            return f"{len(itens)} registro(s)"
        k = j.get("kpis")
        if k:
            zeros = [x for x, v in k.items() if v in (0, 0.0, None)]
            return f"{len(k)} KPIs, {len(zeros)} zerados: {zeros[:4]}"
        if "by_state" in j:
            return f"extrato {j.get('by_state')}"
        return f"{len(j)} campo(s)"
    return "lista"

perfis = [("Diretoria", "roberto@itlbio.com.br"),
          ("Adm. Vendas", "admvendas@itlbio.com.br"),
          ("RC", "rc@itlbio.com.br"),
          ("Originador", "originador@itlbio.com.br")]

for nome, email in perfis:
    h = tok(email)
    print(f"\n=== {nome} ({email}) ===")
    for rotulo, tela, fn in ROTAS_JORNADA:
        st, j = fn(h)
        marca = "OK " if st == 200 else f"{st} "
        extra = resumo(j)
        if st == 200 and j is not None:
            if isinstance(j, dict) and j.get("items") is not None and len(j["items"]) == 0:
                marca = "VAZIO "
            elif isinstance(j, dict) and j.get("kpis"):
                zeros = sum(1 for v in j["kpis"].values() if v in (0, 0.0, None))
                if zeros == len(j["kpis"]):
                    marca = "ZERADO "
        erro = ""
        if st != 200 and j and isinstance(j, dict) and j.get("error"):
            erro = " " + str(j["error"].get("code"))
        print(f"  {marca:7} {rotulo:24} {extra}{erro}")
