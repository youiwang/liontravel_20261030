# Part A-3｜資料品質檢核報告 (Data Quality Audit Report)

本報告針對 `candidate_package/dataset/` 全部 7 個原始 CSV（訂單 4 檔共 113,990 列 / 112,060 筆唯一訂單；會員 9,030 列 / 8,000 人；產品 300 筆；匯率 134 筆）進行系統性品質稽核。

- **報告結構**：
  - **第一節：待業務確認項目（6 項）**——處理方式取決於業務規則而非純工程判斷，**絕不自行拍板**，固定以 4 欄結構（問題與 SQL、問誰與問什麼、不同解讀量化影響、暫採假設與確認後單點切換位置）完整呈現。
  - **第二節：工程明確判定與修復項目（13 項）**——具備客觀技術或數學實證之格式、時區、去重、亂序、哨兵值、本幣匯率缺漏與參照完整性問題。
  - **第三節：補充結構與維運監控觀察（2 項）**。
  - **第四節：已掃描確認為 0 筆異常清單（Verified Clean Checks，負面證據）**——證明已全面排查並以可執行 SQL `[DQ-20]` 佐證非遺漏檢查。
  - **第五節：稽核總結與對帳平衡表**。
- **可重現驗證**：本報告全部 SQL 偵測查詢均已收錄於 [`part_a/sql/dq_checks.sql`](../sql/dq_checks.sql)，可透過以下指令直接對 `warehouse.db` 執行並逐筆複核：
  ```powershell
  python -m part_a.src.pipeline --verify-dq
  ```

---

## 總覽索引表（共 19 項品質與語意議題＋9 項零異常負面證據）

| 編號 | 性質分類 | 來源檔案 | 問題摘要 | 影響規模（實測） | 金額／業務影響 | 處置狀態 |
|---|---|---|---|---|---|---|
| **DQ-08** | **待業務確認** | `orders_base`, `day1` | `amount` 異常放大 **1,000 倍** | 41 列 / **40 筆訂單** | 原始 109.90 億 TWD（佔原始總 GMV **26.49%**） | 暫採隔離 (`fact_order_quarantine`) |
| **DQ-09** | **待業務確認** | `orders_base` | `amount` 為**負數**（遍及全部 4 種狀態） | 50 列 / **50 筆訂單** | 原始 -1,211.91 萬 TWD（與取絕對值相差 2,423.83 萬） | 暫採隔離 (`fact_order_quarantine`) |
| **DQ-10** | **待業務確認** | `orders_base` → `day3` | 時間向前之 **`cancelled → paid`** 轉移 | 20 列 / **20 筆訂單**（6 筆已過出發日） | 543.34 萬 TWD（淨額 542.49 萬） | 暫採終止狀態守門維持 `cancelled` |
| **DQ-11** | **待業務確認** | `members.csv` | `2026-04-30` 同日同會員**等級衝突** | 60 列 / **30 位會員**（429 筆訂單） | 1.18 億 TWD 訂單卡別歸屬挪移 | 暫採高階等級＋標記衝突旗標 |
| **DQ-15** | **待業務確認** | `orders_*.csv` | **`completed` 早於 `departure_date`** 語意 | **25,584 筆**正常單（佔 `completed` 86.4%） | 69.19 億 TWD（60.70 億出發日在 07-03 後） | 保留原狀態，待確認 IFRS 15 認列口徑 |
| **DQ-18** | **待業務確認** | `orders_*.csv` + `fx_rates.csv` | **匯率換算基準日**（下單日 vs 更新日 vs 出發日） | **30,993 筆**外幣單（下單日 ≠ 更新日） | 更新日淨差 **-597.72 萬**（絕對差 2,888.60 萬）；出發日淨差 **-6,373.11 萬**（絕對差 1.55 億） | 暫採 `order_date_tw`（0 筆缺匯率） |
| **DQ-00** | 工程修復 | 全部 7 檔 | 檔案含 **UTF-8 BOM** (`\xef\xbb\xbf`) | 7 / 7 檔首欄 | 若未處理會造成首欄名錯為 `\ufefforder_id` | 統一以 `utf-8-sig` 讀取 |
| **DQ-01a** | 工程修復 | `orders_*.csv` | `order_created_at` 混用 **UTC `Z`** | 3,049 列 / **3,001 筆訂單**（985 筆跨日） | 2.72 億有效單跨日；334 外幣單絕對匯差 20.14 萬 | 轉 `Asia/Taipei (+08:00)` |
| **DQ-01b** | 工程修復 | `orders_*.csv` | `order_created_at` **無時區斜線格式** | 3,061 列 / **3,001 筆訂單** | 若誤當 UTC 將生 329 筆 `updated < created` | 實證為 `+08:00` 並標準化 |
| **DQ-02** | 工程修復 | `orders_*.csv` | 幣別非標準代碼 **`NTD`** | 204 列 / **200 筆訂單** | 5,187.35 萬 TWD（若未轉將漏匯率變 NULL） | 正規化 `NTD → TWD` |
| **DQ-03** | 工程修復 | `orders_*.csv` | **同批次內 `order_id` 重複派送** | 85 組 / **85 列冗餘**（`base`40、`day1~3`各15） | 2~29 秒內同 payload 重送，未去重會膨脹 | 批次內保留最大 `updated_at_tw` |
| **DQ-04** | 工程修復 | `day2` | **跨批次亂序過期事件**（早 30 小時） | **25 筆訂單**（`day1`已取消、`day2`送舊`paid`） | 若盲目覆寫會虛增 743.11 萬 TWD 營收 | 水位比較 `incoming > existing` 忽略 |
| **DQ-05** | 工程修復 | `day2` | **遲到歷史新單＋孤兒更新**（6 月單、首見即 `paid`） | **60 筆訂單**（`06-10 ~ 06-24`） | 1,588.85 萬 TWD；6 筆受 `06-30` SCD2 異動影響 | 以 `UPSERT` 接納並依 `order_date_tw` 做 FX 與 PIT Join |
| **DQ-06** | 工程修復 | `orders_*.csv` | `coupon_discount = -1.0` 哨兵值 | 305 列 / **300 筆訂單** | 直接相減會反增 +300 TWD 且扭曲券均額 | 轉 `NULL`（淨額視同 0）＋旗標 |
| **DQ-07** | 工程修復 | `orders_base`, `day3` | **孤兒 `product_id` (`P9xxxx`)** | 121 列 / **120 筆訂單** / 118 個代碼 | 3,293.05 萬 TWD（INNER JOIN 會直接遺失） | `dim_product` 建 Inferred 推斷列 |
| **DQ-12** | 工程修復 | `members.csv` | 生日哨兵 **`1900-01-01`** | 80 列 / **80 位會員**（17 人可回補） | 誤算年齡 126 歲；可能觸發假 SCD2 版本 | 轉 `NULL`、Type 1 跨快照回補 17 人 |
| **DQ-13** | 工程修復 | `members.csv` | 縣市哨兵 **`N/A`**（含 2 人退化） | 70 列 / **70 位會員**（2 人由真縣市退為 `N/A`） | 誤拆維度／覆蓋既有有效縣市 | 轉 `NULL`；退化 2 人沿用前次縣市 |
| **DQ-14** | 工程修復 | `members.csv` | **連續無實質異動快照** | **201 列**（含無變化、僅生日噪訊、退化保護） | 膨脹 `dim_member` 並製造冗餘版本 | SCD2 比對 `attr_hash`，抑制合併 |
| **DQ-19** | 工程修復 | `fx_rates.csv` | **本幣 `TWD = 1.0` 缺漏**（僅列 `USD`/`JPY`） | **74,683 筆**有效台幣訂單（含 200 筆 `NTD`） | 203.69 億 TWD（佔總 GMV **66.75%**）；直接 JOIN 會變 NULL | 載入 `ref_fx_rates` 時自動補齊每日 `TWD = 1.0` |

