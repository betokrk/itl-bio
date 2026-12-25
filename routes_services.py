"""Serviços: curtumes, perfis de geração, propostas de destinação, contratos,
coletas, pesagens e indicadores de originação."""
from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, g, jsonify, request

import auth as A
from db import get_conn, money, new_id, qkg, tx, utcnow
from engines import RuleError
from guard import auth_required, body

bp = Blueprint("services", __name__, url_prefix="/api/v1")


def _service_company(p) -> str:
    """Serviços SEMPRE opera na empresa de Serviços, nunca na Industrial."""
    ids = p.company_ids()
    conn = get_conn()
    try:
        for cid in ids:
            r = conn.execute("SELECT business_type FROM companies WHERE id=?", (cid,)).fetchone()
            if r and r["business_type"] == "SERVICE":
                return cid
    finally:
        conn.close()
    raise RuleError("SEM_EMPRESA_SERVICOS", "Usuário sem vínculo com a ITL Bio Serviços.", status=403)


def _company(p, b):
    cid = b.get("company_id") or request.args.get("company_id") or _service_company(p)
    if not p.can_access_company(cid):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso a esta empresa.", status=403)
    return cid


@bp.get("/services/dashboard")
@auth_required("dashboard.originador", "dashboard.coord", "dashboard.director.service", "dashboard.integrated")
def services_dashboard():
    p = g.principal
    company = _company(p, {})
    period = request.args.get("period") or date.today().strftime("%Y-%m")
    conn = get_conn()
    try:
        potential = conn.execute(
            "SELECT coalesce(SUM(CAST(potential_kg_month AS REAL)),0) v FROM generator_profiles gp "
            "JOIN party_roles pr ON pr.id=gp.party_role_id WHERE pr.company_id=? AND gp.active=1 AND "
            "gp.qualification_status IN ('APTO','EM_ANALISE')", (company,)).fetchone()["v"]
        contracted = conn.execute(
            "SELECT coalesce(SUM(CAST(cf.contracted_kg AS REAL)),0) v FROM contract_forecasts cf "
            "JOIN service_contracts sc ON sc.id=cf.contract_id WHERE sc.company_id=? AND cf.month=? "
            "AND sc.status='ACTIVE'", (company, period)).fetchone()["v"]
        scheduled = conn.execute(
            "SELECT coalesce(SUM(CAST(c.scheduled_kg AS REAL)),0) v FROM collections c "
            "JOIN service_contracts sc ON sc.id=c.contract_id WHERE sc.company_id=? "
            "AND substr(coalesce(c.scheduled_date,''),1,7)=? AND c.status NOT IN ('CANCELADA')",
            (company, period)).fetchone()["v"]
        recv = conn.execute(
            "SELECT coalesce(SUM(CAST(m.net_kg AS REAL)),0) v, coalesce(SUM(CAST(m.accepted_kg AS REAL)),0) a, "
            "coalesce(SUM(CASE WHEN m.acceptance IN ('RECUSADO') THEN CAST(m.net_kg AS REAL) ELSE 0 END),0) r "
            "FROM receipt_measurements m JOIN collections c ON c.id=m.collection_id "
            "JOIN service_contracts sc ON sc.id=c.contract_id WHERE sc.company_id=? "
            "AND substr(coalesce(c.scheduled_date,''),1,7)=?", (company, period)).fetchone()
        by_state = [dict(r) for r in conn.execute(
            "SELECT coalesce(pr.state,'--') uf, SUM(CAST(gp.potential_kg_month AS REAL))/1000 t "
            "FROM generator_profiles gp JOIN party_roles pr ON pr.id=gp.party_role_id "
            "WHERE pr.company_id=? AND gp.active=1 GROUP BY coalesce(pr.state,'--') "
            "ORDER BY t DESC", (company,))]
        by_type = [dict(r) for r in conn.execute(
            "SELECT rt.commercial_code tipo, SUM(CAST(gp.potential_kg_month AS REAL))/1000 t "
            "FROM generator_profiles gp JOIN party_roles pr ON pr.id=gp.party_role_id "
            "LEFT JOIN residue_types rt ON rt.id=gp.residue_type_id WHERE pr.company_id=? AND gp.active=1 "
            "GROUP BY rt.commercial_code", (company,))]
        pipeline = [dict(r) for r in conn.execute(
            "SELECT o.stage, COUNT(*) n, coalesce(SUM(CAST(o.estimated_kg AS REAL)),0)/1000 t "
            "FROM opportunities o WHERE o.company_id=? AND o.status='OPEN' GROUP BY o.stage", (company,))]
        ren = [dict(r) for r in conn.execute(
            "SELECT sc.id, sc.number, pt.legal_name, sc.ends_on FROM service_contracts sc "
            "JOIN generator_profiles gp ON gp.id=sc.generator_profile_id "
            "JOIN party_roles pr ON pr.id=gp.party_role_id JOIN parties pt ON pt.id=pr.party_id "
            "WHERE sc.company_id=? AND sc.status='ACTIVE' AND sc.ends_on<=? ORDER BY sc.ends_on",
            (company, (date.today() + timedelta(days=60)).isoformat()))]
        target = conn.execute(
            "SELECT value FROM targets WHERE company_id=? AND metric='ACCEPTED_KG' AND period=? "
            "AND version=1 ORDER BY created_at DESC LIMIT 1", (company, period)).fetchone()
        recent = [dict(r) for r in conn.execute(
            "SELECT c.id, c.status, c.scheduled_date, c.scheduled_kg, pt.legal_name, rt.commercial_code tipo, "
            "m.net_kg, m.accepted_kg, m.acceptance FROM collections c "
            "JOIN service_contracts sc ON sc.id=c.contract_id "
            "JOIN generator_profiles gp ON gp.id=sc.generator_profile_id "
            "JOIN party_roles pr ON pr.id=gp.party_role_id JOIN parties pt ON pt.id=pr.party_id "
            "LEFT JOIN residue_types rt ON rt.id=c.residue_type_id "
            "LEFT JOIN receipt_measurements m ON m.collection_id=c.id "
            "WHERE sc.company_id=? ORDER BY coalesce(c.scheduled_date,'') DESC LIMIT 25", (company,))]
        # ---------------------------------------------- VALOR DA DESTINAÇÃO
        # Receita de serviços = tonelada ACEITA x preço por tonelada do contrato.
        # Sem isso o painel só conta peso e não diz quanto entra de dinheiro.
        receita = conn.execute(
            "SELECT"
            "  coalesce(SUM(CASE WHEN m.accepted_kg IS NOT NULL THEN"
            "    CAST(m.accepted_kg AS REAL)/1000 * CAST(coalesce(sc.price_per_ton,'0') AS REAL)"
            "    ELSE 0 END),0) realizada,"
            "  coalesce(SUM(CASE WHEN m.accepted_kg IS NOT NULL THEN CAST(m.accepted_kg AS REAL)"
            "    ELSE 0 END),0) base_kg,"
            "  COUNT(*) n"
            " FROM receipt_measurements m JOIN collections c ON c.id=m.collection_id"
            " JOIN service_contracts sc ON sc.id=c.contract_id"
            " WHERE sc.company_id=? AND substr(coalesce(c.scheduled_date,''),1,7)=?",
            (company, period)).fetchone()
        # receita contratada do mês (previsão x preço) e do que ainda não tem preço
        previsao = conn.execute(
            "SELECT coalesce(SUM(CAST(cf.contracted_kg AS REAL)/1000 *"
            "  CAST(coalesce(sc.price_per_ton,'0') AS REAL)),0) v,"
            " coalesce(SUM(CASE WHEN sc.price_per_ton IS NULL OR sc.price_per_ton=''"
            "  THEN CAST(cf.contracted_kg AS REAL) ELSE 0 END),0) sem_preco_kg"
            " FROM contract_forecasts cf JOIN service_contracts sc ON sc.id=cf.contract_id"
            " WHERE sc.company_id=? AND cf.month=? AND sc.status='ACTIVE'",
            (company, period)).fetchone()
        # preço por tipo de resíduo: a média praticada nos contratos ativos
        por_tipo_valor = [dict(r) for r in conn.execute(
            "SELECT rt.commercial_code tipo,"
            "  AVG(CAST(sc.price_per_ton AS REAL)) preco_medio,"
            "  COUNT(*) contratos,"
            "  SUM(CAST(sc.monthly_kg AS REAL))/1000 volume_t"
            " FROM service_contracts sc"
            " LEFT JOIN residue_types rt ON rt.id=sc.residue_type_id"
            " WHERE sc.company_id=? AND sc.status='ACTIVE' AND sc.price_per_ton IS NOT NULL"
            " GROUP BY rt.commercial_code ORDER BY volume_t DESC", (company,))]
        # custo/resultado por contrato: o que entra e o que falta precificar
        contratos_valor = [dict(r) for r in conn.execute(
            "SELECT sc.id, sc.number, pt.legal_name, sc.status, rt.commercial_code tipo,"
            "  CAST(sc.monthly_kg AS REAL)/1000 volume_t, sc.price_per_ton, sc.direction,"
            "  CASE WHEN sc.price_per_ton IS NOT NULL THEN"
            "    CAST(sc.monthly_kg AS REAL)/1000 * CAST(sc.price_per_ton AS REAL) ELSE NULL END receita_mes,"
            "  coalesce((SELECT SUM(CAST(m2.accepted_kg AS REAL))/1000 * CAST(sc.price_per_ton AS REAL)"
            "    FROM receipt_measurements m2 JOIN collections c2 ON c2.id=m2.collection_id"
            "    WHERE c2.contract_id=sc.id AND m2.accepted_kg IS NOT NULL"
            "    AND substr(coalesce(c2.scheduled_date,''),1,7)=?),0) receita_realizada"
            " FROM service_contracts sc"
            " JOIN generator_profiles gp ON gp.id=sc.generator_profile_id"
            " JOIN party_roles pr2 ON pr2.id=gp.party_role_id"
            " JOIN parties pt ON pt.id=pr2.party_id"
            " LEFT JOIN residue_types rt ON rt.id=sc.residue_type_id"
            " WHERE sc.company_id=? AND sc.status IN ('ACTIVE','IN_APPROVAL')"
            " ORDER BY receita_mes DESC NULLS LAST LIMIT 50", (period, company))]
        tanners = conn.execute("SELECT COUNT(DISTINCT party_role_id) c FROM generator_profiles gp "
                               "JOIN party_roles pr ON pr.id=gp.party_role_id WHERE pr.company_id=?",
                               (company,)).fetchone()["c"]
        qualified = conn.execute("SELECT COUNT(*) c FROM generator_profiles gp "
                                 "JOIN party_roles pr ON pr.id=gp.party_role_id "
                                 "WHERE pr.company_id=? AND gp.qualification_status='APTO'",
                                 (company,)).fetchone()["c"]
    finally:
        conn.close()
    target_v = float(target["value"]) if target else None
    acc = recv["a"] or 0
    return jsonify({
        "period": period,
        "kpis": {
            "potential_t": round(potential / 1000, 1),
            "contracted_t": round(contracted / 1000, 1),
            "scheduled_t": round(scheduled / 1000, 1),
            "received_t": round((recv["v"] or 0) / 1000, 1),
            "accepted_t": round(acc / 1000, 1),
            "rejected_t": round((recv["r"] or 0) / 1000, 1),
            "target_t": round(target_v / 1000, 1) if target_v else None,
            "target_pct": (round(acc / target_v * 100, 1) if target_v else None),
            "contract_realization_pct": (round(acc / contracted * 100, 1) if contracted else None),
            "tanners": tanners, "qualified": qualified,
            # ---- valor da destinação
            "receita_t": round((receita["realizada"] or 0), 2),
            "receita_contratada_t": round((previsao["v"] or 0), 2),
            "preco_medio_t": (round((receita["realizada"] or 0) / ((receita["base_kg"] or 0) / 1000), 2)
                              if (receita["base_kg"] or 0) else None),
            "sem_preco_t": round((previsao["sem_preco_kg"] or 0) / 1000, 1),
            "sem_preco_contratos": sum(1 for c in contratos_valor if c["price_per_ton"] is None),
        },
        "by_state": by_state, "by_type": by_type, "pipeline": pipeline,
        "valor_por_tipo": por_tipo_valor, "contratos_valor": contratos_valor,
        "renewals": ren, "recent": recent,
        "note": "Potencial, contratado, programado, recebido e aceito são medições distintas — "
                "nunca somadas entre si.",
    })


