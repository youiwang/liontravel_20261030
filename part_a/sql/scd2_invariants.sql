-- ============================================================================
-- Part A: 5 Mandatory SCD Type 2 Invariant Assertions for dim_member
-- Every query below MUST return 0 rows (0 violations).
-- Executed automatically via: python -m part_a.src.pipeline --verify-scd2
-- ============================================================================

-- [SCD2-01] Every member must have exactly 1 current record (is_current = 1)
SELECT
    member_id,
    SUM(is_current) AS current_cnt
FROM dim_member
GROUP BY member_id
HAVING SUM(is_current) <> 1;

-- [SCD2-02] Half-open intervals [effective_from, effective_to) must have zero overlaps and zero gaps
WITH ordered AS (
    SELECT
        member_id,
        effective_from,
        effective_to,
        LEAD(effective_from) OVER (PARTITION BY member_id ORDER BY effective_from) AS next_from
    FROM dim_member
)
SELECT
    member_id,
    effective_from,
    effective_to,
    next_from
FROM ordered
WHERE (next_from IS NOT NULL AND effective_to <> next_from)
   OR (next_from IS NULL AND effective_to <> '9999-12-31');

-- [SCD2-03] Adjacent versions must have a genuine tracked attribute change (no version bloat)
WITH ordered AS (
    SELECT
        member_id,
        effective_from,
        attr_hash,
        LAG(attr_hash) OVER (PARTITION BY member_id ORDER BY effective_from) AS prev_hash
    FROM dim_member
)
SELECT
    member_id,
    effective_from,
    attr_hash,
    prev_hash
FROM ordered
WHERE prev_hash IS NOT NULL
  AND attr_hash = prev_hash;

-- [SCD2-04] Deterministic surrogate key member_sk must be non-null, non-empty, and unique
SELECT
    member_sk,
    COUNT(*) AS cnt
FROM dim_member
GROUP BY member_sk
HAVING member_sk IS NULL OR member_sk = '' OR COUNT(*) > 1;

-- [SCD2-05] Point-in-Time Join non-inflation & exact key match on fact_order
WITH fact_with_nat AS (
    SELECT
        f.order_id,
        f.member_sk AS stored_member_sk,
        m0.member_id,
        od.full_date AS order_date
    FROM fact_order f
    JOIN dim_member m0 ON f.member_sk = m0.member_sk
    JOIN dim_date od   ON f.order_date_key = od.date_key
),
pit_joined AS (
    SELECT
        fn.order_id,
        fn.stored_member_sk,
        d.member_sk AS pit_member_sk
    FROM fact_with_nat fn
    LEFT JOIN dim_member d
      ON fn.member_id = d.member_id
     AND fn.order_date >= d.effective_from
     AND fn.order_date < d.effective_to
)
SELECT
    order_id,
    COUNT(*) AS match_cnt,
    MIN(stored_member_sk) AS stored_sk,
    MIN(pit_member_sk) AS pit_sk
FROM pit_joined
GROUP BY order_id
HAVING COUNT(*) <> 1
    OR MIN(pit_member_sk) IS NULL
    OR MIN(stored_member_sk) <> MIN(pit_member_sk);