---

## 第一節｜待業務確認項目（6 項）

### 1. [DQ-08] 金額異常放大 1,000 倍 (`amount` 1000x Outlier) — `【待業務確認】`

- **問題描述**：40 筆唯一訂單（41 列：`orders_base.csv` 40 筆，其中 `ORD00053792` 於 `day1` 更新狀態為 `completed` 且維持異常金額）之換算後台幣金額，竟高達產品定價 × 數量的 **862.97 ～ 1,240.71 倍**（全體正常訂單比值嚴格落於 `0.82 ～ 1.27`）；且跨 `TWD`（26 筆）、`USD`（8 筆）、`JPY`（6 筆）與全部 4 種訂單狀態，原始金額尾數均呈現乘以 1,000 之特徵（如 `TWD 281,026,000.0`、`JPY 2,280,564,000.0`、`USD 10,302,430.0`）。
- **影響規模**：41 原始列 / **40 筆唯一訂單**（僅佔總訂單 0.036%，卻使原始總 GMV 暴增 **+36.0%**，佔原始總額 **26.49%**！）。
- **偵測方式（對應 `dq_checks.sql [DQ-08]`）**：
  ```sql
  WITH latest_raw AS (
      SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd, p.base_price_twd,
             ROW_NUMBER() OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw DESC) AS rn
      FROM stg_orders_raw s
      LEFT JOIN ref_fx_rates fx ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
      LEFT JOIN dim_product p   ON s.product_id = p.product_id AND p.is_inferred = 0
  )
  SELECT COUNT(*) AS unique_orders,
         ROUND(MIN((raw_amount * rate_to_twd) / (base_price_twd * quantity)), 2) AS min_ratio,
         ROUND(MAX((raw_amount * rate_to_twd) / (base_price_twd * quantity)), 2) AS max_ratio,
         ROUND(SUM(raw_amount * rate_to_twd), 2) AS raw_sum_twd,
         ROUND(SUM(raw_amount * rate_to_twd) / 1000.0, 2) AS div1000_sum_twd
  FROM latest_raw
  WHERE rn = 1 AND base_price_twd IS NOT NULL
    AND (raw_amount * rate_to_twd) / (base_price_twd * quantity) > 10.0;
  ```
- **詢問對象與問題**：
  - **問誰**：財務部（對帳組）＋ 上游訂單系統 (OMS) 開發團隊。
  - **問什麼**：(1) 這 40 筆訂單是否因匯出批次發生金額單位／小數點位移（×1,000）的系統 bug？(2) 上游系統實際請款金額是否為原值除以 1,000？(3) 應由上游重送更正檔覆蓋，還是授權 DW 端依規則自動除以 1,000 修正？
- **不同解讀下之量化影響**：
  | 解讀方案 | 40 筆訂單計入 GMV (TWD) | 全體有效 GMV 變化（對比基準 305.15 億） | 風險說明 |
  |---|---:|---:|---|
  | 方案 A：保留原值直接入倉 | `10,989,626,515.62` | **+36.01%**（虛增近 110 億） | 嚴重摧毀所有營收、客單價與業績達成率報表 |
  | 方案 B：確認為單位錯誤並除以 1,000 | `10,989,626.51` | **+0.036%**（+1,098.96 萬） | 須有財務／OMS 簽核後方可修改財務原值 |
  | **方案 C（暫採）：隔離至 `fact_order_quarantine`** | `0.00`（隔離保留） | **0.00%**（偏差最多 -0.036%） | 保護 BI 報表不被 110 億汙染，且不擅改金額、不遺失資料 |
- **本管線暫採假設與後續切換點**：採用**方案 C（隔離處置）**，於 `fact_order_quarantine` 保留原始值並附加 `estimated_corrected_twd = raw / 1000` 供財務核對；未來若確認由上游重送更正檔，直接重跑增量批即可自動寫回 `fact_order`，若授權 DW 端放行或除 1,000 修正，僅需調整 `part_a/src/config.py::PipelinePolicy.quarantine_amount_anomalies` 與 `fact_orders.py` 之修正分流規則即可一鍵重跑。

---

### 2. [DQ-09] 負數訂單金額 (`amount < 0`) — `【待業務確認】`

- **問題描述**：50 筆唯一訂單（全數位於 `orders_base.csv`）的 `amount` 為負數，但令人警覺的是它們**平均分散在全部 4 種訂單狀態**——包含 `paid`（17 筆）、`completed`（14 筆）、`created`（10 筆）與 `cancelled`（9 筆），並非只存在於取消或退款單！且其絕對值與 `base_price_twd * quantity` 的比值為 `0.85 ～ 1.23`（與正常訂單分佈完全一致）。
- **影響規模**：50 原始列 / **50 筆唯一訂單**。
- **偵測方式（對應 `dq_checks.sql [DQ-09]`）**：
  ```sql
  WITH latest_raw AS (
      SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd,
             ROW_NUMBER() OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw DESC) AS rn
      FROM stg_orders_raw s
      LEFT JOIN ref_fx_rates fx ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
  )
  SELECT order_status, COUNT(*) AS unique_orders,
         ROUND(SUM(raw_amount * rate_to_twd), 2) AS raw_sum_twd,
         ROUND(SUM(ABS(raw_amount * rate_to_twd)), 2) AS abs_sum_twd
  FROM latest_raw
  WHERE rn = 1 AND raw_amount < 0
  GROUP BY order_status ORDER BY order_status;
  ```
