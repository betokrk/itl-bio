"""
ITL Bio — camada de banco.

SQLite com WAL. Chaves UUID, timestamps UTC, revisão inteira (concorrência
otimista), exclusão lógica via status. Dinheiro em DECIMAL no domínio (Python
Decimal) e persistido como TEXT normalizado + inteiro de centavos quando o
cálculo for sobre valores monetários, para nunca depender de float.
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation


DB_PATH = os.environ.get("ITL_DB", os.path.join(os.path.dirname(__file__), "dados", "itl.db"))
SCHEMA_VERSION = 12

CENT = Decimal("0.01")
KG = Decimal("0.001")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return str(uuid.uuid4())


class ValorInvalido(Exception):
    """Valor que não converte em número (texto, infinito, NaN). A camada HTTP
    transforma em 422 com o nome do campo — nunca em 500 opaco."""

    def __init__(self, campo: str, valor=None):
        self.campo = campo
        self.valor = valor
        super().__init__(f"O campo {campo} precisa ser um número.")


def dec(v, places="0.000001") -> Decimal:
    return _decimal(v, places)


def qkg(v) -> Decimal:
    return _decimal(v, KG, "quantidade")


def money(v, campo="valor") -> Decimal:
    """Converte para Decimal com 2 casas, HALF_UP, recusando lixo."""
    return _decimal(v, CENT, campo)


def _decimal(v, places, campo="valor"):
    """Converte para Decimal recusando lixo com mensagem de negócio.

    Texto onde se espera número virava `decimal.InvalidOperation` e o usuário
    recebia "erro interno" — sem saber qual campo corrigir.
    """
    if v is None or v == "":
        return Decimal(0).quantize(Decimal(str(places)), rounding=ROUND_HALF_UP)
    try:
        d = Decimal(str(v).strip().replace(".", "").replace(",", ".")
                    if isinstance(v, str) and "," in str(v) else str(v))
    except (InvalidOperation, ValueError):
        raise ValorInvalido(campo, v)
    if not d.is_finite():
        raise ValorInvalido(campo, v)
    return d.quantize(Decimal(str(places)), rounding=ROUND_HALF_UP)


def s(v) -> str | None:
    """Valor monetário serializado (texto exato, sem notação científica)."""
    if v is None:
        return None
    return str(money(v))


def k(v) -> str | None:
    if v is None:
        return None
    return str(qkg(v))


def get_conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def tx():
    """Transação explícita; rollback em qualquer exceção."""
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


@contextmanager
def ro():
    """Leitura consistente (snapshot)."""
    conn = get_conn()
    try:
        conn.execute("BEGIN")
        yield conn
    finally:
        try:
            conn.execute("COMMIT")
        except Exception:
            pass
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


def rows_to_list(rows) -> list[dict]:
    return [dict(r) for r in rows]


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS companies (
  id TEXT PRIMARY KEY,
  legal_name TEXT NOT NULL,
  trade_name TEXT,
  tax_id TEXT,
  business_type TEXT NOT NULL CHECK (business_type IN ('SERVICE','INDUSTRIAL')),
  is_demo INTEGER NOT NULL DEFAULT 1,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS business_units (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'OFFICE' CHECK (kind IN ('DISPATCH','RECEIVING','OFFICE')),
  address_line TEXT, city TEXT, state TEXT, zip TEXT, country TEXT DEFAULT 'BR',
  lat TEXT, lng TEXT,
  vehicle_profile TEXT DEFAULT 'CARRETA',
  effective_from TEXT, effective_to TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_bu_company ON business_units(company_id, active);

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  mfa_secret TEXT,
  mfa_required INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  must_change_password INTEGER NOT NULL DEFAULT 0,
  last_login_at TEXT,
  failed_logins INTEGER NOT NULL DEFAULT 0,
  locked_until TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roles (
  id TEXT PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT
);

CREATE TABLE IF NOT EXISTS user_roles (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  role_code TEXT NOT NULL,
  company_id TEXT,
  business_unit_id TEXT,
  team_id TEXT,
  territory_id TEXT,
  effective_from TEXT, effective_to TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ur_team ON user_roles(team_id, active);
CREATE INDEX IF NOT EXISTS ix_ur_user ON user_roles(user_id, active);

CREATE TABLE IF NOT EXISTS user_scopes (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  scope_type TEXT NOT NULL CHECK (scope_type IN ('TEAM','TERRITORY','ACCOUNT_PORTFOLIO')),
  scope_value TEXT NOT NULL,
  company_id TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(user_id, scope_type, scope_value)
);

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  token_hash TEXT NOT NULL UNIQUE,
  offline_until TEXT,
  ip TEXT, user_agent TEXT,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id, revoked_at);

CREATE TABLE IF NOT EXISTS login_attempts (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL,
  ok INTEGER NOT NULL,
  ip TEXT,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_login_attempts ON login_attempts(email, at);

CREATE TABLE IF NOT EXISTS territories (
  id TEXT PRIMARY KEY,
  company_id TEXT REFERENCES companies(id),
  name TEXT NOT NULL,
  states TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS teams (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  name TEXT NOT NULL,
  leader_user_id TEXT REFERENCES users(id),
  active INTEGER NOT NULL DEFAULT 1
);

-- ---------------------------------------------------------------- clientes
CREATE TABLE IF NOT EXISTS parties (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('PJ','PF')),
  legal_name TEXT NOT NULL,
  trade_name TEXT,
  document TEXT,
  document_normalized TEXT,
  city TEXT, state TEXT,
  dedup_key TEXT,
  notes TEXT,
  is_demo INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  created_by TEXT REFERENCES users(id),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_parties_dedup ON parties(dedup_key) WHERE dedup_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_parties_state ON parties(state);

CREATE TABLE IF NOT EXISTS party_roles (
  id TEXT PRIMARY KEY,
  party_id TEXT NOT NULL REFERENCES parties(id),
  company_id TEXT NOT NULL REFERENCES companies(id),
  role_type TEXT NOT NULL CHECK (role_type IN ('TANNERY','PRODUCER','DISTRIBUTOR','FERTILIZER_INDUSTRY')),
  segment TEXT,
  fiscal_nature TEXT CHECK (fiscal_nature IN ('PF','PJ','PRODUTOR_RURAL') OR fiscal_nature IS NULL),
  owner_user_id TEXT REFERENCES users(id),
  team_id TEXT REFERENCES teams(id),
  territory_id TEXT REFERENCES territories(id),
  state TEXT,
  status TEXT NOT NULL DEFAULT 'ACTIVE',
  revision INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(party_id, company_id, role_type)
);
CREATE INDEX IF NOT EXISTS ix_pr_owner ON party_roles(owner_user_id, company_id);

CREATE TABLE IF NOT EXISTS sites (
  id TEXT PRIMARY KEY,
  party_id TEXT NOT NULL REFERENCES parties(id),
  name TEXT,
  purpose TEXT NOT NULL DEFAULT 'BOTH' CHECK (purpose IN ('FISCAL','DELIVERY','GENERATOR','BOTH')),
  address_line TEXT, city TEXT, state TEXT, zip TEXT,
  lat TEXT, lng TEXT,
  geo_source TEXT, geo_quality TEXT, geo_confirmed_at TEXT,
  consent_at TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sites_party ON sites(party_id, active);

CREATE TABLE IF NOT EXISTS contacts (
  id TEXT PRIMARY KEY,
  party_id TEXT NOT NULL REFERENCES parties(id),
  site_id TEXT REFERENCES sites(id),
  name TEXT NOT NULL, role TEXT, phone TEXT, email TEXT,
  is_decision_maker INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

-- ------------------------------------------- aprovação de cadastro (gate)
CREATE TABLE IF NOT EXISTS customer_approvals (
  id TEXT PRIMARY KEY,
  party_role_id TEXT NOT NULL REFERENCES party_roles(id),
  company_id TEXT NOT NULL REFERENCES companies(id),
  revision INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'DRAFT'
    CHECK (status IN ('DRAFT','PENDING','APPROVED','REJECTED','RETURNED','REVOKED','EXPIRED')),
  fiscal_complete INTEGER NOT NULL DEFAULT 0,
  docs_complete INTEGER NOT NULL DEFAULT 0,
  docs_valid_until TEXT,
  credit_limit TEXT,
  credit_decision TEXT DEFAULT 'PENDING'
    CHECK (credit_decision IN ('PENDING','APPROVED','REJECTED')),
  valid_until TEXT,
  blocking_reason TEXT,
  submitted_at TEXT, submitted_by TEXT,
  decided_at TEXT, decided_by TEXT, decision_reason TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_ca_role ON customer_approvals(party_role_id, status);
CREATE INDEX IF NOT EXISTS ix_ca_company ON customer_approvals(company_id, status);

CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  owner_entity TEXT NOT NULL, owner_id TEXT NOT NULL,
  doc_type TEXT NOT NULL,
  storage_key TEXT, file_name TEXT, mime TEXT, checksum TEXT, size_bytes INTEGER,
  status TEXT NOT NULL DEFAULT 'PENDING',
  valid_until TEXT,
  created_by TEXT, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_docs_owner ON documents(owner_entity, owner_id);

-- ---------------------------------------------------------------- catálogo
CREATE TABLE IF NOT EXISTS products (
  id TEXT PRIMARY KEY,
  presentation TEXT NOT NULL,
  name TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  technical_file_id TEXT,
  agronomic_notes TEXT,
  fiscal_ncm TEXT, fiscal_cest TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(presentation)
);

CREATE TABLE IF NOT EXISTS packagings (
  id TEXT PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  kg_per_pack TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skus (
  id TEXT PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  product_id TEXT NOT NULL REFERENCES products(id),
  packaging_id TEXT NOT NULL REFERENCES packagings(id),
  sales_unit TEXT NOT NULL DEFAULT 'SACK' CHECK (sales_unit IN ('SACK','BIGBAG','BULK')),
  kg_per_pack TEXT,
  min_quantity TEXT NOT NULL DEFAULT '1',
  multiple_quantity TEXT NOT NULL DEFAULT '1',
  weight_confirmed INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS price_tables (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  version INTEGER NOT NULL,
  label TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
  valid_from TEXT NOT NULL, valid_to TEXT,
  published_at TEXT, published_by TEXT,
  created_by TEXT, created_at TEXT NOT NULL,
  UNIQUE(company_id, version)
);

CREATE TABLE IF NOT EXISTS price_rules (
  id TEXT PRIMARY KEY,
  price_table_id TEXT NOT NULL REFERENCES price_tables(id),
  sku_id TEXT NOT NULL REFERENCES skus(id),
  scope_channel TEXT, scope_state TEXT, scope_segment TEXT,
  scope_party_role_id TEXT REFERENCES party_roles(id),
  scope_unit_id TEXT REFERENCES business_units(id),
  min_kg TEXT, max_kg TEXT,
  price_per_ton TEXT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'BRL',
  price_includes_freight INTEGER NOT NULL DEFAULT 0,
  price_includes_tax INTEGER NOT NULL DEFAULT 0,
  priority INTEGER NOT NULL DEFAULT 100,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pricerule_tbl ON price_rules(price_table_id, sku_id, active);

-- ------------------------------------------------------------------ frete
CREATE TABLE IF NOT EXISTS freight_tariffs (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  version INTEGER NOT NULL,
  label TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
  valid_from TEXT NOT NULL, valid_to TEXT,
  dispatch_unit_id TEXT REFERENCES business_units(id),
  vehicle_profile TEXT NOT NULL DEFAULT 'CARRETA',
  rate_per_km TEXT NOT NULL,
  capacity_t TEXT,
  direction TEXT NOT NULL DEFAULT 'ONE_WAY' CHECK (direction IN ('ONE_WAY','ROUND_TRIP')),
  minimum_charge TEXT DEFAULT '0',
  rounding_step TEXT DEFAULT '0.01',
  published_at TEXT, published_by TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(company_id, version)
);

CREATE TABLE IF NOT EXISTS freight_quotes (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  origin_unit_id TEXT, origin_label TEXT,
  delivery_site_id TEXT, delivery_label TEXT,
  lat TEXT, lng TEXT,
  modality TEXT NOT NULL CHECK (modality IN ('CIF','FOB')),
  tariff_id TEXT REFERENCES freight_tariffs(id),
  distance_km TEXT, rate_per_km TEXT, trips INTEGER,
  vehicle_profile TEXT, capacity_t TEXT,
  total TEXT,
  status TEXT NOT NULL DEFAULT 'PENDING'
    CHECK (status IN ('OK','PENDING','FAILED','MANUAL')),
  status_reason TEXT,
  source TEXT, route_ref TEXT,
  cache_key TEXT,
  validity_until TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_fq_cache ON freight_quotes(cache_key);

-- ---------------------------------------------------------------- fiscal
CREATE TABLE IF NOT EXISTS fiscal_configs (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  version INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
  provider TEXT NOT NULL DEFAULT 'DEMO',
  notes TEXT,
  homologated INTEGER NOT NULL DEFAULT 0,
  valid_from TEXT, valid_to TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(company_id, version)
);

-- ------------------------------------------------- prazo / juros / crédito
CREATE TABLE IF NOT EXISTS payment_policies (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  version INTEGER NOT NULL,
  label TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
  valid_from TEXT NOT NULL, valid_to TEXT,
  standard_days INTEGER NOT NULL DEFAULT 30,
  max_rc_days INTEGER NOT NULL DEFAULT 30,
  max_director_days INTEGER NOT NULL DEFAULT 90,
  absolute_max_days INTEGER NOT NULL DEFAULT 120,
  interest_rate_month TEXT NOT NULL DEFAULT '0',
  interest_method TEXT NOT NULL DEFAULT 'SIMPLE_DAILY',
  interest_base TEXT NOT NULL DEFAULT 'PRODUCT',
  base_date_rule TEXT NOT NULL DEFAULT 'ORDER',
  installments_default INTEGER NOT NULL DEFAULT 1,
  published_at TEXT, published_by TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(company_id, version)
);

CREATE TABLE IF NOT EXISTS payment_methods (
  id TEXT PRIMARY KEY,
  payment_policy_id TEXT NOT NULL REFERENCES payment_policies(id),
  code TEXT NOT NULL,
  name TEXT NOT NULL,
  days INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1
);

-- -------------------------------------------------------- alçadas/comissão
CREATE TABLE IF NOT EXISTS authority_policies (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  version INTEGER NOT NULL,
  label TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
  valid_from TEXT NOT NULL, valid_to TEXT,
  published_at TEXT, published_by TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(company_id, version)
);

CREATE TABLE IF NOT EXISTS authority_rules (
  id TEXT PRIMARY KEY,
  authority_policy_id TEXT NOT NULL REFERENCES authority_policies(id),
  role_code TEXT NOT NULL,
  sku_id TEXT REFERENCES skus(id),
  scope_channel TEXT,
  scope_state TEXT,
  min_kg TEXT, max_kg TEXT,
  max_discount_pct TEXT NOT NULL DEFAULT '0',
  max_days INTEGER,
  max_order_value TEXT,
  can_approve_freight_exception INTEGER NOT NULL DEFAULT 0,
  can_approve_commission_exception INTEGER NOT NULL DEFAULT 0,
  absolute INTEGER NOT NULL DEFAULT 0,
  priority INTEGER NOT NULL DEFAULT 100,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS commission_policies (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  version INTEGER NOT NULL,
  label TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','PUBLISHED','RETIRED')),
  valid_from TEXT NOT NULL, valid_to TEXT,
  base TEXT NOT NULL DEFAULT 'PRODUCT_NET' CHECK (base IN ('PRODUCT_NET','PRODUCT_GROSS','TOTAL')),
  accrual_gate TEXT NOT NULL DEFAULT 'APPROVED',
  published_at TEXT, published_by TEXT,
  created_at TEXT NOT NULL,
  UNIQUE(company_id, version)
);

CREATE TABLE IF NOT EXISTS commission_rules (
  id TEXT PRIMARY KEY,
  commission_policy_id TEXT NOT NULL REFERENCES commission_policies(id),
  user_id TEXT REFERENCES users(id),
  team_id TEXT REFERENCES teams(id),
  sku_id TEXT REFERENCES skus(id),
  presentation TEXT,
  channel TEXT,
  min_kg TEXT, max_kg TEXT,
  max_discount_pct TEXT,
  max_payment_days INTEGER,
  rate_pct TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 100,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS commission_accruals (
  id TEXT PRIMARY KEY,
  rc_user_id TEXT NOT NULL REFERENCES users(id),
  order_id TEXT NOT NULL,
  order_revision INTEGER NOT NULL,
  order_item_id TEXT,
  policy_version INTEGER, rule_id TEXT,
  base_amount TEXT NOT NULL, rate_pct TEXT NOT NULL, amount TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'ESTIMATED'
    CHECK (state IN ('ESTIMATED','ELIGIBLE','ACCRUED','PAID','REVERSED')),
  reason TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_accr_rc ON commission_accruals(rc_user_id, state);

-- ------------------------------------------------ oportunidades e visitas
CREATE TABLE IF NOT EXISTS opportunities (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  party_role_id TEXT REFERENCES party_roles(id),
  owner_user_id TEXT REFERENCES users(id),
  title TEXT,
  stage TEXT NOT NULL DEFAULT 'PROSPECT',
  probability TEXT NOT NULL DEFAULT '0.1',
  amount TEXT, estimated_kg TEXT,
  expected_close TEXT,
  loss_reason TEXT,
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','WON','LOST','SUSPENDED')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS visits (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL REFERENCES companies(id),
  party_role_id TEXT REFERENCES party_roles(id),
  site_id TEXT REFERENCES sites(id),
  owner_user_id TEXT NOT NULL REFERENCES users(id),
  opportunity_id TEXT REFERENCES opportunities(id),
  kind TEXT NOT NULL DEFAULT 'PRESENCIAL' CHECK (kind IN ('PRESENCIAL','REMOTA')),
  goal TEXT,
  scheduled_at TEXT, started_at TEXT, ended_at TEXT,
  participants TEXT,
  findings_json TEXT,
  result TEXT,
  next_action TEXT, next_action_due TEXT, next_action_owner TEXT,
  checkin_lat TEXT, checkin_lng TEXT, checkin_accuracy TEXT,
  location_unavailable_reason TEXT,
  notes_internal TEXT,
  local_uuid TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'DONE',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_visits_owner ON visits(owner_user_id, scheduled_at);

CREATE TABLE IF NOT EXISTS followups (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  visit_id TEXT REFERENCES visits(id),
  owner_user_id TEXT NOT NULL,
  party_role_id TEXT,
  action TEXT NOT NULL,
  due_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','DONE','CANCELED')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

-- ------------------------------------------------------------- propostas
CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  party_role_id TEXT REFERENCES party_roles(id),
  order_id TEXT,
  revision INTEGER NOT NULL DEFAULT 1,
  number TEXT,
  snapshot_json TEXT NOT NULL,
  valid_until TEXT,
  ack_status TEXT NOT NULL DEFAULT 'NONE' CHECK (ack_status IN ('NONE','ACKNOWLEDGED','DECLINED')),
  ack_at TEXT, ack_evidence TEXT,
  created_by TEXT, created_at TEXT NOT NULL
);

-- --------------------------------------------------------- pedidos
CREATE TABLE IF NOT EXISTS sales_orders (
  id TEXT PRIMARY KEY,
  number TEXT UNIQUE,
  company_id TEXT NOT NULL REFERENCES companies(id),
  party_role_id TEXT NOT NULL REFERENCES party_roles(id),
  billing_site_id TEXT REFERENCES sites(id),
  delivery_site_id TEXT REFERENCES sites(id),
  dispatch_unit_id TEXT REFERENCES business_units(id),
  rc_user_id TEXT NOT NULL REFERENCES users(id),
  current_revision INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN (
    'DRAFT','LOCAL_PENDING','SUBMITTED','PENDING_GATES','PENDING_REVALIDATION',
    'IN_APPROVAL','AWAITING_ADMIN','APPROVED','IN_PROCESS','INVOICED','DELIVERED',
    'COMPLETED','RETURNED','REJECTED','CANCELED','CONFLICT')),
  local_order_uuid TEXT UNIQUE,
  client_created_at TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_so_company ON sales_orders(company_id, status);
CREATE INDEX IF NOT EXISTS ix_so_rc ON sales_orders(rc_user_id, created_at);

CREATE TABLE IF NOT EXISTS order_revisions (
  id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL REFERENCES sales_orders(id),
  revision INTEGER NOT NULL,
  input_json TEXT NOT NULL,
  policy_snapshot_json TEXT NOT NULL,
  freight_quote_id TEXT REFERENCES freight_quotes(id),
  tax_quote_id TEXT,
  totals_json TEXT NOT NULL,
  product_subtotal TEXT NOT NULL DEFAULT '0',
  freight_total TEXT NOT NULL DEFAULT '0',
  tax_total TEXT NOT NULL DEFAULT '0',
  charges_total TEXT NOT NULL DEFAULT '0',
  grand_total TEXT NOT NULL DEFAULT '0',
  total_kg TEXT NOT NULL DEFAULT '0',
  commission_total TEXT NOT NULL DEFAULT '0',
  hash TEXT,
  status TEXT NOT NULL DEFAULT 'DRAFT',
  needs_director INTEGER NOT NULL DEFAULT 0,
  approval_reasons_json TEXT,
  customer_reacceptance TEXT NOT NULL DEFAULT 'NONE',
  created_by TEXT, created_at TEXT NOT NULL,
  UNIQUE(order_id, revision)
);

CREATE TABLE IF NOT EXISTS order_items (
  id TEXT PRIMARY KEY,
  order_revision_id TEXT NOT NULL REFERENCES order_revisions(id),
  sku_id TEXT NOT NULL REFERENCES skus(id),
  quantity_kg TEXT NOT NULL,
  pack_count INTEGER,
  price_per_ton TEXT NOT NULL,
  reference_price_per_ton TEXT,
  discount_pct TEXT NOT NULL DEFAULT '0',
  subtotal TEXT NOT NULL,
  commission_base TEXT, commission_rate TEXT, commission_amount TEXT,
  price_rule_id TEXT, commission_rule_id TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payment_installments (
  id TEXT PRIMARY KEY,
  order_revision_id TEXT NOT NULL REFERENCES order_revisions(id),
  seq INTEGER NOT NULL,
  base_amount TEXT NOT NULL,
  charge TEXT NOT NULL DEFAULT '0',
  total TEXT NOT NULL,
  due_date TEXT, days INTEGER,
  UNIQUE(order_revision_id, seq)
);

CREATE TABLE IF NOT EXISTS order_gates (
  id TEXT PRIMARY KEY,
  order_revision_id TEXT NOT NULL REFERENCES order_revisions(id),
  type TEXT NOT NULL CHECK (type IN ('CUSTOMER','FISCAL','FREIGHT','CREDIT','DIRECTOR','ADMIN')),
  state TEXT NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PASSED','PENDING','BLOCKED','SKIPPED')),
  reasons_json TEXT,
  snapshot_json TEXT,
  rule_snapshot TEXT,
  deadline TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(order_revision_id, type)
);

CREATE TABLE IF NOT EXISTS approval_decisions (
  id TEXT PRIMARY KEY,
  order_revision_id TEXT NOT NULL REFERENCES order_revisions(id),
  gate_type TEXT NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('APPROVE','REJECT','RETURN','DISMISS')),
  reasons_json TEXT,
  decided_by TEXT NOT NULL REFERENCES users(id),
  decided_at TEXT NOT NULL,
  notes TEXT,
  revision_at_decision INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS order_events (
  id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL,
  order_revision INTEGER,
  type TEXT NOT NULL,
  actor_user_id TEXT,
  source TEXT NOT NULL DEFAULT 'APP',
  correlation_id TEXT,
  idempotency_key TEXT,
  payload_json TEXT,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_oe_order ON order_events(order_id, at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_oe_idem ON order_events(idempotency_key) WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS shipment_events (
  id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL,
  external_id TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL CHECK (kind IN ('INVOICE','SHIPMENT')),
  value TEXT, kg TEXT,
  happened_at TEXT NOT NULL,
  reversal_of TEXT,
  payload_json TEXT,
  created_at TEXT NOT NULL
);

-- ------------------------------------------------------- serviços
CREATE TABLE IF NOT EXISTS residue_types (
  id TEXT PRIMARY KEY,
  commercial_code TEXT NOT NULL UNIQUE,
  description TEXT,
  technical_description TEXT,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS generator_profiles (
  id TEXT PRIMARY KEY,
  party_role_id TEXT NOT NULL REFERENCES party_roles(id),
  site_id TEXT REFERENCES sites(id),
  residue_type_id TEXT REFERENCES residue_types(id),
  potential_kg_month TEXT,
  frequency TEXT,
  seasonality TEXT,
  qualification_status TEXT NOT NULL DEFAULT 'PENDENTE'
    CHECK (qualification_status IN ('PENDENTE','EM_ANALISE','APTO','BLOQUEADO')),
  current_destination TEXT,
  destination_expires TEXT,
  logistics_restriction TEXT,
  collection_own INTEGER,
  carrier TEXT,
  analyses_required INTEGER,
  commercial_terms TEXT,
  conditioning TEXT,
  humidity_notes TEXT,
  technical_notes TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_gp_role ON generator_profiles(party_role_id);

CREATE TABLE IF NOT EXISTS destination_proposals (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  generator_profile_id TEXT NOT NULL REFERENCES generator_profiles(id),
  version INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'DRAFT'
    CHECK (status IN ('DRAFT','SUBMITTED','APPROVED','REJECTED','RETURNED','ACTIVE','EXPIRED')),
  predicted_kg_month TEXT,
  pricing_direction TEXT CHECK (pricing_direction IN ('GENERATOR_PAYS','ITL_PAYS','NO_CHARGE') OR pricing_direction IS NULL),
  price_per_ton TEXT,
  freight_policy TEXT,
  terms_json TEXT,
  valid_until TEXT,
  created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS service_contracts (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  proposal_id TEXT REFERENCES destination_proposals(id),
  generator_profile_id TEXT NOT NULL REFERENCES generator_profiles(id),
  receiver_unit_id TEXT REFERENCES business_units(id),
  residue_type_id TEXT REFERENCES residue_types(id),
  number TEXT,
  status TEXT NOT NULL DEFAULT 'DRAFT'
    CHECK (status IN ('DRAFT','IN_APPROVAL','ACTIVE','SUSPENDED','EXPIRED','CANCELED')),
  starts_on TEXT, ends_on TEXT,
  monthly_kg TEXT,
  direction TEXT,
  price_per_ton TEXT,
  terms_json TEXT,
  approved_by TEXT, approved_at TEXT,
  revision INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contract_forecasts (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL REFERENCES service_contracts(id),
  month TEXT NOT NULL,
  contracted_kg TEXT NOT NULL,
  basis TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  UNIQUE(contract_id, month, version)
);

CREATE TABLE IF NOT EXISTS collections (
  id TEXT PRIMARY KEY,
  contract_id TEXT NOT NULL REFERENCES service_contracts(id),
  residue_type_id TEXT,
  origin_site_id TEXT REFERENCES sites(id),
  receiver_unit_id TEXT REFERENCES business_units(id),
  carrier TEXT,
  scheduled_date TEXT,
  scheduled_kg TEXT,
  status TEXT NOT NULL DEFAULT 'PROGRAMADA' CHECK (status IN (
    'PROGRAMADA','EM_TRANSITO','RECEBIDA','EM_ANALISE','ACEITA_PARCIAL','ACEITA_TOTAL','RECUSADA','CANCELADA')),
  external_ref TEXT,
  window_end TEXT, completed_at TEXT,
  notes TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS receipt_measurements (
  id TEXT PRIMARY KEY,
  collection_id TEXT NOT NULL REFERENCES collections(id),
  measured_at TEXT NOT NULL,
  gross_kg TEXT, tare_kg TEXT, net_kg TEXT, accepted_kg TEXT,
  acceptance TEXT NOT NULL DEFAULT 'PENDENTE'
    CHECK (acceptance IN ('PENDENTE','ACEITO','ACEITO_PARCIAL','RECUSADO')),
  duplicate_ref TEXT,
  lot TEXT, transport_doc TEXT,
  responsible_user_id TEXT,
  deviation_kg TEXT, deviation_reason TEXT,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_rm_dup ON receipt_measurements(duplicate_ref) WHERE duplicate_ref IS NOT NULL;

-- ------------------------------------------------------------- metas
CREATE TABLE IF NOT EXISTS targets (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  metric TEXT NOT NULL,
  period TEXT NOT NULL,
  scope_type TEXT NOT NULL DEFAULT 'COMPANY',
  scope_value TEXT,
  value TEXT NOT NULL,
  unit TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stage_probabilities (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  stage TEXT NOT NULL,
  probability TEXT NOT NULL,
  version INTEGER NOT NULL DEFAULT 1,
  UNIQUE(company_id, stage, version)
);

CREATE TABLE IF NOT EXISTS industrial_conversion_configs (
  id TEXT PRIMARY KEY,
  company_id TEXT NOT NULL,
  residue_type_id TEXT NOT NULL REFERENCES residue_types(id),
  product_id TEXT NOT NULL REFERENCES products(id),
  coefficient TEXT NOT NULL,
  loss_pct TEXT DEFAULT '0',
  capacity_t_month TEXT,
  lead_time_days INTEGER,
  validated_by TEXT, validated_at TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

-- ------------------------------------------------------- sync e auditoria
CREATE TABLE IF NOT EXISTS sync_events (
  id TEXT PRIMARY KEY,
  client_uuid TEXT NOT NULL,
  user_id TEXT NOT NULL,
  device_id TEXT,
  resource TEXT NOT NULL,
  action TEXT NOT NULL,
  dependency_uuids TEXT,
  base_version INTEGER,
  payload_json TEXT,
  request_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('ACCEPTED','CONFLICT','BLOCKED','PENDING','DUPLICATE')),
  server_id TEXT, server_version INTEGER,
  reason_code TEXT, reason TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(user_id, client_uuid)
);
CREATE INDEX IF NOT EXISTS ix_sync_user ON sync_events(user_id, status);

CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  device_uuid TEXT NOT NULL,
  label TEXT,
  last_seen_at TEXT NOT NULL,
  offline_expires_at TEXT,
  UNIQUE(user_id, device_uuid)
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id TEXT PRIMARY KEY,
  at TEXT NOT NULL,
  actor_user_id TEXT, actor_email TEXT,
  company_id TEXT,
  entity TEXT NOT NULL, entity_id TEXT,
  action TEXT NOT NULL,
  before_json TEXT, after_json TEXT,
  reason TEXT,
  ip TEXT, correlation_id TEXT
);
CREATE INDEX IF NOT EXISTS ix_audit_entity ON audit_logs(entity, entity_id, at);
CREATE INDEX IF NOT EXISTS ix_audit_at ON audit_logs(at);

CREATE TABLE IF NOT EXISTS notifications (
  id TEXT PRIMARY KEY,
  user_id TEXT REFERENCES users(id),
  company_id TEXT,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT,
  ref_entity TEXT, ref_id TEXT,
  due_at TEXT,
  read_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_notif_user ON notifications(user_id, read_at);

CREATE TABLE IF NOT EXISTS integration_jobs (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'PENDING',
  payload_json TEXT, result_json TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS erp_events (
  id TEXT PRIMARY KEY,
  external_id TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  order_number TEXT,
  payload_json TEXT NOT NULL,
  processed INTEGER NOT NULL DEFAULT 0,
  received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parametros (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_by TEXT, updated_at TEXT NOT NULL
);
"""


