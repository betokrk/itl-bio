"""Para cada perfil: quais telas o menu mostra e se a API por trás responde."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
c = app.create_app().test_client()
IN = "c0000000-0000-4000-8000-000000000001"
SV = "c0000000-0000-4000-8000-000000000002"
ROTAS = {
 "services": (["dashboard.originador","dashboard.director.service","contract.read.all"],
              f"/api/v1/services/dashboard?company_id={SV}"),
 "negotiations": (["destination_proposal.write","contract.read.all","dashboard.director.service"],
              f"/api/v1/destination-proposals?company_id={SV}"),
 "tanners": (["generator.read.own","generator.read.team","generator.read.all"],
              f"/api/v1/generator-profiles?company_id={SV}"),
 "collections": (["collection.read.own","collection.read.team","collection.read.all"],
              f"/api/v1/collections?company_id={SV}"),
 "commission": (["commission.read.own","commission.read.team","commission.read.all","commission.write"],
              f"/api/v1/commission/policies?company_id={IN}"),
 "commission_efetiva": (["commission.read.own","commission.read.team","commission.read.all","commission.write"],
              f"/api/v1/commission/policies/effective?company_id={IN}"),
 "clients": (["party.read.own","party.read.team","party.read.all"], f"/api/v1/parties?company_id={IN}"),
 "orders": (["order.read.own","order.read.team","order.read.all","order.read.operational"],
              f"/api/v1/orders?company_id={IN}"),
}
perfis = ["roberto@itlbio.com.br","admvendas@itlbio.com.br","rc@itlbio.com.br",
          "originador@itlbio.com.br","coord@itlbio.com.br","fiscal@itlbio.com.br",
          "operacao@itlbio.com.br","admin@itlbio.com.br"]
for e in perfis:
    t = c.post("/api/v1/login", json={"email": e, "password": "itl2026"}).get_json()["token"]
    h = {"Authorization": "Bearer " + t}
    s = c.get("/api/v1/session", headers=h).get_json()
    p = set(s["permissions"])
    linhas = []
    for rota, (perm, url) in ROTAS.items():
        if not any(x in p for x in perm):
            continue
        r = c.get(url, headers=h)
        linhas.append(f"{rota}={r.status_code}")
    print(f"{e:30} {' '.join(linhas)}")