- **詢問對象與問題**：
  - **問誰**：財務會計團隊 ＋ OMS 系統 PM／工程師。
  - **問什麼**：(1) 為何 `created`、`paid`、`completed` 狀態的訂單也會出現負金額？(2) 這些紀錄是上游匯出符號反轉錯誤（應取絕對值），還是人工沖帳／退費折讓單（Credit Memo）借用既有狀態寫入？
- **不同解讀下之量化影響**（細分狀態：`cancelled` 9 筆 -301.03 萬、`completed` 14 筆 -290.21 萬、`created` 10 筆 -245.23 萬、`paid` 17 筆 -375.44 萬）：
  | 解讀方案 | 50 筆總 GMV 影響 (TWD) | 其中 `paid + completed` (31 筆) 影響 (TWD) | 與原始保留之差額 (TWD) |
  |---|---:|---:|---:|
  | 方案 A：視為退款／折讓保留負值 | `-12,119,132.93` | `-6,656,447.42` | 基準 `0.00` |
  | 方案 B：視為正負號 bug 取 `ABS()` | `+12,119,132.93` | `+6,656,447.42` | **+24,238,265.86**（實收差 +1,331.29 萬） |
  | **方案 C（暫採）：隔離至 `fact_order_quarantine`** | `0.00`（隔離保留） | `0.00` | **+12,119,132.93** |
- **本管線暫採假設與後續切換點**：因未確認究竟是符號反轉（+1,212 萬）或退費沖銷（-1,212 萬），兩種解讀相差高達 **2,424 萬 TWD**，絕不可擅自取 `ABS()`；暫採**方案 C（隔離處置）**並於隔離表保留 `raw_gross_amount_twd` 與 `estimated_corrected_twd = ABS()` 供業務簽核。未來確認後僅需調整 `part_a/src/config.py::PipelinePolicy.quarantine_amount_anomalies`（若屬合法退費折讓則放行保留負值入倉，或上游補送修正檔重跑）。

---

### 3. [DQ-10] 時間順序向前的異常狀態轉移：`cancelled → paid` — `【待業務確認】`

- **問題描述**：`orders_incremental_day3.csv` 中有 **20 筆**在 `orders_base.csv`（5～6 月）原為 `cancelled` 的訂單，收到時間戳明顯較新（`2026-07-03`）且狀態為 `paid` 的更新事件。更關鍵的是，這 20 筆之中有 **6 筆的 `departure_date` 早於 `2026-07-03`**（例如 `ORD00002495` 出發日為 `2026-05-26`、5/15 已取消，卻在出發日過後逾一個月的 `2026-07-03` 變成 `paid`！）。
- **影響規模**：**20 筆唯一訂單**（其中 6 筆已過出發日），總毛額 **5,433,410.88 TWD**、總淨額 **5,424,860.88 TWD**。
- **偵測方式（對應 `dq_checks.sql [DQ-10]`）**：
  ```sql
  WITH ordered_events AS (
      SELECT s.*, COALESCE(fx.rate_to_twd, 1.0) AS rate_to_twd,
             LAG(s.order_status) OVER (PARTITION BY s.order_id ORDER BY s.updated_at_tw ASC) AS prev_status
      FROM stg_orders_raw s
      LEFT JOIN ref_fx_rates fx ON s.created_date_tw = fx.rate_date AND s.norm_currency = fx.currency
  )
  SELECT COUNT(*) AS transition_events, COUNT(DISTINCT order_id) AS unique_orders,
         SUM(CASE WHEN departure_date < updated_date_tw THEN 1 ELSE 0 END) AS orders_past_departure,
         ROUND(SUM(raw_amount * rate_to_twd), 2) AS gross_twd,
         ROUND(SUM(raw_amount * rate_to_twd - CASE WHEN raw_coupon_discount < 0 THEN 0 ELSE raw_coupon_discount END), 2) AS net_twd
  FROM ordered_events
  WHERE prev_status = 'cancelled' AND order_status = 'paid';
  ```
- **詢問對象與問題**：
  - **問誰**：訂單系統 PM ＋ 金流對帳組 ＋ 旅遊業務營運團隊。
  - **問什麼**：(1) 業務規則上「已取消 (`cancelled`)」訂單是否允許原單號復原為「已付款 (`paid`)」，還是必須重開新單？(2) 這 20 筆（尤其已過出發日的 6 筆）是否為第三方金流延遲對帳回調（Webhook Retry / Settlement Batch）誤將已取消單覆寫回 `paid`？
- **不同解讀下之量化影響**：
  | 解讀方案 | `cancelled` 筆數 / 毛額 (TWD) | `paid` 筆數 / 毛額 (TWD) | 淨營收口徑差異 (`paid+completed`) |
  |---|---:|---:|---:|
  | **方案 A（暫採）：保守阻擋（維持 `cancelled`）** | 14,849 筆 / `4,061,433,596.70` | 49,710 筆 / `13,559,217,238.38` | 基準 `0.00`（不冒然虛增營收） |
  | 方案 B：視為合法復單（改為 `paid`） | 14,829 筆 / `4,056,000,185.58` | 49,730 筆 / `13,564,650,647.93` | **+5,433,410.88 毛額 / +5,424,860.88 淨額** |
- **本管線暫採假設**：採用**方案 A（保守阻擋終止狀態回退）**，於 `fact_order` 維持 `cancelled` 並將全部 20 筆寫入 `dq_anomaly_log`（`ILLEGAL_STATUS_TRANSITION`, severity=`BLOCKED`），待確認後可透過調整 `PipelinePolicy.block_cancelled_to_paid = False` 一鍵重跑切換。

---

### 4. [DQ-11] `members.csv` 同日 (`2026-04-30`) 會員等級衝突 — `【待業務確認】`