# Colunas acrescentadas depois da primeira versão. `CREATE TABLE IF NOT EXISTS`
# não altera tabela existente, então base em produção precisa disto no boot.
COLUNAS_NOVAS = [
    ("commission_rules", "max_payment_days", "INTEGER"),
    # faturamento: a nota tem de viver no PEDIDO, não só no evento de trilha
    ("sales_orders", "invoice_number", "TEXT"),
    ("sales_orders", "invoiced_at", "TEXT"),
]

# Correções de dados que o boot aplica uma vez (idempotentes).
# SKU vendável sem peso não deveria existir: ele quebra a venda no meio.
DADOS_CORRIGIDOS = [
    ("sku sem peso desativado",
     "UPDATE skus SET active=0 WHERE active=1 AND (kg_per_pack IS NULL OR kg_per_pack='' "
     "OR CAST(kg_per_pack AS REAL)<=0)"),
    # pedido faturado sem a nota gravada: o número está na trilha de eventos
    ("nota fiscal resgatada do evento",
     "UPDATE sales_orders SET invoice_number=("
     "  SELECT json_extract(e.payload_json,'$.nota') FROM order_events e "
     "  WHERE e.order_id=sales_orders.id AND e.type='INVOICED' "
     "    AND json_extract(e.payload_json,'$.nota') IS NOT NULL "
     "  ORDER BY e.at DESC LIMIT 1) "
     "WHERE status='INVOICED' AND (invoice_number IS NULL OR invoice_number='')"),
]