@bp.get("/services/opcoes")
@auth_required("generator.read.own", "generator.read.team", "generator.read.all",
               "contract.propose", "collection.write", "receipt.write")
def opcoes():
    """Listas de apoio dos formulários de originação (nunca hardcode na tela)."""
    p = g.principal
    company = _service_company(p)
    conn = get_conn()
    try:
        residues = [dict(r) for r in conn.execute(
            "SELECT id, commercial_code, description FROM residue_types WHERE active=1 "
            "ORDER BY commercial_code").fetchall()]
        receivers = [dict(r) for r in conn.execute(
            "SELECT id, name, city, state FROM business_units WHERE company_id=? AND active=1 "
            "AND kind IN ('RECEIVING','DISPATCH') ORDER BY kind, name", (company,)).fetchall()]
        gen = [dict(r) for r in conn.execute(
            "SELECT gp.id, gp.party_role_id, gp.site_id, gp.qualification_status, gp.residue_type_id, "
            "gp.potential_kg_month, gp.frequency, pt.legal_name "
            "FROM generator_profiles gp JOIN party_roles pr ON pr.id=gp.party_role_id "
            "JOIN parties pt ON pt.id=pr.party_id WHERE pr.company_id=? AND gp.active=1 "
            "ORDER BY pt.legal_name", (company,)).fetchall()]
        tanners = [dict(r) for r in conn.execute(
            "SELECT pr.id, pt.legal_name, pt.document FROM party_roles pr JOIN parties pt "
            "ON pt.id=pr.party_id WHERE pr.company_id=? AND pr.role_type='TANNERY' "
            "ORDER BY pt.legal_name", (company,)).fetchall()]
        sites = [dict(r) for r in conn.execute(
            "SELECT s.id, s.party_id, s.name, s.city, s.state FROM sites s "
            "JOIN party_roles pr ON pr.party_id=s.party_id WHERE pr.company_id=? AND s.active=1",
            (company,)).fetchall()]
    finally:
        conn.close()
    return jsonify({"residue_types": residues, "receiver_units": receivers,
                    "generator_profiles": gen, "tanners": tanners, "sites": sites})