- **問題描述**：`members.csv` 在 `extract_date = 2026-04-30` 有 **30 位會員**各出現 2 筆紀錄（共 60 列），除 `member_level` 不同外其餘欄位完全一致，且缺乏更細時間戳或版本序號可供判定先後。衝突組合涵蓋：`一般 vs 銀卡`（10 人）、`一般 vs 白金`（8 人，跨兩階跳級！）、`銀卡 vs 金卡`（5 人）、`金卡 vs 白金`（7 人）。
- **影響規模**：60 原始列 / **30 位會員**，關聯到 `fact_order` 中 **429 筆有效訂單**、總毛額 **117,753,884.75 TWD**。
- **偵測方式（對應 `dq_checks.sql [DQ-11]`）**：
  ```sql
  WITH conflict_members AS (
      SELECT member_id, extract_date, COUNT(*) AS row_cnt
      FROM stg_members_raw
      GROUP BY member_id, extract_date
      HAVING COUNT(*) > 1
  )
  SELECT (SELECT COUNT(*) FROM conflict_members) AS conflicting_member_dates,
         (SELECT SUM(row_cnt) FROM conflict_members) AS raw_conflicting_rows,
         COUNT(f.order_id) AS impacted_clean_orders,
         ROUND(SUM(f.gross_amount_twd), 2) AS impacted_clean_gross_twd
  FROM conflict_members c
  LEFT JOIN dim_member m ON c.member_id = m.member_id
  LEFT JOIN fact_order f ON m.member_sk = f.member_sk;
  ```
- **詢問對象與問題**：
  - **問誰**：CRM／會員系統維運團隊。
  - **問什麼**：(1) 2026-04-30 月底萃取作業是否因升等批次重疊導致同一會員同時匯出舊卡別與新卡別？(2) 這 30 位會員（特別是 `一般 vs 白金` 8 人）於 4/30 的權威等級為何？
- **不同解讀下之量化影響（高階 vs 低階之卡別營收挪移）**：
  | 衝突等級對 | 會員數 | 影響有效訂單數 | 挪移毛額 (TWD) |
  |---|---:|---:|---:|
  | `一般 ↔ 銀卡` | 10 | 144 | `37,897,071.02` |
  | `一般 ↔ 白金` | 8 | 126 | `34,601,224.70` |
  | `銀卡 ↔ 金卡` | 5 | 71 | `19,240,837.38` |
  | `金卡 ↔ 白金` | 7 | 88 | `26,014,751.65` |
  | **合計** | **30** | **429** | **`117,753,884.75`** |
- **本管線暫採假設與後續切換點**：決定性採**較高階等級**（`白金 > 金卡 > 銀卡 > 一般`），依據有二：(a) 全體其餘 429 筆跨月乾淨異動皆為單向升等（0 筆降等）；(b) 30 人中唯一具備後續 `2026-06-30` 快照之會員 `M003571`（`04-30` 有 `銀卡`/`金卡`，`06-30` 為 `金卡`）亦與較高階紀錄吻合。同步於 `dim_member.has_source_conflict` 標記 `1` 並記錄於 `dq_anomaly_log`；未來若 CRM 確認應採低階版本，僅需修改 `part_a/src/config.py::PipelinePolicy.conflict_member_level_strategy = "lowest"` 並重跑即可。

---

### 5. [DQ-15] `order_status = 'completed'` 發生於 `departure_date` 之前 — `【待業務確認】`

- **問題描述**：在 `fact_order` 全部 29,611 筆有效 `completed` 訂單中，高達 **25,584 筆（86.4%）** 的 `updated_date_tw < departure_date`（中位數早於出發日 61 天，最早達 119 天），甚至有 **22,534 筆（76.1%）** 之出發日落在資料截止日 `2026-07-03` 之後（7 月～10 月）。然而矛盾的是：針對出發日 `<= 2026-06-30` 的歷史已出發 `completed` 訂單，卻又有 **60.1%** 的 `updated_date_tw` 精準聚集在 `departure_date + 0~2 天`！
- **影響規模**：25,584 筆有效訂單（**6,918,912,019.02 TWD**）；其中出發日在 `2026-07-03` 之後者為 **22,534 筆（6,069,767,673.90 TWD）**。
- **偵測方式（對應 `dq_checks.sql [DQ-15]`）**：
  ```sql
  SELECT COUNT(*) AS completed_clean_orders,
         ROUND(SUM(f.gross_amount_twd), 2) AS completed_total_twd,
         SUM(CASE WHEN dd.full_date > ud.full_date THEN 1 ELSE 0 END) AS completed_before_departure_cnt,
         ROUND(SUM(CASE WHEN dd.full_date > ud.full_date THEN f.gross_amount_twd ELSE 0 END), 2) AS completed_before_departure_twd,
         SUM(CASE WHEN dd.full_date > '2026-07-03' THEN 1 ELSE 0 END) AS completed_future_dep_after_0703_cnt,
         ROUND(SUM(CASE WHEN dd.full_date > '2026-07-03' THEN f.gross_amount_twd ELSE 0 END), 2) AS completed_future_dep_after_0703_twd
  FROM fact_order f
  JOIN dim_date dd ON f.departure_date_key = dd.date_key
  JOIN dim_date ud ON f.updated_date_key = ud.date_key
  WHERE f.order_status = 'completed';
  ```
- **詢問對象與問題**：
  - **問誰**：旅遊商品營運團隊 ＋ 財務會計部（營收認列組）＋ 訂單系統 PM。
  - **問什麼**：(1) `completed` 的權威業務語意究竟是「已完成開票／成團履約（出發前即可成立）」，還是「旅客已出發／返國結案」？(2) 在旅遊業 IFRS 15 實務下，財務已實現營收報表應以 `order_status = 'completed'` 為口徑，還是必須疊加 `departure_date <= 基準日`？
- **不同解讀下之量化影響（以 `2026-07-03` 為報表基準日）**：
  | 營收認列口徑解讀 | 認列筆數 | 認列毛額 (TWD) | 差異規模 |
  |---|---:|---:|---:|
  | 口徑 A：凡 `order_status = 'completed'` 均認列 | 29,611 | `8,037,487,889.00` | 基準 |
  | 口徑 B：僅認列 `completed` 且 `departure_date <= 2026-07-03`（已出發） | 7,077 | `1,967,720,215.10` | **-6,069,767,673.90（-75.5%！）** |
- **本管線暫採假設與後續切換點**：不改動 `order_status = 'completed'` 原值，同時於 `fact_order` 顯式建立 `departure_date_key`（Role-Playing `dim_date`），讓 BI 語意層（如 `vw_order_bi_enriched` 或 Power BI DAX 量值）僅需調整單一篩選條件即可同時支援「訂單履約口徑」與「已出發營收認列口徑」。

