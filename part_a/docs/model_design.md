# Part A-1 & A-2｜星型模型設計與增量冪等 ETL 策略說明

本文件對應考題 **Part A-1（星型模型設計與實作）** 與 **A-2（增量、冪等、可重跑 ETL 管線）**，說明資料倉儲的建模決策、金額與幣別標準化、維度鍵與 SCD Type 2 設計，以及面對增量批次各種真實狀況的處理策略。

---

## 1. 星型模型設計 (A-1)

### 1.1 整體架構與關聯圖 (Star Schema ERD)

數倉以 SQLite 關聯式資料庫實作（DDL 見 [`part_a/sql/ddl.sql`](../sql/ddl.sql)，並強制開啟 `PRAGMA foreign_keys = ON` 確保參照完整性），包含四張星型核心表（`fact_order`、`dim_member`、`dim_product`、`dim_date`）、一張財務異常隔離表（`fact_order_quarantine`）、匯率參考表（`ref_fx_rates`）、原始事件暫存表（`stg_orders_raw`、`stg_members_raw`）及治理稽核表（`dq_anomaly_log`、`etl_batch_audit`）。

```mermaid
erDiagram
    fact_order }o--|| dim_member : "member_sk (SCD2 PIT on order_date)"
    fact_order }o--|| dim_product : "product_sk (incl. Inferred P9xxxx)"
    fact_order }o--|| dim_date : "order_date_key"
    fact_order }o--|| dim_date : "departure_date_key"
    fact_order }o--|| dim_date : "updated_date_key"

    fact_order {
        TEXT order_id PK "Degenerate Natural Key (1 row/order)"
        TEXT member_sk FK "Point-in-Time SCD2 Deterministic Hash SK"
        INTEGER product_sk FK "Product SK"
        INTEGER order_date_key FK "YYYYMMDD (+08:00)"
        INTEGER departure_date_key FK "YYYYMMDD"
        INTEGER updated_date_key FK "YYYYMMDD (+08:00)"
        TEXT channel "web / app / 門市 / 電銷"
        TEXT order_status "created / paid / completed / cancelled"
        INTEGER quantity "1..4"
        TEXT original_currency "TWD / USD / JPY"
        REAL original_amount "原幣別金額"
        REAL fx_rate_to_twd "下單日匯率 (TWD=1.0)"
        REAL gross_amount_twd "原幣金額 x 匯率 (TWD)"
        REAL coupon_discount_twd "折價券折扣 (TWD, -1->NULL)"
        REAL net_amount_twd "gross - COALESCE(discount, 0)"
        INTEGER is_coupon_missing "0/1 (-1 哨兵旗標)"
        TEXT order_created_at_tw "ISO-8601 +08:00"
        TEXT updated_at_tw "ISO-8601 +08:00 (水位比較鍵)"
        TEXT dq_flags "非阻斷品質清洗註記"
        TEXT last_loaded_batch "最後更新來源檔名"
    }

    dim_member {
        TEXT member_sk PK "Deterministic SHA-256(member_id|effective_from)"
        TEXT member_id "Natural Key (M000001..M008000)"
        TEXT member_name "SCD Type 1"
        TEXT member_level "SCD Type 2 Tracked"
        TEXT city "SCD Type 2 Tracked (N/A->NULL)"
        TEXT birth_date "SCD Type 1 (1900-01-01->NULL/回補)"
        TEXT register_date "SCD Type 1"
        TEXT attr_hash "SHA-256(member_level|city) Change Hash"
        TEXT effective_from "YYYY-MM-DD 含 (左閉 [)"
        TEXT effective_to "YYYY-MM-DD 不含 (右開 ), 現行=9999-12-31)"
        INTEGER is_current "1=現行 / 0=歷史"
        INTEGER version_num "版本號 (1, 2, ...)"
        INTEGER has_source_conflict "1=2026-04-30 同日等級衝突"
    }

    dim_product {
        INTEGER product_sk PK "Surrogate Key (-1=Unknown, 1..300, 1001+)"
        TEXT product_id UK "Natural Key"
        TEXT product_name "產品名稱"
        TEXT product_type "機票/訂房/票券/自由行/團體旅遊/Unknown"
        TEXT destination_country "目的地國家"
        TEXT destination_city "目的地城市"
        INTEGER trip_days "天數"
        REAL base_price_twd "基準售價 (TWD)"
        TEXT is_active "Y / N / U"
        INTEGER is_inferred "0=主檔 / 1=孤兒推斷列"
    }

    dim_date {
        INTEGER date_key PK "YYYYMMDD (20260101..20261231)"
        TEXT full_date UK "YYYY-MM-DD"
        INTEGER year "年份"
        INTEGER quarter "季度 (1..4)"
        INTEGER month "月份 (1..12)"
        TEXT month_name "月份名稱"
        INTEGER day "日"
        INTEGER day_of_week "1=週一..7=週日"
        TEXT day_name "星期名稱"
        INTEGER week_of_year "ISO 週數"
        INTEGER is_weekend "0/1"
        TEXT year_month "YYYY-MM"
    }
```