@bp.get("/generator-profiles")
@auth_required("generator.read.own", "generator.read.team", "generator.read.all")
def list_profiles():
    p = g.principal
    company = _company(p, {})
    conn = get_conn()
    try:
        sql = ("SELECT gp.*, pr.state, pt.legal_name, rt.commercial_code tipo, s.city, s.name site_name, "
               "u.name owner_name FROM generator_profiles gp JOIN party_roles pr ON pr.id=gp.party_role_id "
               "JOIN parties pt ON pt.id=pr.party_id LEFT JOIN residue_types rt ON rt.id=gp.residue_type_id "
               "LEFT JOIN sites s ON s.id=gp.site_id LEFT JOIN users u ON u.id=pr.owner_user_id "
               "WHERE pr.company_id=?")
        params = [company]
        allowed = p.allowed_user_ids()
        if allowed is not None:
            sql += f" AND pr.owner_user_id IN ({','.join('?' * len(allowed))})"
            params += allowed
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY pt.legal_name", params)]
        # valor por curtume: o que já gerou de receita e o que tem contrato vivo
        mes = date.today().strftime("%Y-%m")
        for r in rows:
            ctr = conn.execute(
                "SELECT sc.id, sc.number, sc.status, sc.price_per_ton, sc.monthly_kg, "
                "  CAST(sc.monthly_kg AS REAL)/1000 * CAST(coalesce(sc.price_per_ton,'0') AS REAL) receita_mes "
                "FROM service_contracts sc WHERE sc.generator_profile_id=? "
                "AND sc.company_id=? ORDER BY CASE sc.status WHEN 'ACTIVE' THEN 0 ELSE 1 END, "
                "sc.created_at DESC LIMIT 1", (r["id"], company)).fetchone()
            real = conn.execute(
                "SELECT coalesce(SUM(CAST(m.accepted_kg AS REAL)),0) kg, "
                " coalesce(SUM(CASE WHEN sc2.price_per_ton IS NOT NULL THEN "
                "   CAST(m.accepted_kg AS REAL)/1000 * CAST(sc2.price_per_ton AS REAL) ELSE 0 END),0) valor "
                "FROM receipt_measurements m JOIN collections c2 ON c2.id=m.collection_id "
                "JOIN service_contracts sc2 ON sc2.id=c2.contract_id "
                "WHERE sc2.generator_profile_id=? AND substr(coalesce(c2.scheduled_date,''),1,7)=?",
                (r["id"], mes)).fetchone()
            r["contrato_numero"] = ctr["number"] if ctr else None
            r["contrato_status"] = ctr["status"] if ctr else None
            r["preco_contrato"] = ctr["price_per_ton"] if ctr else None
            # preço efetivo do que entrou: o valor realizado dividido pela tonelada aceita
            r["preco_ton"] = (round(float(real["valor"]) / (float(real["kg"]) / 1000), 2)
                              if real and real["kg"] and real["valor"] else
                              (float(ctr["price_per_ton"]) if ctr and ctr["price_per_ton"] else None))
            r["receita_mes"] = ctr["receita_mes"] if ctr else None
            r["aceito_mes_kg"] = real["kg"] if real else 0
            r["valor_mes"] = real["valor"] if real else 0
            r["sem_contrato"] = ctr is None
            r["sem_preco"] = bool(ctr and ctr["price_per_ton"] in (None, "", "0"))
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.post("/generator-profiles")
@auth_required("generator.write")
def create_profile():
    p = g.principal
    b = body()
    company = _company(p, b)
    with tx() as conn:
        if not b.get("party_role_id"):
            raise RuleError("CLIENTE_OBRIGATORIO", "Selecione o curtume.")
        role = conn.execute("SELECT * FROM party_roles WHERE id=?", (b["party_role_id"],)).fetchone()
        if not role or role["company_id"] != company:
            raise RuleError("CLIENTE_INEXISTENTE", "Curtume não encontrado nesta empresa.", status=404)
        if role["role_type"] != "TANNERY":
            raise RuleError("TIPO_INVALIDO", "O perfil de gerador exige que o cliente seja curtume.")
        gid = new_id()
        conn.execute(
            "INSERT INTO generator_profiles(id,party_role_id,site_id,residue_type_id,potential_kg_month,"
            "frequency,seasonality,qualification_status,current_destination,destination_expires,"
            "logistics_restriction,collection_own,carrier,analyses_required,commercial_terms,conditioning,"
            "humidity_notes,technical_notes,active,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
            (gid, b["party_role_id"], b.get("site_id"), b.get("residue_type_id"),
             str(qkg(b.get("potential_kg_month") or 0)), b.get("frequency"), b.get("seasonality"),
             (b.get("qualification_status") or "PENDENTE").upper(), b.get("current_destination"),
             b.get("destination_expires"), b.get("logistics_restriction"),
             1 if b.get("collection_own") else 0, b.get("carrier"),
             1 if b.get("analyses_required") else 0, b.get("commercial_terms"),
             b.get("conditioning"), b.get("humidity_notes"), b.get("technical_notes"),
             utcnow(), utcnow()))
        A.audit(conn, p, company, "generator_profile", gid, "CREATE", after=b,
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": gid}), 201


@bp.patch("/generator-profiles/<gid>")
@auth_required("generator.write")
def update_profile(gid):
    p = g.principal
    b = body()
    with tx() as conn:
        gp = conn.execute("SELECT gp.*, pr.company_id FROM generator_profiles gp "
                          "JOIN party_roles pr ON pr.id=gp.party_role_id WHERE gp.id=?", (gid,)).fetchone()
        if not gp:
            raise RuleError("PERFIL_INEXISTENTE", "Perfil não encontrado.", status=404)
        if not p.can_access_company(gp["company_id"]):
            raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso.", status=403)
        sets, params = [], []
        for k in ("potential_kg_month", "frequency", "seasonality", "qualification_status",
                  "current_destination", "destination_expires", "logistics_restriction", "carrier",
                  "commercial_terms", "conditioning", "humidity_notes", "technical_notes"):
            if k in b:
                sets.append(f"{k}=?")
                params.append(str(qkg(b[k])) if k == "potential_kg_month" and b[k] not in (None, "") else b[k])
        for k in ("collection_own", "analyses_required"):
            if k in b:
                sets.append(f"{k}=?")
                params.append(1 if b[k] else 0)
        if not sets:
            return jsonify({"ok": True})
        params += [utcnow(), gid]
        conn.execute(f"UPDATE generator_profiles SET {', '.join(sets)}, updated_at=? WHERE id=?", params)
        A.audit(conn, p, gp["company_id"], "generator_profile", gid, "UPDATE", after=b,
                ip=request.remote_addr or "")
    return jsonify({"ok": True})


@bp.get("/destination-proposals")
@auth_required("destination_proposal.write", "contract.read.all", "contract.read.own",
               "contract.read.team", "dashboard.director.service")
def list_destination_proposals():
    """Negociações de destinação de Serviços.

    É a etapa entre o potencial do curtume e o contrato: aqui se registra o que
    foi conversado (preço, frete, prazo) e em que ponto a conversa está.
    """
    p = g.principal
    company = _company(p, {})
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT dp.*, pt.legal_name, rt.commercial_code tipo, gp.potential_kg_month, "
            "gp.qualification_status, gp.frequency, u.name owner_name, "
            "sc.number contract_number, sc.status contract_status, sc.id contract_id "
            "FROM destination_proposals dp "
            "JOIN generator_profiles gp ON gp.id=dp.generator_profile_id "
            "JOIN party_roles pr ON pr.id=gp.party_role_id "
            "JOIN parties pt ON pt.id=pr.party_id "
            "LEFT JOIN residue_types rt ON rt.id=gp.residue_type_id "
            "LEFT JOIN users u ON u.id=dp.created_by "
            "LEFT JOIN service_contracts sc ON sc.proposal_id=dp.id "
            "WHERE dp.company_id=? ORDER BY dp.created_at DESC LIMIT 200", (company,))]
        for r in rows:
            r["sem_contrato_ativo"] = any(
                x["generator_profile_id"] == r["generator_profile_id"] and x["status"] == "ACTIVE"
                for x in conn.execute("SELECT generator_profile_id, status FROM service_contracts "
                                      "WHERE company_id=?", (company,)).fetchall())
    finally:
        conn.close()
    return jsonify({"items": rows})