---

### 6. [DQ-18] 外幣匯率換算基準日（下單日 vs 狀態更新日 vs 出發日） — `【待業務確認】`

- **問題描述**：`fact_order` 共含 **37,287 筆**有效外幣訂單（`USD`、`JPY`），其中 **30,993 筆（83.1%）** 的 `order_date_tw <> updated_date_tw`，且高達 **29,377 筆**的 `departure_date > 2026-07-03`（尚未出發）。不同業務／財務口徑（下單日鎖匯 vs 付款／狀態更新日匯率 vs 出發日認列匯率）會直接改變台幣營收總額，而且若採 `updated_date_tw` 或 `departure_date` 將分別出現 **1,850 筆**與 **29,377 筆**落於 `fx_rates.csv` 截止日（`2026-07-03`）之後而必須採 forward-fill 估算。
- **影響規模**：37,287 筆外幣訂單（30,993 筆跨日更新）。
- **偵測方式（對應 `dq_checks.sql [DQ-18]`）**：
  ```sql
  SELECT SUM(CASE WHEN f.original_currency <> 'TWD' THEN 1 ELSE 0 END) AS fx_orders,
         SUM(CASE WHEN f.original_currency <> 'TWD' AND od.full_date <> ud.full_date THEN 1 ELSE 0 END) AS fx_orders_order_ne_updated,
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
  JOIN ref_fx_rates fxu ON fxu.currency = f.original_currency
       AND fxu.rate_date = CASE WHEN ud.full_date > '2026-07-03' THEN '2026-07-03' ELSE ud.full_date END
  JOIN ref_fx_rates fxd ON fxd.currency = f.original_currency
       AND fxd.rate_date = CASE WHEN dd.full_date > '2026-07-03' THEN '2026-07-03' ELSE dd.full_date END;
  ```
- **詢問對象與問題**：
  - **問誰**：財務會計部（外幣結算／營收認列組）＋ 財報 BI 負責人。
  - **問什麼**：(1) 旅遊業外幣訂單換算台幣之權威基準日應採「下單日 (`order_date`)」、「實際付款／入帳日 (`updated_date` / `paid_at`)」，還是「出發認列日 (`departure_date`)」？(2) 若未來改採付款日或出發日，在尚未有當日匯率（如跨日延遲或未來出發團）時，應採最新可得匯率 forward-fill (ASOF JOIN) 還是留待結算月重估（匯兌損益）？
- **不同解讀下之量化影響**：
  | 匯率基準日口徑 | 需 forward-fill 筆數 | 有效訂單總毛額 (TWD) | 淨額差異（對比下單日） | 逐筆絕對匯差合計 (TWD) |
  |---|---:|---:|---:|---:|
  | **口徑 A（暫採）：下單日 (`order_date_tw`)** | **0** | `30,514,924,554.45` | 基準 `0.00` | `0.00` |
  | 口徑 B：狀態更新日 (`updated_date_tw` + 07-03 ffill) | 1,850 | `30,508,947,306.03` | **`-5,977,248.42` (`-0.020%`)** | **`28,886,037.36`** |
  | 口徑 C：出發日 (`departure_date` + 07-03 估算) | 29,377 | `30,451,193,443.46` | **`-63,731,110.99` (`-0.209%`)** | **`154,950,284.33`** |
- **本管線暫採假設與後續切換點**：暫採**口徑 A（下單日 `order_date_tw`）**，理由為 `fx_rates.csv`（`2026-04-28 ~ 2026-07-03`）與下單日 **100% 無缺口吻合**，且原始表並無獨立 `paid_at` 欄位；同時 `fact_order` 完整保留 `original_currency` 與 `original_amount`，未來若財務確認改用他日匯率，僅需調整 `part_a/src/fact_orders.py` 中 `fx_map.get((order_date_tw, norm_curr))` 單一查表日期鍵（並輔以 ASOF forward-fill）即可無損重算。

---

## 第二節｜工程明確判定與修復項目（13 項）

### 7. [DQ-00] 全部 CSV 檔案皆含 UTF-8 BOM (`\xef\xbb\xbf`)
- **問題描述與影響**：全部 7 個原始 CSV 均帶有 3-byte UTF-8 BOM 與 CRLF；若以一般 `utf-8` 讀取，第一欄欄位名稱會變為 `\ufefforder_id`（或 `\ufeffmember_id` 等）導致 Schema 對映失敗。
- **偵測方式**：二進位檢視檔案開頭 3 bytes（`raw.startswith(b"\xef\xbb\xbf")`），7 / 7 檔為 `True`。
- **處理決策與理由**：於 `staging.py::read_csv_clean()` 統一指定 `encoding="utf-8-sig"` 並去除欄位前後空白，無副作用且相容無 BOM 檔案。

### 8. [DQ-01a & DQ-01b] `order_created_at` 混用三種時間戳格式與時區
- **問題描述與影響**：
  - `ISO +08:00`：107,880 列（106,058 筆唯一訂單）。
  - **`UTC Z` 格式**：**3,049 列 / 3,001 筆唯一訂單**。轉為 `Asia/Taipei (+08:00)` 後有 **1,005 列 / 985 筆唯一訂單（984 筆有效訂單，毛額 271,712,796.48 TWD）跨午夜換日**，其中 22 筆在 UTC 下誤落於 `2026-04-30`（剛好 `fx_rates.csv` 從 `04-28` 開始而默默錯接前一日匯率！），334 筆外幣訂單受匯率錯日影響（絕對匯差 `201,380.60 TWD`）。
  - **無時區斜線格式 (`YYYY/MM/DD HH:MM:SS`)**：**3,061 列 / 3,001 筆唯一訂單**。實證檢驗顯示：將其視為 `+08:00` 時 `updated_at - order_created_at` 最小值為 `+0.02h`（0 筆倒流）且 `base` 嚴格落於 `05-01 ~ 06-30`；若誤視為 UTC 則會產生 **329 筆 `updated_at < order_created_at`** 且溢出至 `07-01`。
