"""D-J: máquina de estados, idempotência, concorrência, entrada malformada, integridade."""
import sys, os, json, uuid
from decimal import Decimal
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, db
IN="c0000000-0000-4000-8000-000000000001"; SV="c0000000-0000-4000-8000-000000000002"
c=app.create_app().test_client()
def tok(e): return {"Authorization":"Bearer "+c.post("/api/v1/login",json={"email":e,"password":"itl2026"}).get_json()["token"]}
hrc=tok("rc@itlbio.com.br"); hadm=tok("admvendas@itlbio.com.br"); hori=tok("originador@itlbio.com.br")

print("D. MÁQUINA DE ESTADOS")
cli=c.get(f"/api/v1/parties?company_id={IN}",headers=hrc).get_json()["items"]
aprov=[x for x in cli if x.get("approval_status")=="APPROVED"][0]
d=c.get(f"/api/v1/parties/{aprov['party_role_id']}",headers=hrc).get_json()
site=(d.get("sites") or [{}])[0].get("id")
base={"company_id":IN,"party_role_id":aprov["party_role_id"],"billing_site_id":site,
      "delivery_site_id":site,"modality":"FOB","payment_days":30,
      "items":[{"sku":"GRA-S25","packs":100}]}
o=c.post("/api/v1/orders",headers=hrc,json={**base,"client_order_uuid":str(uuid.uuid4())})
if o.status_code!=201: print("  criar pedido falhou:",o.get_json()); raise SystemExit
oid=o.get_json()["order_id"]
print("  pedido criado:",o.get_json().get("number"),"status:",o.get_json().get("status"))
# faturar um pedido em rascunho deve ser recusado
r=c.post(f"/api/v1/orders/{oid}/invoice",headers=hadm,json={"invoice_number":"X1"})
print(f"  faturar rascunho: {r.status_code} {r.get_json().get('error',{}).get('code')}")
if r.status_code==200: print("  [CRITICO] D faturou pedido não aprovado!")
# aprovar sem submeter? liberar sem decisão
r=c.post(f"/api/v1/orders/{oid}/release",headers=hadm,json={})
print(f"  liberar sem submeter: {r.status_code} {r.get_json().get('error',{}).get('code') if r.status_code!=200 else 'LIBEROU!'}")

print("\nE. IDEMPOTÊNCIA")
u=str(uuid.uuid4())
a=c.post("/api/v1/orders",headers=hrc,json={**base,"client_order_uuid":u})
b=c.post("/api/v1/orders",headers=hrc,json={**base,"client_order_uuid":u})
print(f"  mesmo uuid 2x: {a.status_code} e {b.status_code} | mesmo id: {a.get_json().get('order_id')==b.get_json().get('order_id')}")

print("\nF. CONCORRÊNCIA (revisão velha)")
if a.status_code==201:
    oid2=a.get_json()["order_id"]
    r1=c.post(f"/api/v1/orders/{oid2}/revisions",headers=hrc,json={"expected_revision":1})
    r2=c.post(f"/api/v1/orders/{oid2}/revisions",headers=hrc,json={"expected_revision":1})
    print(f"  duas revisões com a mesma base: {r1.status_code} e {r2.status_code} (2o deve ser 409)")

print("\nG. ENTRADA MALFORMADA (500 é falha)")
casos = [
    ("sku inexistente", {**base,"client_order_uuid":str(uuid.uuid4()),"items":[{"sku":"NAO-EXISTE","packs":1}]}),
    ("packs negativo", {**base,"client_order_uuid":str(uuid.uuid4()),"items":[{"sku":"GRA-S25","packs":-5}]}),
    ("packs texto", {**base,"client_order_uuid":str(uuid.uuid4()),"items":[{"sku":"GRA-S25","packs":"abc"}]}),
    ("sem itens", {**base,"client_order_uuid":str(uuid.uuid4()),"items":[]}),
    ("payment_days texto", {**base,"client_order_uuid":str(uuid.uuid4()),"payment_days":"abc"}),
    ("preco negativo", {**base,"client_order_uuid":str(uuid.uuid4()),"items":[{"sku":"GRA-S25","packs":10,"price_per_ton":-50}]}),
]
for nome,payload in casos:
    r=c.post("/api/v1/quotes/simulate",headers=hrc,json=payload)
    marca = "500 FALHA" if r.status_code>=500 else ("ok" if 400<=r.status_code<500 else "ACEITOU")
    print(f"  {nome:22} {r.status_code:4} {marca}")

print("\nH. INTEGRIDADE REFERENCIAL")
conn=db.get_conn()
q=[
 ("contrato ativo sem preço", "SELECT COUNT(*) c FROM service_contracts WHERE status='ACTIVE' AND (price_per_ton IS NULL OR price_per_ton='')"),
 ("coleta de contrato cancelado", "SELECT COUNT(*) c FROM collections co JOIN service_contracts sc ON sc.id=co.contract_id WHERE sc.status='CANCELED'"),
 ("aceito > recebido", "SELECT COUNT(*) c FROM receipt_measurements WHERE CAST(accepted_kg AS REAL) > CAST(net_kg AS REAL) + 0.01"),
 ("pedido aprovado com gate pendente", "SELECT COUNT(*) c FROM sales_orders so WHERE so.status='APPROVED' AND EXISTS (SELECT 1 FROM order_gates g JOIN order_revisions r ON r.id=g.order_revision_id WHERE r.order_id=so.id AND g.state='PENDING' AND g.type IN ('CREDIT','CUSTOMER','FISCAL'))"),
 ("comissão de pedido cancelado", "SELECT COUNT(*) c FROM commission_accruals ca JOIN sales_orders so ON so.id=ca.order_id WHERE so.status='CANCELED' AND ca.state IN ('ACCRUED','PAID')"),
 ("data fim antes do início", "SELECT COUNT(*) c FROM service_contracts WHERE ends_on IS NOT NULL AND starts_on IS NOT NULL AND ends_on < starts_on"),
 ("contratos ativos duplicados (unidade+tipo)", "SELECT COUNT(*) c FROM (SELECT generator_profile_id, residue_type_id, COUNT(*) n FROM service_contracts WHERE status='ACTIVE' GROUP BY 1,2 HAVING n>1)"),
 ("cliente aprovado sem endereço", "SELECT COUNT(*) c FROM party_roles pr WHERE pr.role_type='PRODUCER' AND EXISTS(SELECT 1 FROM customer_approvals ca WHERE ca.party_role_id=pr.id AND ca.status='APPROVED') AND NOT EXISTS(SELECT 1 FROM sites s WHERE s.party_id=pr.party_id AND s.active=1)"),
]
for nome,sql in q:
    n=conn.execute(sql).fetchone()["c"]
    marca="OK" if n==0 else f"ACHADO {n}"
    print(f"  {nome:44} {marca}")
conn.close()