---

### 1.2 事實表粒度的決定 (`fact_order`)

- **粒度定義**：**每筆唯一訂單一列 (`1 row per order_id`)**，反映訂單截至最新已知 `updated_at_tw` 的現況狀態（Order Current-State Fact，兼具 Accumulating Snapshot 精神）。
- **決策理由**：
  1. **BI 直接可加性 (Additivity)**：旅遊訂單分析的核心指標（訂單數、GMV、淨營收、取消率、各卡別/通路貢獻）均以「訂單」為分析單位。採 `1 row per order_id` 讓下游 Power BI / SQL 查詢可直接 `COUNT(*)`、`SUM(net_amount_twd)`，無須在每次查詢都套用 `ROW_NUMBER()` 去重，避免重複計算風險。
  2. **稽核歷程不遺失**：所有原始增量事件（共 113,990 列）完整保留於 `stg_orders_raw`，異常與被阻擋的事件記錄於 `dq_anomaly_log`，兼具分析簡潔性與完整事件可追溯性。
  3. **財務安全隔離（待業務確認項目）**：90 筆金額異常訂單（40 筆 × 1000 倍異常、合計 109.9 億 TWD，以及 50 筆負數金額、合計 -1,212 萬 TWD）在財務與 OMS 團隊確認前，分流至結構對齊的 `fact_order_quarantine` 隔離表；`fact_order` 存放 111,970 筆財務有效訂單，另提供 `vw_fact_order_all` 視圖合併兩表（`111,970 + 90 = 112,060` 筆，確保 100% 唯一訂單對帳零遺漏）。

---

### 1.3 金額欄位與幣別統一處理

1. **幣別正規化**：將原始資料中 200 筆非標準代碼 `NTD` 統一轉為標準 ISO-4217 代碼 `TWD`（經 `amount / (base_price_twd * quantity)` 驗證為 1:1 等值，區間 0.85~1.25），並於 `dq_flags` 註記 `CURRENCY_NTD_NORMALIZED`。
2. **匯率關聯基準日 (`order_date_tw`)**：
   - 統一以 `order_created_at` 轉換為 **`Asia/Taipei (+08:00)`** 後的日曆日 `order_date_tw` 關聯 `ref_fx_rates(rate_date, currency)`（`TWD` 匯率固定為 `1.0`）。
   - **為何必選 `order_date_tw` 而非 `updated_date` 或 `departure_date`？**
     - *業務與會計面*：外幣交易匯率於下單成立日鎖定，且須以台灣營業日為基準（若不將 3,001 筆 UTC `Z` 訂單轉為 `+08:00`，有 985 筆跨午夜錯日，其中 334 筆外幣訂單會套用錯誤日期的匯率，造成 201,381 TWD 絕對匯差）。
     - *實證資料覆蓋面*：`fx_rates.csv` 日期區間為 `2026-04-28 ~ 2026-07-03`，與 `order_date_tw`（`2026-05-01 ~ 2026-07-03`）**100% 匹配（0 筆缺漏）**；若誤用 `updated_date_tw`（延伸至 `2026-07-06`），會導致 **1,859 筆**外幣列查無匯率！
