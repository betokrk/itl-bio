"""A. isolamento entre usuários; I. sessão/token; J. frete."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, db
IN="c0000000-0000-4000-8000-000000000001"; SV="c0000000-0000-4000-8000-000000000002"
c=app.create_app().test_client()
def tok(e): return {"Authorization":"Bearer "+c.post("/api/v1/login",json={"email":e,"password":"itl2026"}).get_json()["token"]}

print("I. SESSÃO E TOKEN")
casos=[("sem token",{}, "/api/v1/session"),("token falso",{"Authorization":"Bearer abc.def.ghi"},"/api/v1/session"),
       ("token vazio",{"Authorization":"Bearer "},"/api/v1/session")]
for nome,h,url in casos:
    r=c.get(url,headers=h); print(f"  {nome:14} {r.status_code} {r.get_json().get('error',{}).get('code')}")
# token de um usuário não pode agir como outro
h_rc=tok("rc@itlbio.com.br")
r=c.post("/api/v1/parties",headers=h_rc,json={"legal_name":"X","role_type":"PRODUCER","company_id":SV})
print(f"  RC criando cadastro em Serviços: {r.status_code} (deve ser 403/422)")

print("\nA. ISOLAMENTO (dado de um usuário visto por outro)")
# originador só vê os próprios curtumes; diretoria vê todos
ho=tok("originador@itlbio.com.br"); hd=tok("roberto@itlbio.com.br")
a=c.get(f"/api/v1/generator-profiles?company_id={SV}",headers=ho).get_json()["items"]
b=c.get(f"/api/v1/generator-profiles?company_id={SV}",headers=hd).get_json()["items"]
print(f"  originador vê {len(a)} perfis | diretoria vê {len(b)}")
escopo_o=c.get("/api/v1/session",headers=ho).get_json().get("scope")
escopo_d=c.get("/api/v1/session",headers=hd).get_json().get("scope")
print(f"  escopo originador={escopo_o} diretoria={escopo_d}")
# pedido de um RC: outro perfil sem permissão não lê
r=c.get(f"/api/v1/orders?company_id={SV}",headers=ho)
print(f"  originador lendo pedidos industriais: {r.status_code} (esperado 403)")
# um cliente de outra empresa não pode ser usado para vender
cli_sv=c.get(f"/api/v1/parties?company_id={SV}",headers=hd).get_json()["items"]
if cli_sv:
    r=c.post("/api/v1/quotes/simulate",headers=hd,json={
        "company_id":IN,"party_role_id":cli_sv[0]["party_role_id"],
        "items":[{"sku":"GRA-S25","packs":1}],"payment_days":30})
    print(f"  cliente de Serviços usado em pedido Industrial: {r.status_code} {r.get_json().get('error',{}).get('code','')}")

print("\nJ. FRETE")
# frete deve recusar destino sem coordenada e não inventar distância
cli=c.get(f"/api/v1/parties?company_id={IN}",headers=hd).get_json()["items"]
aprov=[x for x in cli if x.get("approval_status")=="APPROVED"][0]
d=c.get(f"/api/v1/parties/{aprov['party_role_id']}",headers=hd).get_json()
site=(d.get("sites") or [{}])[0]
print(f"  site do cliente tem coordenada? lat={site.get('lat')} lng={site.get('lng')}")
r=c.post("/api/v1/quotes/simulate",headers=hd,json={
    "company_id":IN,"party_role_id":aprov["party_role_id"],
    "billing_site_id":site.get("id"),"delivery_site_id":site.get("id"),
    "modality":"CIF","items":[{"sku":"GRA-S25","packs":80}],"payment_days":30})
j=r.get_json()
print(f"  simulação CIF: status={r.status_code} frete={j.get('freight',{}).get('status')} "
      f"valor={j.get('freight',{}).get('charged')} bloqueios={j.get('blocking_gates')}")
