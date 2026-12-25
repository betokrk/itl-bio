"""
ITL Bio — autenticação, sessão e RBAC no servidor.

Regras: nenhuma decisão de acesso é tomada no cliente. Toda rota declara a
permissão exigida; o recorte (empresa, carteira, equipe, território) é aplicado
pelo servidor em cada consulta.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone
from typing import Iterable

from db import get_conn, new_id, utcnow, tx

PBKDF2_ROUNDS = 260_000
SESSION_HOURS = 12
OFFLINE_DAYS = 7

# ------------------------------------------------------------------ papéis
ROLES = {
    "RC_INDUSTRIAL": "Representante comercial Industrial (RC)",
    "ORIGINADOR": "Originador de resíduos (Serviços)",
    "COORD_INDUSTRIAL": "Coordenação Comercial Industrial",
    "COORD_SERVICOS": "Coordenação de Serviços",
    "DIRETOR_INDUSTRIAL": "Diretor Industrial",
    "DIRETOR_SERVICOS": "Diretor de Serviços",
    "ADMIN_VENDAS": "Administração de Vendas",
    "CONTROLADORIA": "Controladoria / Financeiro / Fiscal",
    "OPERACAO_LOGISTICA": "Operação / Logística",
    "ADMIN_SISTEMA": "Administrador do sistema",
    "DIRETORIA_GERAL": "Diretoria geral (visão integrada)",
}

# Permissões: verbo.recurso. O servidor checa sempre.
PERMS = {
    "RC_INDUSTRIAL": {
        "party.read.own", "party.write.draft", "customer_approval.submit",
        "visit.read.own", "visit.write", "opportunity.read.own", "opportunity.write",
        "order.read.own", "order.create", "order.edit.draft", "quote.simulate",
        "commission.read.own", "catalog.read", "proposal.render", "dashboard.seller",
        "sync.use", "sku.read",
    },
    "ORIGINADOR": {
        "party.read.own", "party.write.draft", "customer_approval.submit",
        "visit.read.own", "visit.write", "opportunity.read.own", "opportunity.write",
        "generator.read.own", "generator.write", "contract.read.own", "contract.propose",
        "collection.read.own", "dashboard.originador", "sync.use",
        "destination_proposal.write",
    },
    "COORD_INDUSTRIAL": {
        "party.read.team", "party.write.draft", "customer_approval.submit",
        "visit.read.team", "visit.write", "opportunity.read.team", "opportunity.write",
        "order.read.team", "order.create", "order.edit.draft", "quote.simulate",
        "commission.read.team", "catalog.read", "proposal.render", "dashboard.coord",
        "report.read.team", "target.read.team", "target.write", "sync.use", "sku.read",
        "authority.approve.if_assigned",
    },
    "COORD_SERVICOS": {
        "party.read.team", "party.write.draft", "visit.read.team", "visit.write",
        "opportunity.read.team", "generator.read.team", "generator.write",
        "contract.read.team", "contract.propose", "collection.read.team",
        "dashboard.coord", "report.read.team", "target.read.team", "target.write",
        "destination_proposal.write", "sync.use",
    },
    "DIRETOR_INDUSTRIAL": {
        "party.read.all", "visit.read.all", "opportunity.read.all", "order.read.all",
        "order.create", "order.edit.draft", "quote.simulate",
        "order.approve.exception", "order.approve.review", "commission.read.all",
        "catalog.read", "sku.read", "proposal.render", "dashboard.director",
        "report.read.all", "target.read.all", "target.write", "authority.read",
        "dashboard.integrated.if_granted", "price.read", "sync.use", "visit.write",
    },
    "DIRETOR_SERVICOS": {
        "party.read.all.service", "visit.read.all.service", "generator.read.all",
        "contract.read.all", "contract.approve", "collection.read.all",
        "dashboard.director.service", "report.read.all", "target.write",
        "dashboard.integrated.if_granted", "sync.use",
        "generator.write", "collection.write", "party.write.draft",
        "destination_proposal.write", "opportunity.write",
    },
    "ADMIN_VENDAS": {
        "party.read.all", "party.write.all", "customer_approval.decide",
        "customer_approval.read.all", "order.read.all", "order.release",
        "order.create", "order.edit.draft", "quote.simulate", "proposal.render", "sku.read",
        "order.approve.review", "credit.read", "credit.decide",
        "catalog.read", "dashboard.admin", "report.read.all", "sync.use",
        "price.read", "audit.read.scope",
        # Originação: a administração de vendas opera e aprova, não só olha
        "generator.read.all", "generator.write", "contract.read.all", "contract.propose",
        "contract.approve", "collection.read.all", "collection.write", "receipt.read",
        "destination_proposal.write", "dashboard.director.service",
        # comissão: parametriza por produto e faixa de desconto, e apura
        "commission.read.all", "commission.write", "commission.confirm",
        # campo: gestão de vendas acompanha visitas e pipeline do time inteiro
        "visit.read.all", "opportunity.read.all",
    },
    "CONTROLADORIA": {
        "party.read.all", "order.read.all", "fiscal.read", "fiscal.write",
        "tax.parametrize", "credit.read", "credit.decide", "commission.read.all",
        "commission.confirm", "cost.read", "report.read.all", "price.read",
        "price.write", "commission.write", "payment.write", "freight.write",
        "dashboard.finance", "audit.read.scope", "sync.use",
    },
    "OPERACAO_LOGISTICA": {
        "collection.read.all", "collection.write", "receipt.write",
        "shipment.write", "order.read.operational", "freight.read",
        "dashboard.ops", "report.read.all", "sync.use",
    },
    "ADMIN_SISTEMA": {
        "user.manage", "param.manage", "integration.manage", "audit.read.all",
        "company.manage", "policy.publish.technical", "catalog.write",
        "sync.use", "integration.health",
    },
    "DIRETORIA_GERAL": {
        "dashboard.integrated", "party.read.all", "order.read.all", "order.create",
        "order.edit.draft", "quote.simulate", "proposal.render", "catalog.read", "sku.read",
        "report.read.all", "audit.read.scope", "target.read.all", "target.read.all",
        "dashboard.director", "visit.read.all", "opportunity.read.all", "sync.use",
        "commission.read.all", "price.read", "visit.write",
        "generator.read.all", "generator.write", "contract.read.all", "contract.propose",
        "contract.approve", "collection.read.all", "collection.write",
        "destination_proposal.write", "dashboard.director.service",
        "commission.read.all", "commission.write",
        # a diretoria vê a fila de cadastro (lê, não decide por outro)
        "customer_approval.read.all",
    },
}


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 401):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


# ------------------------------------------------------------------- senha
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ROUNDS)
    return "pbkdf2$%d$%s$%s" % (PBKDF2_ROUNDS, base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt_b64, dk_b64 = stored.split("$")
        if algo != "pbkdf2":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(rounds))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ------------------------------------------------------------------- TOTP
def totp_now(secret_b32: str, step: int = 30, offset: int = 0) -> str:
    key = base64.b32decode(secret_b32 + "=" * ((8 - len(secret_b32) % 8) % 8))
    counter = int(time.time() // step) + offset
    msg = struct.pack(">Q", counter)
    h = hmac.new(key, msg, hashlib.sha1).digest()
    o = h[19] & 15
    code = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_verify(secret_b32: str, code: str, window: int = 1) -> bool:
    if not secret_b32:
        return True
    code = (code or "").strip()
    for off in range(-window, window + 1):
        if hmac.compare_digest(totp_now(secret_b32, offset=off), code):
            return True
    return False


# ----------------------------------------------------------------- sessão
def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def login(email: str, password: str, ip: str = "", ua: str = "", otp: str = "") -> dict:
    email = (email or "").strip().lower()
    conn = get_conn()
    try:
        since = _iso(_now_dt() - timedelta(minutes=15))
        fails = conn.execute(
            "SELECT COUNT(*) c FROM login_attempts WHERE email=? AND ok=0 AND at>=?", (email, since)
        ).fetchone()["c"]
        if fails >= 10:
            raise AuthError("RATE_LIMITED", "Muitas tentativas. Aguarde 15 minutos.", 429)
        u = conn.execute("SELECT * FROM users WHERE email=? AND active=1", (email,)).fetchone()
        ok = bool(u) and verify_password(password, u["password_hash"])
        conn.execute("INSERT INTO login_attempts(id,email,ok,ip,at) VALUES(?,?,?,?,?)",
                     (new_id(), email, 1 if ok else 0, ip, utcnow()))
        if not ok:
            if u:
                conn.execute("UPDATE users SET failed_logins=failed_logins+1 WHERE id=?", (u["id"],))
            raise AuthError("BAD_CREDENTIALS", "E-mail ou senha inválidos.", 401)
        if u["mfa_required"] and u["mfa_secret"]:
            if not otp:
                raise AuthError("MFA_REQUIRED", "Informe o código de verificação.", 401)
            if not totp_verify(u["mfa_secret"], otp):
                raise AuthError("MFA_INVALID", "Código de verificação inválido.", 401)
        token = secrets.token_urlsafe(32)
        sid = new_id()
        now = _now_dt()
        conn.execute(
            "INSERT INTO sessions(id,user_id,token_hash,offline_until,ip,user_agent,created_at,last_seen_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (sid, u["id"], _token_hash(token), _iso(now + timedelta(days=OFFLINE_DAYS)), ip, ua[:300],
             _iso(now), _iso(now)),
        )
        conn.execute("UPDATE users SET last_login_at=?, failed_logins=0 WHERE id=?", (_iso(now), u["id"]))
        conn.commit()
        return {"token": token, "session_id": sid, "user_id": u["id"],
                "offline_valid_until": _iso(now + timedelta(days=OFFLINE_DAYS))}
    finally:
        conn.close()


def session_from_token(token: str, allow_expired_offline: bool = False) -> dict | None:
    if not token:
        return None
    conn = get_conn()
    try:
        r = conn.execute(
            "SELECT s.*, u.email, u.name, u.active, u.must_change_password "
            "FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
            (_token_hash(token),),
        ).fetchone()
        if not r or r["revoked_at"] or not r["active"]:
            return None
        now = _now_dt()
        created = datetime.fromisoformat(r["created_at"])
        expired = now > created + timedelta(hours=SESSION_HOURS)
        offline_expired = now > datetime.fromisoformat(r["offline_until"] or r["created_at"])
        if expired and not (allow_expired_offline and not offline_expired):
            return None
        conn.execute("UPDATE sessions SET last_seen_at=? WHERE id=?", (_iso(now), r["id"]))
        conn.commit()
        return {"session_id": r["id"], "user_id": r["user_id"], "email": r["email"],
                "name": r["name"], "must_change_password": r["must_change_password"],
                "session_expired": expired, "offline_until": r["offline_until"]}
    finally:
        conn.close()


def logout(token: str) -> None:
    if not token:
        return
    conn = get_conn()
    try:
        conn.execute("UPDATE sessions SET revoked_at=? WHERE token_hash=?", (utcnow(), _token_hash(token)))
        conn.commit()
    finally:
        conn.close()


def revoke_user_sessions(user_id: str) -> int:
    with tx() as conn:
        cur = conn.execute("UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
                           (utcnow(), user_id))
        return cur.rowcount


# -------------------------------------------------------------- permissões
class Principal:
    """Identidade autenticada + escopo efetivo, montado no servidor."""

    def __init__(self, user_id: str, email: str, name: str):
        self.user_id = user_id
        self.email = email
        self.name = name
        self.roles: list[dict] = []
        self.scopes: list[dict] = []
        self.perms: set[str] = set()
        self.companies: list[dict] = []
        self._load()

    def _load(self):
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM user_roles WHERE user_id=? AND active=1", (self.user_id,)).fetchall()
            self.roles = [dict(r) for r in rows]
            for r in self.roles:
                self.perms |= PERMS.get(r["role_code"], set())
            self.scopes = [dict(r) for r in conn.execute(
                "SELECT * FROM user_scopes WHERE user_id=?", (self.user_id,)).fetchall()]
            self.companies = [dict(r) for r in conn.execute(
                "SELECT * FROM companies WHERE active=1 ORDER BY business_type DESC").fetchall()]
        finally:
            conn.close()

    # -- papéis -----------------------------------------------------------
    def has_role(self, *codes: str) -> bool:
        mine = {r["role_code"] for r in self.roles}
        return any(c in mine for c in codes)

    def has(self, perm: str) -> bool:
        return perm in self.perms

    def require(self, *alts: str) -> None:
        if not any(self.has(p) for p in alts):
            raise AuthError("FORBIDDEN", "Sem permissão para esta operação.", 403)

    def company_ids(self) -> list[str]:
        """Empresas que este usuário efetivamente acessa."""
        out = set()
        for r in self.roles:
            if r["company_id"]:
                out.add(r["company_id"])
        if not out:
            # papéis globais (administração/diretoria) só enxergam empresas com papel explícito
            for r in self.roles:
                if r["role_code"] in ("ADMIN_SISTEMA", "DIRETORIA_GERAL", "CONTROLADORIA"):
                    out |= {c["id"] for c in self.companies}
        return sorted(out)

    def primary_company(self) -> str | None:
        """Empresa em foco: a que combina com o papel, não a primeira alfabética."""
        ids = self.company_ids()
        if not ids:
            return None
        conn = get_conn()
        try:
            types = {r["id"]: r["business_type"] for r in conn.execute(
                "SELECT id, business_type FROM companies").fetchall()}
        finally:
            conn.close()
        want = None
        if self.has_role("RC_INDUSTRIAL", "COORD_INDUSTRIAL", "ADMIN_VENDAS") and not self.is_service():
            want = "INDUSTRIAL"
        elif self.is_service() and not self.is_industrial():
            want = "SERVICE"
        if want:
            for i in ids:
                if types.get(i) == want:
                    return i
        return ids[0]

    def can_access_company(self, company_id: str) -> bool:
        return company_id in self.company_ids()

    def is_industrial(self) -> bool:
        return self.has_role("RC_INDUSTRIAL", "COORD_INDUSTRIAL", "DIRETOR_INDUSTRIAL")

    def is_service(self) -> bool:
        return self.has_role("ORIGINADOR", "COORD_SERVICOS", "DIRETOR_SERVICOS")

    # -- recorte de dados -------------------------------------------------
    def scope_kind(self, company_id: str) -> str:
        """'all' | 'team' | 'own' | 'none' — recorte que o servidor aplica."""
        if self.has_role("ADMIN_SISTEMA", "DIRETORIA_GERAL", "CONTROLADORIA", "ADMIN_VENDAS"):
            return "all"
        if self.has_role("DIRETOR_INDUSTRIAL", "DIRETOR_SERVICOS"):
            return "all"
        if self.has_role("COORD_INDUSTRIAL", "COORD_SERVICOS"):
            return "team"
        if self.has_role("OPERACAO_LOGISTICA"):
            return "all"
        return "own"

    def team_user_ids(self) -> list[str]:
        """Membros das equipes que este usuário lidera (inclui ele mesmo)."""
        conn = get_conn()
        try:
            team_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM teams WHERE leader_user_id=?", (self.user_id,)).fetchall()]
            ids = {self.user_id}
            if team_ids:
                q = ",".join("?" * len(team_ids))
                for r in conn.execute(
                        f"SELECT DISTINCT user_id FROM user_roles WHERE active=1 AND team_id IN ({q})",
                        team_ids).fetchall():
                    ids.add(r["user_id"])
            return sorted(ids)
        finally:
            conn.close()

    def allowed_user_ids(self) -> list[str] | None:
        """None = sem restrição por usuário (gestão). Lista = apenas esses."""
        kind = self.scope_kind(self.primary_company())
        if kind == "all":
            return None
        if kind == "team":
            members = self.team_user_ids()
            return members if len(members) > 1 else [self.user_id]
        return [self.user_id]

    def _team_members(self) -> list[str]:
        return self.team_user_ids()


# ------------------------------------------------------------- auditoria
def audit(conn, actor: Principal | None, company_id: str | None, entity: str, entity_id: str | None,
          action: str, before: dict | None = None, after: dict | None = None,
          reason: str | None = None, ip: str = "", correlation_id: str = "") -> None:
    import json
    conn.execute(
        "INSERT INTO audit_logs(id,at,actor_user_id,actor_email,company_id,entity,entity_id,action,"
        "before_json,after_json,reason,ip,correlation_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (new_id(), utcnow(), actor.user_id if actor else None, actor.email if actor else None,
         company_id, entity, entity_id, action,
         json.dumps(before, default=str) if before is not None else None,
         json.dumps(after, default=str) if after is not None else None,
         reason, ip, correlation_id),
    )
