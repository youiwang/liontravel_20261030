-- ============================================================================
-- Part A-3: Executable SQL Data Quality Detection Queries
-- Run against part_a/output/warehouse.db (or via: python -m part_a.src.pipeline --verify-dq)
-- Each query is tagged with `-- [DQ-XX] <title>` for automated runner parsing.
-- ============================================================================

-- [DQ-01] order_created_at mixed timezone & format distribution (UTC Z vs slash naive vs +08:00)
SELECT
    CASE
        WHEN raw_order_created_at LIKE '%Z' THEN 'UTC_Z'
        WHEN raw_order_created_at LIKE '%/%' THEN 'SLASH_NAIVE'
        WHEN raw_order_created_at LIKE '%+08:00' THEN 'ISO_PLUS08'
        ELSE 'OTHER'
    END AS ts_format,
    COUNT(*) AS raw_rows,
    COUNT(DISTINCT order_id) AS unique_orders,
    SUM(CASE WHEN raw_order_created_at LIKE '%Z' AND substr(raw_order_created_at, 1, 10) <> created_date_tw THEN 1 ELSE 0 END) AS utc_midnight_shifted_rows
FROM stg_orders_raw
GROUP BY ts_format
ORDER BY raw_rows DESC;

-- [DQ-02] Currency non-standard alias 'NTD' (rows, unique orders, TWD gross sum)
WITH latest_raw AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY updated_at_tw DESC, source_file DESC, source_row_num DESC) AS rn
    FROM stg_orders_raw
)
SELECT
    (SELECT COUNT(*) FROM stg_orders_raw WHERE raw_currency = 'NTD') AS raw_rows,
    COUNT(*) AS unique_orders,
    ROUND(SUM(raw_amount), 2) AS sum_twd
FROM latest_raw
WHERE rn = 1 AND raw_currency = 'NTD';

-- [DQ-03] Within-file duplicate order_id pairs (retry / re-delivery within same batch)
WITH dup_groups AS (
    SELECT
        source_file,
        order_id,
        COUNT(*) AS cnt,
        MIN(updated_at_tw) AS min_upd,
        MAX(updated_at_tw) AS max_upd
    FROM stg_orders_raw
    GROUP BY source_file, order_id
    HAVING COUNT(*) > 1
)
SELECT
    source_file,
    COUNT(*) AS duplicate_order_groups,
    SUM(cnt - 1) AS redundant_rows
FROM dup_groups
GROUP BY source_file
ORDER BY source_file;

-- [DQ-04] Out-of-order stale events in day2 (incoming updated_at_tw < already-loaded day1 updated_at_tw)
WITH prior_state AS (
    SELECT order_id, order_status AS prev_status, updated_at_tw AS prev_updated_at
    FROM (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY updated_at_tw DESC) AS rn
        FROM stg_orders_raw
        WHERE source_file IN ('orders_base.csv', 'orders_incremental_day1.csv')
    ) WHERE rn = 1
),
d2_fx AS (
    SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd
    FROM stg_orders_raw s
    LEFT JOIN ref_fx_rates fx
      ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
    WHERE s.source_file = 'orders_incremental_day2.csv'
)
SELECT
    COUNT(*) AS stale_event_rows,
    COUNT(DISTINCT d.order_id) AS unique_orders,
    p.prev_status,
    d.order_status AS stale_incoming_status,
    ROUND(SUM(d.raw_amount * d.rate_to_twd), 2) AS impacted_twd_if_reverted
FROM d2_fx d
JOIN prior_state p ON d.order_id = p.order_id
WHERE d.updated_at_tw < p.prev_updated_at
GROUP BY p.prev_status, d.order_status;

-- [DQ-05] Late-arriving historical NEW orders in day2 (created in June, arrived in July 2 batch)
WITH prior_ids AS (
    SELECT DISTINCT order_id
    FROM stg_orders_raw
    WHERE source_file IN ('orders_base.csv', 'orders_incremental_day1.csv')
),
d2_new AS (
    SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd,
           ROW_NUMBER() OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw DESC) AS rn
    FROM stg_orders_raw s
    LEFT JOIN prior_ids p ON s.order_id = p.order_id
    LEFT JOIN ref_fx_rates fx
      ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
    WHERE s.source_file = 'orders_incremental_day2.csv'
      AND p.order_id IS NULL
)
SELECT
    COUNT(*) AS late_new_orders,
    MIN(created_date_tw) AS min_order_date,
    MAX(created_date_tw) AS max_order_date,
    ROUND(SUM(raw_amount * rate_to_twd), 2) AS sum_twd,
    SUM(CASE WHEN EXISTS (
        SELECT 1 FROM dim_member m
        WHERE m.member_id = d2_new.member_id AND m.effective_from = '2026-06-30'
    ) THEN 1 ELSE 0 END) AS orders_with_jun30_scd2_change