- **偵測方式（對應 `dq_checks.sql [DQ-01]`）**：
  ```sql
  SELECT CASE WHEN raw_order_created_at LIKE '%Z' THEN 'UTC_Z'
              WHEN raw_order_created_at LIKE '%/%' THEN 'SLASH_NAIVE'
              WHEN raw_order_created_at LIKE '%+08:00' THEN 'ISO_PLUS08' ELSE 'OTHER' END AS ts_format,
         COUNT(*) AS raw_rows, COUNT(DISTINCT order_id) AS unique_orders,
         SUM(CASE WHEN raw_order_created_at LIKE '%Z' AND substr(raw_order_created_at,1,10) <> created_date_tw THEN 1 ELSE 0 END) AS utc_midnight_shifted_rows
  FROM stg_orders_raw GROUP BY ts_format;
  ```
- **處理決策與理由**：`Z` 依標準 UTC 轉 `Asia/Taipei (+08:00)`；斜線無時區格式依實證補上 `+08:00`，全數輸出為固定 25 字元 `YYYY-MM-DDTHH:MM:SS+08:00`，同時確保 SQLite 字串序與時間序完全等價。

### 9. [DQ-02] 幣別代碼非標準別名 `NTD`
- **問題描述與影響**：204 列 / **200 筆唯一訂單**（`base`: 200、`day1`: 1、`day2`: 1、`day3`: 2；毛額 **51,873,515.00 TWD**）使用 `NTD` 而非 `TWD`；`amount / (base_price_twd * qty)` 落於 `0.853 ~ 1.247`，100% 證實為新台幣。若未正規化將導致 FX Join 失敗、損失 5,187 萬營收。
- **偵測方式（對應 `dq_checks.sql [DQ-02]`）**：查詢 `stg_orders_raw WHERE raw_currency = 'NTD'`。
- **處理決策與理由**：於 staging 層統一映射 `NTD → TWD`（匯率 `1.0`），並於 `dq_flags` 寫入 `CURRENCY_NTD_NORMALIZED` 與記錄 `dq_anomaly_log`。

### 10. [DQ-03] 同批次內 `order_id` 重複派送（Near-Duplicate Re-deliveries）
- **問題描述與影響**：全部 4 個訂單檔皆存在同 `order_id` 重複列，共 **85 組 / 85 列冗餘**（`orders_base`: 40、`day1`: 15、`day2`: 15、`day3`: 15）。檢驗確認每組的商業欄位（金額、狀態、產品、會員等）100% 一致，僅 `updated_at` 相差 **2～29 秒**（典型上游 webhook 重試派送）。
- **偵測方式（對應 `dq_checks.sql [DQ-03]`）**：`GROUP BY source_file, order_id HAVING COUNT(*) > 1`。
- **處理決策與理由**：批次 staging 先依 `order_id` 去重並保留最大 `updated_at_tw`（若同秒再以 `source_row_num` 決定性排序），被捨棄列記錄至 `dq_anomaly_log`（`WITHIN_BATCH_DUPLICATE_DROPPED`）。

### 11. [DQ-04] `day2` 跨批次亂序／過期事件 (Out-of-Order Stale Events)
- **問題描述與影響**：`orders_incremental_day2.csv` 中有 **25 筆訂單**，在 `day1` 已更新為 `cancelled`，但 `day2` 卻送來一筆 `updated_at` **恰好早 30 小時**的 `paid` 過期事件（總額 **7,431,121.34 TWD**）。若管線採盲目 `UPSERT`（不比對 `updated_at`），會將 25 筆已取消單誤回復為 `paid`。
- **偵測方式（對應 `dq_checks.sql [DQ-04]`）**：比較 `day2` 紀錄與 `base + day1` 最新 `updated_at_tw`，篩出 `d2.updated_at_tw < prev.updated_at_tw`。
- **處理決策與理由**：`fact_order` MERGE 強制要求 `incoming.updated_at_tw > existing.updated_at_tw` 才允許更新；較舊事件一律忽略並寫入 `dq_anomaly_log`（`STALE_OUT_OF_ORDER_EVENT`）。

### 12. [DQ-05] `day2` 遲到歷史新單兼孤兒更新 (Late-Arriving Facts / Missing Initial `created`)
- **問題描述與影響**：`orders_incremental_day2.csv` 首次出現 **60 筆**新訂單（`ORD00112001 ~ ORD00112060`，毛額 **15,888,456.06 TWD**），同時具備兩項經典增量挑戰：(1) `order_created_at` 落於 **`2026-06-10 ~ 2026-06-24`**（延遲 1～3 週入帳的遲到事實），其中 **6 筆**所屬會員在 `2026-06-30` 有真實 SCD2 等級／縣市異動；(2) 全數 60 筆從未出現於 `base` 或 `day1`，**首見狀態即為 `paid`（缺少初始 `created` 建單紀錄的孤兒更新特徵）**。
- **偵測方式（對應 `dq_checks.sql [DQ-05]`）**：篩出首見於 `day2` 但 `created_date_tw < '2026-07-02'` 之訂單，並交叉比對 `dim_member` 於 `2026-06-30` 之新版本。
- **處理決策與理由**：管線採完整 `UPSERT`（不存在即 `INSERT`，絕不因狀態為 `paid` 而僅做 `UPDATE` 導致掉單），亦不以批次日期過濾歷史下單日；FX 與 `dim_member` SCD2 一律以 `order_date_tw` 進行 Point-in-Time Join，確保這 60 筆訂單皆正確關聯至 6 月份歷史匯率與會員版本。

### 13. [DQ-06] `coupon_discount = -1.0` 哨兵值
- **問題描述與影響**：305 列 / **300 筆唯一訂單**（`base`: 300、`day1`: 3、`day2`: 1、`day3`: 1）之 `coupon_discount` 為 `-1.0`，而其餘全部 113,685 列均為 `0, 50, 100, ..., 950`（50 的倍數）。顯為上游以 `-1` 表示未填／無折價券之哨兵值；若不清洗，`gross - (-1)` 會使每筆淨額多加 1 TWD（共虛增 300 TWD），並拉低折價券平均金額。
- **偵測方式（對應 `dq_checks.sql [DQ-06]`）**：`WHERE raw_coupon_discount < 0`。
- **處理決策與理由**：轉為 `NULL`（計算 `net_amount_twd` 時以 `COALESCE(coupon_discount_twd, 0)` 視同 0 折扣），並設 `is_coupon_missing = 1`；另於交付備註提醒與行銷／OMS 確認 `-1` 語意為「未使用」或「欄位遺失」。

