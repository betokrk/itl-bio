"""Varredura de entradas malformadas em TODAS as rotas POST/PATCH: 500 é falha."""
import sys, os, json, uuid
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
IN="c0000000-0000-4000-8000-000000000001"; SV="c0000000-0000-4000-8000-000000000002"
c=app.create_app().test_client()
def tok(e): return {"Authorization":"Bearer "+c.post("/api/v1/login",json={"email":e,"password":"itl2026"}).get_json()["token"]}
H={"adm":tok("admvendas@itlbio.com.br"),"rc":tok("rc@itlbio.com.br"),
   "ori":tok("originador@itlbio.com.br"),"dir":tok("roberto@itlbio.com.br")}
cli=c.get(f"/api/v1/parties?company_id={IN}",headers=H["rc"]).get_json()["items"]
aprov=[x for x in cli if x.get("approval_status")=="APPROVED"][0]
det=c.get(f"/api/v1/parties/{aprov['party_role_id']}",headers=H["rc"]).get_json()
site=(det.get("sites") or [{}])[0].get("id")
ped=c.get(f"/api/v1/orders?company_id={IN}",headers=H["rc"]).get_json()["items"]
oid=ped[0]["id"]
prof=c.get(f"/api/v1/generator-profiles?company_id={SV}",headers=H["ori"]).get_json()["items"]
gid=prof[0]["id"]
ct=c.get(f"/api/v1/service-contracts?company_id={SV}",headers=H["ori"]).get_json()["items"]
cid=ct[0]["id"]
pol=c.get(f"/api/v1/commission/policies?company_id={IN}",headers=H["adm"]).get_json()["items"]
pid=pol[0]["id"]

# (metodo, url, corpo, token) com corpo adversário
casos = [
 ("POST","/api/v1/quotes/simulate",{"payment_days":"abc","items":[]}, "rc"),
 ("POST","/api/v1/quotes/simulate",{"items":"nao-e-lista","company_id":IN}, "rc"),
 ("POST","/api/v1/quotes/simulate",{"items":[{"sku":"GRA-S25","packs":1e309}],"payment_days":1}, "rc"),
 ("POST","/api/v1/quotes/simulate",{"items":[{"sku":"GRA-S25","packages":None}],"payment_days":None}, "rc"),
 ("POST",f"/api/v1/orders/{oid}/revisions",{"expected_revision":"abc"}, "rc"),
 ("POST",f"/api/v1/orders/{oid}/invoice",{"invoice_number":123}, "adm"),
 ("POST",f"/api/v1/orders/{oid}/credit-check",{}, "adm"),
 ("POST","/api/v1/parties",{"legal_name":None,"role_type":"PRODUCER","company_id":IN}, "rc"),
 ("POST","/api/v1/parties",{"legal_name":"X","kind":"INVALIDO","role_type":"PRODUCER","company_id":IN}, "rc"),
 ("POST","/api/v1/generator-profiles",{"potential_kg_month":"abc","party_role_id":gid}, "ori"),
 ("POST","/api/v1/generator-profiles",{"potential_kg_month":-5,"party_role_id":gid}, "ori"),
 ("POST","/api/v1/service-contracts",{"monthly_kg":"abc","generator_profile_id":gid}, "ori"),
 ("POST","/api/v1/service-contracts",{"monthly_kg":-100,"generator_profile_id":gid}, "ori"),
 ("POST",f"/api/v1/service-contracts/{cid}/status",{"status":None}, "ori"),
 ("POST","/api/v1/collections",{"contract_id":cid,"scheduled_kg":"abc"}, "ori"),
 ("POST","/api/v1/destination-proposals",{"generator_profile_id":gid,"predicted_kg_month":"abc","pricing_direction":"GENERATOR_PAYS"}, "ori"),
 ("POST",f"/api/v1/commission/policies/{pid}/rules",{"rate_pct":"abc"}, "adm"),
 ("POST",f"/api/v1/commission/policies/{pid}/rules",{"rate_pct":-5}, "adm"),
 ("POST",f"/api/v1/commission/policies/{pid}/rules",{"rate_pct":500}, "adm"),
 ("POST",f"/api/v1/commission/simulate",{"sku":"GRA-S25","kg":"abc"}, "adm"),
 ("POST","/api/v1/commission/policies",{"base":"INVALIDO"}, "adm"),
 ("PATCH",f"/api/v1/service-contracts/{cid}",{"price_per_ton":"abc"}, "ori"),
 ("PATCH",f"/api/v1/service-contracts/{cid}",{"monthly_kg":-1}, "ori"),
 ("POST","/api/v1/visits",{"party_role_id":aprov["party_role_id"],"kind":None}, "rc"),
 ("POST","/api/v1/opportunities",{"stage":"INVALIDO","amount":"abc"}, "rc"),
 ("POST","/api/v1/targets",{"metric":"X","period":"20XX","value":"abc"}, "dir"),
 ("POST","/api/v1/orders",{"items":[{"sku":"GRA-S25","packs":"1e999"}],"payment_days":"abc"}, "rc"),
]
print("ENTRADA MALFORMADA POR ROTA (500 = falha)")
falhas=0
for m,url,corpo,tk in casos:
    f = c.post if m=="POST" else c.patch
    if m=="POST": r=f(url,headers=H[tk],json=corpo)
    else: r=f(url,headers=H[tk],json=corpo)
    if r.status_code>=500:
        falhas+=1
        print(f"  500 {m} {url:52} {json.dumps(corpo)[:60]}")
print(f"falhas 500: {falhas}/{len(casos)}")
