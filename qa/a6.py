"""K. Coerência entre BIs: a mesma grandeza tem de fechar entre telas."""
import sys, os
from decimal import Decimal
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, db
IN="c0000000-0000-4000-8000-000000000001"; SV="c0000000-0000-4000-8000-000000000002"
c=app.create_app().test_client()
h={"Authorization":"Bearer "+c.post("/api/v1/login",json={"email":"roberto@itlbio.com.br","password":"itl2026"}).get_json()["token"]}
def g(u): 
    r=c.get(u,headers=h)
    return r.get_json() if r.status_code==200 else None

ind=g(f"/api/v1/dashboard/industrial?company_id={IN}")
svc=g(f"/api/v1/services/dashboard?company_id={SV}")
bal=g(f"/api/v1/dashboard/integrated?company_id={IN}")
rep=g(f"/api/v1/reports/summary?company_id={IN}")

print("K1. RECEITA INDUSTRIAL: painel x banco")
conn=db.get_conn()
banco=conn.execute("SELECT coalesce(SUM(CAST(r.grand_total AS REAL)),0) v, COUNT(*) n FROM sales_orders so "
  "JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
  "WHERE so.company_id=? AND so.status IN ('APPROVED','INVOICED','DELIVERED','COMPLETED')",(IN,)).fetchone()
print(f"  painel: receita={ind['kpis']['revenue']} pedidos={ind['kpis']['orders']}")
print(f"  banco : receita={round(banco['v'],2)} pedidos={banco['n']}")
dif = abs(Decimal(str(ind['kpis']['revenue'])) - Decimal(str(round(banco['v'],2))))
print(f"  {'OK' if dif < Decimal('1') else 'DIVERGENCIA'} (dif {dif})")

print("\nK2. VOLUME: painel x banco")
vol=conn.execute("SELECT coalesce(SUM(CAST(r.total_kg AS REAL)),0) v FROM sales_orders so "
  "JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
  "WHERE so.company_id=? AND so.status IN ('APPROVED','INVOICED','DELIVERED','COMPLETED')",(IN,)).fetchone()['v']
print(f"  painel kg={ind['kpis']['kg']} | banco kg={round(vol,3)}")

print("\nK3. RESUMO x PAINEL")
print(f"  reports.summary = {str(rep)[:300] if rep else 'erro'}")

print("\nK4. BALANÇO INTEGRADO x ORIGINAÇÃO")
print(f"  balanço keys: {list(bal.keys())[:10] if bal else 'erro'}")
print(f"  balanço: {str(bal)[:300] if bal else ''}")

print("\nK5. ORIGINAÇÃO: aceito x recebido x contratado")
k=svc['kpis']
print(f"  potencial {k['potential_t']} t | contratado {k['contracted_t']} | programado {k['scheduled_t']} "
      f"| recebido {k['received_t']} | aceito {k['accepted_t']}")
if k['accepted_t'] > k['received_t'] + 0.05:
    print("  [ALTO] aceito maior que recebido")
else: print("  OK aceito <= recebido")

print("\nK6. COMISSÃO: previsão + apurada x soma do pedal")
st=g("/api/v1/commission/statement")
print(f"  extrato: {st['by_state'] if st else 'erro'}")
print(f"  painel comissão: previsão={ind['kpis']['commission_forecast']} apurada={ind['kpis']['commission_accrued']}")
prev = (st['by_state'].get('ESTIMATED',0) + st['by_state'].get('ELIGIBLE',0)) if st else 0
ap = (st['by_state'].get('ACCRUED',0) + st['by_state'].get('PAID',0)) if st else 0
print(f"  extrato soma: previsão={round(prev,2)} apurada={round(ap,2)}")
d1 = abs(Decimal(str(ind['kpis']['commission_forecast'])) - Decimal(str(round(prev,2))))
d2 = abs(Decimal(str(ind['kpis']['commission_accrued'])) - Decimal(str(round(ap,2))))
print(f"  {'OK' if d1 < Decimal('1') else 'DIVERGENCIA previsão '+str(d1)} | "
      f"{'OK' if d2 < Decimal('1') else 'DIVERGENCIA apurada '+str(d2)}")
conn.close()