### 14. [DQ-07] 孤兒 `product_id` (`P9xxxx`) 不存在於 `products.csv`
- **問題描述與影響**：121 列 / **120 筆唯一訂單**（`base`: 120、`day3`: 1）引用了 **118 個**不在 `products.csv`（`P00001 ~ P00300`）中的 `P91096 ~ P99908` 產品代碼，涉及有效交易金額 **32,930,494.54 TWD**。若對 `dim_product` 做 INNER JOIN 會靜默遺失 120 筆訂單與 3,293 萬營收。
- **偵測方式（對應 `dq_checks.sql [DQ-07]`）**：`LEFT JOIN dim_product (is_inferred = 0) WHERE product_id IS NULL`。
- **處理決策與理由**：採 Kimball **Inferred Dimension Member** 模式，於 `dim_product` 自動補建 118 筆推斷列（`product_sk = 1001..1118`、`is_inferred = 1`、`is_active = 'U'`），保留完整 `product_id` 且滿足外鍵完整性；同時發出 `ORPHAN_PRODUCT_INFERRED` 警示供產品主檔團隊確認是否為舊系統／已下架刪除或外部串接商品。

### 15. [DQ-12] `members.csv` 生日哨兵值 `1900-01-01`
- **問題描述與影響**：**80 列 / 80 位會員**之 `birth_date = '1900-01-01'`（72 筆在 `04-30`、6 筆在 `05-31`、2 筆在 `06-30`）。深入跨快照比對發現：**17 位會員**在其他月份快照擁有真實生日（包含部分會員在 `04-30` 有真實生日，卻於 `05-31` 反被 `1900-01-01` 覆蓋！），另有 **63 人**僅有 `1900-01-01`。若直接保留會計算出 126 歲異常年齡，更可能誤觸發假的 SCD2 版本切分。
- **偵測方式（對應 `dq_checks.sql [DQ-12]`）**：篩出 `birth_date = '1900-01-01'` 並比對同會員是否另有合法生日快照。
- **處理決策與理由**：將 `1900-01-01` 清為 `NULL`；將 `birth_date` 定為不可變 SCD Type 1 屬性，自動跨快照回補 17 位可還原會員之真實生日（其餘 63 人維持 `NULL`），絕不因此切分 SCD2 版本。

### 16. [DQ-13] `members.csv` 縣市哨兵字串 `'N/A'`（含有效縣市退化）
- **問題描述與影響**：**70 列 / 70 位會員**之 `city = 'N/A'`（68 筆在 `04-30`、2 筆在 `06-30`）。其中 8 位會員於後續快照補齊真實縣市（`N/A → 真實縣市`），60 位全期皆為 `N/A`，另有 **2 位會員（`M004313`、`M007687`）** 於 `04-30` 原有真實縣市（桃園市、宜蘭縣），卻在 `06-30` 退化為 `'N/A'`。
- **偵測方式（對應 `dq_checks.sql [DQ-13]`）**：篩出 `city = 'N/A'` 並自關聯後續快照偵測 `真實縣市 → N/A` 退化會員。
- **處理決策與理由**：將 `'N/A'` 標準化為 `NULL`（於 BI 視圖 `vw_order_bi_enriched` 透過 `COALESCE(city, 'Unknown')` 呈現）；針對 2 位退化會員視為上游萃取缺漏、沿用前次有效縣市並記入 `dq_anomaly_log`（`MEMBER_CITY_REGRESSION_CARRIED_FORWARD`）。

### 17. [DQ-14] `members.csv` 連續快照無實質異動（SCD2 膨脹風險）
- **問題描述與影響**：扣除 30 筆同日衝突後之 9,000 列會員快照中，有 **201 列**後續快照在追蹤屬性 `(member_level, city)` 上與前一版本完全相同（包含 196 筆純重複快照、2 筆僅 `1900-01-01` 生日噪訊、2 筆 `city → N/A` 退化沿用、1 筆 `M003571` 衝突解決後與 `06-30` 一致）。若盲目將每筆快照轉為一列 SCD2，將導致 `dim_member` 膨脹並產生假異動事件。
- **偵測方式（對應 `dq_checks.sql [DQ-14]`）**：以 `LAG(member_level), LAG(clean_city)` 比對相鄰快照是否實質改變。
- **處理決策與理由**：建置 SCD2 時比對 `(member_level, city)`，無變化即抑制合併，最終 `dim_member` 精煉為 **8,799 列**（8,000 位會員 + 799 筆真實異動）。

### 18. [DQ-19] `fx_rates.csv` 缺漏本幣 `TWD = 1.0`
- **問題描述與影響**：原始 `fx_rates.csv`（134 列）僅收錄 `USD`（67 天）與 `JPY`（67 天），**未包含本幣 `TWD`**。若 ETL 管線直接將訂單與 `fx_rates.csv` 做 JOIN 而未特處理本幣，將導致全部 **74,683 筆**有效台幣訂單（含正規化後之 200 筆 `NTD`）、總毛額 **20,368,872,502.00 TWD（佔全體有效 GMV 66.75%）** 匯率變成 `NULL` 而營收蒸發。
- **偵測方式（對應 `dq_checks.sql [DQ-19]`）**：檢視 `fx_rates.csv` 幣別清單僅 `{'USD', 'JPY'}`，並統計 `fact_order WHERE original_currency = 'TWD'` 之筆數與毛額佔比。
- **處理決策與理由**：於 `dims.py::load_fx_rates()` 載入 `ref_fx_rates` 時，針對每個 `rate_date` 自動補建 `('TWD', 1.0)`，且於 `fact_orders.py` 查表時對 `TWD` 強制回傳 `1.0`，雙重防呆確保本幣換算永不漏接。

---

## 第三節｜額外結構與維運監控觀察

1. **[DQ-16] 停用產品 (`products.is_active = 'N'`) 持續被下單**：18 項標記為 `is_active = 'N'` 的產品對應到 **6,723 筆**有效訂單（**1,893,151,584.31 TWD**），甚至在 7 月增量批（`2026-07-01 ~ 07-03`）仍有 **731 筆新單（203,380,747.53 TWD）**。交易屬真實發生故保留於 `fact_order`，建議向商品營運團隊確認 `products.csv` 是否為 7/3 之後才下架的現行快照（產品主檔缺 SCD2），或下單檢核漏擋下架商品。
2. **[DQ-17] `updated_at` 跨越批次名義日與 7 月單量跳升**：`orders_base`（名義 5～6 月）含 2,543 列 `updated_at` 落於 `07-01 ~ 07-03`，`day1~3` 延伸至 `07-06`（使 `updated_date` 查無匯率達 1,859 列，而 `order_date_tw` 查無匯率為 0 列）。另 7 月每日新單量由 5～6 月日均 ~1,642 筆跳升至 4,000 筆（暑期旺季／增量批特徵），規劃生產端資料量監控（Volume Anomaly Alert）時應設定季節性基準，避免誤報。