3. **折價券與淨額公式**：
   - 依題目欄位定義，`coupon_discount` **原單位即為 TWD**，絕不可再乘以外幣匯率。
   - 300 筆 `coupon_discount = -1.0` 為哨兵值（正常值均為 0~950 的 50 倍數），清洗為 `NULL` 並設 `is_coupon_missing = 1`，避免相減時每筆反增 +1 TWD。
   - **金額計算（採用 Python `Decimal` 四捨五入至小數第 2 位 `ROUND_HALF_UP`，消除浮點誤差）**：
     - `gross_amount_twd = ROUND(original_amount * fx_rate_to_twd, 2)`
     - `net_amount_twd = ROUND(gross_amount_twd - COALESCE(coupon_discount_twd, 0), 2)`
   - 同步保留 `original_currency`、`original_amount`、`fx_rate_to_twd` 以支援原幣對帳與匯率敏感度分析。

---

### 1.4 維度鍵與 SCD Type 2 設計

| 維度表 | 代理鍵 (Surrogate Key) | 自然鍵 (Natural Key) | 設計重點 |
|---|---|---|---|
| **`dim_member`** | `member_sk` (`TEXT`, 無狀態確定性雜湊 `SHA-256(member_id \|\| '\|' \|\| effective_from)[:32]`) | `member_id` (非唯一，與 `effective_from` 構成複合唯一鍵) | **SCD Type 2** 保留會員歷史。採**左閉右開 `[effective_from, effective_to)`** 區間與落表 `attr_hash`；僅追蹤業務異動屬性 **`member_level`、`city`**；將不可變屬性 `birth_date`（`1900-01-01` 清為 `NULL` 並跨快照回補 17 人）、`register_date`、`member_name` 視為 **SCD Type 1**，避免髒生日資料製造假版本。 |
| **`dim_product`** | `product_sk` (`-1` Unknown、`1..300` 主檔、`1001..1118` 推斷列) | `product_id` (UNIQUE) | **SCD Type 1**（單一現行快照）。針對 120 筆訂單引用不存在於 `products.csv` 的 118 個 `P9xxxx` 產品代碼，採 Kimball **Inferred Dimension Member** 模式補建推斷列（`is_inferred = 1`、`is_active = 'U'`），保留原始 `product_id` 且不因 INNER JOIN 掉單；未來主檔補齊時僅需原地更新該列、無須重寫 `fact_order`。 |
| **`dim_date`** | `date_key` (語意整數鍵 `YYYYMMDD`) | `full_date` (`YYYY-MM-DD`, UNIQUE) | 涵蓋 `2026-01-01 ~ 2026-12-31`（365 列），採 **Role-Playing Dimension** 設計，被 `fact_order` 同時關聯為 `order_date_key`（下單日）、`departure_date_key`（出發日，支撐旅遊業出發日認列與出團排程分析）、`updated_date_key`（最後狀態更新日）。 |

#### `dim_member` SCD Type 2 實作與 Point-in-Time Join 驗證
- **左閉右開區間 `[effective_from, effective_to)` 設計**：
  - 現行版本 `effective_to = '9999-12-31'`、`is_current = 1`；當追蹤屬性 `attr_hash = SHA-256(member_level || '|' || COALESCE(city, '__NULL__'))[:32]` 發生實質異動時，前一版本的 `effective_to` **嚴格等於**新版本的 `effective_from`（例如 v1 `[2026-04-30, 2026-05-31)`、v2 `[2026-05-31, 9999-12-31)`）。
  - **為何採左閉右開而非雙閉？**：徹底消除「減 1 天／減 1 秒／減 1 毫秒」的精度耦合風險，未來即使從 `DATE` 升級為 `TIMESTAMP` 仍保持嚴格無縫不重疊；且無重疊／無斷層驗證僅需純等號 `effective_to <> LEAD(effective_from)`，跨 SQL 引擎通用。現行紀錄以 `'9999-12-31'` 取代 `NULL`，讓 Join 免寫 `OR IS NULL` 並維持範圍索引效能。
- **無狀態確定性代理鍵 (`member_sk`)**：
  - 採 `SHA-256(member_id || '|' || effective_from)[:32]` 取代自增序號，無論是單機重跑、歷史補資料、還是擴展至 Spark／Microsoft Fabric 分散式環境，同一個 `(member_id, effective_from)` 永遠計算出完全一致的 `member_sk`，大幅簡化冪等性驗證。