# DRAFT preparando · SUBMITTED enviada · SUBMITTED->APPROVED aceita ·
# APPROVED->ACTIVE convertida em contrato · RETURNED devolvida · REJECTED recusada
FLUXO_PROPOSTA = {
    "DRAFT": {"SUBMITTED", "CANCELED"},
    "SUBMITTED": {"APPROVED", "RETURNED", "REJECTED"},
    "RETURNED": {"DRAFT", "SUBMITTED", "REJECTED"},
    "APPROVED": {"ACTIVE", "RETURNED"},
    "REJECTED": set(), "ACTIVE": set(), "EXPIRED": set(),
}


@bp.post("/destination-proposals/<pid>/status")
@auth_required("destination_proposal.write")
def destination_proposal_status(pid):
    p = g.principal
    b = body()
    novo = (b.get("status") or "").upper()
    company = _company(p, {})
    with tx() as conn:
        dp = conn.execute("SELECT * FROM destination_proposals WHERE id=? AND company_id=?",
                          (pid, company)).fetchone()
        if not dp:
            raise RuleError("PROPOSTA_INEXISTENTE", "Proposta não encontrada.", status=404)
        if novo not in FLUXO_PROPOSTA.get(dp["status"], set()):
            raise RuleError("TRANSICAO_INVALIDA",
                            f"Não é possível passar de {dp['status']} para {novo}.")
        if novo == "REJECTED" and not (b.get("reason") or "").strip():
            raise RuleError("MOTIVO_OBRIGATORIO", "Informe o motivo da recusa.")
        conn.execute("UPDATE destination_proposals SET status=?, updated_at=?, "
                     "terms_json=? WHERE id=?",
                     (novo, utcnow(),
                      json.dumps({**json.loads(dp["terms_json"] or "{}"),
                                  **({"motivo_recusa": b.get("reason")} if b.get("reason") else {})},
                                 default=str), pid))
        A.audit(conn, p, company, "destination_proposal", pid, "STATUS",
                before={"status": dp["status"]}, after={"status": novo, "motivo": b.get("reason")})
    return jsonify({"ok": True, "status": novo})


