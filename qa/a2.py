import sys, os, json
from decimal import Decimal
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
IN="c0000000-0000-4000-8000-000000000001"
c=app.create_app().test_client()
h={"Authorization":"Bearer "+c.post("/api/v1/login",json={"email":"rc@itlbio.com.br","password":"itl2026"}).get_json()["token"]}
cli=c.get(f"/api/v1/parties?company_id={IN}",headers=h).get_json()["items"]
aprov=[x for x in cli if x.get("approval_status")=="APPROVED"][0]
d=c.get(f"/api/v1/parties/{aprov['party_role_id']}",headers=h).get_json()
site=(d.get("sites") or [{}])[0].get("id")
base={"company_id":IN,"party_role_id":aprov["party_role_id"],"billing_site_id":site,
      "delivery_site_id":site,"modality":"CIF","payment_days":30}

for preco in [None, 1, 500, 1800, 5000]:
    p=dict(base); it={"sku":"GRA-S25","packs":80}
    if preco is not None: it["price_per_ton"]=preco
    p["items"]=[it]
    r=c.post("/api/v1/quotes/simulate",headers=h,json=p)
    if r.status_code!=200:
        print(f"preco={preco}: recusado {r.get_json()['error']['code']}"); continue
    j=r.get_json()
    print(f"preco={preco}: total={j['totals']['grand_total']} desc={j['items'][0]['discount_pct']}% "
          f"bloqueios={j.get('blocking_gates')} status={j.get('status')} "
          f"excecoes={[x.get('code') for x in (j.get('authority') or {}).get('reasons',[])]}")