- **品質清洗與無異動抑制**：
  - 解決 30 位會員於 `2026-04-30` 的同日等級衝突（暫採高階等級並設 `has_source_conflict = 1`，詳見品質報告）。
  - 保護 2 位 `真實縣市 → N/A` 萃取退化會員（`M004313`、`M007687`），沿用前次有效縣市。
  - 以 `attr_hash` 比對抑制 **201 筆**無實質追蹤屬性變化的連續快照，最終 `dim_member` 為 **8,799 列**（8,000 位會員；7,201 人 1 版、799 人 2 版）。
- **5 條自動化 SQL 不變量斷言**（見 [`part_a/sql/scd2_invariants.sql`](../sql/scd2_invariants.sql)，可透過 `--verify-scd2` 執行，全數 **0 違規 PASS**）：
  1. `[SCD2-01]` 每位會員恰好只有 1 筆 `is_current = 1`（`0` 違規）。
  2. `[SCD2-02]` 相鄰版本 `effective_to = LEAD(effective_from)` 且末版 `effective_to = '9999-12-31'`（`0` 重疊、`0` 斷層）。
  3. `[SCD2-03]` 相鄰版本 `attr_hash <> LAG(attr_hash)`，確保零無意義版本膨脹（`0` 違規）。
  4. `[SCD2-04]` `member_sk` 非空且唯一（`0` 違規）。
  5. `[SCD2-05]` `fact_order` 以左閉右開條件 `order_date >= effective_from AND order_date < effective_to` 重跑 SQL PIT Join，驗證 111,970 筆訂單 **0 筆膨脹、0 筆漏接、100% 吻合儲存之 `member_sk`**。
- **Point-in-Time Join 價值量化與 Early-Arriving Fact 策略**：
  - 全量 111,970 筆有效訂單中，高達 **7,426 筆（2,047,353,056.79 TWD，超過 20.4 億 TWD）** 係發生於會員升等／遷居之前；若誤以 `is_current = 1` 關聯，這 7,426 筆歷史訂單（含 `day2` 遲到的 6 筆 6 月份訂單）將全數錯歸新會員等級。
  - *Early-Arriving Fact 防禦考量*：本資料集全部 8,000 位會員均具 `2026-04-30` 初始快照，且全部訂單 `order_date_tw >= 2026-05-01`，故無早於首版快照之訂單（0 筆）；若未來生產環境遇到 `order_date < 最早 extract_date`，標準策略為將首版會員之 `effective_from` 回推至 `register_date`（或 `'1900-01-01'`），或在會員完全缺席時比照 `dim_product` 採 Inferred / Unknown 維度鍵。

---

## 2. 增量、冪等、可重跑 ETL 管線設計 (A-2)

### 2.1 管線執行流程

```mermaid
flowchart TD
    A["Raw CSVs (utf-8-sig)"] --> B["Master & Ref Load (dim_date, ref_fx_rates, dim_product, dim_member SCD2)"]
    A --> C["Stage Order Batch (orders_base / day1 / day2 / day3)"]
    C --> D["Normalize Timestamps (+08:00), Currency (NTD->TWD), Coupon (-1->NULL)"]
    D --> E["Within-Batch Dedup by order_id (Latest updated_at_tw)"]
    E --> F{"Amount Valid? (not <0 & not 1000x)"}
    F -- "No (90 orders)" --> Q["Idempotent UPSERT fact_order_quarantine + dq_anomaly_log"]
    F -- "Yes" --> G["Ensure Inferred dim_product + FX Join (order_date_tw) + SCD2 PIT Join"]
    G --> H{"order_id exists in fact_order?"}
    H -- "No (New / Late-Arriving)" --> I["INSERT into fact_order"]
    H -- "Yes" --> J{"Compare updated_at_tw"}
    J -- "incoming < existing" --> K["IGNORE Stale Event + Log WARN"]
    J -- "incoming == existing" --> L["NO-OP (Bit-for-Bit Idempotent)"]
    J -- "incoming > existing" --> M{"cancelled -> paid?"}
    M -- "Blocked (Terminal Guard)" --> N["Keep cancelled + Log BLOCKED"]
    M -- "Allowed" --> O["UPDATE fact_order"]
    I --> P["Atomic Transaction Commit + etl_batch_audit & SHA-256 Checksum"]
    O --> P
    L --> P
    K --> P
    N --> P
    Q --> P
```