@bp.post("/destination-proposals/<pid>/convert")
@auth_required("contract.propose")
def destination_proposal_convert(pid):
    """Aceita a negociação e gera o CONTRATO de destinação, em rascunho."""
    p = g.principal
    company = _company(p, {})
    with tx() as conn:
        dp = conn.execute("SELECT * FROM destination_proposals WHERE id=? AND company_id=?",
                          (pid, company)).fetchone()
        if not dp:
            raise RuleError("PROPOSTA_INEXISTENTE", "Proposta não encontrada.", status=404)
        if dp["status"] != "APPROVED":
            raise RuleError("PROPOSTA_NAO_ACEITA",
                            "Só proposta ACEITA gera contrato. Marque como aceita primeiro.")
        ja = conn.execute("SELECT id, number FROM service_contracts WHERE proposal_id=?",
                          (pid,)).fetchone()
        if ja:
            raise RuleError("CONTRATO_JA_EXISTE",
                            f"Esta negociação já gerou o contrato {ja['number']}.", status=409)
        gp = conn.execute("SELECT * FROM generator_profiles WHERE id=?",
                          (dp["generator_profile_id"],)).fetchone()
        if conn.execute("SELECT 1 FROM service_contracts WHERE company_id=? AND status='ACTIVE' "
                        "AND generator_profile_id=? AND residue_type_id IS ?",
                        (company, gp["id"], gp["residue_type_id"])).fetchone():
            raise RuleError("CONTRATO_CONFLITANTE",
                            "Já existe contrato ativo para esta unidade e tipo. "
                            "Suspenda o anterior antes de criar outro.", status=409)
        ano = utcnow()[:4]
        seq = conn.execute("SELECT COUNT(*) c FROM service_contracts WHERE company_id=?",
                           (company,)).fetchone()["c"] + 1
        numero = f"SRV-{ano}{utcnow()[5:7]}-{seq:03d}"
        cid = new_id()
        conn.execute(
            "INSERT INTO service_contracts(id,company_id,proposal_id,generator_profile_id,"
            "residue_type_id,receiver_unit_id,number,status,monthly_kg,starts_on,direction,"
            "price_per_ton,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,'DRAFT',?,?,?,?,?,?)",
            (cid, company, pid, gp["id"], gp["residue_type_id"],
             _receptora(conn, company), numero, str(qkg(dp["predicted_kg_month"] or 0)),
             utcnow()[:10], dp["pricing_direction"], dp["price_per_ton"],
             utcnow(), utcnow()))
        conn.execute("UPDATE destination_proposals SET status='ACTIVE', updated_at=? WHERE id=?",
                     (utcnow(), pid))
        A.audit(conn, p, company, "service_contract", cid, "CREATE",
                after={"de_negociacao": pid, "numero": numero})
    return jsonify({"ok": True, "contract_id": cid, "number": numero}), 201


def _receptora(conn, company):
    r = conn.execute("SELECT id FROM business_units WHERE company_id=? AND active=1 "
                     "AND kind='RECEIVING' ORDER BY name LIMIT 1", (company,)).fetchone()
    return r["id"] if r else None


