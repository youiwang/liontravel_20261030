-- =============================================================================
-- Module E｜AI 問數專用認證語意視圖 (Certified Semantic View for Text-to-SQL)
-- -----------------------------------------------------------------------------
-- 適用引擎：SQLite（可直接於 candidate_package/module_E/warehouse 驗證）
--           與 Microsoft Fabric Warehouse（僅需將 CREATE VIEW 改為 CREATE OR ALTER VIEW）
--
-- 設計目標：對應模組 E 守門機制揭露之 E1~E6 錯誤型態，從語意層源頭根絕：
--   [E1] 漏排 cancelled：預先計算 revenue_twd / net_revenue_twd（cancelled 歸 0）
--        以及 avg_net_order_numerator_twd（cancelled 為 NULL，避免稀釋 AVG 分母）
--   [E2] 淨額忘扣折扣：將原始毛額改名 order_gross_amount_twd，並直接提供
--        order_net_amount_twd = amount_twd - coupon_discount_twd
--   [E3] SCD2 自然鍵 Fan-out：視圖內強制以 f.member_sk = m.member_sk 展開下單當下
--        歷史會員屬性（member_level_at_order / member_city_at_order），並同時以
--        子查詢綁定最新屬性（member_level_current / member_city_current），
--        讓 AI 角色完全無需自行 JOIN dim_member，從根源消滅 1:N 倍增風險
--   [E4] 幻覺欄位 cancel_flag：內建標準 0/1 旗標 is_cancelled / is_completed
--   [E6] 跨年與中文標籤防護：內建 order_year_month ('YYYY-MM')、day_type ('週末'/'平日')
-- =============================================================================

DROP VIEW IF EXISTS vw_ai_order_metrics;

CREATE VIEW vw_ai_order_metrics AS
SELECT
    -- 訂單主鍵與狀態
    f.order_id,
    f.order_status,
    f.quantity,

    -- [E4] 標準衍生布林旗標（避免 LLM 幻覺 cancel_flag / completed_flag）
    CASE WHEN f.order_status = 'cancelled' THEN 1 ELSE 0 END                    AS is_cancelled,
    CASE WHEN f.order_status = 'completed' THEN 1 ELSE 0 END                    AS is_completed,
    CASE WHEN f.order_status <> 'cancelled' THEN 1 ELSE 0 END                   AS is_valid_revenue_order,

    -- 日期維度（預先關聯 dim_date，補齊 YYYY-MM 與中文日別標籤）
    d.date_key                                                                  AS order_date_key,
    d.full_date                                                                 AS order_date,
    d.year                                                                      AS order_year,
    d.month                                                                     AS order_month,
    printf('%04d-%02d', d.year, d.month)                                        AS order_year_month,
    d.weekday                                                                   AS order_weekday,
    d.is_weekend                                                                AS is_weekend,
    CASE WHEN d.is_weekend = 'Y' THEN '週末' ELSE '平日' END                      AS day_type,

    -- [E2] 明確區分「訂單毛額」與「訂單淨額」，消除 amount_twd 語意歧義
    f.amount_twd                                                                AS order_gross_amount_twd,
    f.coupon_discount_twd                                                       AS coupon_discount_twd,
    (f.amount_twd - f.coupon_discount_twd)                                      AS order_net_amount_twd,

    -- [E1] 權威口徑預計算金額（已內建排除 cancelled，供 SUM 直接加總）
    CASE
        WHEN f.order_status <> 'cancelled' THEN f.amount_twd
        ELSE 0.0
    END                                                                         AS revenue_twd,
    CASE
        WHEN f.order_status <> 'cancelled' THEN (f.amount_twd - f.coupon_discount_twd)
        ELSE 0.0
    END                                                                         AS net_revenue_twd,

    -- [E1 + E2] 專供 AVG() 使用之條件淨額（cancelled 設為 NULL，避免 0 稀釋平均分母！）
    CASE
        WHEN f.order_status <> 'cancelled' THEN (f.amount_twd - f.coupon_discount_twd)
        ELSE NULL
    END                                                                         AS valid_order_net_for_avg_twd,
    CASE
        WHEN f.order_status <> 'cancelled' THEN f.amount_twd
        ELSE NULL
    END                                                                         AS valid_order_gross_for_avg_twd,

    -- [E3] SCD Type 2 歷史歸因（預設使用，已透過 member_sk 鎖定下單當下有效版本）
    f.member_id                                                                 AS member_id,
    m_pit.member_level                                                          AS member_level_at_order,
    m_pit.city                                                                  AS member_city_at_order,

    -- [E3] 會員目前最新屬性（僅當問題明確詢問「目前」等級／城市時使用，已預濾 is_current='Y'）
    m_cur.member_level                                                          AS member_level_current,
    m_cur.city                                                                  AS member_city_current,

    -- 產品維度（已預先以 product_sk 關聯）
    p.product_id,
    p.product_name,
    p.product_type,
    p.destination_country
FROM fact_order f
INNER JOIN dim_date d
    ON f.date_key = d.date_key
INNER JOIN dim_member m_pit
    ON f.member_sk = m_pit.member_sk
INNER JOIN dim_member m_cur
    ON f.member_id = m_cur.member_id
   AND m_cur.is_current = 'Y'
INNER JOIN dim_product p
    ON f.product_sk = p.product_sk;
