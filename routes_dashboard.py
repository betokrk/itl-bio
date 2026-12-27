"""Painéis: Industrial do vendedor, coordenação, diretoria e balanço integrado."""
from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, g, jsonify, request

from db import get_conn, money, new_id, tx, utcnow
from engines import RuleError
from guard import auth_required, body

bp = Blueprint("dashboards", __name__, url_prefix="/api/v1")

MONTHS = ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11", "12"]


def _period_range(period: str | None):
    p = period or date.today().strftime("%Y-%m")
    y, m = p.split("-")
    start = f"{p}-01"
    ny, nm = (int(y) + 1, 1) if m == "12" else (int(y), int(m) + 1)
    end = f"{ny:04d}-{nm:02d}-01"
    return start, end, p


def _scope_filter(p, alias="so"):
    allowed = p.allowed_user_ids()
    if allowed is None:
        return "", []
    return f" AND {alias}.rc_user_id IN ({','.join('?' * len(allowed))})", list(allowed)


@bp.get("/dashboard/industrial")
@auth_required("dashboard.seller", "dashboard.coord", "dashboard.director", "dashboard.integrated",
               "dashboard.admin")
def industrial_dashboard():
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    start, end, period = _period_range(request.args.get("period"))
    conn = get_conn()
    try:
        sc, sp = _scope_filter(p)
        base = (f"FROM sales_orders so LEFT JOIN order_revisions r ON r.order_id=so.id "
                f"AND r.revision=so.current_revision WHERE so.company_id=? {sc}")
        kpi = conn.execute(
            f"SELECT COUNT(*) n, coalesce(SUM(CAST(r.grand_total AS REAL)),0) total, "
            f"coalesce(SUM(CAST(r.total_kg AS REAL)),0) kg "
            f"{base} AND so.status IN ('APPROVED','IN_PROCESS','INVOICED','DELIVERED','COMPLETED') "
            f"AND substr(so.created_at,1,7)=?", [company] + sp + [period]).fetchone()
        pending = conn.execute(
            f"SELECT COUNT(*) n {base} AND so.status IN ('DRAFT','IN_APPROVAL','AWAITING_ADMIN',"
            f"'PENDING_GATES','PENDING_REVALIDATION')", [company] + sp).fetchone()["n"]
        by_status = [dict(r) for r in conn.execute(
            f"SELECT so.status, COUNT(*) n {base} GROUP BY so.status", [company] + sp)]
        series = []
        for i in range(5, -1, -1):
            y, m = date.today().year, date.today().month - i
            while m <= 0:
                m += 12
                y -= 1
            per = f"{y:04d}-{m:02d}"
            row = conn.execute(
                f"SELECT coalesce(SUM(CAST(r.grand_total AS REAL)),0) t, coalesce(SUM(CAST(r.total_kg AS REAL)),0) kg "
                f"{base} AND so.status IN ('APPROVED','IN_PROCESS','INVOICED','DELIVERED','COMPLETED') "
                f"AND substr(so.created_at,1,7)=?", [company] + sp + [per]).fetchone()
            tgt = conn.execute("SELECT value, unit FROM targets WHERE company_id=? AND period=? "
                               "AND metric IN ('REVENUE','REVENUE_BRL') AND version=1 "
                               "ORDER BY created_at DESC LIMIT 1", (company, per)).fetchone()
            series.append({"month": per, "revenue": round(row["t"], 2), "kg": round(row["kg"], 1),
                           "target": float(tgt["value"]) if tgt else None})
        funnel = [dict(r) for r in conn.execute(
            "SELECT stage, COUNT(*) n, coalesce(SUM(CAST(amount AS REAL)),0) v FROM opportunities "
            "WHERE company_id=? AND status IN ('OPEN','WON') GROUP BY stage",
            (company,))]
        targets = [dict(r) for r in conn.execute(
            "SELECT metric, scope_type, scope_value, value, unit FROM targets WHERE company_id=? "
            "AND period=? AND version=1", (company, period))]
        allowed_c = p.allowed_user_ids()
        cfilter, cparams = "", []
        if allowed_c is not None:
            cfilter = f" AND ca.rc_user_id IN ({','.join('?' * len(allowed_c))})"
            cparams = list(allowed_c)
        comm = conn.execute(
            "SELECT coalesce(SUM(CAST(ca.amount AS REAL)),0) v FROM commission_accruals ca "
            "WHERE ca.state IN ('ESTIMATED','ELIGIBLE')" + cfilter, cparams).fetchone()["v"]
        comm_paid = conn.execute(
            "SELECT coalesce(SUM(CAST(ca.amount AS REAL)),0) v FROM commission_accruals ca "
            "WHERE ca.state IN ('ACCRUED','PAID')" + cfilter, cparams).fetchone()["v"]
        top = [dict(r) for r in conn.execute(
            f"SELECT u.name, coalesce(SUM(CAST(r.grand_total AS REAL)),0) v, COUNT(*) n "
            f"FROM sales_orders so JOIN users u ON u.id=so.rc_user_id "
            f"LEFT JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
            f"WHERE so.company_id=? AND so.status IN ('APPROVED','INVOICED','DELIVERED','COMPLETED') "
            f"AND substr(so.created_at,1,7)=? GROUP BY u.name ORDER BY v DESC LIMIT 8",
            (company, period))]
        actions = [dict(r) for r in conn.execute(
            "SELECT n.* FROM notifications n WHERE n.user_id=? AND n.read_at IS NULL "
            "ORDER BY n.created_at DESC LIMIT 8", (p.user_id,))]
        if not actions:
            # sem notificação: mostra o que realmente precisa de decisão no escopo
            for o in conn.execute(
                    "SELECT so.id, so.number, so.status, pt.legal_name, r.grand_total "
                    "FROM sales_orders so JOIN party_roles pr ON pr.id=so.party_role_id "
                    "JOIN parties pt ON pt.id=pr.party_id "
                    "LEFT JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
                    "WHERE so.company_id=? AND so.status IN ('IN_APPROVAL','AWAITING_ADMIN',"
                    "'PENDING_GATES') ORDER BY so.updated_at DESC LIMIT 5", (company,)):
                actions.append({"title": "Pedido " + o["number"] + " aguardando decisão",
                                "body": o["legal_name"] + " · " + str(o["grand_total"]),
                                "ref_entity": "sales_order", "ref_id": o["id"],
                                "created_at": utcnow(), "kind": "PENDENCIA"})
        tgt_rev = next((float(t["value"]) for t in targets if t["metric"] in ("REVENUE", "REVENUE_BRL")), None)
        tgt_kg = next((float(t["value"]) for t in targets if t["metric"] in ("VOLUME", "VOLUME_KG")), None)
    finally:
        conn.close()
    return jsonify({
        "period": period,
        "kpis": {
            "revenue": round(kpi["total"], 2), "orders": kpi["n"], "kg": round(kpi["kg"], 1),
            "tons": round(kpi["kg"] / 1000, 1),
            "target_revenue": tgt_rev,
            "target_pct": round(kpi["total"] / tgt_rev * 100, 1) if tgt_rev else None,
            "target_kg": tgt_kg,
            "target_kg_pct": round(kpi["kg"] / tgt_kg * 100, 1) if tgt_kg else None,
            "pending_orders": pending,
            "commission_forecast": round(comm, 2),
            "commission_accrued": round(comm_paid, 2),
            "ticket_medio": round(kpi["total"] / kpi["n"], 2) if kpi["n"] else 0,
        },
        "by_status": by_status, "series": series, "funnel": funnel,
        "targets": targets, "ranking": top, "actions": actions,
        "scope": p.scope_kind(company),
    })


