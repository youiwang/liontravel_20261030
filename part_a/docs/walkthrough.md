# Part A｜旅遊訂單資料倉建置 — 實作與驗證總結 (Walkthrough)

## 1. 完成項目總覽

已依照核准之實作計畫完成 **Part A（A-1 星型模型、A-2 增量冪等 ETL 管線、A-3 資料品質檢核報告＋README 含重跑證明）** 全部開發與驗證工作，所有檔案皆獨立置於 `part_a/` 下，保持原始考題資料包 `candidate_package/` 唯讀不更動。

### 新增交付物

- **SQL 定義與稽核查詢**
  - [`ddl.sql`](../sql/ddl.sql)：SQLite 星型數倉（`dim_date`、`dim_product`、`dim_member` SCD2、`fact_order`）、財務異常隔離表（`fact_order_quarantine`）、參考與暫存層（`ref_fx_rates`、`stg_orders_raw`、`stg_members_raw`）、治理稽核表（`dq_anomaly_log`、`etl_batch_audit`）及視圖（`vw_fact_order_all`、`vw_order_bi_enriched`）。
  - [`dq_checks.sql`](../sql/dq_checks.sql)：對應 A-3 全部 17 項品質與語意議題之可執行 SQL 偵測查詢集。
- **Python + SQLite ETL 管線（零額外套件依賴）**
  - [`config.py`](../src/config.py)：路徑、常數與可切換之暫採業務策略 (`PipelinePolicy`)。
  - [`db.py`](../src/db.py)：SQLite 外鍵與 WAL 連線管理、金融 `Decimal` 精準四捨五入、Snapshot 與整表 SHA-256 Checksum 工具。
  - [`staging.py`](../src/staging.py)：`utf-8-sig` BOM 清洗、`order_created_at` 三種時間戳（`+08:00`、`Z`、斜線無時區）正規化、`NTD → TWD`、`coupon_discount = -1` 清洗與批次內依最新 `updated_at_tw` 去重。
  - [`dims.py`](../src/dims.py)：`dim_date`、`ref_fx_rates`、`dim_product`（含 Kimball Inferred Dimension Member 處理 118 個孤兒 `P9xxxx` 產品）、`dim_member` SCD Type 2（同日等級衝突取高階、`1900-01-01` 生日 Type 1 回補、`N/A` 縣市防退化保護、201 筆無異動快照抑制）。
  - [`fact_orders.py`](../src/fact_orders.py)：單批次原子交易增量 MERGE，實作 `order_date_tw` 匯率換算、SCD2 Point-in-Time Join、金額異常隔離（`fact_order_quarantine`）、`updated_at_tw` 水位防亂序／冪等 NO-OP，以及 `cancelled → paid` 終止狀態守門。
  - [`pipeline.py`](../src/pipeline.py)：CLI 主程式（`--fresh`、`--run-all`、`--batch`、`--verify-idempotency`、`--verify-dq`、`--export-csv`）。
- **自動化測試**
  - [`test_pipeline.py`](../tests/test_pipeline.py)：Python 內建 `unittest` 測試套件，覆蓋全部核心資料品質與工程邊界情境。
- **交付文件**
  - [`README.md`](../README.md)：快速重現指令、數倉產出摘要與完整冪等重跑證明表格。
  - [`model_design.md`](model_design.md)：A-1 星型模型設計說明（含 ERD）＋ A-2 增量處理策略（含流程圖與 8 類增量情境）。
  - [`data_quality_report.md`](data_quality_report.md)：A-3 完整資料品質檢核報告（5 項「待業務確認」含對象／問題／量化影響對照表＋12 項工程修復＋2 項結構觀察＋對帳平衡表）。
  - [`implementation_plan.md`](implementation_plan.md)：定案之實作計畫文件。
- **機器可驗證產出 (`part_a/output/`)**
  - [`idempotency_proof.json`](../output/idempotency_proof.json)、[`dq_checks_results.json`](../output/dq_checks_results.json)（另執行管線可於本地即時重建 `warehouse.db` 與 7 張 CSV 檔）。

---

## 2. 測試與驗證結果

### A. 自動化單元與整合測試 (`unittest`)
- **指令**：`python -m unittest discover -s part_a/tests -v`
- **結果**：**3 / 3 PASS (0.59s)**
  - `test_dim_member_scd2_integrity_and_cleaning` — 驗證 SCD2 連續區間、同日衝突、生日回補、`N/A` 縣市防退化與無變化抑制。
  - `test_timestamp_currency_coupon_orphan_and_quarantine` — 驗證 UTF-8 BOM、UTC 跨午夜選對匯率日、斜線時間、`NTD`、`coupon=-1`、孤兒產品推斷列與 1000x／負數隔離。
  - `test_incremental_updates_pit_scd2_stale_guard_and_idempotency` — 驗證增量更新、遲到 6 月單 SCD2 PIT Join、過期事件忽略、終止狀態阻擋與重跑／跨日回頭重跑 SHA-256 冪等一致性。
- **開發期間透過測試即時發現並修復的兩項細節**：
  1. pandas 3.0 `Series.where(..., None)` 在字串欄會產生 `pd.NA`/`nan` 而非 Python `None`，修正為顯式 `pd.isna(...)` 轉換。
  2. `dq_anomaly_log` 改以 `source_file`（而非執行標籤 `batch_name`）作為唯一去重鍵，讓告警表本身在任意重跑標籤下也保持零膨脹冪等。

### B. 真實資料全量執行、冪等證明與 DQ SQL 對核
- **指令**：`python -m part_a.src.pipeline --fresh --run-all --verify-idempotency --verify-dq`
- **關鍵驗證指標**：
  - **訂單 100% 平衡**：`fact_order` (`111,970`) + `fact_order_quarantine` (`90`) = **`112,060`** 唯一訂單，0 漏單、0 重複 PK、`PRAGMA foreign_key_check` = **0 違規**。
  - **金額對帳**：`fact_order` 總毛額 `30,514,924,554.45` TWD、總折價券 `53,047,300.00` TWD、總淨額 `30,461,877,254.45` TWD。
  - **SCD Type 2 完整性**：`dim_member` 共 `8,799` 列（`8,000` 會員；`799` 筆真實異動；`201` 筆無變化抑制）；`is_current <> 1` 會員數 = **0**、區間重疊 = **0**、相鄰日期斷層 = **0**；正確以 Point-in-Time 對應了 **7,426 筆（20.47 億 TWD）** 會員異動前的歷史訂單。
  - **增量邊界防護**：`day1` 同步更新 1 筆隔離單、`day2` 成功接納 60 筆遲到 6 月新單並忽略 25 筆過期 `paid` 事件、`day3` 保守阻擋 20 筆 `cancelled → paid` 非法轉移。
  - **4 項冪等重跑驗證全數 PASS**：
    - `after_day3_rerun`: **PASS**
    - `after_day2_double_rerun`: **PASS**
    - `after_day1_out_of_order_replay`: **PASS**
    - `after_dimensions_rerun`: **PASS**
    - 全 5 張核心與維度表重跑前後 SHA-256 100% 一致（`fact_order`: `1febb4ed2b7b64019d3ec95d687dff236d67ee704155fac308199482daecdd8a`）。
  - **17 項 SQL 品質檢核 (`dq_checks.sql`)**：全數成功執行並與 [`data_quality_report.md`](data_quality_report.md) 數據逐筆吻合。
