# Part A｜旅遊訂單資料倉建置 — 實作計畫 (Implementation Plan)

> **狀態**：已定案並核准執行（所有關鍵工程與暫採業務假設決策已確認）。

## 1. 目標與交付範疇

針對雄獅資訊資料工程師 Take-Home 考題 **Part A（35 分：資料品質發現與處理 20 分＋建模與工程品質 15 分）**，使用 `candidate_package/dataset/` 的 7 個原始 CSV 檔案，建置一套可重現、冪等、可審計的旅遊訂單分析資料倉儲，並交付完整技術文件：

- **A-1 星型模型設計與實作**：`fact_order`、`dim_member`（SCD Type 2）、`dim_product`、`dim_date`，附模型設計說明（粒度、幣別與金額統一、維度鍵與 SCD2 設計）。
- **A-2 增量、冪等、可重跑 ETL 管線**：依序載入 `orders_base` → `orders_incremental_day1` → `day2` → `day3`；同一增量檔重複執行（或跨日回頭重跑）皆確保結果 100% 一致，並在 README 展示重跑前後的筆數、金額與全表 SHA-256 雜湊 checksum 證明。
- **A-3 資料品質檢核報告**：列出原始資料中發現的**全部 17 項品質問題與語意觀察**，逐項附影響筆數／金額、可執行的 SQL 偵測查詢、處理決策與理由；針對取決於業務規則的項目明確標示 **「待業務確認」**、詢問對象／問題及不同解讀下的量化影響。

> 所有 Part A 產出皆建立於專案根目錄 `part_a/` 下，保持原始考題資料包 `candidate_package/` 唯讀不更動。

---

## 2. 已確認之關鍵設計與暫採決策

| 決策項目 | 採納方案 | 理由與影響 |
|---|---|---|
| **執行引擎** | **Python (`pandas` + 內建 `sqlite3`)** | 本機零額外安裝，同時產出關聯式數倉 `.db`、可執行 SQL DDL／DQ 檢核查詢與星型表 CSV，閱卷者可在數分鐘內完整重現。 |
| **90 筆金額異常訂單（40 筆 × 1000 倍＋50 筆負數，待業務確認）** | **隔離處置 (`fact_order_quarantine`)** | `fact_order` 維持財務安全（111,970 筆），避免 40 筆 1000 倍異常單（109.9 億 TWD）汙染 BI 總額；90 筆完整保留於 `fact_order_quarantine` 待財務／OMS 確認，並提供 `vw_fact_order_all` 稽核視圖確保零漏單。 |
| **20 筆 `cancelled → paid`（`day3`，待業務確認）** | **保守阻擋終止狀態回退** | 業務確認前視 `cancelled` 為終止狀態，維持 `cancelled` 不覆寫，並寫入 `dq_anomaly_log`（`ILLEGAL_STATUS_TRANSITION`）；避免將已取消且部分已過出發日之訂單（543 萬 TWD）誤計入實收營收。 |
| **30 位 `2026-04-30` 同日會員等級衝突（待業務確認）** | **決定性取高階等級 (`白金 > 金卡 > 銀卡 > 一般`)** | 所有 429 筆跨日乾淨異動皆為單向升等，且唯一有後續 `06-30` 快照的重疊會員 `M003571` 與較高階一致；同步標記 `has_source_conflict = 1` 並記錄於 `dq_anomaly_log` 待 CRM 團隊確認。 |

---

## 3. 資料集深度盤點摘要（17 項品質與語意議題）

### A. 工程可明確判定並處理之項目（12 項）

