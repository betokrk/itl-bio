"""L. dados órfãos/mortos; M. permissões; N. performance."""
import sys, os, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, db
IN="c0000000-0000-4000-8000-000000000001"; SV="c0000000-0000-4000-8000-000000000002"
a=app.create_app()   # boot aplica as correções idempotentes
c=a.test_client()
conn=db.get_conn()

print("L. DADOS ÓRFÃOS E INCOERENTES")
checks=[
 ("site de party inexistente","SELECT COUNT(*) c FROM sites s WHERE NOT EXISTS(SELECT 1 FROM parties p WHERE p.id=s.party_id)"),
 ("party_role sem party","SELECT COUNT(*) c FROM party_roles pr WHERE NOT EXISTS(SELECT 1 FROM parties p WHERE p.id=pr.party_id)"),
 ("usuário sem papel","SELECT COUNT(*) c FROM users u WHERE NOT EXISTS(SELECT 1 FROM user_roles r WHERE r.user_id=u.id)"),
 ("perfil sem site","SELECT COUNT(*) c FROM generator_profiles WHERE site_id IS NULL"),
 ("coleta sem contrato","SELECT COUNT(*) c FROM collections co WHERE NOT EXISTS(SELECT 1 FROM service_contracts s WHERE s.id=co.contract_id)"),
 ("accrual sem pedido","SELECT COUNT(*) c FROM commission_accruals ca WHERE NOT EXISTS(SELECT 1 FROM sales_orders o WHERE o.id=ca.order_id)"),
 ("contrato ativo sem previsão","SELECT COUNT(*) c FROM service_contracts sc WHERE sc.status='ACTIVE' AND NOT EXISTS(SELECT 1 FROM contract_forecasts cf WHERE cf.contract_id=sc.id)"),
 # previsão de mês passado é histórico legítimo (o painel filtra pelo mês): não é defeito
 ("contrato ACTIVE vencido","SELECT COUNT(*) c FROM service_contracts WHERE status='ACTIVE' AND ends_on IS NOT NULL AND ends_on < date('now')"),
 ("pedido faturado sem nota","SELECT COUNT(*) c FROM sales_orders WHERE status='INVOICED' AND (invoice_number IS NULL OR invoice_number='')"),
 ("auditoria sem ator","SELECT COUNT(*) c FROM audit_logs WHERE actor_user_id IS NULL"),
 ("política de comissão sem regra","SELECT COUNT(*) c FROM commission_policies cp WHERE cp.status='PUBLISHED' AND NOT EXISTS(SELECT 1 FROM commission_rules r WHERE r.commission_policy_id=cp.id AND r.active=1)"),
 ("duas políticas publicadas","SELECT COUNT(*) c FROM (SELECT company_id FROM commission_policies WHERE status='PUBLISHED' GROUP BY company_id HAVING COUNT(*)>1)"),
 ("SKU vendável sem peso","SELECT COUNT(*) c FROM skus WHERE active=1 AND (kg_per_pack IS NULL OR kg_per_pack='')"),
 ("tabela de preço publicada sem item","SELECT COUNT(*) c FROM price_tables pt WHERE pt.status='PUBLISHED' AND NOT EXISTS(SELECT 1 FROM price_rules pr WHERE pr.price_table_id=pt.id)"),
]
tot=0
for nome,sql in checks:
    n=conn.execute(sql).fetchone()["c"]
    tot+=n
    print(f"  {nome:38} {'OK' if n==0 else f'ACHADO {n}'}")

print("\nM. PERMISSÕES: quem vê o que")
h={"Authorization":"Bearer "+c.post('/api/v1/login',json={'email':'roberto@itlbio.com.br','password':'itl2026'}).get_json()['token']}
s=c.get('/api/v1/session',headers=h).get_json()
print(f"  diretoria: {len(s['permissions'])} permissões, {len(s['roles'])} papéis")
# rota administrativa com perfil comum
hc={"Authorization":"Bearer "+c.post('/api/v1/login',json={'email':'rc@itlbio.com.br','password':'itl2026'}).get_json()['token']}
for url in ['/api/v1/admin/users','/api/v1/admin/audit','/api/v1/admin/parametros','/api/v1/commission/policies']:
    r=c.get(url,headers=hc)
    print(f"  RC -> {url:38} {r.status_code}")

print("\nN. PERFORMANCE (tempo de resposta)")
for url in [f"/api/v1/dashboard/industrial?company_id={IN}", f"/api/v1/services/dashboard?company_id={SV}",
            f"/api/v1/orders?company_id={IN}", f"/api/v1/parties?company_id={IN}",
            "/api/v1/commission/policies?company_id="+IN]:
    t0=time.time(); r=c.get(url,headers=h); dt=(time.time()-t0)*1000
    marca = "LENTO" if dt>800 else ""
    print(f"  {dt:7.1f}ms {r.status_code} {url.split('?')[0]} {marca}")
conn.close()
print(f"\ntotal de achados de dados: {tot}")