@bp.post("/destination-proposals")
@auth_required("destination_proposal.write")
def create_destination_proposal():
    p = g.principal
    b = body()
    company = _company(p, b)
    with tx() as conn:
        gp = conn.execute("SELECT gp.*, pr.company_id FROM generator_profiles gp "
                          "JOIN party_roles pr ON pr.id=gp.party_role_id WHERE gp.id=?",
                          (b.get("generator_profile_id"),)).fetchone()
        if not gp or gp["company_id"] != company:
            raise RuleError("PERFIL_INEXISTENTE", "Perfil de gerador não encontrado.", status=404)
        if gp["qualification_status"] == "BLOQUEADO" and not b.get("force_reason"):
            raise RuleError("QUALIFICACAO_BLOQUEADA",
                            "Unidade bloqueada tecnicamente. Nenhum lote é encaminhado sem liberação "
                            "do responsável técnico.")
        if not b.get("pricing_direction"):
            raise RuleError("CONDICAO_OBRIGATORIA",
                            "Diga quem paga a destinação: gerador, ITL ou sem cobrança.")
        pid = new_id()
        conn.execute(
            "INSERT INTO destination_proposals(id,company_id,generator_profile_id,version,status,"
            "predicted_kg_month,pricing_direction,price_per_ton,freight_policy,terms_json,valid_until,"
            "created_by,created_at,updated_at) VALUES(?,?,?,1,'DRAFT',?,?,?,?,?,?,?,?,?)",
            (pid, company, b["generator_profile_id"], str(qkg(b.get("predicted_kg_month") or 0)),
             b.get("pricing_direction"), str(money(b.get("price_per_ton"))) if b.get("price_per_ton") else None,
             b.get("freight_policy"), json.dumps(b.get("terms") or {}, default=str),
             b.get("valid_until") or (date.today() + timedelta(days=30)).isoformat(),
             p.user_id, utcnow(), utcnow()))
        A.audit(conn, p, company, "destination_proposal", pid, "CREATE", after=b,
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": pid}), 201


@bp.get("/service-contracts")
@auth_required("contract.read.own", "contract.read.team", "contract.read.all")
def list_contracts():
    p = g.principal
    company = _company(p, {})
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT sc.*, pt.legal_name, rt.commercial_code tipo, bu.name receiver "
            "FROM service_contracts sc JOIN generator_profiles gp ON gp.id=sc.generator_profile_id "
            "JOIN party_roles pr ON pr.id=gp.party_role_id JOIN parties pt ON pt.id=pr.party_id "
            "LEFT JOIN residue_types rt ON rt.id=sc.residue_type_id "
            "LEFT JOIN business_units bu ON bu.id=sc.receiver_unit_id "
            "WHERE sc.company_id=? ORDER BY sc.created_at DESC", (company,))]
        for r in rows:
            r["forecast"] = [dict(f) for f in conn.execute(
                "SELECT month, contracted_kg FROM contract_forecasts WHERE contract_id=? ORDER BY month",
                (r["id"],))]
            r["collections"] = conn.execute(
                "SELECT COUNT(*) c FROM collections WHERE contract_id=?", (r["id"],)).fetchone()["c"]
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.post("/service-contracts")
@auth_required("contract.propose", "contract.approve")
def create_contract():
    p = g.principal
    b = body()
    company = _company(p, b)
    with tx() as conn:
        gp = conn.execute("SELECT gp.*, pr.company_id FROM generator_profiles gp "
                          "JOIN party_roles pr ON pr.id=gp.party_role_id WHERE gp.id=?",
                          (b.get("generator_profile_id"),)).fetchone()
        if not gp or gp["company_id"] != company:
            raise RuleError("PERFIL_INEXISTENTE", "Perfil não encontrado.", status=404)
        # um contrato ativo por unidade geradora + tipo (evita conflito silencioso)
        active = conn.execute(
            "SELECT number FROM service_contracts WHERE generator_profile_id=? AND residue_type_id IS ? "
            "AND status='ACTIVE'", (b["generator_profile_id"], b.get("residue_type_id"))).fetchone()
        if active:
            raise RuleError("CONTRATO_CONFLITANTE",
                            f"Já existe contrato ativo ({active['number']}) para esta unidade e tipo. "
                            "Suspenda o anterior antes de criar outro.", status=409)
        cid = new_id()
        number = f"SRV-{date.today():%Y%m}-{conn.execute('SELECT COUNT(*) c FROM service_contracts').fetchone()['c'] + 1:03d}"
        conn.execute(
            "INSERT INTO service_contracts(id,company_id,proposal_id,generator_profile_id,receiver_unit_id,"
            "residue_type_id,number,status,starts_on,ends_on,monthly_kg,direction,price_per_ton,terms_json,"
            "revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
            (cid, company, b.get("proposal_id"), b["generator_profile_id"], b.get("receiver_unit_id"),
             b.get("residue_type_id"), number, "DRAFT", b.get("starts_on") or date.today().isoformat(),
             b.get("ends_on"), str(qkg(b.get("monthly_kg") or 0)), b.get("direction"),
             str(money(b.get("price_per_ton"))) if b.get("price_per_ton") else None,
             json.dumps(b.get("terms") or {}, default=str), utcnow(), utcnow()))
        previsao = b.get("forecast") or []
        if not previsao and b.get("months"):
            # gera a previsão mensal a partir do volume e da duração do contrato
            from datetime import date as _d
            ini = _d.fromisoformat(b.get("starts_on") or _d.today().isoformat())
            for i in range(int(b["months"])):
                y, m = ini.year + (ini.month - 1 + i) // 12, (ini.month - 1 + i) % 12 + 1
                previsao.append({"month": f"{y:04d}-{m:02d}",
                                 "contracted_kg": b.get("monthly_kg"),
                                 "basis": "volume informado × duração"})
        for f in previsao:
            conn.execute("INSERT OR REPLACE INTO contract_forecasts(id,contract_id,month,contracted_kg,"
                         "basis,version) VALUES(?,?,?,?,?,1)",
                         (new_id(), cid, f["month"], str(qkg(f["contracted_kg"])), f.get("basis")))
        A.audit(conn, p, company, "service_contract", cid, "CREATE", after={"number": number},
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": cid, "number": number}), 201


@bp.patch("/service-contracts/<cid>")
@auth_required("contract.propose", "destination_proposal.write")
def update_contract(cid):
    """Corrige o contrato vivo: preço, volume, condição, prazo.

    Sem isso, contrato criado sem preço ficava para sempre fora da receita —
    o peso era contado e o dinheiro nunca aparecia.
    """
    p = g.principal
    b = body()
    company = _company(p, {})
    permitido = {"monthly_kg", "price_per_ton", "direction", "receiver_unit_id",
                 "residue_type_id", "starts_on", "ends_on", "terms"}
    campos = {k: v for k, v in b.items() if k in permitido}
    if not campos:
        raise RuleError("NADA_PARA_ALTERAR", "Nenhum campo informado.")
    with tx() as conn:
        sc = conn.execute("SELECT * FROM service_contracts WHERE id=? AND company_id=?",
                          (cid, company)).fetchone()
        if not sc:
            raise RuleError("CONTRATO_INEXISTENTE", "Contrato não encontrado.", status=404)
        if sc["status"] == "CANCELED":
            raise RuleError("CONTRATO_CANCELADO", "Contrato cancelado não é editado.")
        sets, vals = [], []
        for k, v in campos.items():
            if k == "terms":
                sets.append("terms_json=?"); vals.append(json.dumps(v, default=str))
            elif k == "monthly_kg":
                if float(qkg(v)) <= 0:
                    raise RuleError("VOLUME_INVALIDO", "O volume mensal precisa ser maior que zero.")
                sets.append("monthly_kg=?"); vals.append(str(qkg(v)))
            elif k == "price_per_ton":
                if v in (None, "", 0, "0"):
                    sets.append("price_per_ton=NULL"); 
                else:
                    if float(money(v)) < 0:
                        raise RuleError("PRECO_INVALIDO", "Preço não pode ser negativo.")
                    sets.append("price_per_ton=?"); vals.append(str(money(v)))
            else:
                sets.append(k + "=?"); vals.append(v)
        sets.append("updated_at=?"); vals.append(utcnow())
        vals.append(cid)
        conn.execute("UPDATE service_contracts SET " + ", ".join(sets) + " WHERE id=?", vals)
        # preço novo vale para as previsões ainda em aberto (mês corrente em diante)
        if "price_per_ton" in campos:
            conn.execute(
                "UPDATE contract_forecasts SET basis=? WHERE contract_id=? "
                "AND month >= substr(?,1,7)",
                ("preço reajustado em " + utcnow()[:10], cid, utcnow()))
        A.audit(conn, p, company, "service_contract", cid, "UPDATE",
                before={k: sc[k] for k in campos if k in sc.keys()}, after=campos)
    return jsonify({"ok": True})


@bp.post("/service-contracts/<cid>/status")
@auth_required("contract.propose", "contract.approve")
def contract_status(cid):
    p = g.principal
    b = body()
    new = (b.get("status") or "").upper()
    allowed = {"DRAFT": {"IN_APPROVAL", "CANCELED"}, "IN_APPROVAL": {"ACTIVE", "DRAFT", "CANCELED"},
               "ACTIVE": {"SUSPENDED", "EXPIRED", "CANCELED"}, "SUSPENDED": {"ACTIVE", "CANCELED"},
               "EXPIRED": {"ACTIVE", "CANCELED"}, "CANCELED": set()}
    with tx() as conn:
        c = conn.execute("SELECT * FROM service_contracts WHERE id=?", (cid,)).fetchone()
        if not c:
            raise RuleError("CONTRATO_INEXISTENTE", "Contrato não encontrado.", status=404)
        if new not in allowed.get(c["status"], set()):
            raise RuleError("TRANSICAO_INVALIDA", f"Não é possível passar de {c['status']} para {new}.")
        if new == "ACTIVE" and not (p.has("contract.approve") or p.has("contract.propose")):
            raise RuleError("FORBIDDEN", "Sem permissão para ativar contrato.", status=403)
        conn.execute("UPDATE service_contracts SET status=?, approved_by=?, approved_at=?, updated_at=? "
                     "WHERE id=?",
                     (new, p.user_id if new == "ACTIVE" else c["approved_by"],
                      utcnow() if new == "ACTIVE" else c["approved_at"], utcnow(), cid))
        A.audit(conn, p, c["company_id"], "service_contract", cid, "STATUS",
                before={"status": c["status"]}, after={"status": new}, reason=b.get("reason"),
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "status": new})