@bp.get("/dashboard/integrated")
@auth_required("dashboard.integrated", "dashboard.director", "dashboard.admin")
def integrated_dashboard():
    """
    Balanço entre originação e demanda. Não converte 1 t de resíduo em 1 t de
    fertilizante sem coeficiente validado (E36).
    """
    p = g.principal
    period = request.args.get("period") or date.today().strftime("%Y-%m")
    conn = get_conn()
    try:
        comps = [dict(r) for r in conn.execute("SELECT id, trade_name, business_type FROM companies").fetchall()]
        ind = next((c["id"] for c in comps if c["business_type"] == "INDUSTRIAL"), None)
        srv = next((c["id"] for c in comps if c["business_type"] == "SERVICE"), None)
        demand = conn.execute(
            "SELECT coalesce(SUM(CAST(r.total_kg AS REAL)),0) kg FROM sales_orders so "
            "JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
            "WHERE so.company_id=? AND so.status IN ('APPROVED','IN_PROCESS','INVOICED','DELIVERED') "
            "AND substr(so.created_at,1,7)=?", (ind, period)).fetchone()["kg"]
        supply = conn.execute(
            "SELECT coalesce(SUM(CAST(m.accepted_kg AS REAL)),0) kg FROM receipt_measurements m "
            "JOIN collections c ON c.id=m.collection_id JOIN service_contracts sc ON sc.id=c.contract_id "
            "WHERE sc.company_id=? AND substr(coalesce(c.scheduled_date,''),1,7)=?", (srv, period)).fetchone()["kg"]
        conv = conn.execute("SELECT * FROM industrial_conversion_configs WHERE active=1 AND "
                            "validated_at IS NOT NULL").fetchall()
        curvas = []
        for i in range(5, -1, -1):
            y, m = date.today().year, date.today().month - i
            while m <= 0:
                m += 12
                y -= 1
            per = f"{y:04d}-{m:02d}"
            d = conn.execute(
                "SELECT coalesce(SUM(CAST(r.total_kg AS REAL)),0) kg FROM sales_orders so "
                "JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
                "WHERE so.company_id=? AND so.status IN ('APPROVED','IN_PROCESS','INVOICED','DELIVERED') "
                "AND substr(so.created_at,1,7)=?", (ind, per)).fetchone()["kg"]
            s = conn.execute(
                "SELECT coalesce(SUM(CAST(m.accepted_kg AS REAL)),0) kg FROM receipt_measurements m "
                "JOIN collections c ON c.id=m.collection_id JOIN service_contracts sc ON sc.id=c.contract_id "
                "WHERE sc.company_id=? AND substr(coalesce(c.scheduled_date,''),1,7)=?", (srv, per)).fetchone()["kg"]
            curvas.append({"month": per, "demand_t": round(d / 1000, 1), "supply_t": round(s / 1000, 1)})
        pend = [dict(r) for r in conn.execute(
            "SELECT so.id, so.number, so.status, pt.legal_name, r.grand_total, r.needs_director "
            "FROM sales_orders so JOIN party_roles pr ON pr.id=so.party_role_id "
            "JOIN parties pt ON pt.id=pr.party_id "
            "LEFT JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
            "WHERE so.status IN ('IN_APPROVAL','AWAITING_ADMIN','PENDING_GATES') "
            "ORDER BY so.updated_at LIMIT 10").fetchall()]
    finally:
        conn.close()
    coverage = None
    if conv and demand:
        coverage = None  # exige coeficientes por tipo/produto; ver bloco abaixo
    return jsonify({
        "period": period,
        "kpis": {"demand_t": round(demand / 1000, 1), "supply_t": round(supply / 1000, 1)},
        "curves": curvas,
        "conversion": {"configured": len(conv) > 0, "rules": [dict(c) for c in conv],
                       "coverage": coverage,
                       "message": ("Conversão não configurada: as curvas são exibidas lado a lado, "
                                   "sem equivalência 1:1 entre resíduo e fertilizante."
                                   if not conv else
                                   "Coeficientes cadastrados, mas cobertura exige estoque e capacidade "
                                   "validados pela Industrial.")},
        "pending_approvals": pend,
        "companies": comps,
    })


