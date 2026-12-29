# Part A｜旅遊訂單資料倉儲建置（交付說明與冪等重跑證明）

本目錄包含雄獅資訊資料工程師 Take-Home 考題 **Part A** 的完整程式碼、星型數倉模型、自動化測試、資料品質檢核報告與冪等重跑證明。所有原始資料皆唯讀讀取自 `../candidate_package/dataset/`。

---

## 1. 交付文件與目錄總覽

```text
part_a/
├── README.md                          # 本說明文件（快速重現步驟與冪等重跑證明）
├── docs/
│   ├── implementation_plan.md         # Part A 實作計畫與已確認之設計決策
│   ├── walkthrough.md                 # Part A 實作與驗證總結 (Walkthrough)
│   ├── model_design.md                # A-1 星型模型設計說明＋A-2 增量處理策略
│   └── data_quality_report.md         # A-3 資料品質檢核報告（19 項議題＋6 項待業務確認量化＋零異常負面證據清單）
├── sql/
│   ├── ddl.sql                        # SQLite 星型數倉、隔離表、稽核表與 BI 視圖 DDL
│   ├── dq_checks.sql                  # 對應 A-3 全部 20 項可執行 SQL 品質與零異常檢核查詢
│   └── scd2_invariants.sql            # 5 條強制執行之 dim_member SCD Type 2 不變量 SQL 斷言
├── src/
│   ├── config.py                      # 路徑、常數與暫採業務假設策略設定 (PipelinePolicy)
│   ├── db.py                          # SQLite 連線、交易管理、Snapshot 與 SHA-256 Checksum 工具
│   ├── staging.py                     # utf-8-sig 讀取、三種時間戳正規化、幣別清洗與批次內去重
│   ├── dims.py                        # dim_date、ref_fx_rates、dim_product (含 Inferred)、dim_member (SCD2)
│   ├── fact_orders.py                 # fact_order / quarantine 增量冪等 MERGE、SCD2 PIT Join、FX 換算
│   └── pipeline.py                    # CLI 主程式
├── tests/
│   └── test_pipeline.py               # unittest 自動化單元與整合測試（零額外套件依賴）
└── output/                            # 執行產出目錄
    ├── warehouse.db                   # SQLite 星型資料倉儲（.gitignore 排除，可由下方指令重建）
    ├── idempotency_proof.json         # 機器可驗證之冪等重跑 Checksum 證明檔
    ├── scd2_invariants_results.json   # 5 條 SCD2 不變量斷言驗證結果（全數 0 違規）
    ├── dq_checks_results.json         # 20 項 DQ SQL 查詢執行結果
    └── csv/                           # 匯出之 7 張核心與稽核表 CSV（.gitignore 排除，可由下方指令重建）
```

---

## 2. 環境需求與 3 分鐘快速重現

### 環境需求
- **Python 3.10+**（實測環境：Python 3.12.4）
- **套件**：僅需 `pandas` 與 Python 內建標準庫 `sqlite3`（無需安裝 Spark、DuckDB 或 Docker，無需雲端帳號）。

### 重現指令（請於專案根目錄 `liontravel_20261030/` 執行）

1. **執行單元與整合測試**（驗證 BOM、時區跨日、SCD2、亂序、終止狀態守門、隔離與冪等性）：
   ```powershell
   python -m unittest discover -s part_a/tests -v
   ```
2. **從零重建數倉、依序執行 `base → day1 → day2 → day3`、執行冪等重跑驗證、5 條 SCD2 不變量斷言、20 項 DQ SQL 檢核並匯出 CSV**：
   ```powershell
   python -m part_a.src.pipeline --fresh --run-all --verify-idempotency --verify-scd2 --verify-dq
   ```
3. **（選用）單獨重跑任一增量批次**（例如重跑 `day2`）：
   ```powershell
   python -m part_a.src.pipeline --batch day2
   ```

---

## 3. 數倉產出摘要

完成 `orders_base` → `day1` → `day2` → `day3` 後，數倉最終狀態如下（外鍵約束檢查 `PRAGMA foreign_key_check` = **0 筆違規**）：