# ---------------------------------------------------------------- coletas
@bp.get("/collections")
@auth_required("collection.read.own", "collection.read.team", "collection.read.all")
def list_collections():
    p = g.principal
    company = _company(p, {})
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT c.*, sc.number contrato, sc.price_per_ton, pt.legal_name, "
            "rt.commercial_code tipo, "
            "m.net_kg, m.accepted_kg, m.acceptance, m.id measurement_id, "
            "CASE WHEN m.accepted_kg IS NOT NULL AND sc.price_per_ton IS NOT NULL "
            "THEN CAST(m.accepted_kg AS REAL)/1000 * CAST(sc.price_per_ton AS REAL) END valor "
            "FROM collections c JOIN service_contracts sc ON sc.id=c.contract_id "
            "JOIN generator_profiles gp ON gp.id=sc.generator_profile_id "
            "JOIN party_roles pr ON pr.id=gp.party_role_id JOIN parties pt ON pt.id=pr.party_id "
            "LEFT JOIN residue_types rt ON rt.id=c.residue_type_id "
            "LEFT JOIN receipt_measurements m ON m.collection_id=c.id "
            "WHERE sc.company_id=? ORDER BY coalesce(c.scheduled_date,'') DESC LIMIT 200", (company,))]
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.post("/collections")
@auth_required("collection.write", "contract.propose")
def create_collection():
    p = g.principal
    b = body()
    with tx() as conn:
        c = conn.execute("SELECT * FROM service_contracts WHERE id=?", (b.get("contract_id"),)).fetchone()
        if not c:
            raise RuleError("CONTRATO_INEXISTENTE", "Contrato não encontrado.", status=404)
        if c["status"] != "ACTIVE":
            raise RuleError("CONTRATO_INATIVO", "Só contrato ativo gera coleta.")
        gp = conn.execute("SELECT * FROM generator_profiles WHERE id=?",
                          (c["generator_profile_id"],)).fetchone()
        if gp["qualification_status"] in ("BLOQUEADO", "PENDENTE", "EM_ANALISE"):
            raise RuleError("QUALIFICACAO_PENDENTE",
                            f"Unidade em qualificação '{gp['qualification_status']}'. "
                            "Coleta exige unidade apta — sem peso fictício.",
                            {"qualification_status": gp["qualification_status"]})
        cid = new_id()
        conn.execute("INSERT INTO collections(id,contract_id,residue_type_id,origin_site_id,receiver_unit_id,"
                     "carrier,scheduled_date,scheduled_kg,status,window_end,notes,created_at,updated_at) "
                     "VALUES(?,?,?,?,?,?,?,?,'PROGRAMADA',?,?,?,?)",
                     (cid, c["id"], b.get("residue_type_id") or c["residue_type_id"], gp["site_id"],
                      b.get("receiver_unit_id") or c["receiver_unit_id"], b.get("carrier"),
                      b.get("scheduled_date") or date.today().isoformat(),
                      str(qkg(b.get("scheduled_kg") or 0)), b.get("window_end"), b.get("notes"),
                      utcnow(), utcnow()))
        A.audit(conn, p, c["company_id"], "collection", cid, "CREATE", after=b,
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": cid}), 201


@bp.post("/collections/<cid>/receipt")
@auth_required("receipt.write")
def register_receipt(cid):
    """Pesagem só pela Operação. Aceito nunca passa do recebido (E33)."""
    p = g.principal
    b = body()
    dup = b.get("duplicate_ref")
    with tx() as conn:
        c = conn.execute("SELECT c.*, sc.company_id FROM collections c JOIN service_contracts sc "
                         "ON sc.id=c.contract_id WHERE c.id=?", (cid,)).fetchone()
        if not c:
            raise RuleError("COLETA_INEXISTENTE", "Coleta não encontrada.", status=404)
        if dup:
            ex = conn.execute("SELECT id FROM receipt_measurements WHERE duplicate_ref=?", (dup,)).fetchone()
            if ex:
                raise RuleError("PESAGEM_DUPLICADA",
                                "Esta pesagem já foi registrada (mesma referência). "
                                "Não contamos duas vezes.", {"measurement_id": ex["id"]}, status=409)
        gross = b.get("gross_kg")
        tare = b.get("tare_kg")
        net = b.get("net_kg")
        if net in (None, "") and gross not in (None, "") and tare not in (None, ""):
            net = str(qkg(Decimal(str(gross)) - Decimal(str(tare))))
        if net in (None, ""):
            raise RuleError("PESO_OBRIGATORIO", "Informe o peso líquido ou bruto e tara.")
        net = qkg(net)
        if net <= 0:
            raise RuleError("PESO_INVALIDO", "Peso líquido precisa ser maior que zero.")
        acc = b.get("accepted_kg")
        accd = qkg(acc) if acc not in (None, "") else None
        if accd is not None and accd > net:
            raise RuleError("ACEITE_MAIOR_QUE_RECEBIDO",
                            f"Aceito ({accd} kg) não pode exceder o recebido ({net} kg). "
                            "Corrija a pesagem com auditoria.")
        acceptance = (b.get("acceptance") or "PENDENTE").upper()
        if acceptance not in ("PENDENTE", "ACEITO", "ACEITO_PARCIAL", "RECUSADO"):
            raise RuleError("ACEITE_INVALIDO", "Situação de aceite inválida.")
        mid = new_id()
        conn.execute(
            "INSERT INTO receipt_measurements(id,collection_id,measured_at,gross_kg,tare_kg,net_kg,"
            "accepted_kg,acceptance,duplicate_ref,lot,transport_doc,responsible_user_id,deviation_kg,"
            "deviation_reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (mid, cid, b.get("measured_at") or utcnow(), str(qkg(gross)) if gross not in (None, "") else None,
             str(qkg(tare)) if tare not in (None, "") else None, str(net),
             str(accd) if accd is not None else None, acceptance, dup, b.get("lot"),
             b.get("transport_doc"), p.user_id,
             str(qkg(Decimal(str(c["scheduled_kg"] or 0)) - net)) if c["scheduled_kg"] else None,
             b.get("deviation_reason"), utcnow()))
        st = {"PENDENTE": "EM_ANALISE", "ACEITO": "ACEITA_TOTAL",
              "ACEITO_PARCIAL": "ACEITA_PARCIAL", "RECUSADO": "RECUSADA"}[acceptance]
        conn.execute("UPDATE collections SET status=?, completed_at=?, updated_at=? WHERE id=?",
                     (st, utcnow(), utcnow(), cid))
        if c["scheduled_kg"] and Decimal(str(c["scheduled_kg"])) > 0:
            dev = abs(Decimal(str(c["scheduled_kg"])) - net) / Decimal(str(c["scheduled_kg"])) * 100
            if dev > 10:
                conn.execute("INSERT INTO notifications(id,user_id,company_id,kind,title,body,ref_entity,"
                             "ref_id,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                             (new_id(), p.user_id, c["company_id"], "DIVERGENCIA_PESO",
                              "Divergência de peso na coleta",
                              f"Programado {c['scheduled_kg']} kg × recebido {net} kg "
                              f"({dev.quantize(Decimal('0.1'))}%).", "collection", cid, utcnow()))
        A.audit(conn, p, c["company_id"], "receipt_measurement", mid, "CREATE",
                after={"net_kg": str(net), "accepted_kg": str(accd), "acceptance": acceptance},
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "id": mid, "net_kg": str(net), "status": st}), 201