def _corrigir_dados(conn) -> None:
    """Correções idempotentes. SQL simples; o resgate de nota é em Python
    porque `json_extract` depende da extensão JSON1 estar compilada no SQLite
    do servidor — em produção ela não estava."""
    for nome, sql in DADOS_CORRIGIDOS:
        if "json_extract" in sql:
            continue
        conn.execute(sql)
    _resgatar_notas(conn)


def _resgatar_notas(conn) -> None:
    """Pedido faturado sem a nota no registro: o número está na trilha de eventos."""
    import json as _json
    faltando = conn.execute(
        "SELECT id FROM sales_orders WHERE status='INVOICED' "
        "AND (invoice_number IS NULL OR invoice_number='')").fetchall()
    for row in faltando:
        ev = conn.execute(
            "SELECT payload_json FROM order_events WHERE order_id=? AND type='INVOICED' "
            "ORDER BY at DESC", (row["id"],)).fetchall()
        for e in ev:
            try:
                nota = (_json.loads(e["payload_json"] or "{}") or {}).get("nota")
            except Exception:
                nota = None
            if nota:
                conn.execute("UPDATE sales_orders SET invoice_number=? WHERE id=?",
                             (str(nota).strip(), row["id"]))
                break


def _migrar_colunas(conn) -> None:
    for tabela, coluna, tipo in COLUNAS_NOVAS:
        if not conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                            (tabela,)).fetchone():
            continue
        existentes = [r[1] for r in conn.execute(f"PRAGMA table_info({tabela})").fetchall()]
        if coluna not in existentes:
            conn.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")


def init_db(seed: bool = False) -> None:
    conn = get_conn()
    try:
        conn.executescript(SCHEMA)
        _migrar_colunas(conn)
        _corrigir_dados(conn)
        cur = conn.execute("SELECT value FROM schema_meta WHERE key='version'")
        row = cur.fetchone()
        if not row:
            conn.execute("INSERT INTO schema_meta(key,value) VALUES('version',?)", (str(SCHEMA_VERSION),))
        conn.commit()
    finally:
        conn.close()


def parametro(conn, key: str, default: str | None = None) -> str | None:
    r = conn.execute("SELECT value FROM parametros WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def set_parametro(conn, key: str, value: str, user_id: str | None = None):
    conn.execute(
        "INSERT INTO parametros(key,value,updated_by,updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_by=excluded.updated_by, updated_at=excluded.updated_at",
        (key, value, user_id, utcnow()),
    )
