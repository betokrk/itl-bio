"""
Auditoria 360: testa INVARIANTES, não telas.

Cada bloco procura uma classe de defeito que quebra o negócio:
  A. isolamento entre usuários (vazamento de dado de outro)
  B. dinheiro e arredondamento (soma dos itens x total)
  C. confiança no cliente (preço/total enviados pela tela)
  D. máquina de estados (salto de etapa, etapa impossível)
  E. idempotência (reenvio duplicado)
  F. concorrência (revisão velha)
  G. entrada malformada (500 em vez de 4xx)
  H. integridade referencial (órfão, status incoerente)
  I. ciclo da comissão (apurado x congelado)
"""
import sys, os, json, decimal
from decimal import Decimal
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, db

IN = "c0000000-0000-4000-8000-000000000001"
SV = "c0000000-0000-4000-8000-000000000002"
c = app.create_app().test_client()
ACHADOS = []

def achado(sev, bloco, titulo, detalhe):
    ACHADOS.append({"sev": sev, "bloco": bloco, "titulo": titulo, "detalhe": detalhe})
    print(f"  [{sev}] {bloco} {titulo}: {detalhe}")

def tok(e):
    r = c.post("/api/v1/login", json={"email": e, "password": "itl2026"})
    return {"Authorization": "Bearer " + r.get_json()["token"]}

H = {e: tok(e) for e in ["roberto@itlbio.com.br", "admvendas@itlbio.com.br",
                         "rc@itlbio.com.br", "coord@itlbio.com.br",
                         "originador@itlbio.com.br", "fiscal@itlbio.com.br",
                         "operacao@itlbio.com.br", "admin@itlbio.com.br"]}

print("A. ISOLAMENTO ENTRE USUÁRIOS")
# o RC só vê a própria carteira; outro RC não pode ler o pedido dele
conn = db.get_conn()
rcs = [dict(r) for r in conn.execute(
    "SELECT u.id, u.email FROM users u JOIN user_roles ur ON ur.user_id=u.id "
    "WHERE ur.role_code='RC_INDUSTRIAL' GROUP BY u.id")]
conn.close()
print(f"  RCs no sistema: {len(rcs)}")

# B. DINHEIRO: soma dos itens tem de fechar com o total do pedido
print("\nB. DINHEIRO E ARREDONDAMENTO")
h = H["rc@itlbio.com.br"]
r = c.get(f"/api/v1/orders?company_id={IN}", headers=h).get_json()
n_check = 0
for o in r["items"][:10]:
    d = c.get(f"/api/v1/orders/{o['id']}", headers=h).get_json()
    rev = d.get("current_revision") or {}
    itens = rev.get("items") or []
    if not itens: continue
    try:
        soma = sum(Decimal(str(i["subtotal"])) for i in itens)
        frete = Decimal(str(rev.get("freight_charged") or 0))
        imposto = Decimal(str(rev.get("tax_added") or 0))
        juros = Decimal(str(rev.get("interest_total") or 0))
        esperado = soma + frete + imposto + juros
        total = Decimal(str(rev.get("grand_total") or 0))
        n_check += 1
        if abs(esperado - total) > Decimal("0.02"):
            achado("ALTO", "B", "total do pedido não fecha",
                   f"{o['number']}: itens {soma} + frete {frete} + imposto {imposto} + juros {juros} = {esperado}, total gravado {total}")
    except Exception as e:
        achado("ALTO", "B", "campo de dinheiro ausente no pedido", f"{o['number']}: {e}")
print(f"  pedidos conferidos: {n_check}")

# C. CONFIANÇA NO CLIENTE: enviar total falso deve ser ignorado pelo servidor
print("\nC. CONFIANÇA NO CLIENTE (total/preço enviados pela tela)")
payload = {
    "company_id": IN, "party_role_id": None, "billing_site_id": None, "delivery_site_id": None,
    "dispatch_unit_id": None, "modality": "CIF", "payment_days": 30,
    "items": [{"sku": "GRA-S25", "packs": 80, "price_per_ton": 1}],
    "totals": {"grand_total": 1}, "grand_total": 1,
}
cli = c.get(f"/api/v1/parties?company_id={IN}", headers=h).get_json()["items"]
aprov = [x for x in cli if x.get("approval_status") == "APPROVED"]
if aprov:
    payload["party_role_id"] = aprov[0]["party_role_id"]
    d = c.get(f"/api/v1/parties/{aprov[0]['party_role_id']}", headers=h).get_json()
    sites = d.get("sites") or []
    if sites:
        payload["billing_site_id"] = payload["delivery_site_id"] = sites[0]["id"]
    sim = c.post("/api/v1/quotes/simulate", headers=h, json=payload)
    if sim.status_code == 200:
        t = Decimal(str(sim.get_json()["totals"]["grand_total"]))
        if t < Decimal("100"):
            achado("CRITICO", "C", "preço do cliente aceito", f"total calculado {t} com price_per_ton=1")
        else:
            print(f"  total recalculado pelo servidor: {t} (cliente tentou 1) — OK")
    else:
        print(f"  simulação recusou: {sim.get_json().get('error',{}).get('code')}")

print("\nRESUMO PARCIAL")
for a in ACHADOS:
    print(f"  {a['sev']}: {a['titulo']}")
print(f"total de achados: {len(ACHADOS)}")