1. **UTF-8 BOM (`\xef\xbb\xbf`)**：全部 7 個 CSV 皆含 BOM，統一以 `utf-8-sig` 讀取。
2. **`order_created_at` UTC `Z` 時區混用**：3,049 列 / 3,001 筆訂單；轉 `Asia/Taipei (+08:00)` 後 985 筆跨日（22 筆原 UTC 落於 `2026-04-30`，334 筆外幣訂單匯率日受影響）。
3. **`order_created_at` 無時區斜線格式 (`YYYY/MM/DD HH:MM:SS`)**：3,061 列 / 3,001 筆訂單；實證為 `+08:00`（若誤認 UTC 將造成 329 筆 `updated_at < order_created_at`）。
4. **幣別非標準別名 `NTD`**：204 列 / 200 筆訂單（51,873,515 TWD），正規化為 `TWD`。
5. **同批次內 `order_id` 重複派送**：85 組重複（`base`: 40、`day1`: 15、`day2`: 15、`day3`: 15），payload 一致、`updated_at` 僅差 2~29 秒；批次 staging 依最新 `updated_at_tw` 去重。
6. **跨批次亂序過期事件 (`day2`)**：25 筆在 `day1` 已 `cancelled` 的訂單於 `day2` 收到早 30 小時的 `paid` 事件（7,431,121 TWD）；MERGE 以 `incoming.updated_at_tw > existing.updated_at_tw` 阻擋回退並記錄 log。
7. **遲到歷史新單 (`day2`)**：60 筆 `ORD00112001~00112060`（15,888,456 TWD）首見於 `day2`，但 `order_created_at` 落於 `2026-06-10 ~ 06-24`（其中 6 筆會員於 `06-30` 有真實 SCD2 異動）；以 `order_date_tw` 關聯 FX 與 SCD2 Point-in-Time 版本。
8. **`coupon_discount = -1.0` 哨兵值**：305 列 / 300 筆訂單；轉為 `NULL`（淨額計算用 `COALESCE(coupon_discount_twd, 0)`）並標記 `is_coupon_missing = 1`。
9. **孤兒 `product_id` (`P9xxxx`)**：121 列 / 120 筆訂單 / 118 個代碼（32,930,495 TWD）；於 `dim_product` 採 Kimball Inferred Dimension Member 模式補建推斷列（`is_inferred = 1`）。
10. **`members.csv` 生日哨兵 `1900-01-01`**：80 列 / 80 人（17 人可由同會員其他快照回補真實生日，63 人轉 `NULL`）；`birth_date` 採 SCD Type 1 不觸發假版本。
11. **`members.csv` 縣市哨兵 `N/A`**：70 列 / 70 人（轉 `NULL`；2 人 `M004313`/`M007687` 由真實縣市退化為 `N/A`，沿用前次有效縣市並記錄 DQ 警示）。
12. **`members.csv` 連續無異動快照**：201 筆連續快照（含無變化、僅生日噪訊、退化沿用與衝突去重後無異動）於追蹤欄位（`member_level`, `city`）無變化，建置 SCD2 時予以抑制合併。

### B. 明確標示「待業務確認」之項目（5 項）

13. **1000 倍異常金額 (`amount` 1000x Outlier)**：41 列 / 40 筆訂單，原始合計 10,989,626,516 TWD（佔原始總 GMV 26.49%），除以 1000 為 10,989,627 TWD。→ 暫採隔離至 `fact_order_quarantine`。
14. **負數金額 (`amount < 0`)**：50 筆訂單涵蓋全部 4 種狀態，原始合計 -12,119,133 TWD（取絕對值則差額 24,238,266 TWD）。→ 暫採隔離至 `fact_order_quarantine`。
15. **向前時間之 `cancelled → paid` 狀態轉移 (`day3`)**：20 筆訂單（5,433,411 TWD，其中 6 筆已過出發日）。→ 暫採終止狀態守門維持 `cancelled` 並記 log。
16. **同日 (`2026-04-30`) 會員等級衝突**：30 位會員 / 429 筆訂單 / 117,753,885 TWD。→ 暫採決定性取高階並標記 `has_source_conflict = 1`。
17. **`completed` 狀態語意與 `departure_date` 關係**：25,584 筆正常 `completed` 訂單（86.4%，6,918,912,019 TWD）在出發日前即標記為 `completed`（其中 22,534 筆、6,069,767,674 TWD 出發日在 `2026-07-03` 之後）；另 18 筆 `is_active='N'` 產品於 7 月仍有 735 筆新單，一併列入業務確認項。

---

## 4. 專案架構與模組設計 (`part_a/`)

```text
part_a/
├── README.md                    # 執行說明、重現指令、冪等重跑證明 (checksums)
├── docs/
│   ├── implementation_plan.md   # 本實作計畫文件
│   ├── model_design.md          # A-1 星型模型設計說明＋A-2 增量策略說明
│   └── data_quality_report.md   # A-3 資料品質檢核報告（17 項問題＋SQL＋待業務確認）
├── sql/
│   ├── ddl.sql                  # Star Schema / Staging / Quarantine / Audit / Views DDL
│   ├── dq_checks.sql            # 對應 A-3 全部 17 項品質問題之可執行 SQL 查詢
│   └── scd2_invariants.sql      # 5 條強制執行之 dim_member SCD Type 2 不變量 SQL 斷言
├── src/
│   ├── __init__.py
│   ├── config.py                # 路徑與暫採政策設定
│   ├── db.py                    # SQLite 連線、交易、DDL 初始化、SHA-256 Checksum 工具
│   ├── staging.py               # utf-8-sig 載入、時間戳/幣別/數值標準化與批次內去重
│   ├── dims.py                  # dim_date、dim_product (含 Inferred)、dim_member (SCD2)
│   ├── fact_orders.py           # fact_order 增量冪等 MERGE、SCD2 PIT Join、FX 換算與隔離分流
│   └── pipeline.py              # CLI 主程式（--run-all / --batch / --verify-idempotency / --verify-dq）
├── tests/
│   └── test_pipeline.py         # unittest 單元與整合測試（零額外套件依賴）
└── output/                      # warehouse.db、star schema CSVs、idempotency_proof.json
```

