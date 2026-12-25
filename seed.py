"""
ITL Bio — seed do AMBIENTE DE DEMONSTRAÇÃO.

Todos os números aqui são SINTÉTICOS e ficam marcados (is_demo) e rotulados na
interface. Em ITL_AMBIENTE=PROD este seed se recusa a rodar: produção começa
vazia e só recebe parâmetros homologados pela ITL.
"""
from __future__ import annotations

import os
import sys
from datetime import date, timedelta
from decimal import Decimal

from auth import hash_password
from db import get_conn, init_db, new_id, set_parametro, utcnow

DEMO_PASSWORD = "itl2026"

INDUSTRIAL = "c0000000-0000-4000-8000-000000000001"
SERVICE = "c0000000-0000-4000-8000-000000000002"


def demo_allowed() -> bool:
    return os.environ.get("ITL_AMBIENTE", "DEMO").upper() != "PROD"


def _unit(conn, company, name, kind, city, state, lat=None, lng=None, profile="CARRETA"):
    uid = new_id()
    conn.execute(
        "INSERT INTO business_units(id,company_id,name,kind,address_line,city,state,zip,lat,lng,"
        "vehicle_profile,effective_from,active,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
        (uid, company, name, kind, f"Rod. BR-116, km 0 — {city}/{state}", city, state, "00000-000",
         str(lat) if lat else None, str(lng) if lng else None, profile,
         date.today().isoformat(), utcnow(), utcnow()))
    return uid


def _user(conn, email, name, password=DEMO_PASSWORD, mfa=False):
    uid = new_id()
    conn.execute(
        "INSERT INTO users(id,email,name,password_hash,mfa_required,active,created_at,updated_at) "
        "VALUES(?,?,?,?,?,1,?,?)",
        (uid, email, name, hash_password(password), 1 if mfa else 0, utcnow(), utcnow()))
    return uid


def _role(conn, user, code, company=None, unit=None, team=None):
    conn.execute(
        "INSERT INTO user_roles(id,user_id,role_code,company_id,business_unit_id,team_id,active,created_at) "
        "VALUES(?,?,?,?,?,?,1,?)", (new_id(), user, code, company, unit, team, utcnow()))