@bp.post("/collections/<cid>/status")
@auth_required("collection.write")
def collection_status(cid):
    p = g.principal
    b = body()
    new = (b.get("status") or "").upper()
    valid = {"PROGRAMADA": {"EM_TRANSITO", "CANCELADA"}, "EM_TRANSITO": {"RECEBIDA", "CANCELADA"},
             "RECEBIDA": {"EM_ANALISE", "ACEITA_TOTAL", "ACEITA_PARCIAL", "RECUSADA"},
             "EM_ANALISE": {"ACEITA_TOTAL", "ACEITA_PARCIAL", "RECUSADA"}, "ACEITA_PARCIAL": set(),
             "ACEITA_TOTAL": set(), "RECUSADA": set(), "CANCELADA": set()}
    with tx() as conn:
        c = conn.execute("SELECT c.*, sc.company_id FROM collections c JOIN service_contracts sc "
                         "ON sc.id=c.contract_id WHERE c.id=?", (cid,)).fetchone()
        if not c:
            raise RuleError("COLETA_INEXISTENTE", "Coleta não encontrada.", status=404)
        if new not in valid.get(c["status"], set()):
            raise RuleError("TRANSICAO_INVALIDA", f"De {c['status']} para {new} não é permitido.")
        conn.execute("UPDATE collections SET status=?, updated_at=? WHERE id=?", (new, utcnow(), cid))
        A.audit(conn, p, c["company_id"], "collection", cid, "STATUS",
                before={"status": c["status"]}, after={"status": new}, reason=b.get("reason"),
                ip=request.remote_addr or "")
    return jsonify({"ok": True, "status": new})