### 2.2 增量檔中各種狀況的處理策略

實際分析 `orders_base` → `day1` → `day2` → `day3` 後，增量批次出現 **8 類真實世界狀況**，本管線逐一設計對應機制：

| # | 增量檔出現的狀況 | 實測案例與規模 | 本管線處理策略 |
|---|---|---|---|
| 1 | **正常新訂單 (New Orders)** | `day1`: 4,000、`day2`: 4,000、`day3`: 4,000 | 以 `order_date_tw` 關聯 FX 與 SCD2 維度後直接 `INSERT` 進 `fact_order`。 |
| 2 | **正常狀態推進更新 (Legitimate State Updates)** | `day1`: 599、`day2`: 600、`day3`: 600（`created→paid/cancelled`、`paid→completed/cancelled`） | 驗證 `incoming.updated_at_tw > existing.updated_at_tw` 且符合狀態機規則後，`UPDATE` 狀態、`updated_at_tw`、`updated_date_key` 與 `last_loaded_batch`。 |
| 3 | **同批次內重複派送 (Within-Batch Duplicates)** | 每批增量各有 15 組（`base` 40 組），payload 相同、`updated_at` 僅差 2~29 秒 | 進入 MERGE 前先於 staging 依 `order_id` 分群保留最新 `updated_at_tw`（同秒再以 `source_row_num` 決定性排序），被捨棄列記入 `dq_anomaly_log`。 |
| 4 | **跨批次亂序／過期事件 (Out-of-Order Stale Events)** | `day2` 有 **25 筆**訂單送來早於 `day1` `cancelled` 達 30 小時的 `paid` 事件 | 嚴格比對標準化 `+08:00` 時間戳水位：`incoming.updated_at_tw < existing.updated_at_tw` 一律**忽略不覆寫**，防止已取消單被誤回復為 `paid`（保護 743 萬 TWD），並寫入 `dq_anomaly_log`（`STALE_OUT_OF_ORDER_EVENT`）。 |
| 5 | **遲到歷史新單 (Late-Arriving Facts)** | `day2` 首見 **60 筆**（`ORD00112001~00112060`），`order_created_at` 落於 `2026-06-10 ~ 06-24` | 絕不以批次日過濾掉歷史建立日；FX 匯率與 `dim_member` SCD2 皆以 **`order_date_tw`** 進行回溯對應（正確還原 6 筆於 `06-30` 異動之會員歷史等級）。 |
| 6 | **時間向前之非法狀態回退 (`cancelled → paid`)** | `day3` 有 **20 筆**在 `base` 已取消之訂單（含 6 筆已過出發日）收到 `07-03` 的 `paid` 事件 | 實作終止狀態守門（Terminal State Guard）：業務確認前阻擋 `cancelled → paid` 轉移、維持 `cancelled`，並記錄於 `dq_anomaly_log`（`ILLEGAL_STATUS_TRANSITION`）。 |
| 7 | **已隔離異常訂單的後續更新** | `day1` 更新了 `base` 中 1 筆 1000 倍異常單（`ORD00053792`：`paid → completed`） | 隔離表 `fact_order_quarantine` 同樣具備 `updated_at_tw` 水位冪等 UPSERT，確保隔離區狀態亦與上游同步且重跑冪等。 |
| 8 | **重複重跑同批次／跨日回頭重跑舊批次** | 重跑 `day3`、連跑 `day2` 兩次、或於 `day3` 後回頭重跑 `day1` | 透過 (a) `incoming.updated_at_tw == existing.updated_at_tw` 觸發 **NO-OP**（不更動任何欄位包含 `last_loaded_batch`）、(b) 舊批次較早事件被水位阻擋、(c) 維度與暫存表以自然鍵／行號 `INSERT OR IGNORE / UPSERT`、(d) 單批次包覆於原子交易 (`BEGIN...COMMIT`)，保證星型表、隔離表與維度表在任何重跑組合下均 **位元級 (SHA-256) 完全一致**。 |