def seed_all(force: bool = False) -> dict:
    if not demo_allowed():
        raise SystemExit("Seed de demonstração bloqueado em ITL_AMBIENTE=PROD.")
    init_db()
    conn = get_conn()
    info = {}
    try:
        existing = conn.execute("SELECT COUNT(*) c FROM companies").fetchone()["c"]
        if existing and not force:
            return {"already": True}
        if force:
            for t in ("audit_logs", "order_events", "approval_decisions", "order_gates", "payment_installments",
                      "order_items", "order_revisions", "sales_orders", "commission_accruals",
                      "shipment_events", "proposals", "receipt_measurements", "collections",
                      "contract_forecasts", "service_contracts", "destination_proposals",
                      "generator_profiles", "followups", "visits", "opportunities", "documents",
                      "customer_approvals", "contacts", "sites", "party_roles", "parties",
                      "targets", "stage_probabilities", "industrial_conversion_configs",
                      "commission_rules", "commission_policies", "authority_rules", "authority_policies",
                      "payment_methods", "payment_policies", "fiscal_configs", "freight_quotes",
                      "freight_tariffs", "price_rules", "price_tables", "skus", "packagings",
                      "products", "residue_types", "sync_events", "notifications", "integration_jobs",
                      "erp_events", "user_scopes", "user_roles", "sessions", "login_attempts",
                      "users", "teams", "territories", "business_units", "companies", "parametros"):
                conn.execute(f"DELETE FROM {t}")

        now = utcnow()
        # ---------------------------------------------------- empresas
        conn.execute("INSERT INTO companies(id,legal_name,trade_name,tax_id,business_type,is_demo,active,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,1,1,?,?)",
                     (INDUSTRIAL, "ITL Bio Industrial Ltda.", "ITL Bio Industrial", "00.000.000/0001-01",
                      "INDUSTRIAL", now, now))
        conn.execute("INSERT INTO companies(id,legal_name,trade_name,tax_id,business_type,is_demo,active,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,1,1,?,?)",
                     (SERVICE, "ITL Bio Serviços Ltda.", "ITL Bio Serviços", "00.000.000/0001-02",
                      "SERVICE", now, now))

        fab = _unit(conn, INDUSTRIAL, "Fábrica Curitibanos/SC", "DISPATCH", "Curitibanos", "SC", -27.2833, -50.5833)
        cdal = _unit(conn, INDUSTRIAL, "CD Lages/SC", "DISPATCH", "Lages", "SC", -27.8156, -50.3261)
        rec = _unit(conn, SERVICE, "Receptor Curitibanos/SC", "RECEIVING", "Curitibanos", "SC", -27.2833, -50.5833)
        _unit(conn, SERVICE, "Escritório Serviços Lages/SC", "OFFICE", "Lages", "SC", -27.8156, -50.3261)
        info["units"] = {"fabrica": fab, "cd": cdal, "receptor": rec}

        for code, name in [("SP", "São Paulo"), ("MG", "Minas Gerais"), ("GO", "Goiás"),
                           ("PR", "Paraná"), ("SC", "Santa Catarina"), ("RS", "Rio Grande do Sul")]:
            conn.execute("INSERT INTO territories(id,company_id,name,states,active) VALUES(?,?,?,?,1)",
                         (new_id(), SERVICE, f"Território {name}", code))

        t_ind = new_id()
        t_svc = new_id()
        conn.execute("INSERT INTO teams(id,company_id,name,active) VALUES(?,?,?,1)",
                     (t_ind, INDUSTRIAL, "Equipe Sul Industrial"))
        conn.execute("INSERT INTO teams(id,company_id,name,active) VALUES(?,?,?,1)",
                     (t_svc, SERVICE, "Equipe Originação Sul"))

        # ------------------------------------------------------ usuários
        u_roberto = _user(conn, "roberto@itlbio.com.br", "Roberto Dimas")
        u_rc = _user(conn, "rc@itlbio.com.br", "Weslei (RC)")
        u_coord = _user(conn, "coord@itlbio.com.br", "Liliane (Coord. Industrial)")
        u_origin = _user(conn, "originador@itlbio.com.br", "João (Originador)")
        u_adminv = _user(conn, "admvendas@itlbio.com.br", "Administração de Vendas")
        u_fiscal = _user(conn, "fiscal@itlbio.com.br", "Controladoria")
        u_op = _user(conn, "operacao@itlbio.com.br", "Operação / Logística")
        u_sys = _user(conn, "admin@itlbio.com.br", "Administrador do Sistema")

        conn.execute("UPDATE teams SET leader_user_id=? WHERE id=?", (u_coord, t_ind))
        conn.execute("UPDATE teams SET leader_user_id=? WHERE id=?", (u_origin, t_svc))

        _role(conn, u_roberto, "DIRETORIA_GERAL", INDUSTRIAL)
        _role(conn, u_roberto, "DIRETORIA_GERAL", SERVICE)
        _role(conn, u_roberto, "DIRETOR_INDUSTRIAL", INDUSTRIAL)
        _role(conn, u_roberto, "DIRETOR_SERVICOS", SERVICE)
        _role(conn, u_rc, "RC_INDUSTRIAL", INDUSTRIAL, team=t_ind)
        _role(conn, u_coord, "COORD_INDUSTRIAL", INDUSTRIAL, team=t_ind)
        _role(conn, u_origin, "ORIGINADOR", SERVICE, team=t_svc)
        _role(conn, u_adminv, "ADMIN_VENDAS", INDUSTRIAL)
        _role(conn, u_adminv, "ADMIN_VENDAS", SERVICE)
        _role(conn, u_fiscal, "CONTROLADORIA", INDUSTRIAL)
        _role(conn, u_fiscal, "CONTROLADORIA", SERVICE)
        _role(conn, u_op, "OPERACAO_LOGISTICA", INDUSTRIAL)
        _role(conn, u_op, "OPERACAO_LOGISTICA", SERVICE)
        _role(conn, u_sys, "ADMIN_SISTEMA", INDUSTRIAL)
        _role(conn, u_sys, "ADMIN_SISTEMA", SERVICE)

        info["users"] = {"roberto": u_roberto, "rc": u_rc, "coord": u_coord, "originador": u_origin,
                         "admvendas": u_adminv, "fiscal": u_fiscal, "operacao": u_op, "admin": u_sys}

        # ------------------------------------------------------ catálogo
        pack_s25 = new_id()
        pack_bb = new_id()
        pack_glr = new_id()
        conn.execute("INSERT INTO packagings(id,code,name,kg_per_pack,active,created_at) VALUES(?,?,?,?,1,?)",
                     (pack_s25, "S25", "Saco 25 kg", "25", now))
        conn.execute("INSERT INTO packagings(id,code,name,kg_per_pack,active,created_at) VALUES(?,?,?,?,1,?)",
                     (pack_bb, "BB", "Big bag", "0", now))  # peso definido por SKU, nunca presumido
        conn.execute("INSERT INTO packagings(id,code,name,kg_per_pack,active,created_at) VALUES(?,?,?,?,1,?)",
                     (pack_glr, "GRL", "Granel", "0", now))

        presentations = [("GRA", "Granulado"), ("MIC", "Microgranulado"), ("PO", "Pó")]
        pres_order = {"GRA": 1, "MIC": 2, "PO": 3}
        demo_prices = {"GRA-S25": "1800", "GRA-BB": "1720", "GRA-GRL": "1650",
                       "MIC-S25": "1950", "MIC-BB": "1860", "MIC-GRL": "1800",
                       "PO-S25": "1500", "PO-BB": "1420", "PO-GRL": "1360"}
        skus = {}
        catalog_rows = []
        for i, (code, name) in enumerate(presentations):
            pid = new_id()
            conn.execute("INSERT INTO products(id,presentation,name,active,created_at,updated_at) "
                         "VALUES(?,?,?,1,?,?)", (pid, name, f"Fertilizante nitrogenado — {name}", now, now))
            for suff, pack_id, unit, kg, minq, mult, confirmed in [
                ("S25", pack_s25, "SACK", "25", "1", "1", 1),
                ("BB", pack_bb, "BIGBAG", None, "1", "1", 0),
                ("GRL", pack_glr, "BULK", None, "1000", "1000", 1),
            ]:
                sku_code = f"{code}-{suff}"
                sid = new_id()
                if sku_code == "GRA-BB":
                    kg, confirmed = "1000", 0  # peso provisório, NÃO confirmado pela ITL
                conn.execute(
                    "INSERT INTO skus(id,code,product_id,packaging_id,sales_unit,kg_per_pack,min_quantity,"
                    "multiple_quantity,weight_confirmed,active,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,1,?,?)",
                    (sid, sku_code, pid, pack_id, unit, kg, minq, mult, confirmed, now, now))
                skus[sku_code] = {"id": sid, "code": sku_code, "sales_unit": unit,
                                  "kg_per_pack": kg, "min_quantity": minq,
                                  "multiple_quantity": mult, "weight_confirmed": confirmed,
                                  "presentation": name,
                                  "price": demo_prices[sku_code]}
                catalog_rows.append((sku_code, name, unit, kg, confirmed))
        info["skus"] = skus

        # --------------------------------------------------------- preços
        def price_table(version, label, vfrom, vto, status, published=True):
            tid = new_id()
            conn.execute(
                "INSERT INTO price_tables(id,company_id,version,label,status,valid_from,valid_to,"
                "published_at,published_by,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (tid, INDUSTRIAL, version, label, status, vfrom, vto,
                 now if published else None, u_fiscal if published else None, u_fiscal, now))
            return tid

        t_v1 = price_table(1, "Tabela 1 — vigor anterior (demonstração)",
                           (date.today() - timedelta(days=60)).isoformat(),
                           (date.today() - timedelta(days=1)).isoformat(), "PUBLISHED")
        t_v2 = price_table(2, "Tabela 2 — vigente (demonstração)",
                           date.today().isoformat(),
                           (date.today() + timedelta(days=365)).isoformat(), "PUBLISHED")
        for code, sku in skus.items():
            for tid, price in ((t_v1, Decimal(sku["price"]) - Decimal("50")), (t_v2, Decimal(sku["price"]))):
                conn.execute(
                    "INSERT INTO price_rules(id,price_table_id,sku_id,price_per_ton,currency,"
                    "price_includes_freight,price_includes_tax,priority,active,created_at) "
                    "VALUES(?,?,?,?,'BRL',0,1,100,1,?)", (new_id(), tid, sku["id"], str(price), now))

        # --------------------------------------------------------- frete
        ft = new_id()
        conn.execute(
            "INSERT INTO freight_tariffs(id,company_id,version,label,status,valid_from,valid_to,"
            "dispatch_unit_id,vehicle_profile,rate_per_km,capacity_t,direction,minimum_charge,"
            "rounding_step,published_at,published_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ft, INDUSTRIAL, 1, "Tarifário rodoviário (demonstração)", "PUBLISHED",
             (date.today() - timedelta(days=30)).isoformat(), (date.today() + timedelta(days=335)).isoformat(),
             fab, "CARRETA", "6.00", "28", "ONE_WAY", "0", "0.01", now, u_fiscal, now))

        # --------------------------------------------------------- fiscal
        conn.execute(
            "INSERT INTO fiscal_configs(id,company_id,version,status,provider,notes,homologated,"
            "valid_from,valid_to,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (new_id(), INDUSTRIAL, 1, "PUBLISHED", "DEMO",
             "Sintético: alíquotas 0% para demonstração. NÃO homologado pelo responsável fiscal.",
             0, date.today().isoformat(), None, now))  # homologated=0: NUNCA homologado em demo
        set_parametro(conn, "fiscal_demo_rotulo",
                      "Tributos sintéticos (0%) — ambiente demonstração, não homologado.", u_fiscal)

        # ------------------------------------------------- prazo / juros
        pp = new_id()
        conn.execute(
            "INSERT INTO payment_policies(id,company_id,version,label,status,valid_from,valid_to,"
            "standard_days,max_rc_days,max_director_days,absolute_max_days,interest_rate_month,"
            "interest_method,interest_base,base_date_rule,installments_default,published_at,"
            "published_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pp, INDUSTRIAL, 1, "Prazo padrão 30 dias (demonstração)", "PUBLISHED",
             date.today().isoformat(), None, 30, 30, 90, 120, "1.0", "SIMPLE_DAILY", "PRODUCT",
             "ORDER", 1, now, u_fiscal, now))
        for code, name, days in [("A_VISTA", "À vista", 0), ("28", "28 dias", 28), ("30", "30 dias", 30),
                                 ("45", "45 dias", 45), ("60", "60 dias", 60)]:
            conn.execute("INSERT INTO payment_methods(id,payment_policy_id,code,name,days,active) "
                         "VALUES(?,?,?,?,?,1)", (new_id(), pp, code, name, days))

        # -------------------------------------------------------- alçadas
        ap = new_id()
        conn.execute(
            "INSERT INTO authority_policies(id,company_id,version,label,status,valid_from,valid_to,"
            "published_at,published_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (ap, INDUSTRIAL, 1, "Alçadas comerciais (demonstração)", "PUBLISHED",
             date.today().isoformat(), None, now, u_fiscal, now))
        for code, disc, days, val, absolute, prio in [
            ("RC_INDUSTRIAL", "3", 30, None, 0, 100),
            ("COORD_INDUSTRIAL", "5", 45, None, 0, 100),
            ("DIRETOR_INDUSTRIAL", "8", 90, None, 0, 100),
            ("ABSOLUTE", "15", 120, None, 1, 100),
        ]:
            conn.execute(
                "INSERT INTO authority_rules(id,authority_policy_id,role_code,max_discount_pct,max_days,"
                "max_order_value,absolute,priority,active) VALUES(?,?,?,?,?,?,?,?,1)",
                (new_id(), ap, code, disc, days, val, absolute, prio))

        # ------------------------------------------------------- comissão
        cp = new_id()
        conn.execute(
            "INSERT INTO commission_policies(id,company_id,version,label,status,valid_from,valid_to,"
            "base,accrual_gate,published_at,published_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (cp, INDUSTRIAL, 1, "Comissão RC (demonstração)", "PUBLISHED",
             date.today().isoformat(), None, "PRODUCT_NET", "APPROVED", now, u_fiscal, now))
        # Faixas de comissão: o desconto e o prazo REDUZEM a taxa.
        # À vista (0 dia) paga mais; prazo maior paga menos. Desconto maior paga menos.
        faixas_rc = [
            # (teto de desconto %, prazo máx dias, taxa %)
            ("0", 0, "3.0"), ("0", 30, "2.5"), ("0", 60, "2.0"), ("0", None, "1.8"),
            ("3", 0, "2.7"), ("3", 30, "2.3"), ("3", 60, "1.9"), ("3", None, "1.6"),
            ("5", 0, "2.4"), ("5", 30, "2.0"), ("5", 60, "1.7"), ("5", None, "1.4"),
            ("8", 0, "2.0"), ("8", 30, "1.7"), ("8", 60, "1.4"), ("8", None, "1.1"),
            ("10", 0, "1.6"), ("10", 30, "1.3"), ("10", 60, "1.1"), ("10", None, "0.8"),
        ]
        for teto_d, dias, taxa in faixas_rc:
            conn.execute(
                "INSERT INTO commission_rules(id,commission_policy_id,user_id,max_discount_pct,"
                "max_payment_days,rate_pct,priority,active) VALUES(?,?,?,?,?,?,?,1)",
                (new_id(), cp, u_rc, teto_d, dias, taxa, 50))

        # --------------------------------------------- resíduos e curtumes
        rt_a = new_id()
        rt_b = new_id()
        conn.execute("INSERT INTO residue_types(id,commercial_code,description,technical_description,active) "
                     "VALUES(?,?,?,?,1)", (rt_a, "A", "Resíduo de couro — tipo comercial A",
                                           "Classificação técnica/ambiental a validar por responsável habilitado"))
        conn.execute("INSERT INTO residue_types(id,commercial_code,description,technical_description,active) "
                     "VALUES(?,?,?,?,1)", (rt_b, "B", "Resíduo de couro — tipo comercial B",
                                           "Classificação técnica/ambiental a validar por responsável habilitado"))

        info["residue_types"] = {"A": rt_a, "B": rt_b}
        info["team_industrial"] = t_ind
        info["team_service"] = t_svc
        info["tariff"] = ft
        info["payment_policy"] = pp
        info["price_table_v2"] = t_v2
        conn.commit()
    finally:
        conn.close()
    return info


if __name__ == "__main__":
    r = seed_all(force="--force" in sys.argv)
    print(r if r.get("already") else "Seed aplicado.")