@bp.get("/targets")
@auth_required("target.read.team", "target.read.all", "target.write", "dashboard.coord")
def list_targets():
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    conn = get_conn()
    try:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM targets WHERE company_id=? ORDER BY period DESC, metric", (company,))]
    finally:
        conn.close()
    return jsonify({"items": rows})


@bp.post("/targets")
@auth_required("target.write")
def upsert_target():
    p = g.principal
    b = body()
    company = b.get("company_id") or p.primary_company()
    if not p.can_access_company(company):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso.", status=403)
    with tx() as conn:
        tid = new_id()
        conn.execute("INSERT INTO targets(id,company_id,metric,period,scope_type,scope_value,value,unit,"
                     "version,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (tid, company, b["metric"], b["period"], b.get("scope_type") or "COMPANY",
                      b.get("scope_value"), str(b["value"]), b.get("unit"), 1, utcnow()))
    return jsonify({"ok": True, "id": tid}), 201


@bp.get("/reports/summary")
@auth_required("report.read.team", "report.read.all", "report.read.own",
               "dashboard.director", "dashboard.seller")
def report_summary():
    """
    Exportação e tela usam o MESMO recorte (E37). Formato CSV ou JSON.
    """
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    fmt = (request.args.get("format") or "json").lower()
    start, end, period = _period_range(request.args.get("period"))
    conn = get_conn()
    try:
        sc, sp = _scope_filter(p)
        rows = conn.execute(
            f"SELECT so.number, pt.legal_name cliente, so.status, r.total_kg kg, r.grand_total total, "
            f"r.freight_total frete, r.tax_total tributos, so.created_at, u.name rc "
            f"FROM sales_orders so JOIN party_roles pr ON pr.id=so.party_role_id "
            f"JOIN parties pt ON pt.id=pr.party_id JOIN users u ON u.id=so.rc_user_id "
            f"LEFT JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
            f"WHERE so.company_id=? {sc} AND substr(so.created_at,1,7)=? ORDER BY so.created_at",
            [company] + sp + [period]).fetchall()
        data = [dict(r) for r in rows]
    finally:
        conn.close()
    if fmt == "csv":
        import csv
        import io
        from flask import Response
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=list(data[0].keys()) if data else
                           ["number", "cliente", "status", "kg", "total", "frete", "tributos", "created_at", "rc"])
        w.writeheader()
        for r in data:
            w.writerow(r)
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="pedidos-{period}.csv"'})
    total = sum(float(r["total"] or 0) for r in data)
    return jsonify({"period": period, "items": data, "count": len(data),
                    "total": round(total, 2),
                    "scope": p.scope_kind(company)})