---

## 第四節｜已掃描確認為 0 筆異常清單（Verified Clean Checks）

為避免「未寫出是否等於沒檢查」的疑慮，下表列出本專案已透過可執行 SQL（對應 `dq_checks.sql [DQ-20]`）與 Python 盤點腳本全面掃描、**實證確認為 0 筆異常**之檢核項目：

| 來源檔案 | 已檢核項目 | 實測異常數 | 驗證依據 |
|---|---|---:|---|
| `orders_*.csv` | 整列 100% 完全重複列 | `0` | 全部 85 組重複皆為 `updated_at` 差 2~29 秒之近重複 (`DQ-03`) |
| `orders_*.csv` | 同 `(source_file, order_id, updated_at_tw)` 衝突 | `0` | `dq_checks.sql [DQ-20]` (`same_order_same_updated_at_conflicts = 0`) |
| `orders_*.csv` | 金額等於 0 (`amount = 0`) 或數量 ≤ 0 (`quantity <= 0`) | `0` | `dq_checks.sql [DQ-20]`（`quantity` 嚴格落於 `1..4`） |
| `orders_*.csv` | 邏輯倒置：`departure_date < order_date_tw` 或 `updated_at < order_created_at` | `0` | `dq_checks.sql [DQ-20]`（時區正規化後雙雙為 0；斜線若誤當 UTC 會生 329 筆） |
| `orders_*.csv` | 未知狀態碼、通路／狀態大小寫混用、前後空白字元 | `0` | `staging.py` 白名單驗證通過（`{created, paid, completed, cancelled}`、`{web, app, 門市, 電銷}`） |
| `orders_*.csv` × `members.csv` | 孤兒 `member_id` 或 Early-Arriving Fact（下單早於會員註冊日／首版快照日 `2026-04-30`） | `0` | `dq_checks.sql [DQ-20]` (`orphan_member_order_rows = 0`)；8,000 人全具 `04-30` 快照 |
| `members.csv` | 除 `1900-01-01` 外之異常生日、`register_date < birth_date`、異常姓名 | `0` | 有效生日全落於 `1960-01-09 ~ 2003-10-20`（22~66 歲），姓名全為 2~4 字正體中文 |
| `products.csv` | `product_id` 重複、`base_price_twd <= 0`、`trip_days <= 0` 或與品名天數不符、國家／城市拼字異常 | `0` | `dq_checks.sql [DQ-20]` (`invalid_master_product_rows = 0`)；300 筆主檔全數健全 |
| `fx_rates.csv` | 區間內 (`2026-04-28 ~ 2026-07-03`) 週末／假日缺口、匯率倒數或 10 倍錯位 | `0` | `dq_checks.sql [DQ-20]`（67 天連日無缺；USD `30.35~31.54`、JPY `0.202~0.209`，日跳動皆 `< 5%`） |

---

## 第五節｜稽核總結與對帳平衡表

### 1. 訂單總量 100% 平衡對帳

| 層級／表名 | 筆數 | 說明 |
|---|---:|---|
| 原始輸入總列數 (`stg_orders_raw`) | `113,990` | `base`(100,040) + `day1`(4,615) + `day2`(4,700) + `day3`(4,635) |
| 減：同批內重複列 (`DQ-03`) | `-85` | `base`(40) + `day1`(15) + `day2`(15) + `day3`(15) |
| 減：跨批狀態更新／過期／阻擋事件 | `-1,845` | 合法更新 1,799 + 隔離單更新 1 + `day2` 過期忽略 25 + `day3` 阻擋 20 |
| **唯一訂單總數 (`COUNT(DISTINCT order_id)`)** | **`112,060`** | **`ORD00000001` ～ `ORD00112060` 連續無斷號** |
| ├─ 有效訂單事實表 (`fact_order`) | `111,970` | 毛額 `30,514,924,554.45` TWD / 淨額 `30,461,877,254.45` TWD |
| └─ 財務異常隔離表 (`fact_order_quarantine`) | `90` | 1000x 異常 40 筆 (`10,989,626,515.62`) + 負數金額 50 筆 (`-12,119,132.93`) |
| **合併視圖 (`vw_fact_order_all`)** | **`112,060`** | **0 漏單、0 重複 PK、外鍵違規數 = 0** |

### 2. `dq_anomaly_log` 異常事件稽核摘要（共 1,030 筆，全數冪等記錄）

| Severity | Anomaly Code | 紀錄筆數 | 說明 |
|---|---|---:|---|
| `BLOCKED` | `ILLEGAL_STATUS_TRANSITION` | 20 | `day3` 阻擋之 `cancelled → paid` |
| `QUARANTINE` | `AMOUNT_1000X_OUTLIER` | 41 | 40 筆 1000x 異常訂單（含 `day1` 狀態更新 1 筆） |
| `QUARANTINE` | `NEGATIVE_AMOUNT` | 50 | 50 筆負數金額訂單 |
| `WARN` | `ORPHAN_PRODUCT_INFERRED` | 118 | `P9xxxx` 孤兒產品自動建立推斷列 |
| `WARN` | `MEMBER_CONFLICT_SAME_DATE` | 30 | `2026-04-30` 同日會員等級衝突 |
| `WARN` | `STALE_OUT_OF_ORDER_EVENT` | 25 | `day2` 忽略之早 30 小時 `paid` 過期事件 |
| `WARN` | `MEMBER_CITY_REGRESSION_CARRIED_FORWARD` | 2 | `真實縣市 → N/A` 沿用前值保護 |
| `INFO` | `COUPON_DISCOUNT_SENTINEL` | 305 | `coupon_discount = -1.0` 清洗紀錄 |
| `INFO` | `CURRENCY_ALIAS_NORMALIZED` | 204 | `NTD → TWD` 正規化紀錄 |
| `INFO` | `WITHIN_BATCH_DUPLICATE_DROPPED` | 85 | 同批次重複派送去除紀錄 |
| `INFO` | `MEMBER_BIRTHDATE_SENTINEL` | 80 | `1900-01-01` 生日哨兵清洗紀錄 |
| `INFO` | `MEMBER_CITY_NA_SENTINEL` | 70 | `city = 'N/A'` 哨兵清洗紀錄 |
| **合計** | | **1,030** | |
