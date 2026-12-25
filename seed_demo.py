"""
ITL Bio — dados de demonstração (clientes, sites, pedidos, coletas).

SINTÉTICO. Todo cliente criado aqui nasce com is_demo=1 e aparece na interface
com o selo DEMONSTRAÇÃO. Não roda em ITL_AMBIENTE=PROD.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
from datetime import date, timedelta
from decimal import Decimal

from auth import hash_password
from db import get_conn, new_id, qkg, utcnow
from engines import RuleError

INDUSTRIAL = "c0000000-0000-4000-8000-000000000001"
SERVICE = "c0000000-0000-4000-8000-000000000002"

CLIENTES = [
    ("Produtor Vale Verde", "PJ", "12.345.678/0001-90", "SC", "Lages", "PRODUCER", "B2C", "PRODUTOR_RURAL", -27.8156, -50.3261),
    ("Cooperativa Primavera", "PJ", "23.456.789/0001-01", "PR", "Ponta Grossa", "DISTRIBUTOR", "B2C", "PJ", -25.0916, -50.1668),
    ("Agro Campo Alto", "PJ", "34.567.890/0001-12", "RS", "Passo Fundo", "PRODUCER", "B2C", "PJ", -28.2620, -52.4091),
    ("Fertilizantes Sul Ltda", "PJ", "45.678.901/0001-23", "RS", "Canoas", "FERTILIZER_INDUSTRY", "B2B", "PJ", -29.9177, -51.1839),
    ("Fazenda Boa Esperança", "PF", "123.456.789-00", "SC", "Campos Novos", "PRODUCER", "B2C", "PF", -27.4020, -51.2247),
    ("Distribuidora Cerrado", "PJ", "56.789.012/0001-34", "GO", "Rio Verde", "DISTRIBUTOR", "B2C", "PJ", -17.7975, -50.9269),
    ("Indústria Nitrogenada MG", "PJ", "67.890.123/0001-45", "MG", "Uberaba", "FERTILIZER_INDUSTRY", "B2B", "PJ", -19.7483, -47.9319),
]

CURTUMES = [
    ("Curtume Alfa Couros", "78.901.234/0001-56", "RS", "Estância Velha", 380000, "A", "APTO", -29.6486, -51.1731),
    ("Curtume Beta Peles", "89.012.345/0001-67", "SP", "Franca", 240000, "B", "APTO", -20.5386, -47.4008),
    ("Curtume Gama", "90.123.456/0001-78", "MG", "Juiz de Fora", 160000, "A", "EM_ANALISE", -21.7642, -43.3502),
    ("Curtume Delta", "01.234.567/0001-89", "PR", "Apucarana", 120000, "B", "APTO", -23.5507, -51.4612),
    ("Curtume Épsilon", "11.222.333/0001-99", "SC", "Caçador", 95000, "A", "PENDENTE", -26.7753, -51.0147),
    ("Curtume Zeta", "22.333.444/0001-11", "GO", "Goiânia", 180000, "B", "APTO", -16.6869, -49.2648),
]


def seed_demo_data(force: bool = False) -> dict:
    if os.environ.get("ITL_AMBIENTE", "DEMO").upper() == "PROD":
        raise SystemExit("Dados de demonstração bloqueados em produção.")
    conn = get_conn()
    out = {}
    try:
        existing = conn.execute("SELECT COUNT(*) c FROM parties").fetchone()["c"]
        if existing and not force:
            return {"already": True}
        now = utcnow()
        skus = {r["code"]: dict(r) for r in conn.execute(
            "SELECT sk.*, p.presentation FROM skus sk JOIN products p ON p.id=sk.product_id").fetchall()}
        users = {r["email"]: dict(r) for r in conn.execute("SELECT * FROM users").fetchall()}
        rc = users["rc@itlbio.com.br"]["id"]
        originador = users["originador@itlbio.com.br"]["id"]
        u_sys = users["admin@itlbio.com.br"]["id"]
        adminv = users["admvendas@itlbio.com.br"]["id"]
        fiscal = users["fiscal@itlbio.com.br"]["id"]
        op = users["operacao@itlbio.com.br"]["id"]
        units = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM business_units").fetchall()}
        fab = units["Fábrica Curitibanos/SC"]
        cdal = units["CD Lages/SC"]
        receptor = units["Receptor Curitibanos/SC"]
        residues = {r["commercial_code"]: dict(r) for r in conn.execute("SELECT * FROM residue_types")}
        tariff = conn.execute("SELECT * FROM freight_tariffs WHERE status='PUBLISHED' "
                              "ORDER BY version DESC LIMIT 1").fetchone()

        def mk_site(party_id, name, purpose, city, state, lat, lng):
            sid = new_id()
            conn.execute("INSERT INTO sites(id,party_id,name,purpose,address_line,city,state,zip,lat,lng,"
                         "geo_source,geo_quality,geo_confirmed_at,consent_at,active,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,'DEMO_PIN','aproximada',?,?,1,?,?)",
                         (sid, party_id, name, purpose, f"Estrada municipal — {city}/{state}", city, state,
                          "00000-000", str(lat), str(lng), now, now, now, now))
            return sid

        def mk_party(legal, kind, doc, state, city, role_type, segment, fisc, lat, lng, owner,
                     approval="APPROVED", potential=None, residue=None, qual=None):
            pid = new_id()
            ndoc = "".join(ch for ch in doc if ch.isdigit())
            conn.execute("INSERT INTO parties(id,kind,legal_name,trade_name,document,document_normalized,"
                         "city,state,dedup_key,is_demo,status,created_by,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,1,'ACTIVE',?,?,?)",
                         (pid, kind, legal, legal, doc, ndoc, city, state, ndoc, owner, now, now))
            rid = new_id()
            conn.execute("INSERT INTO party_roles(id,party_id,company_id,role_type,segment,fiscal_nature,"
                         "owner_user_id,team_id,state,status,revision,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,null,?,'ACTIVE',1,?,?)",
                         (rid, pid, INDUSTRIAL if role_type != "TANNERY" else SERVICE, role_type, segment,
                          fisc, owner, state, now, now))
            sid = mk_site(pid, "Sede / entrega", "BOTH", city, state, lat, lng)
            conn.execute("INSERT INTO contacts(id,party_id,site_id,name,role,phone,email,is_decision_maker,"
                         "active,created_at) VALUES(?,?,?,?,?,?,?,1,1,?)",
                         (new_id(), pid, sid, "Contato " + legal.split()[1], "Comprador",
                          "(11) 90000-0000", "demo@exemplo.com.br", now))
            ap = new_id()
            status = approval
            conn.execute("INSERT INTO customer_approvals(id,party_role_id,company_id,revision,status,"
                         "fiscal_complete,docs_complete,docs_valid_until,credit_limit,credit_decision,"
                         "valid_until,submitted_at,submitted_by,decided_at,decided_by,decision_reason,"
                         "created_at,updated_at) VALUES(?,?,?,1,?,1,1,?,?,?,?,?,?,?,?,?,?,?)",
                         (ap, rid, INDUSTRIAL if role_type != "TANNERY" else SERVICE, status,
                          (date.today() + timedelta(days=300)).isoformat(), "250000",
                          "APPROVED" if status == "APPROVED" else "PENDING",
                          (date.today() + timedelta(days=180)).isoformat() if status == "APPROVED" else None,
                          now, owner, now if status == "APPROVED" else None,
                          adminv if status == "APPROVED" else None,
                          "Cadastro demonstrativo aprovado" if status == "APPROVED" else None, now, now))
            if role_type == "TANNERY":
                gid = new_id()
                conn.execute("INSERT INTO generator_profiles(id,party_role_id,site_id,residue_type_id,"
                             "potential_kg_month,frequency,seasonality,qualification_status,"
                             "current_destination,logistics_restriction,collection_own,carrier,"
                             "analyses_required,commercial_terms,active,created_at,updated_at) "
                             "VALUES(?,?,?,?,?,'SEMANAL','estável',?,?,'Acesso por estrada de chão',0,"
                             "'Transportadora demo',1,'Condição sintética',1,?,?)",
                             (gid, rid, sid, residues.get(residue or "A", residues["A"])["id"],
                              str(qkg(potential or 0)), qual or "APTO",
                              "Destinação atual a renovar", now, now))
            return {"party_id": pid, "role_id": rid, "site_id": sid}

        # ------------------------------------------------ clientes industrial
        clients = []
        for i, (legal, kind, doc, uf, city, role_type, seg, fisc, lat, lng) in enumerate(CLIENTES):
            st = "APPROVED" if i < 5 else ("PENDING" if i == 5 else "APPROVED")
            clients.append({**mk_party(legal, kind, doc, uf, city, role_type, seg, fisc, lat, lng, rc,
                                       approval=st),
                            "name": legal, "state": uf, "city": city})
        out["clients"] = clients

        # ------------------------------------------------------- curtumes
        tanners = []
        for legal, doc, uf, city, pot, res, qual, lat, lng in CURTUMES:
            tanners.append({**mk_party(legal, "PJ", doc, uf, city, "TANNERY", "B2C", "PJ", lat, lng,
                                       originador, approval="APPROVED", potential=pot, residue=res,
                                       qual=qual),
                            "name": legal, "state": uf, "potential": pot})
        out["tanners"] = tanners

        # ------------------------------------------------------- oportunidades
        stages = ["PROSPECT", "QUALIFICATION", "PROPOSAL", "NEGOTIATION", "WON"]
        probs = {"PROSPECT": "0.1", "QUALIFICATION": "0.3", "PROPOSAL": "0.5",
                 "NEGOTIATION": "0.75", "WON": "1"}
        for i, c in enumerate(clients):
            st = stages[i % len(stages)]
            perdida = (i == len(clients) - 1)
            oid = new_id()
            conn.execute("INSERT INTO opportunities(id,company_id,party_role_id,owner_user_id,title,stage,"
                         "probability,amount,estimated_kg,expected_close,loss_reason,status,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (oid, INDUSTRIAL, c["role_id"], rc, f"Venda {c['name']}", "LOST" if perdida else st,
                          probs[st], str(18000 + i * 9000), str(10000 + i * 4000),
                          (date.today() + timedelta(days=10 + i * 5)).isoformat(),
                          "Preço do concorrente" if perdida else None,
                          "LOST" if perdida else "OPEN", now, now))
        for i, t in enumerate(tanners):
            oid = new_id()
            conn.execute("INSERT INTO opportunities(id,company_id,party_role_id,owner_user_id,title,stage,"
                         "probability,estimated_kg,expected_close,status,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,'OPEN',?,?)",
                         (oid, SERVICE, t["role_id"], originador, f"Originação {t['name']}",
                          ["PROSPECT", "QUALIFICATION", "PROPOSAL", "NEGOTIATION", "WON", "PROSPECT"][i],
                          "0.4", str(t["potential"]), (date.today() + timedelta(days=20)).isoformat(),
                          now, now))

        # ------------------------------------------------ trilha de auditoria
        # Sem isso a tela de Auditoria abria vazia na demonstração.
        for i, (ent, act, det) in enumerate([
                ("commission_policy", "PUBLISH", "Tabela de comissão v1 publicada"),
                ("service_contract", "CREATE", "Contrato de destinação criado"),
                ("order", "INVOICE", "Pedido faturado — comissão apurada"),
                ("customer_approval", "DECIDE", "Cadastro aprovado pela administração")]):
            conn.execute(
                "INSERT INTO audit_logs(id,at,actor_user_id,actor_email,company_id,entity,entity_id,"
                "action,before_json,after_json,reason,ip,correlation_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_id(), now, u_sys, "admin@itlbio.com.br", INDUSTRIAL, ent, new_id(), act,
                 None, json.dumps({"demo": True, "detalhe": det}), None, "127.0.0.1", "seed"))

        # ------------------------------------------- negociações de destinação
        # A etapa que faltava: potencial do curtume -> conversa -> contrato.
        perfis = [dict(r) for r in conn.execute(
            "SELECT gp.id, gp.residue_type_id, gp.potential_kg_month, gp.qualification_status, "
            "pt.legal_name FROM generator_profiles gp JOIN party_roles pr ON pr.id=gp.party_role_id "
            "JOIN parties pt ON pt.id=pr.party_id WHERE pr.company_id=? ORDER BY pt.legal_name",
            (SERVICE,)).fetchall()]
        cenarios = [
            ("SUBMITTED", "GENERATOR_PAYS", "180", "CIF", 12),
            ("SUBMITTED", "ITL_PAYS", "95", "FOB", 20),
            ("APPROVED", "GENERATOR_PAYS", "165", "CIF", 25),
            ("DRAFT", "GENERATOR_PAYS", "150", "A_DEFINIR", 8),
            ("RETURNED", "NO_CHARGE", None, "CIF", 15),
        ]
        for i, pf in enumerate(perfis[:5]):
            st, dir_, preco, frete, dias = cenarios[i % len(cenarios)]
            conn.execute(
                "INSERT INTO destination_proposals(id,company_id,generator_profile_id,version,status,"
                "predicted_kg_month,pricing_direction,price_per_ton,freight_policy,terms_json,"
                "valid_until,created_by,created_at,updated_at) VALUES(?,?,?,1,?,?,?,?,?,?,?,?,?,?)",
                (new_id(), SERVICE, pf["id"], st, str(pf["potential_kg_month"] or 0), dir_, preco,
                 frete, json.dumps({"combinado": "Coleta semanal; gerador entrega na unidade receptora."
                                    if frete == "FOB" else "Coleta quinzenal pela ITL, janela de 6h."}),
                 (date.today() + timedelta(days=dias)).isoformat(), originador, now, now))

        # ----------------------------------------------------------- metas
        for m in range(4):
            y, mo = date.today().year, date.today().month - m
            while mo <= 0:
                mo += 12
                y -= 1
            per = f"{y:04d}-{mo:02d}"
            conn.execute("INSERT INTO targets(id,company_id,metric,period,scope_type,value,unit,version,"
                         "created_at) VALUES(?,?,?,?,'COMPANY',?,'BRL',1,?)",
                         (new_id(), INDUSTRIAL, "REVENUE", per, "180000", now))
            conn.execute("INSERT INTO targets(id,company_id,metric,period,scope_type,value,unit,version,"
                         "created_at) VALUES(?,?,?,?,'COMPANY',?,'KG',1,?)",
                         (new_id(), INDUSTRIAL, "VOLUME", per, "95000", now))
            conn.execute("INSERT INTO targets(id,company_id,metric,period,scope_type,value,unit,version,"
                         "created_at) VALUES(?,?,?,?,'COMPANY',?,'KG',1,?)",
                         (new_id(), SERVICE, "ACCEPTED_KG", per, "1300000", now))

        for st in stages + ["LOST"]:
            conn.execute("INSERT INTO stage_probabilities(id,company_id,stage,probability,version) "
                         "VALUES(?,?,?,?,1)", (new_id(), INDUSTRIAL, st, probs.get(st, "0")))

        # ------------------------------------------------ contratos e coletas
        for i, t in enumerate(tanners[:4]):
            gp = conn.execute("SELECT * FROM generator_profiles WHERE party_role_id=?",
                              (t["role_id"],)).fetchone()
            if not gp:
                continue
            cid = new_id()
            num = f"SRV-{date.today():%Y%m}-{i + 1:03d}"
            conn.execute("INSERT INTO service_contracts(id,company_id,generator_profile_id,receiver_unit_id,"
                         "residue_type_id,number,status,starts_on,ends_on,monthly_kg,direction,"
                         "price_per_ton,terms_json,approved_by,approved_at,revision,created_at,updated_at) "
                         "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
                         (cid, SERVICE, gp["id"], receptor["id"], gp["residue_type_id"], num,
                          "ACTIVE", (date.today() - timedelta(days=90)).isoformat(),
                          (date.today() + timedelta(days=275)).isoformat(),
                          str(qkg(t["potential"])), "GENERATOR_PAYS", "180",
                          json.dumps({"demo": True}), originador, now, now, now))
            for m in range(3):
                ym = (date.today().replace(day=1) - timedelta(days=30 * m)).strftime("%Y-%m")
                conn.execute("INSERT INTO contract_forecasts(id,contract_id,month,contracted_kg,basis,version) "
                             "VALUES(?,?,?,?,'previsão contratual',1)",
                             (new_id(), cid, ym, str(qkg(t["potential"])), ))
            # coletas
            for k in range(3):
                colid = new_id()
                sched = (date.today() - timedelta(days=k * 9 + i)).isoformat()
                scheduled = qkg(t["potential"] / 4)
                status = "ACEITA_TOTAL" if k < 2 else "EM_ANALISE"
                conn.execute("INSERT INTO collections(id,contract_id,residue_type_id,origin_site_id,"
                             "receiver_unit_id,carrier,scheduled_date,scheduled_kg,status,window_end,"
                             "notes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (colid, cid, gp["residue_type_id"], t["site_id"], receptor["id"],
                              "Transportadora demo", sched, str(scheduled), status,
                              sched, "Coleta demonstrativa", now, now))
                if k < 2:
                    net = qkg(Decimal(str(scheduled)) * Decimal("0.96"))
                    acc = qkg(Decimal(str(net)) * Decimal("0.98"))
                    conn.execute("INSERT INTO receipt_measurements(id,collection_id,measured_at,gross_kg,"
                                 "tare_kg,net_kg,accepted_kg,acceptance,duplicate_ref,lot,transport_doc,"
                                 "responsible_user_id,deviation_kg,deviation_reason,created_at) "
                                 "VALUES(?,?,?,?,?,?,?,'ACEITO',?,?,?,?,?,'Divergência padrão demo',?)",
                                 (new_id(), colid, sched + "T14:00:00+00:00",
                                  str(qkg(net + 12000)), "12000", str(net), str(acc),
                                  f"TICKET-{colid[:8]}", f"LOTE-{k}-{i}", f"MTR-{colid[:6]}", op,
                                  str(qkg(Decimal(str(scheduled)) - net)), now))

        # ------------------------------------------------------------- visitas
        goals = ["Prospecção", "Diagnóstico", "Negociação", "Pós-venda"]
        coord = users["coord@itlbio.com.br"]["id"]
        diretor = users["roberto@itlbio.com.br"]["id"]
        # visitas da diretoria e da coordenação, para nenhuma visão nascer vazia
        for owner, off in ((diretor, 0), (coord, 2)):
            for i, c in enumerate(clients[2:6]):
                vid = new_id()
                # metade no passado (histórico) e metade à frente (agenda viva)
                sched = (date.today() + timedelta(days=(i * 4) - 6 + off)).isoformat() + "T09:30:00+00:00"
                conn.execute(
                    "INSERT INTO visits(id,company_id,party_role_id,site_id,owner_user_id,kind,goal,"
                    "scheduled_at,started_at,ended_at,participants,findings_json,result,next_action,"
                    "next_action_due,next_action_owner,location_unavailable_reason,status,"
                    "created_at,updated_at) VALUES(?,?,?,?,?,'PRESENCIAL',?,?,?,?,?,?,?,?,?,?,?,'DONE',?,?)",
                    (vid, INDUSTRIAL, c["role_id"], c["site_id"], owner,
                     ["Acompanhamento","Negociação","Prospecção","Pós-venda"][i % 4],
                     sched, sched if off else None, sched if not off else None,
                     "Diretor da cooperativa, agrônomo",
                     json.dumps({"cultura": "soja", "demanda_t": 120 + i * 30,
                                 "concorrente": "concorrente demo"}, ensure_ascii=False),
                     ["Avançou", "Avançou", "Retorno necessário", "Sem avanço"][i % 4],
                     "Revisar condição comercial", (date.today() + timedelta(days=4 + i)).isoformat(),
                     "Weslei (RC)", "GPS não capturado", now, now))
        for i, c in enumerate(clients[:5]):
            vid = new_id()
            sched = (date.today() - timedelta(days=i * 4)).isoformat() + "T13:00:00+00:00"
            conn.execute("INSERT INTO visits(id,company_id,party_role_id,site_id,owner_user_id,kind,goal,"
                         "scheduled_at,started_at,ended_at,participants,findings_json,result,next_action,"
                         "next_action_due,next_action_owner,location_unavailable_reason,status,"
                         "created_at,updated_at) VALUES(?,?,?,?,?,'PRESENCIAL',?,?,?,?,?,?,?,?,?,?,?,'DONE',?,?)",
                         (vid, INDUSTRIAL, c["role_id"], c["site_id"], rc, goals[i % 4], sched, sched,
                          sched, "Comprador, agrônomo",
                          json.dumps({"cultura": "soja/milho", "demanda_t": 40 + i * 10,
                                      "concorrente": "concorrente demo"}, ensure_ascii=False),
                          "Avançou" if i % 3 else "Retorno necessário",
                          "Enviar proposta técnica" if i % 3 else "Retornar com análise de solo",
                          (date.today() + timedelta(days=5 + i)).isoformat(), "Weslei (RC)",
                          "GPS indisponível no local", now, now))
            conn.execute("INSERT INTO followups(id,company_id,visit_id,owner_user_id,party_role_id,action,"
                         "due_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'OPEN',?,?)",
                         (new_id(), INDUSTRIAL, vid, rc, c["role_id"],
                          "Enviar proposta técnica", (date.today() + timedelta(days=5 + i)).isoformat(),
                          now, now))
        for i, t in enumerate(tanners[:4]):
            vid = new_id()
            sched = (date.today() - timedelta(days=i * 5 + 1)).isoformat() + "T10:00:00+00:00"
            conn.execute("INSERT INTO visits(id,company_id,party_role_id,site_id,owner_user_id,kind,goal,"
                         "scheduled_at,started_at,ended_at,participants,findings_json,result,next_action,"
                         "next_action_due,next_action_owner,location_unavailable_reason,status,"
                         "created_at,updated_at) VALUES(?,?,?,?,?,'PRESENCIAL','Diagnóstico',?,?,?,?,?,?,?,?,?,?,'DONE',?,?)",
                         (vid, SERVICE, t["role_id"], t["site_id"], originador, sched, sched, sched,
                          "Gerente industrial",
                          json.dumps({"residuo_A": True, "residuo_B": i % 2 == 0,
                                      "destino_atual": "aterro demo", "requer_analise": True},
                                     ensure_ascii=False),
                          "Avançou", "Enviar proposta de destinação",
                          (date.today() + timedelta(days=7)).isoformat(), "João (Originador)",
                          "Sem sinal no local", now, now))

        # ---------------------------------------------- pedidos de demonstração
        out["orders"] = _seed_orders(conn, clients, skus, rc, adminv, fiscal, fab, tariff)
        conn.commit()
    finally:
        conn.close()
    return out


def _seed_orders(conn, clients, skus, rc, adminv, fiscal, fab, tariff) -> list:
    """Gera pedidos históricos em estados distintos, sem passar pela API."""
    import orders as O

    class FakePrincipal:
        user_id = rc
        email = "rc@itlbio.com.br"
        name = "Weslei (RC)"

        def has(self, *p):
            return p[0] in ("quote.simulate", "order.create", "commission.read.own", "catalog.read",
                            "proposal.render", "dashboard.seller", "sync.use")

        def can_access_company(self, c):
            return c == INDUSTRIAL

        def company_ids(self):
            return [INDUSTRIAL]

        def allowed_user_ids(self):
            return [rc]

        def primary_company(self):
            return INDUSTRIAL

        def require(self, *p):
            return None

        def has_role(self, *c):
            return "RC_INDUSTRIAL" in c

        def scope_kind(self, c):
            return "own"

    made = []
    plan = [("APPROVED", 2, 1), ("APPROVED", 5, 2), ("AWAITING_ADMIN", 1, 1),
            ("APPROVED", 3, 3), ("IN_APPROVAL", 4, 1), ("APPROVED", 0, 2)]
    for idx, (status, cli_i, sku_i) in enumerate(plan):
        c = clients[cli_i]
        code = ["GRA-S25", "MIC-S25", "PO-GRL", "GRA-S25", "MIC-BB", "PO-S25"][idx]
        sku = skus[code]
        payload = {
            "company_id": INDUSTRIAL, "party_role_id": c["role_id"],
            "billing_site_id": c["site_id"], "delivery_site_id": c["site_id"],
            "dispatch_unit_id": fab["id"], "modality": "CIF",
            "items": [{"sku": code, "packs": 80 if sku["sales_unit"] == "SACK" else None,
                       "kg": 2000 if sku["sales_unit"] == "BULK" else None}],
            "payment_days": 30, "installments": 1, "channel": "B2C",
        }
        if code == "MIC-BB":
            payload["items"] = [{"sku": "MIC-S25", "packs": 200}]
        try:
            sim = O.simulate(conn, FakePrincipal(), payload)
        except RuleError:
            continue
        oid = new_id()
        year = date.today().year
        cnt = conn.execute("SELECT COUNT(*) c FROM sales_orders WHERE number LIKE ?",
                           (f"IND-{year}-%",)).fetchone()["c"]
        number = f"IND-{year}-{cnt + 1:05d}"
        created = (date.today() - timedelta(days=(5 - idx) * 4 + 1)).isoformat() + "T15:00:00+00:00"
        conn.execute("INSERT INTO sales_orders(id,number,company_id,party_role_id,billing_site_id,"
                     "delivery_site_id,dispatch_unit_id,rc_user_id,current_revision,status,local_order_uuid,"
                     "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,1,?,?,?,?)",
                     (oid, number, INDUSTRIAL, c["role_id"], c["site_id"], c["site_id"], fab["id"],
                      rc, status, f"seed-{oid}", created, created))
        from routes_orders import _persist_revision
        _persist_revision(conn, oid, 1, sim, payload, FakePrincipal(),
                          status="SUBMITTED" if status != "APPROVED" else "APPROVED")
        conn.execute("INSERT INTO commission_accruals(id,rc_user_id,order_id,order_revision,base_amount,"
                     "rate_pct,amount,state,created_at,updated_at) VALUES(?,?,?,1,?,?,?,?,?,?)",
                     (new_id(), rc, oid, sim["totals"]["product_subtotal"], "2.5",
                      (sim["commission"] or {}).get("total", "0"),
                      "ELIGIBLE" if status == "APPROVED" else "ESTIMATED", created, created))
        faturado = (idx == 1 and status == "APPROVED")
        if faturado:
            conn.execute("UPDATE sales_orders SET status='INVOICED' WHERE id=?", (oid,))
            conn.execute("UPDATE commission_accruals SET state='ACCRUED', updated_at=? "
                         "WHERE order_id=?", (created, oid))
        for g in sim["gates"]:
            if status == "APPROVED" and g in ("ADMIN", "CREDIT", "FISCAL", "CUSTOMER", "FREIGHT", "DIRECTOR"):
                conn.execute("UPDATE order_gates SET state='PASSED' WHERE order_revision_id=? AND type=?",
                             (conn.execute("SELECT id FROM order_revisions WHERE order_id=?",
                                           (oid,)).fetchone()["id"], g))
        made.append(number)
    return made


if __name__ == "__main__":
    print(seed_demo_data(force="--force" in __import__("sys").argv))