FROM d2_new
WHERE rn = 1 AND created_date_tw < '2026-07-02';

-- [DQ-06] coupon_discount = -1.0 sentinel values
WITH latest_raw AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY updated_at_tw DESC) AS rn
    FROM stg_orders_raw
)
SELECT
    (SELECT COUNT(*) FROM stg_orders_raw WHERE raw_coupon_discount < 0) AS raw_rows,
    COUNT(*) AS unique_orders,
    MIN(raw_coupon_discount) AS min_val,
    MAX(raw_coupon_discount) AS max_val
FROM latest_raw
WHERE rn = 1 AND raw_coupon_discount < 0;

-- [DQ-07] Orphan product_id not in products.csv (P9xxxx)
WITH latest_raw AS (
    SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd,
           ROW_NUMBER() OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw DESC) AS rn
    FROM stg_orders_raw s
    LEFT JOIN ref_fx_rates fx
      ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
)
SELECT
    (SELECT COUNT(*) FROM stg_orders_raw s LEFT JOIN dim_product p ON s.product_id = p.product_id AND p.is_inferred = 0 WHERE p.product_id IS NULL) AS raw_rows,
    COUNT(*) AS unique_orders,
    COUNT(DISTINCT l.product_id) AS unique_orphan_products,
    ROUND(SUM(l.raw_amount * l.rate_to_twd), 2) AS sum_twd
FROM latest_raw l
LEFT JOIN dim_product p ON l.product_id = p.product_id AND p.is_inferred = 0
WHERE l.rn = 1 AND p.product_id IS NULL;

-- [DQ-08] [PENDING BUSINESS] 1000x inflated amount outliers (price_ratio > 10x base_price * qty)
WITH latest_raw AS (
    SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd,
           p.base_price_twd,
           ROW_NUMBER() OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw DESC) AS rn
    FROM stg_orders_raw s
    LEFT JOIN ref_fx_rates fx
      ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
    LEFT JOIN dim_product p
      ON s.product_id = p.product_id AND p.is_inferred = 0
)
SELECT
    (SELECT COUNT(*) FROM stg_orders_raw s
     LEFT JOIN ref_fx_rates fx ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
     JOIN dim_product p ON s.product_id = p.product_id AND p.is_inferred = 0
     WHERE (s.raw_amount * COALESCE(fx.rate_to_twd, 1.0)) / (p.base_price_twd * s.quantity) > 10.0) AS raw_rows,
    COUNT(*) AS unique_orders,
    ROUND(MIN((raw_amount * rate_to_twd) / (base_price_twd * quantity)), 2) AS min_ratio,
    ROUND(MAX((raw_amount * rate_to_twd) / (base_price_twd * quantity)), 2) AS max_ratio,
    ROUND(SUM(raw_amount * rate_to_twd), 2) AS raw_sum_twd,
    ROUND(SUM(raw_amount * rate_to_twd) / 1000.0, 2) AS div1000_sum_twd
FROM latest_raw
WHERE rn = 1
  AND base_price_twd IS NOT NULL
  AND (raw_amount * rate_to_twd) / (base_price_twd * quantity) > 10.0;

-- [DQ-09] [PENDING BUSINESS] Negative amount orders by status
WITH latest_raw AS (
    SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd,
           ROW_NUMBER() OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw DESC) AS rn
    FROM stg_orders_raw s
    LEFT JOIN ref_fx_rates fx
      ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
)
SELECT
    order_status,
    COUNT(*) AS unique_orders,
    ROUND(SUM(raw_amount * rate_to_twd), 2) AS raw_sum_twd,
    ROUND(SUM(ABS(raw_amount * rate_to_twd)), 2) AS abs_sum_twd
FROM latest_raw
WHERE rn = 1 AND raw_amount < 0
GROUP BY order_status
ORDER BY order_status;