@bp.get("/approvals/queue")
@auth_required("customer_approval.decide", "customer_approval.read.all", "order.release",
               "order.approve.exception", "order.approve.review")
def approvals_queue():
    """Tudo que espera decisão de quem está olhando, numa lista só.

    Antes a tela montava a fila juntando duas chamadas e o contador do menu
    usava NOTIFICAÇÃO (que ninguém gerava), então o menu dizia 1 e a fila
    tinha 3. A fila é a verdade; o contador vem dela.
    """
    p = g.principal
    company = request.args.get("company_id") or p.primary_company()
    if not p.can_access_company(company):
        raise RuleError("SEM_ACESSO_EMPRESA", "Sem acesso a esta empresa.", status=403)
    conn = get_conn()
    try:
        cadastros = []
        if p.has("customer_approval.decide") or p.has("customer_approval.read.all"):
            cadastros = [dict(r) for r in conn.execute(
                "SELECT ca.id, ca.party_role_id, ca.status, ca.submitted_at, "
                " pt.legal_name, pt.trade_name, pt.document, u.name submitted_by_name "
                "FROM customer_approvals ca JOIN party_roles pr ON pr.id=ca.party_role_id "
                "JOIN parties pt ON pt.id=pr.party_id LEFT JOIN users u ON u.id=ca.submitted_by "
                "WHERE ca.company_id=? AND ca.status='PENDING' ORDER BY ca.submitted_at",
                (company,))]
        pedidos = []
        if p.has("order.release") or p.has("order.approve.exception") or p.has("order.approve.review"):
            pedidos = [dict(r) for r in conn.execute(
                "SELECT so.id, so.number, so.status, so.created_at, pt.legal_name, pt.trade_name, "
                " r.grand_total, r.total_kg, r.approval_reasons_json, u.name rc_name "
                "FROM sales_orders so JOIN party_roles pr ON pr.id=so.party_role_id "
                "JOIN parties pt ON pt.id=pr.party_id LEFT JOIN users u ON u.id=so.rc_user_id "
                "LEFT JOIN order_revisions r ON r.order_id=so.id AND r.revision=so.current_revision "
                "WHERE so.company_id=? AND so.status IN ('IN_APPROVAL','AWAITING_ADMIN','PENDING_GATES') "
                "ORDER BY so.created_at", (company,))]
    finally:
        conn.close()
    return jsonify({
        "cadastros": cadastros, "pedidos": pedidos,
        "total": len(cadastros) + len(pedidos),
        "note": "A fila é o que espera decisão AGORA; aprovar não é editar.",
    })


@bp.get("/commission/statement")
@auth_required("commission.read.own", "commission.read.team", "commission.read.all")
def commission_statement():
    p = g.principal
    conn = get_conn()
    try:
        allowed = p.allowed_user_ids()
        sql = ("SELECT ca.*, so.number, u.name rc FROM commission_accruals ca "
               "JOIN sales_orders so ON so.id=ca.order_id JOIN users u ON u.id=ca.rc_user_id WHERE 1=1")
        params = []
        if allowed is not None:
            sql += f" AND ca.rc_user_id IN ({','.join('?' * len(allowed))})"
            params += allowed
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY ca.created_at DESC LIMIT 200", params)]
    finally:
        conn.close()
    agg = {}
    for r in rows:
        agg.setdefault(r["state"], 0.0)
        agg[r["state"]] += float(r["amount"] or 0)
    return jsonify({"items": rows, "by_state": {k: round(v, 2) for k, v in agg.items()},
                    "note": "Previsão, elegível, apurada e paga são estados distintos — não somar."})