| 資料表 | 最終筆數 | 說明 |
|---|---:|---|
| `fact_order` | `111,970` | 有效訂單現況事實表（毛額 `30,514,924,554.45` TWD；折價券 `53,047,300.00` TWD；淨額 `30,461,877,254.45` TWD） |
| `fact_order_quarantine` | `90` | 待業務確認金額異常隔離表（40 筆 × 1000 倍 + 50 筆負數金額；與 `fact_order` 合計 **112,060** 筆唯一訂單，零漏單） |
| `dim_member` | `8,799` | SCD Type 2 會員維度（左閉右開 `[effective_from, effective_to)`、確定性雜湊 `member_sk`、`attr_hash`；5 條 SQL 不變量全數 0 違規） |
| `dim_product` | `419` | 300 筆主檔產品 + 118 筆孤兒 `P9xxxx` 推斷列 (`is_inferred=1`) + 1 筆保留 `UNKNOWN (-1)` |
| `dim_date` | `365` | `2026-01-01 ~ 2026-12-31`（支援下單日、出發日、更新日三角色關聯） |
| `stg_orders_raw` | `113,990` | 全部 4 批訂單原始列（供稽核與 `dq_checks.sql` 重現） |
| `dq_anomaly_log` | `1,030` | 冪等記錄全部阻擋／隔離／警示／清洗異常事件 |

### `fact_order` 各狀態分佈

| `order_status` | 訂單筆數 | 總毛額 `gross_amount_twd` | 總淨額 `net_amount_twd` |
|---|---:|---:|---:|
| `paid` | `49,710` | `13,559,217,238.38` | `13,535,641,438.38` |
| `completed` | `29,611` | `8,037,487,889.00` | `8,023,501,939.00` |
| `created` | `17,800` | `4,856,785,830.37` | `4,848,330,980.37` |
| `cancelled` | `14,849` | `4,061,433,596.70` | `4,054,402,896.70` |
| **合計** | **`111,970`** | **`30,514,924,554.45`** | **`30,461,877,254.45`** |

---

## 4. 管線冪等性證明 (Idempotency Proof)

本管線透過 **`--verify-idempotency`** 自動執行四項嚴格重跑測試，不只比對筆數與金額，更針對全部 5 張核心表（`fact_order`、`fact_order_quarantine`、`dim_member`、`dim_product`、`dim_date`）逐列依主鍵排序計算**整表內容 SHA-256 密碼學雜湊值**，完整結果留存於 [`output/idempotency_proof.json`](output/idempotency_proof.json) 與 `etl_batch_audit` 資料表。

### 4.1 逐批執行與重跑稽核紀錄 (`etl_batch_audit`)