-- [DQ-10] [PENDING BUSINESS] Forward-timestamp illegal transition: cancelled -> paid (day3)
WITH ordered_events AS (
    SELECT
        s.*,
        COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd,
        LAG(s.order_status) OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw ASC) AS prev_status,
        LAG(s.updated_at_tw) OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw ASC) AS prev_updated_at
    FROM stg_orders_raw s
    LEFT JOIN ref_fx_rates fx
      ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
)
SELECT
    COUNT(*) AS transition_events,
    COUNT(DISTINCT order_id) AS unique_orders,
    SUM(CASE WHEN departure_date < updated_date_tw THEN 1 ELSE 0 END) AS orders_past_departure,
    ROUND(SUM(raw_amount * rate_to_twd), 2) AS gross_twd,
    ROUND(SUM(raw_amount * rate_to_twd - CASE WHEN raw_coupon_discount < 0 THEN 0 ELSE raw_coupon_discount END), 2) AS net_twd
FROM ordered_events
WHERE prev_status = 'cancelled' AND order_status = 'paid';

-- [DQ-11] [PENDING BUSINESS] members.csv duplicate (member_id, extract_date) conflicting member_level
WITH conflict_members AS (
    SELECT member_id, extract_date, COUNT(*) AS row_cnt, COUNT(DISTINCT member_level) AS distinct_levels
    FROM stg_members_raw
    GROUP BY member_id, extract_date
    HAVING COUNT(*) > 1
)
SELECT
    (SELECT COUNT(*) FROM conflict_members) AS conflicting_member_dates,
    (SELECT SUM(row_cnt) FROM conflict_members) AS raw_conflicting_rows,
    COUNT(f.order_id) AS impacted_clean_orders,
    ROUND(SUM(f.gross_amount_twd), 2) AS impacted_clean_gross_twd
FROM conflict_members c
LEFT JOIN dim_member m ON c.member_id = m.member_id
LEFT JOIN fact_order f ON m.member_sk = f.member_sk;

-- [DQ-12] members.csv sentinel birth_date = '1900-01-01' (recoverable vs unrecoverable)
WITH bad_bd AS (
    SELECT DISTINCT member_id
    FROM stg_members_raw
    WHERE birth_date = '1900-01-01'
),
has_real_bd AS (
    SELECT DISTINCT member_id
    FROM stg_members_raw
    WHERE birth_date <> '1900-01-01'
)
SELECT
    (SELECT COUNT(*) FROM stg_members_raw WHERE birth_date = '1900-01-01') AS raw_sentinel_rows,
    COUNT(*) AS unique_members_affected,
    SUM(CASE WHEN r.member_id IS NOT NULL THEN 1 ELSE 0 END) AS recoverable_from_other_snapshot,
    SUM(CASE WHEN r.member_id IS NULL THEN 1 ELSE 0 END) AS unrecoverable_set_null
FROM bad_bd b
LEFT JOIN has_real_bd r ON b.member_id = r.member_id;

-- [DQ-13] members.csv sentinel city = 'N/A' (and regression from real city -> N/A)
WITH na_city AS (
    SELECT DISTINCT member_id FROM stg_members_raw WHERE city = 'N/A'
),
has_real_city AS (
    SELECT DISTINCT member_id FROM stg_members_raw WHERE city <> 'N/A'
),
regressions AS (
    SELECT a.member_id
    FROM stg_members_raw a
    JOIN stg_members_raw b
      ON a.member_id = b.member_id AND b.extract_date > a.extract_date
    WHERE a.city <> 'N/A' AND b.city = 'N/A'
)
SELECT
    (SELECT COUNT(*) FROM stg_members_raw WHERE city = 'N/A') AS raw_na_rows,
    COUNT(*) AS unique_members_with_na,
    SUM(CASE WHEN r.member_id IS NOT NULL THEN 1 ELSE 0 END) AS also_have_real_city,
    (SELECT COUNT(DISTINCT member_id) FROM regressions) AS regression_real_to_na_members
FROM na_city n
LEFT JOIN has_real_city r ON n.member_id = r.member_id;