### 星型模型設計 (ERD)

```mermaid
erDiagram
    fact_order }o--|| dim_member : "member_sk (SCD2 PIT)"
    fact_order }o--|| dim_product : "product_sk (incl. Inferred)"
    fact_order }o--|| dim_date : "order_date_key"
    fact_order }o--|| dim_date : "departure_date_key"
    fact_order }o--|| dim_date : "updated_date_key"

    fact_order {
        TEXT order_id PK
        TEXT member_sk FK
        INTEGER product_sk FK
        INTEGER order_date_key FK
        INTEGER departure_date_key FK
        INTEGER updated_date_key FK
        TEXT channel
        TEXT order_status
        INTEGER quantity
        TEXT original_currency
        REAL original_amount
        REAL fx_rate_to_twd
        REAL gross_amount_twd
        REAL coupon_discount_twd
        REAL net_amount_twd
        INTEGER is_coupon_missing
        TEXT order_created_at_tw
        TEXT updated_at_tw
        TEXT dq_flags
        TEXT last_loaded_batch
    }

    dim_member {
        TEXT member_sk PK
        TEXT member_id
        TEXT member_name
        TEXT member_level
        TEXT city
        TEXT birth_date
        TEXT register_date
        TEXT attr_hash
        TEXT effective_from
        TEXT effective_to
        INTEGER is_current
        INTEGER version_num
        INTEGER has_source_conflict
    }

    dim_product {
        INTEGER product_sk PK
        TEXT product_id UK
        TEXT product_name
        TEXT product_type
        TEXT destination_country
        TEXT destination_city
        INTEGER trip_days
        REAL base_price_twd
        TEXT is_active
        INTEGER is_inferred
    }

    dim_date {
        INTEGER date_key PK
        TEXT full_date UK
        INTEGER year
        INTEGER quarter
        INTEGER month
        INTEGER day
        INTEGER day_of_week
        TEXT day_name
        INTEGER week_of_year
        INTEGER is_weekend
        TEXT year_month
    }
```

### 增量冪等 ETL 流程

```mermaid
flowchart TD
    A["Raw CSVs (utf-8-sig)"] --> B["Load Master & Ref Tables (dim_date, dim_product, ref_fx_rates, dim_member SCD2)"]
    A --> C["Batch Staging (orders_base / day1 / day2 / day3)"]
    C --> D["Normalize TZ (+08:00), Currency (NTD->TWD), Coupon (-1->NULL)"]
    D --> E["Within-Batch Dedup by order_id (Latest updated_at_tw)"]
    E --> F{"Amount Valid? (not <0 & not 1000x)"}
    F -- "No" --> Q["Idempotent UPSERT to fact_order_quarantine + dq_anomaly_log"]
    F -- "Yes" --> G["Ensure Inferred dim_product + FX Join (order_date_tw) + SCD2 PIT Join"]
    G --> H{"order_id in fact_order?"}
    H -- "No" --> I["INSERT into fact_order"]
    H -- "Yes" --> J{"Compare updated_at_tw"}
    J -- "incoming < existing" --> K["IGNORE Stale Event + Log"]
    J -- "incoming == existing" --> L["NO-OP (Idempotent)"]
    J -- "incoming > existing" --> M{"cancelled -> paid?"}
    M -- "Blocked" --> N["Keep cancelled + Log ILLEGAL_STATUS_TRANSITION"]
    M -- "Allowed" --> O["UPDATE fact_order"]
    I --> P["Commit Transaction + Record etl_batch_audit & Checksums"]
    O --> P
    L --> P
    K --> P
    N --> P
    Q --> P
```

---

## 5. 驗證計畫

1. **自動化測試**：`python -m unittest discover -s part_a/tests -v`
   - 驗證 BOM、三種時間戳跨日轉換、幣別／折價券清洗、孤兒產品推斷列、SCD2 連續無重疊區間與 Point-in-Time Join、批次內去重、亂序過期忽略、終止狀態守門、異常金額隔離、外鍵零違規與重複／跨日重跑 SHA-256 冪等一致性。
2. **全量實跑＋冪等驗證＋SQL 品質對核**：
   - `python -m part_a.src.pipeline --run-all --verify-idempotency --verify-dq`
   - 核對 `fact_order` (111,970) + `fact_order_quarantine` (90) = 112,060 唯一訂單、外鍵完整性檢查 0 違規、重跑前後筆數／金額／SHA-256 完全一致，且 `dq_checks.sql` 查詢結果與報告完全對齊。