| Run | 批次名稱 | 原始列 | 去重後 | 新增 | 更新 | NO-OP (冪等) | 過期忽略 | 阻擋非法轉移 | 隔離寫入 | 執行後 `fact_order` 筆數 | 執行後總毛額 (TWD) | 執行後總淨額 (TWD) | `fact_order` SHA-256 (前 16 碼) |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1 | `base` | 100,040 | 100,000 | 99,910 | 0 | 0 | 0 | 0 | 90 | 99,910 | 27,269,430,292.82 | 27,222,131,892.82 | `74c36809dbba2f09` |
| 2 | `day1` | 4,615 | 4,600 | 4,000 | 599 | 0 | 0 | 0 | 1 | 103,910 | 28,372,007,539.33 | 28,322,807,689.33 | `39c02a1bdbce78bd` |
| 3 | `day2` | 4,700 | 4,685 | 4,060 | 600 | 0 | 25 | 0 | 0 | 107,970 | 29,458,563,236.01 | 29,407,421,136.01 | `84d496880eea22db` |
| 4 | `day3` **(基準)** | 4,635 | 4,620 | 4,000 | 600 | 0 | 0 | 20 | 0 | **111,970** | **30,514,924,554.45** | **30,461,877,254.45** | **`67e25d1aa2465582`** |
| 5 | `day3_rerun_1` (重跑 day3) | 4,635 | 4,620 | **0** | **0** | 4,600 | 0 | 20 | **0** | **111,970** | **30,514,924,554.45** | **30,461,877,254.45** | **`67e25d1aa2465582`** |
| 6 | `day2_rerun_1` (重跑 day2 #1) | 4,700 | 4,685 | **0** | **0** | 4,660 | 25 | 0 | **0** | **111,970** | **30,514,924,554.45** | **30,461,877,254.45** | **`67e25d1aa2465582`** |
| 7 | `day2_rerun_2` (連跑 day2 #2) | 4,700 | 4,685 | **0** | **0** | 4,660 | 25 | 0 | **0** | **111,970** | **30,514,924,554.45** | **30,461,877,254.45** | **`67e25d1aa2465582`** |
| 8 | `day1_replay_after_day3` (跨日回頭重跑) | 4,615 | 4,600 | **0** | **0** | 4,599 | 0 | 0 | **0** | **111,970** | **30,514,924,554.45** | **30,461,877,254.45** | **`67e25d1aa2465582`** |

### 4.2 全表 SHA-256 密碼學比對結果（Run 4 基準 vs Run 8＋維度重跑後）

| 檢查項目／資料表 | 重跑前 (Baseline) | 所有重跑後 (After Reruns) | 判定 |
|---|---|---|---|
| `fact_order` 筆數 / 總毛額 / 總淨額 | `111,970` / `30,514,924,554.45` / `30,461,877,254.45` | `111,970` / `30,514,924,554.45` / `30,461,877,254.45` | **PASS (差額 0.00)** |
| `fact_order` 全表 SHA-256 | `67e25d1aa246558239640d1a2b442c0731bedacec150cbd4d67c36a0179b5292` | `67e25d1aa246558239640d1a2b442c0731bedacec150cbd4d67c36a0179b5292` | **PASS (100% 一致)** |
| `fact_order_quarantine` 全表 SHA-256 | `48edad36bbd7b802c32ec982c615776ffc9888b982c4f075670b77188e5fa06c` | `48edad36bbd7b802c32ec982c615776ffc9888b982c4f075670b77188e5fa06c` | **PASS (100% 一致)** |
| `dim_member` 全表 SHA-256 | `2e60582e90ffdbbac0002eb6bbefc57903ffd57dfa5c3c05e8875a9480d0538d` | `2e60582e90ffdbbac0002eb6bbefc57903ffd57dfa5c3c05e8875a9480d0538d` | **PASS (100% 一致)** |
| `dim_product` 全表 SHA-256 | `305335a8eb4a0491bb13a2d2d0f5d8277a92078125a721e820e1941c951fa51a` | `305335a8eb4a0491bb13a2d2d0f5d8277a92078125a721e820e1941c951fa51a` | **PASS (100% 一致)** |
| `dim_date` 全表 SHA-256 | `d6f5777af66a819a25fa2f80c9810c4f1fa865da0147a66c142ad4c63e6429fb` | `d6f5777af66a819a25fa2f80c9810c4f1fa865da0147a66c142ad4c63e6429fb` | **PASS (100% 一致)** |
| `stg_orders_raw` / `dq_anomaly_log` 筆數 | `113,990` / `1,030` | `113,990` / `1,030` | **PASS (零重複膨脹)** |
| `PRAGMA foreign_key_check` | `0` violations | `0` violations | **PASS** |
| 5 條 SCD2 SQL 不變量斷言 (`scd2_invariants.sql`) | `0` violations (`5/5 PASS`) | `0` violations (`5/5 PASS`) | **PASS** |

---

## 5. 延伸文件導覽

- **模型設計與增量策略詳解**：[`docs/model_design.md`](docs/model_design.md)
- **資料品質檢核報告（19 項議題＋6 項待業務確認量化＋零異常清單）**：[`docs/data_quality_report.md`](docs/data_quality_report.md)
- **實作計畫與決策紀錄**：[`docs/implementation_plan.md`](docs/implementation_plan.md)
- **實作與驗證總結 (Walkthrough)**：[`docs/walkthrough.md`](docs/walkthrough.md)