-- [DQ-14] members.csv redundant no-change snapshots suppressed by SCD2
WITH dedup_members AS (
    SELECT
        member_id,
        extract_date,
        member_level,
        NULLIF(city, 'N/A') AS clean_city,
        ROW_NUMBER() OVER (
            PARTITION BY member_id, extract_date
            ORDER BY CASE member_level WHEN '白金' THEN 4 WHEN '金卡' THEN 3 WHEN '銀卡' THEN 2 ELSE 1 END DESC
        ) AS rn
    FROM stg_members_raw
),
ordered_snap AS (
    SELECT
        member_id,
        extract_date,
        member_level,
        clean_city,
        LAG(member_level) OVER (PARTITION BY member_id ORDER BY extract_date) AS prev_level,
        LAG(clean_city)   OVER (PARTITION BY member_id ORDER BY extract_date) AS prev_city
    FROM dedup_members
    WHERE rn = 1
)
SELECT
    COUNT(*) AS total_dedup_snapshots,
    SUM(CASE
        WHEN prev_level IS NOT NULL
         AND member_level = prev_level
         AND (
             COALESCE(clean_city, '__NULL__') = COALESCE(prev_city, '__NULL__')
             OR (clean_city IS NULL AND prev_city IS NOT NULL)
         )
        THEN 1 ELSE 0
    END) AS suppressed_no_change_snapshots,
    (SELECT COUNT(*) FROM dim_member) AS final_dim_member_scd2_rows
FROM ordered_snap;

-- [DQ-15] [PENDING BUSINESS] 'completed' status occurring before departure_date (revenue recognition semantics)
SELECT
    COUNT(*) AS completed_clean_orders,
    ROUND(SUM(f.gross_amount_twd), 2) AS completed_total_twd,
    SUM(CASE WHEN dd.full_date > ud.full_date THEN 1 ELSE 0 END) AS completed_before_departure_cnt,
    ROUND(SUM(CASE WHEN dd.full_date > ud.full_date THEN f.gross_amount_twd ELSE 0 END), 2) AS completed_before_departure_twd,
    SUM(CASE WHEN dd.full_date > '2026-07-03' THEN 1 ELSE 0 END) AS completed_future_dep_after_0703_cnt,
    ROUND(SUM(CASE WHEN dd.full_date > '2026-07-03' THEN f.gross_amount_twd ELSE 0 END), 2) AS completed_future_dep_after_0703_twd
FROM fact_order f
JOIN dim_date dd ON f.departure_date_key = dd.date_key
JOIN dim_date ud ON f.updated_date_key = ud.date_key
WHERE f.order_status = 'completed';

-- [DQ-16] Orders referencing inactive products (products.is_active = 'N'), incl. July new orders
SELECT
    COUNT(*) AS total_clean_orders_inactive_prod,
    ROUND(SUM(f.gross_amount_twd), 2) AS total_twd,
    SUM(CASE WHEN od.full_date >= '2026-07-01' THEN 1 ELSE 0 END) AS july_new_orders_inactive_prod,
    ROUND(SUM(CASE WHEN od.full_date >= '2026-07-01' THEN f.gross_amount_twd ELSE 0 END), 2) AS july_new_orders_twd
FROM fact_order f
JOIN dim_product p ON f.product_sk = p.product_sk
JOIN dim_date od   ON f.order_date_key = od.date_key
WHERE p.is_active = 'N';

-- [DQ-17] FX coverage proof: order_date_tw vs updated_date_tw for USD/JPY orders
SELECT
    SUM(CASE WHEN norm_currency IN ('USD', 'JPY') AND fx_ord.rate_to_twd IS NULL THEN 1 ELSE 0 END) AS missing_fx_on_order_date,
    SUM(CASE WHEN norm_currency IN ('USD', 'JPY') AND fx_upd.rate_to_twd IS NULL THEN 1 ELSE 0 END) AS missing_fx_on_updated_date
FROM stg_orders_raw s
LEFT JOIN ref_fx_rates fx_ord ON s.created_date_tw = fx_ord.rate_date AND s.norm_currency = fx_ord.currency
LEFT JOIN ref_fx_rates fx_upd ON s.updated_date_tw = fx_upd.rate_date AND s.norm_currency = fx_upd.currency;

