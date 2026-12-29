-- ============================================================================
-- Part A: Travel Order Analytical Data Warehouse (SQLite Star Schema DDL)
-- ============================================================================
PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- 1. Reference & Staging Layer (Raw Lineage for Audit & Reproducible DQ SQL)
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS ref_fx_rates (
    rate_date       TEXT    NOT NULL,  -- YYYY-MM-DD
    currency        TEXT    NOT NULL,  -- TWD / USD / JPY
    rate_to_twd     REAL    NOT NULL CHECK (rate_to_twd > 0),
    PRIMARY KEY (rate_date, currency)
);

CREATE TABLE IF NOT EXISTS stg_members_raw (
    source_row_num  INTEGER NOT NULL PRIMARY KEY,
    member_id       TEXT    NOT NULL,
    member_name     TEXT    NOT NULL,
    member_level    TEXT    NOT NULL,
    city            TEXT    NOT NULL,
    birth_date      TEXT    NOT NULL,
    register_date   TEXT    NOT NULL,
    extract_date    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_stg_members_raw_mid
    ON stg_members_raw (member_id, extract_date);

CREATE TABLE IF NOT EXISTS stg_orders_raw (
    source_file          TEXT    NOT NULL,
    source_row_num       INTEGER NOT NULL,
    order_id             TEXT    NOT NULL,
    member_id            TEXT    NOT NULL,
    product_id           TEXT    NOT NULL,
    channel              TEXT    NOT NULL,
    order_status         TEXT    NOT NULL,
    quantity             INTEGER NOT NULL,
    raw_currency         TEXT    NOT NULL,
    norm_currency        TEXT    NOT NULL,
    raw_amount           REAL    NOT NULL,
    raw_coupon_discount  REAL    NOT NULL,
    raw_order_created_at TEXT    NOT NULL,
    created_at_tw        TEXT    NOT NULL, -- ISO-8601 +08:00
    created_date_tw      TEXT    NOT NULL, -- YYYY-MM-DD (+08:00)
    departure_date       TEXT    NOT NULL, -- YYYY-MM-DD
    raw_updated_at       TEXT    NOT NULL,
    updated_at_tw        TEXT    NOT NULL, -- ISO-8601 +08:00
    updated_date_tw      TEXT    NOT NULL, -- YYYY-MM-DD (+08:00)
    PRIMARY KEY (source_file, source_row_num)
);

CREATE INDEX IF NOT EXISTS idx_stg_orders_raw_oid
    ON stg_orders_raw (order_id, updated_at_tw);

-- ----------------------------------------------------------------------------
-- 2. Star Schema Dimensions
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS dim_date (
    date_key        INTEGER NOT NULL PRIMARY KEY, -- YYYYMMDD
    full_date       TEXT    NOT NULL UNIQUE,      -- YYYY-MM-DD
    year            INTEGER NOT NULL,
    quarter         INTEGER NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    month           INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
    month_name      TEXT    NOT NULL,
    day             INTEGER NOT NULL CHECK (day BETWEEN 1 AND 31),
    day_of_week     INTEGER NOT NULL CHECK (day_of_week BETWEEN 1 AND 7), -- 1=Mon..7=Sun
    day_name        TEXT    NOT NULL,
    week_of_year    INTEGER NOT NULL,
    is_weekend      INTEGER NOT NULL CHECK (is_weekend IN (0, 1)),
    year_month      TEXT    NOT NULL              -- YYYY-MM
);

CREATE TABLE IF NOT EXISTS dim_product (
    product_sk          INTEGER NOT NULL PRIMARY KEY,
    product_id          TEXT    NOT NULL UNIQUE,
    product_name        TEXT    NOT NULL,
    product_type        TEXT    NOT NULL,
    destination_country TEXT    NOT NULL,
    destination_city    TEXT    NOT NULL,
    trip_days           INTEGER,
    base_price_twd      REAL,
    is_active           TEXT    NOT NULL CHECK (is_active IN ('Y', 'N', 'U')),
    is_inferred         INTEGER NOT NULL DEFAULT 0 CHECK (is_inferred IN (0, 1))
);

-- SCD Type 2 Member Dimension (Half-Open Interval [effective_from, effective_to))
-- Tracked SCD2 attributes: member_level, city (hashed into attr_hash for change detection & SQL audit)
-- Type 1 attributes: member_name, birth_date (1900-01-01 -> NULL & backfilled), register_date
-- Deterministic Surrogate Key: member_sk = SHA-256(member_id || '|' || effective_from)[:32]
CREATE TABLE IF NOT EXISTS dim_member (
    member_sk            TEXT    NOT NULL PRIMARY KEY,
    member_id            TEXT    NOT NULL,
    member_name          TEXT    NOT NULL,
    member_level         TEXT    NOT NULL,
    city                 TEXT,                     -- NULL when 'N/A'
    birth_date           TEXT,                     -- NULL when '1900-01-01' & unrecoverable
    register_date        TEXT    NOT NULL,
    attr_hash            TEXT    NOT NULL,         -- SHA-256(member_level || '|' || COALESCE(city, '__NULL__'))[:32]
    effective_from       TEXT    NOT NULL,         -- YYYY-MM-DD inclusive ([)
    effective_to         TEXT    NOT NULL,         -- YYYY-MM-DD exclusive ()); '9999-12-31' for current
    is_current           INTEGER NOT NULL CHECK (is_current IN (0, 1)),
    version_num          INTEGER NOT NULL CHECK (version_num >= 1),
    has_source_conflict  INTEGER NOT NULL DEFAULT 0 CHECK (has_source_conflict IN (0, 1)),
    UNIQUE (member_id, effective_from),
    CHECK (effective_from < effective_to)
);

CREATE INDEX IF NOT EXISTS idx_dim_member_pit
    ON dim_member (member_id, effective_from, effective_to);

CREATE INDEX IF NOT EXISTS idx_dim_member_current
    ON dim_member (member_id, is_current);

-- ----------------------------------------------------------------------------
-- 3. Star Schema Fact Table (Grain: 1 row per order_id, current valid state)
-- ----------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS fact_order (
    order_id             TEXT    NOT NULL PRIMARY KEY,
    member_sk            TEXT    NOT NULL REFERENCES dim_member (member_sk),
    product_sk           INTEGER NOT NULL REFERENCES dim_product (product_sk),
    order_date_key       INTEGER NOT NULL REFERENCES dim_date (date_key),
    departure_date_key   INTEGER NOT NULL REFERENCES dim_date (date_key),
    updated_date_key     INTEGER NOT NULL REFERENCES dim_date (date_key),
    channel              TEXT    NOT NULL,
    order_status         TEXT    NOT NULL CHECK (order_status IN ('created', 'paid', 'completed', 'cancelled')),
    quantity             INTEGER NOT NULL CHECK (quantity > 0),
    original_currency    TEXT    NOT NULL CHECK (original_currency IN ('TWD', 'USD', 'JPY')),
    original_amount      REAL    NOT NULL CHECK (original_amount > 0),
    fx_rate_to_twd       REAL    NOT NULL CHECK (fx_rate_to_twd > 0),
    gross_amount_twd     REAL    NOT NULL CHECK (gross_amount_twd > 0),
    coupon_discount_twd  REAL    CHECK (coupon_discount_twd IS NULL OR coupon_discount_twd >= 0),
    net_amount_twd       REAL    NOT NULL,
    is_coupon_missing    INTEGER NOT NULL DEFAULT 0 CHECK (is_coupon_missing IN (0, 1)),
    order_created_at_tw  TEXT    NOT NULL,
    updated_at_tw        TEXT    NOT NULL,
    dq_flags             TEXT    NOT NULL DEFAULT '',
    last_loaded_batch    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fact_order_order_date ON fact_order (order_date_key);
CREATE INDEX IF NOT EXISTS idx_fact_order_dep_date   ON fact_order (departure_date_key);
CREATE INDEX IF NOT EXISTS idx_fact_order_member_sk  ON fact_order (member_sk);
CREATE INDEX IF NOT EXISTS idx_fact_order_product_sk ON fact_order (product_sk);
CREATE INDEX IF NOT EXISTS idx_fact_order_status     ON fact_order (order_status);

-- ----------------------------------------------------------------------------
-- 4. Quarantine & Governance / Audit Tables
-- ----------------------------------------------------------------------------

-- Holds financially unconfirmed orders (40 x 1000x inflated + 50 x negative amount)
-- Pending Finance & OMS confirmation so fact_order remains safe for direct BI aggregation.
CREATE TABLE IF NOT EXISTS fact_order_quarantine (
    order_id                TEXT    NOT NULL PRIMARY KEY,
    member_sk               TEXT    NOT NULL REFERENCES dim_member (member_sk),
    product_sk              INTEGER NOT NULL REFERENCES dim_product (product_sk),
    order_date_key          INTEGER NOT NULL REFERENCES dim_date (date_key),
    departure_date_key      INTEGER NOT NULL REFERENCES dim_date (date_key),
    updated_date_key        INTEGER NOT NULL REFERENCES dim_date (date_key),
    channel                 TEXT    NOT NULL,
    order_status            TEXT    NOT NULL CHECK (order_status IN ('created', 'paid', 'completed', 'cancelled')),
    quantity                INTEGER NOT NULL,
    original_currency       TEXT    NOT NULL,
    raw_original_amount     REAL    NOT NULL,
    fx_rate_to_twd          REAL    NOT NULL,
    raw_gross_amount_twd    REAL    NOT NULL,
    estimated_corrected_twd REAL    NOT NULL, -- /1000 for 1000x, ABS() for negative (reference only)
    coupon_discount_twd     REAL,
    is_coupon_missing       INTEGER NOT NULL DEFAULT 0,
    order_created_at_tw     TEXT    NOT NULL,
    updated_at_tw           TEXT    NOT NULL,
    quarantine_reason       TEXT    NOT NULL, -- AMOUNT_1000X_OUTLIER / NEGATIVE_AMOUNT
    price_ratio_vs_base     REAL,
    last_loaded_batch       TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS dq_anomaly_log (
    anomaly_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file     TEXT    NOT NULL,
    entity_type     TEXT    NOT NULL, -- order / member / product
    entity_id       TEXT    NOT NULL,
    anomaly_code    TEXT    NOT NULL,
    severity        TEXT    NOT NULL CHECK (severity IN ('INFO', 'WARN', 'QUARANTINE', 'BLOCKED')),
    event_timestamp TEXT    NOT NULL DEFAULT '',
    details         TEXT    NOT NULL,
    UNIQUE (source_file, entity_type, entity_id, anomaly_code, event_timestamp)
);

CREATE TABLE IF NOT EXISTS etl_batch_audit (
    run_id                INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_name            TEXT    NOT NULL,
    source_file           TEXT    NOT NULL,
    file_sha256           TEXT    NOT NULL,
    executed_at_utc       TEXT    NOT NULL,
    raw_rows              INTEGER NOT NULL,
    deduped_rows          INTEGER NOT NULL,
    within_batch_dups     INTEGER NOT NULL,
    inserted_fact         INTEGER NOT NULL,
    updated_fact          INTEGER NOT NULL,
    noop_idempotent       INTEGER NOT NULL,
    ignored_stale         INTEGER NOT NULL,
    blocked_transition    INTEGER NOT NULL,
    quarantined_upserted  INTEGER NOT NULL,
    post_fact_rows        INTEGER NOT NULL,
    post_quarantine_rows  INTEGER NOT NULL,
    post_fact_gross_twd   REAL    NOT NULL,
    post_fact_net_twd     REAL    NOT NULL,
    post_fact_sha256      TEXT    NOT NULL
);

-- ----------------------------------------------------------------------------
-- 5. Analytical & Reconciliation Views
-- ----------------------------------------------------------------------------

-- Full order reconciliation view combining fact_order + fact_order_quarantine (100% of unique order_ids)
CREATE VIEW IF NOT EXISTS vw_fact_order_all AS
SELECT
    order_id,
    member_sk,
    product_sk,
    order_date_key,
    departure_date_key,
    updated_date_key,
    channel,
    order_status,
    quantity,
    original_currency,
    original_amount,
    fx_rate_to_twd,
    gross_amount_twd,
    coupon_discount_twd,
    net_amount_twd,
    0 AS is_quarantined,
    dq_flags AS quality_note,
    order_created_at_tw,
    updated_at_tw,
    last_loaded_batch
FROM fact_order
UNION ALL
SELECT
    order_id,
    member_sk,
    product_sk,
    order_date_key,
    departure_date_key,
    updated_date_key,
    channel,
    order_status,
    quantity,
    original_currency,
    raw_original_amount AS original_amount,
    fx_rate_to_twd,
    raw_gross_amount_twd AS gross_amount_twd,
    coupon_discount_twd,
    ROUND(raw_gross_amount_twd - COALESCE(coupon_discount_twd, 0), 2) AS net_amount_twd,
    1 AS is_quarantined,
    quarantine_reason AS quality_note,
    order_created_at_tw,
    updated_at_tw,
    last_loaded_batch
FROM fact_order_quarantine;

-- BI-friendly KPI view joining Star Schema dimensions with clean display labels
CREATE VIEW IF NOT EXISTS vw_order_bi_enriched AS
SELECT
    f.order_id,
    od.full_date AS order_date,
    od.year_month AS order_year_month,
    dd.full_date AS departure_date,
    ud.full_date AS updated_date,
    f.channel,
    f.order_status,
    f.quantity,
    f.original_currency,
    f.original_amount,
    f.fx_rate_to_twd,
    f.gross_amount_twd,
    f.coupon_discount_twd,
    f.net_amount_twd,
    f.is_coupon_missing,
    f.dq_flags,
    m.member_id,
    m.member_level AS order_time_member_level,
    COALESCE(m.city, 'Unknown') AS order_time_member_city,
    m.has_source_conflict AS member_has_source_conflict,
    p.product_id,
    p.product_name,
    p.product_type,
    p.destination_country,
    p.destination_city,
    p.is_active AS product_is_active,
    p.is_inferred AS product_is_inferred
FROM fact_order f
JOIN dim_date od    ON f.order_date_key = od.date_key
JOIN dim_date dd    ON f.departure_date_key = dd.date_key
JOIN dim_date ud    ON f.updated_date_key = ud.date_key
JOIN dim_member m   ON f.member_sk = m.member_sk
JOIN dim_product p  ON f.product_sk = p.product_sk;
