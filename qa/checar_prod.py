"""Diagnóstico do que roda em produção: versão do SQLite, JSON1, e o payload do evento."""
import subprocess, json, os
B="https://web-production-374476e8.up.railway.app"
import urllib.request
def req(url, data=None, hdr=None):
    r=urllib.request.Request(url, data=data, headers=hdr or {})
    return urllib.request.urlopen(r, timeout=30).read().decode()
login=json.loads(req(B+"/api/v1/login", json.dumps({"email":"roberto@itlbio.com.br","password":"itl2026"}).encode(),
    {"Content-Type":"application/json"}))
H={"Authorization":"Bearer "+login["token"]}
IN="c0000000-0000-4000-8000-000000000001"
orders=json.loads(req(f"{B}/api/v1/orders?company_id={IN}", hdr=H))
fat=[o for o in orders["items"] if o["status"]=="INVOICED"]
print("faturados:",[(o["number"], o.get("invoice_number")) for o in fat])
for o in fat:
    tl=json.loads(req(f"{B}/api/v1/orders/{o['id']}/timeline", hdr=H))
    for e in tl.get("items",[]):
        if e.get("type")=="INVOICED":
            print(" evento:", json.dumps(e.get("payload"))[:200])