-- [DQ-18] [PENDING BUSINESS] FX conversion date sensitivity: order_date vs updated_date (ffill) vs departure_date (ffill)
SELECT
    COUNT(*) AS total_clean_orders,
    SUM(CASE WHEN f.original_currency <> 'TWD' THEN 1 ELSE 0 END) AS fx_orders,
    SUM(CASE WHEN f.original_currency <> 'TWD' AND od.full_date <> ud.full_date THEN 1 ELSE 0 END) AS fx_orders_order_ne_updated,
    SUM(CASE WHEN f.original_currency <> 'TWD' AND ud.full_date > '2026-07-03' THEN 1 ELSE 0 END) AS fx_orders_updated_need_ffill,
    SUM(CASE WHEN f.original_currency <> 'TWD' AND dd.full_date > '2026-07-03' THEN 1 ELSE 0 END) AS fx_orders_dep_need_ffill,
    ROUND(SUM(f.gross_amount_twd), 2) AS sum_order_date_twd,
    ROUND(SUM(ROUND(f.original_amount * fxu.rate_to_twd, 2)), 2) AS sum_updated_date_ffill_twd,
    ROUND(SUM(ROUND(f.original_amount * fxu.rate_to_twd, 2) - f.gross_amount_twd), 2) AS updated_vs_order_net_diff_twd,
    ROUND(SUM(ABS(ROUND(f.original_amount * fxu.rate_to_twd, 2) - f.gross_amount_twd)), 2) AS updated_vs_order_abs_diff_twd,
    ROUND(SUM(ROUND(f.original_amount * fxd.rate_to_twd, 2)), 2) AS sum_dep_date_ffill_twd,
    ROUND(SUM(ROUND(f.original_amount * fxd.rate_to_twd, 2) - f.gross_amount_twd), 2) AS dep_vs_order_net_diff_twd,
    ROUND(SUM(ABS(ROUND(f.original_amount * fxd.rate_to_twd, 2) - f.gross_amount_twd)), 2) AS dep_vs_order_abs_diff_twd
FROM fact_order f
JOIN dim_date od ON f.order_date_key = od.date_key
JOIN dim_date ud ON f.updated_date_key = ud.date_key
JOIN dim_date dd ON f.departure_date_key = dd.date_key
JOIN ref_fx_rates fxu
  ON fxu.currency = f.original_currency
 AND fxu.rate_date = CASE WHEN ud.full_date > '2026-07-03' THEN '2026-07-03' ELSE ud.full_date END
JOIN ref_fx_rates fxd
  ON fxd.currency = f.original_currency
 AND fxd.rate_date = CASE WHEN dd.full_date > '2026-07-03' THEN '2026-07-03' ELSE dd.full_date END;

-- [DQ-19] fx_rates.csv missing home currency TWD (impact if TWD=1.0 is not explicitly injected)
SELECT
    COUNT(*) AS twd_clean_orders_incl_ntd,
    ROUND(SUM(gross_amount_twd), 2) AS twd_clean_gross_twd,
    ROUND(SUM(gross_amount_twd) * 100.0 / (SELECT SUM(gross_amount_twd) FROM fact_order), 2) AS pct_of_total_gmv
FROM fact_order
WHERE original_currency = 'TWD';

-- [DQ-20] Verified clean checks (negative evidence: expected 0 violations across all checks)
SELECT
    (SELECT COUNT(*) FROM (
        SELECT source_file, order_id, updated_at_tw, COUNT(*) c
        FROM stg_orders_raw GROUP BY source_file, order_id, updated_at_tw HAVING c > 1
    )) AS same_order_same_updated_at_conflicts,
    (SELECT COUNT(*) FROM stg_orders_raw WHERE raw_amount = 0) AS zero_amount_rows,
    (SELECT COUNT(*) FROM stg_orders_raw WHERE quantity <= 0) AS non_positive_quantity_rows,
    (SELECT COUNT(*) FROM stg_orders_raw WHERE departure_date < created_date_tw) AS departure_before_order_rows,
    (SELECT COUNT(*) FROM stg_orders_raw WHERE updated_at_tw < created_at_tw) AS updated_before_created_rows,
    (SELECT COUNT(*) FROM stg_orders_raw s LEFT JOIN (SELECT DISTINCT member_id FROM stg_members_raw) m ON s.member_id = m.member_id WHERE m.member_id IS NULL) AS orphan_member_order_rows,
    (SELECT COUNT(*) FROM dim_product WHERE is_inferred = 0 AND (base_price_twd <= 0 OR trip_days <= 0)) AS invalid_master_product_rows,
    (SELECT COUNT(*) FROM ref_fx_rates WHERE (currency = 'USD' AND (rate_to_twd < 20 OR rate_to_twd > 45)) OR (currency = 'JPY' AND (rate_to_twd < 0.1 OR rate_to_twd > 0.4)) OR rate_to_twd <= 0) AS abnormal_fx_rate_rows,
    (SELECT COUNT(*) FROM (
        SELECT d.full_date
        FROM dim_date d
        LEFT JOIN ref_fx_rates fx ON d.full_date = fx.rate_date AND fx.currency = 'USD'
        WHERE d.full_date BETWEEN '2026-04-28' AND '2026-07-03' AND fx.rate_to_twd IS NULL
    )) AS fx_weekend_or_holiday_gaps;
