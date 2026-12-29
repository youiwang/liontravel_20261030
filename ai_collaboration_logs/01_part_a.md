# Part A｜旅遊訂單資料倉建置 — 完整 AI 協作紀錄

- **Conversation Title**: `Liontravel Data Engineer TakeHome PartA`
- **Conversation ID**: `6f7569bc-6bd1-4660-ad1c-91b066d9e470`
- **時間範圍 (UTC)**: `2026-12-23T03:53:57Z` ~ `2026-12-29T05:38:41Z`
- **模型**: `gemini-4-neon-xhigh`
- **互動統計**: User 訊息 `7` 則 · Assistant 回覆 `29` 則 · Tool 呼叫 `181` 次
- **原始 Session Log**: [`raw/01_part_a.jsonl`](raw/01_part_a.jsonl)

---
## Turn 1 — User (2026-12-23T03:53:57Z)

/plan 閱讀C:\Users\youi.wang\dev\personal\liontravel_20261030\01_考題卷_資料工程師TakeHome.docx
先一起來處理partA

> **Tool activity**: `read_file`(01_考題卷_資料工程師TakeHome.docx), `run_command`(List workspace files), `manage_task`, `run_command`(List files in workspace), `manage_task`, `read_file`(README.md), `read_file`(orders_base.csv), `read_file`(orders_incremental_day1.csv), `read_file`(members.csv), `read_file`(products.csv), `read_file`(fx_rates.csv), `run_command`(Check Python environment and installed packages), ... (+23 more), `write_file`(profile_part_a_impacts.py), `run_command`(Calculate exact TWD financial impact per quality issue), `write_file`(part_a_implementation_plan.md)

### Assistant (2026-12-23T04:05:36Z)

已完成 [01_考題卷_資料工程師TakeHome.docx](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/01_考題卷_資料工程師TakeHome.docx)、[candidate_package/README.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/candidate_package/README.md) 的閱讀，以及 `candidate_package/dataset/` 全部 7 個原始 CSV 檔的實測資料盤點（共找出 17 項品質與語意議題，涵蓋工程處理項與「待業務確認」項），並已撰寫完整的實作計畫：

👉 **[part_a_implementation_plan.md](file:///C:/Users/youi.wang/.gemini/antigravity/brain/6f7569bc-6bd1-4660-ad1c-91b066d9e470/part_a_implementation_plan.md)**

在動手實作前，請您審閱計畫並確認以下 **4 項關鍵決策**（細節與量化影響均詳列於計畫第 2、3 節）：

1. **執行引擎**：建議採本機零額外安裝的 **Python (`pandas` + 內建 `sqlite3`)**（同時產出關聯式 `.db`、可執行 SQL 稽核查詢與星型表 CSV），或者您偏好安裝 **DuckDB**？
2. **90 筆金額異常訂單（40 筆 × 1000 倍、50 筆負數，均待業務確認）的暫採處置**：建議分流至 `fact_order_quarantine` 隔離表（保持 `fact_order` 財務加總安全，另提供 `vw_fact_order_all` 稽核視圖），還是全數留在 `fact_order` 內將金額設為 `NULL` 並以旗標＋BI View 過濾？
3. **20 筆 `cancelled → paid`（`day3`，待業務確認）的暫採處置**：建議保守阻擋終止狀態回退（維持 `cancelled` 並寫入異常 log），還是依 `updated_at` 覆寫為 `paid` 並加註旗標？
4. **30 位 `2026-04-30` 同日會員等級衝突（待業務確認）的暫採處置**：建議決定性取高階等級（`白金 > 金卡 > 銀卡 > 一般`）並加註 `has_source_conflict = 1` 與 log，您是否同意？

請確認上述決策或直接點擊 Proceed，我便立即開始建置 Part A 程式碼、測試與完整交付文件！

## Turn 2 — User (2026-12-23T09:27:16Z)

執行引擎：建議採本機零額外安裝的 Python (pandas + 內建 sqlite3)（同時產出關聯式 .db、可執行 SQL 稽核查詢與星型表 CSV），或者您偏好安裝 DuckDB？ pandas+sqlite3
90 筆金額異常訂單（40 筆 × 1000 倍、50 筆負數，均待業務確認）的暫採處置：建議分流至 fact_order_quarantine 隔離表（保持 fact_order 財務加總安全，另提供 vw_fact_order_all 稽核視圖），還是全數留在 fact_order 內將金額設為 NULL 並以旗標＋BI View 過濾？隔離處置
20 筆 cancelled → paid（day3，待業務確認）的暫採處置：建議保守阻擋終止狀態回退（維持 cancelled 並寫入異常 log），還是依 updated_at 覆寫為 paid 並加註旗標？保守阻擋終止狀態回退（維持 cancelled 並寫入異常 log
30 位 2026-04-30 同日會員等級衝突（待業務確認）的暫採處置：建議決定性取高階等級（白金 > 金卡 > 銀卡 > 一般）並加註 has_source_conflict = 1 與 log，您是否同意？ok


也幫我把PartA implementation Plan建成真的.md

> **Tool activity**: `write_file`(implementation_plan.md), `write_file`(ddl.sql), `write_file`(dq_checks.sql), `write_file`(__init__.py), `write_file`(__init__.py), `write_file`(config.py), `write_file`(db.py), `write_file`(staging.py), `write_file`(dims.py), `write_file`(fact_orders.py), `write_file`(pipeline.py)

### Assistant (2026-12-23T09:29:05Z)

已完成 Part A 的 SQL DDL（[ddl.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql)）、17 項可執行資料品質偵測查詢（[dq_checks.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/dq_checks.sql)），並將核准定案的實作計畫儲存為 [implementation_plan.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/implementation_plan.md)。接下來開始實作核心 ETL 管線模組。

> **Tool activity**: `write_file`(__init__.py), `write_file`(test_pipeline.py)

### Assistant (2026-12-23T09:31:08Z)

已完成 `part_a/src/` 核心 ETL 模組實作（含 BOM 與三種時間戳正規化、SCD Type 2 會員維度、Inferred 產品維度、金額異常隔離、水位防亂序與終止狀態守門、以及 CLI 與 Checksum 驗證工具）。接下來撰寫自動化單元與整合測試。

> **Tool activity**: `run_command`(Run Part A unit tests), `run_command`(Run full Part A ETL pipeline and verifications)

### Assistant (2026-12-23T09:32:00Z)

已完成自動化單元與整合測試 [test_pipeline.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/tests/test_pipeline.py)（驗證 BOM、三種時間戳跨日匯率、SCD Type 2 歷史與遲到訂單 PIT Join、亂序事件阻擋、終止狀態守門、金額異常隔離與 SHA-256 冪等一致性）。接下來執行測試與全量真實資料 ETL 管線、冪等重跑證明及 17 項 SQL 品質對核。

> **Tool activity**: `manage_task`, `edit_file`(ddl.sql), `edit_file`(db.py), `edit_file`(staging.py), `edit_file`(dims.py), `edit_file`(fact_orders.py)

### Assistant (2026-12-23T09:32:25Z)

單元測試迅速抓出兩個細微問題，先修正後再重跑全量管線：
1. **pandas 3.0 `pd.NA` vs Python `None`**：`dims.py` 中 `Series.where(..., None)` 在 pandas 3.0 會回傳 `nan`/`pd.NA` 而非 `None`，導致 `city_val is None` 未命中「`真實縣市 → N/A` 沿用前值」的保護。
2. **`dq_anomaly_log` 重跑去重鍵**：`dq_anomaly_log` 原以執行批次標籤 `batch_name` 作為唯一鍵之一，導致以不同標籤（如 `day2_rerun`）重跑同一個檔案時會新增重複告警（星型表本體已 100% SHA-256 一致）。改以 `source_file` 作為去重鍵，讓告警表本身也完全冪等。

> **Tool activity**: `edit_file`(db.py), `edit_file`(pipeline.py), `edit_file`(test_pipeline.py), `run_command`(Run Part A unit tests), `run_command`(Run full Part A ETL pipeline and verifications)

### Assistant (2026-12-23T09:33:38Z)

單元測試 3/3 已全部通過（0.65s）；全量資料 ETL 管線、冪等重跑驗證與 17 項 SQL 品質檢核正在執行中，完成後將立即呈現驗證數據並產出完整交付文件。

> **Tool activity**: `manage_task`, `run_command`(Check Part A output progress), `manage_task`, `edit_file`(db.py), `edit_file`(dq_checks.sql), `edit_file`(pipeline.py)

### Assistant (2026-12-23T09:34:54Z)

全量管線執行超過 60 秒，檢視後定位到兩處效能瓶頸（`compute_table_sha256` 重複以 `sqlite3.Row`＋`json.dumps` 序列化 11 萬列十餘次，以及 `dq_checks.sql` 中 `NOT IN (CTE)` 未走索引），先終止背景任務並優化後立即重跑。

> **Tool activity**: `edit_file`(ddl.sql), `run_command`(Run optimized Part A full ETL and verifications), `run_command`(Re-run Part A unit tests after optimization)

### Assistant (2026-12-23T09:35:46Z)

已完成效能優化且單元測試 3/3 通過，正在等待優化後的全量 ETL、冪等驗證與 SQL 品質對核執行完成。

> **Tool activity**: `manage_task`

### Assistant (2026-12-23T09:36:41Z)

全量 ETL 管線已完成並全數命中預期指標（`fact_order=111,970`、`quarantine=90`、總唯一訂單 `112,060`、`fk_violations=0`、`day2` 攔截 25 筆過期事件、`day3` 阻擋 20 筆 `cancelled → paid`），正進行最後的冪等重跑驗證與 CSV 匯出。

> **Tool activity**: `read_file`(idempotency_proof.json), `run_command`(Verify SCD2 integrity and audit table summaries)

### Assistant (2026-12-23T09:38:19Z)

全量 ETL、4 項冪等重跑驗證（含同批連跑與跨日回頭重跑）及 17 項 SQL 品質檢核全數通過，且 `fact_order` SHA-256 前後 100% 一致、外鍵違規為 0。接下來讀取完整驗證結果與稽核統計，作為撰寫三份正式交付文件（模型設計、資料品質報告、README）的權威依據。

> **Tool activity**: `write_file`(verify_wh_stats.py), `run_command`(Run warehouse SCD2 and audit stats verification), `write_file`(model_design.md), `write_file`(data_quality_report.md), `write_file`(README.md)

### Assistant (2026-12-23T09:39:00Z)

已完成自動化測試（3/3 通過）、全量真實資料管線實跑、SCD2 完整性驗證（0 重疊、0 斷層、0 外鍵違規）與 4 項冪等重跑證明（全表 SHA-256 100% 一致）。接下來依據實跑驗證數據，撰寫三份 Part A 正式交付文件：`model_design.md`、`data_quality_report.md` 與 `README.md`。

> **Tool activity**: `run_command`(Verify git status and Part A output files), `write_file`(walkthrough.md)

### Assistant (2026-12-23T09:41:36Z)

已完成三份 Part A 正式交付文件：[model_design.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/model_design.md)、[data_quality_report.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/data_quality_report.md) 與 [README.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/README.md)。接下來進行最終檔案結構與 `git status` 確認，並產生 Walkthrough 總結報告。

### Assistant (2026-12-23T09:42:22Z)

**Part A** 已全部實作、驗證並產出完整交付物（原始 `candidate_package/` 維持唯讀不變），完整執行結果與驗證細節請見：

👉 **[walkthrough.md](file:///C:/Users/youi.wang/.gemini/antigravity/brain/6f7569bc-6bd1-4660-ad1c-91b066d9e470/walkthrough.md)**

### 主要專案交付檔快速連結
- **實作計畫（實體 `.md`）**：[implementation_plan.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/implementation_plan.md)
- **總說明與冪等重跑證明**：[README.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/README.md)（完整 JSON 證明：[idempotency_proof.json](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/idempotency_proof.json)）
- **A-1 模型設計與 A-2 增量策略**：[model_design.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/model_design.md)
- **A-3 資料品質檢核報告（17 項問題＋5 項待業務確認量化）**：[data_quality_report.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/data_quality_report.md)
- **SQL DDL 與可執行 DQ 查詢**：[ddl.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql)、[dq_checks.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/dq_checks.sql)
- **ETL 主程式與測試**：[pipeline.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/pipeline.py)、[test_pipeline.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/tests/test_pipeline.py)

您可以檢視上述文件與 `part_a/output/csv/` 產出；確認無誤後，隨時告訴我即可繼續處理 **Part B**、**Part C** 或進階模組（D／E／F 三選一）！

## Turn 3 — User (2026-12-23T09:46:42Z)

part_a_implementation_plan.md
walkthrough.md

可以同時讓git 同步?
幫我把所有變更git commit push

> **Tool activity**: `run_command`(Inspect git status and output file sizes), `run_command`(Check git log and root directory files), `write_file`(.gitignore), `write_file`(walkthrough.md), `edit_file`(implementation_plan.md), `edit_file`(README.md), `run_command`(Stage Part A files and inspect git status), `run_command`(Stage Part A files and inspect git status), `run_command`(Commit Part A deliverables), `run_command`(Commit Part A deliverables), `run_command`(Push commit to origin main), `run_command`(Push commit to origin main), `run_command`(Check clean git working tree)

### Assistant (2026-12-23T09:50:16Z)

已將 `implementation_plan.md` 與 `walkthrough.md` 同步進 Git 專案目錄（使用 GitHub 相對路徑連結），並完成 `git commit` 與 `git push` 至 `origin/main`（commit `5bf062c`）：

- **同步進 Git 之計畫與總結文件**：
  - [implementation_plan.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/implementation_plan.md)
  - [walkthrough.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/walkthrough.md)
- **同步新增 [.gitignore](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/.gitignore)**：
  - 排除 `__pycache__/`、Word 暫存鎖定檔 `~$*.docx`，以及可由指令一鍵重建的大型產出檔（`warehouse.db` 約 67MB 與 `part_a/output/csv/`），避免超過 GitHub 50MB 檔案警示並保持 repo 輕量。
  - 保留機器驗證紀錄檔 [idempotency_proof.json](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/idempotency_proof.json) 與 [dq_checks_results.json](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/dq_checks_results.json) 於版控中。
- **推送結果**：共 20 個檔案（`3,846 insertions(+)`）已推送至 `https://github.com/youiwang/liontravel_20261030`（`main`），目前 `git status` 為 `working tree clean`。

隨時準備好進入 **Part B**、**Part C** 或進階模組時再告訴我！

## Turn 4 — User (2026-12-29T03:27:24Z)

SCD2 連續區間 是[effective_from, effective_to) OR [effective_from, effective_to] 為什麼?

SCD Type 2（dim_member）實作與驗證重點
members.csv 是每日快照萃取，建立 SCD Type 2 最乾淨的做法是採用左閉右開區間 [effective_from, effective_to)（現行紀錄的 effective_to 設為 NULL 或 9999-12-31），這樣可以徹底避開「差一天／差一秒」的邊界重疊問題。

實作必做的 3 件事
先清洗同日重複：以 (member_id, extract_date) 為粒度去重，確保每個會員每天最多一筆快照。

壓縮無變動列（Change Detection）：只針對要追蹤歷史的業務欄位（如 tier, city, status 等）計算 Hash，利用 Window Function LAG() 比對前一日 Hash，只有第一筆或 Hash 改變的列才保留為新版本。

確定性代理鍵（Deterministic Surrogate Key）：與其用亂數 UUID 或自增序號，不如用 HASH(member_id || '|' || effective_from) 產生 member_sk，這樣整支管線重跑時，連代理鍵都會完全一致，驗證冪等性超省力。

5 條必跑的 SCD2 不變量驗證（可直接寫成 SQL 斷言）
SQL
-- 1. 每個會員必須恰好只有 1 筆現行紀錄 (預期回傳 0 筆)
SELECT member_id, COUNT(*) AS current_cnt
FROM dim_member
WHERE is_current = TRUE
GROUP BY member_id
HAVING COUNT(*) <> 1;

-- 2. 時間區間不得重疊、不得有斷層 (預期回傳 0 筆)
WITH ordered AS (
    SELECT
        member_id,
        effective_from,
        effective_to,
        LEAD(effective_from) OVER (PARTITION BY member_id ORDER BY effective_from) AS next_from
    FROM dim_member
)
SELECT *
FROM ordered
WHERE next_from IS NOT NULL
  AND effective_to <> next_from;

-- 3. 相鄰版本必須真的有屬性變動，不能有無意義的版本膨脹 (預期回傳 0 筆)
WITH ordered AS (
    SELECT
        member_id,
        attr_hash,
        LAG(attr_hash) OVER (PARTITION BY member_id ORDER BY effective_from) AS prev_hash
    FROM dim_member
)
SELECT *
FROM ordered
WHERE prev_hash IS NOT NULL
  AND attr_hash = prev_hash;

-- 4. 代理鍵唯一且不為空 (預期回傳 0 筆)
SELECT member_sk, COUNT(*)
FROM dim_member
GROUP BY member_sk
HAVING member_sk IS NULL OR COUNT(*) > 1;

-- 5. Point-in-Time Join 驗證：fact_order 關聯 dim_member 不得膨脹筆數
-- 驗證 COUNT(*) of fact_order == COUNT(*) after joining dim_member on:
--   f.member_id = d.member_id
--   AND f.order_date >= d.effective_from
--   AND (f.order_date < d.effective_to OR d.effective_to IS NULL)
(註：若實測發現有訂單的 order_date 早於該會員在 members.csv 的最早 extract_date，這屬於經典的 Early-Arriving Fact，記得在文件說明你的策略——例如將最早一筆會員紀錄的 effective_from 回推至 1900-01-01，或導向 Unknown 維度鍵。)

### Assistant (2026-12-29T03:27:24Z)

簡短結論：**在現代資料工程實務（dbt snapshots、Spark／Delta／Microsoft Fabric）中，左閉右開 `[effective_from, effective_to)` 是更嚴謹、無精度耦合的業界標準**；雙閉區間 `[effective_from, effective_to]` 僅適合「確定永遠停留在純日期（`DATE`）離散粒度」的傳統 BI 數倉。

以下先說明兩者的核心差異與原因，再對照我們目前在 [ddl.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql) 與 [dims.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/dims.py) 的實作差異，方便您決定是否順勢升級 `part_a`。

---

### 一、為什麼左閉右開 `[effective_from, effective_to)` 比雙閉 `[effective_from, effective_to]` 更乾淨？

| 比較面向 | 左閉右開 `[effective_from, effective_to)` | 雙閉區間 `[effective_from, effective_to]`（目前實作） |
|---|---|---|
| **相鄰版本邊界範例** | v1: `[2026-04-30, 2026-05-31)`<br>v2: `[2026-05-31, 9999-12-31)` | v1: `[2026-04-30, 2026-05-30]`<br>v2: `[2026-05-31, 9999-12-31]` |
| **時間精度演進能力** | **與精度無關（最強優勢）**。不論未來從 `DATE` 升級到 `TIMESTAMP`（秒／毫秒／微秒／奈秒），`v1.to = v2.from` 永遠嚴格連續無縫。 | **強耦合於最小時間單位**。`DATE` 可減 1 天；但若升級為 `TIMESTAMP`，設 `23:59:59` 會漏掉 `.500` 秒事件，設 `.999` 會漏掉 `.9995`，極易產生「差一秒／差一毫秒」的斷層。 |
| **無重疊／無斷層驗證** | 單純等號比對：`effective_to <> LEAD(effective_from)`，完全跨 SQL 方言通用。 | 必須做日期加減（SQLite `date(..., '+1 day')`、T-SQL `DATEADD`、Spark `date_add`），語法隨引擎變動。 |
| **有效期間長度計算** | 直接相減：`effective_to - effective_from`（如 `05-31 - 04-30 = 31` 天）。 | 必須額外 `+ 1` 天，分析師容易少算 1 天。 |
| **Point-in-Time Join 寫法** | 須寫 `order_date >= effective_from AND order_date < effective_to`（**不可用 `BETWEEN`**，否則落在交界日 `05-31` 的訂單會同時匹配 v1 與 v2 造成筆數膨脹！）。 | 可直接用 `order_date BETWEEN effective_start_date AND effective_end_date`，對非工程背景 BI 使用者較直覺。 |
| **現行紀錄 `effective_to`** | 設為 `'9999-12-31'`（推薦，Join 免寫 `OR IS NULL` 且利於索引／Parquet 範圍下推）或 `NULL`。 | 設為 `'9999-12-31'`。 |

> **面試官常見追問點**：如果被問到「用 `9999-12-31` 還是 `NULL` 表示現行版本？」，建議答：**`9999-12-31` 在查詢與效能上更優**（不需要 `OR effective_to IS NULL` 破壞索引與 Partition/Z-Order Pruning，也避開 SQL 三值邏輯 `NULL` 陷阱），唯一要注意的是做「有效天數平均」計算時須先用 `LEAST(effective_to, CURRENT_DATE)` 或過濾現行版。

---

### 二、對照您貼的「實作 3 件事 ＋ 5 條 SQL 斷言」與我們現行 `part_a` 的落差盤點

檢視我們目前的 [ddl.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql)、[dims.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/dims.py) 與 [fact_orders.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/fact_orders.py)：

1. **區間語意**：目前採雙閉 `[effective_start_date, effective_end_date]`（純日期粒度下已驗證 0 重疊、0 斷層），尚未改為左閉右開 `[effective_from, effective_to)`。
2. **去重與壓縮無變動列 (`attr_hash`)**：
   - 我們已做到同日去重與追蹤欄位 `(member_level, city)` 壓縮（成功抑制 201 筆無變動快照）。
   - **可補強處**：目前比對是在 Python 記憶體中進行，尚未將 `attr_hash` 落表存入 `dim_member`，因此無法直接用第 3 條 SQL 斷言（`LAG(attr_hash)`）於 SQL 層獨立驗證。
3. **確定性代理鍵 (`member_sk`)**：
   - 目前我們用「依 `(member_id, effective_start_date)` 排序後的自增整數 `1..8799`」加上 `existing_sk_map` 查表維持重跑一致。
   - **重要工程盲點**：若未來出現歷史回補或新進早期會員（如 `M000000`），「從零重建」與「增量執行」所產生的自增整數 SK 會不一致；且在 Spark／Fabric 分散式環境無法安全使用單機自增序號。改採 **`SHA-256(member_id || '|' || effective_from)`**（可存 32 碼 hex 或 64-bit 確定性正整數）是真正的**無狀態確定性代理鍵（Stateless Deterministic SK）**，與 Part B / Part C 的分散式思維完全對齊！
4. **5 條 SCD2 不變量 SQL 驗證與 Early-Arriving Fact**：
   - 本資料集實測全部 8,000 位會員皆有 `2026-04-30` 初始快照，而所有訂單 `order_date_tw >= 2026-05-01`，故無 Early-Arriving Fact（0 筆漏接）；但我們可在 [model_design.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/model_design.md) 明確補寫「若未來發生 Early-Arriving Fact 的防禦策略（如首版 `effective_from` 回推或導向 Unknown SK `-1`）」，並將這 **5 條 SQL 斷言**直接納入 [dq_checks.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/dq_checks.sql) 與 [test_pipeline.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/tests/test_pipeline.py) 自動執行！

---

您是否希望我將 `part_a` 重構升級為這套更嚴謹的標準（**左閉右開 `[effective_from, effective_to)` ＋ 落表 `attr_hash` ＋ 無狀態確定性雜湊 `member_sk` ＋ 內建 5 條 SCD2 SQL 不變量斷言**），並重新跑完測試、冪等證明、更新文件後再 `git commit & push`？

## Turn 5 — User (2026-12-29T03:49:23Z)

ok

> **Tool activity**: `edit_file`(ddl.sql), `edit_file`(dq_checks.sql), `write_file`(scd2_invariants.sql)

### Assistant (2026-12-29T03:49:23Z)

收到！接下來將 `part_a` 的 SCD Type 2 設計升級為左閉右開 `[effective_from, effective_to)`、落表 `attr_hash`、無狀態確定性雜湊代理鍵 `member_sk`，並納入 5 條自動化 SQL 不變量斷言，完成後重跑測試與全量驗證並推送至 Git。

> **Tool activity**: `edit_file`(dims.py), `edit_file`(fact_orders.py), `edit_file`(pipeline.py), `edit_file`(test_pipeline.py)

### Assistant (2026-12-29T03:50:03Z)

已完成 SQL 升級（[ddl.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql) 改為左閉右開 `[effective_from, effective_to)`、新增 `attr_hash` 與確定性 `TEXT member_sk`，並建立 [scd2_invariants.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/scd2_invariants.sql) 5 條 SQL 不變量斷言）。接下來重構 `dims.py`、`fact_orders.py`、`pipeline.py` 與單元測試。

> **Tool activity**: `run_command`(Run upgraded Part A unit tests), `run_command`(Run full Part A ETL with SCD2 invariants and idempotency proof)

### Assistant (2026-12-29T03:51:05Z)

已完成 `dims.py`、`fact_orders.py`、`pipeline.py` 與測試重構（改採無狀態確定性 `SHA-256` `member_sk`、`attr_hash`、左閉右開 `[effective_from, effective_to)` 與邊界日測試）。接下來執行單元測試、全量真實資料管線、5 條 SCD2 不變量斷言、4 項冪等重跑驗證與 17 項 DQ SQL 檢核。

### Assistant (2026-12-29T03:51:35Z)

升級版單元測試 3/3 已全數通過（含左閉右開邊界日 `05-30`／`05-31` 測試、無狀態確定性雜湊 `member_sk` 測試與 5 條 SQL 不變量斷言），正等待全量真實資料管線、冪等重跑與不變量驗證完成。

> **Tool activity**: `read_file`(idempotency_proof.json), `run_command`(Read updated batch audit SHA-256 hashes)

### Assistant (2026-12-29T03:53:20Z)

全量管線實跑完成：5 條 SCD2 SQL 不變量斷言全數 0 違規通過（含全量 111,970 筆 `fact_order` 的左閉右開 PIT Join 無膨脹驗證）、4 項冪等重跑驗證全數 PASS、外鍵違規為 0。接下來讀取更新後的 Checksum 與審計紀錄，同步更新所有交付文件。

> **Tool activity**: `edit_file`(model_design.md), `edit_file`(README.md), `edit_file`(implementation_plan.md), `edit_file`(walkthrough.md), `edit_file`(walkthrough.md), `run_command`(Verify no stale SCD2 column names and check git status)

### Assistant (2026-12-29T03:55:03Z)

已同步更新全部交付文件（`model_design.md`、`README.md`、`implementation_plan.md` 與 `walkthrough.md`）至最新左閉右開 SCD2 設計、5 條不變量斷言與 SHA-256 雜湊。接下來檢查殘留舊欄位名並執行 `git commit & push`。

> **Tool activity**: `run_command`(Stage upgraded Part A files), `run_command`(Stage upgraded Part A files), `run_command`(Commit Part A SCD2 upgrades), `run_command`(Commit Part A SCD2 upgrades), `run_command`(Push SCD2 upgrade commit to origin main), `run_command`(Push SCD2 upgrade commit to origin main), `run_command`(Verify clean git working tree)

### Assistant (2026-12-29T04:07:50Z)

已完成 `part_a` 的 **SCD Type 2 全面升級**，並完成測試、全量重跑驗證、文件同步與 `git commit & push`（commit `ab434a6` → `origin/main`）：

### 核心升級內容
1. **左閉右開區間 `[effective_from, effective_to)`**：更新 [ddl.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql)、[dims.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/dims.py) 與 [fact_orders.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/fact_orders.py)，相鄰版本採 `v1.effective_to = v2.effective_from`、現行版本設 `'9999-12-31'`，PIT Join 改採嚴格 `order_date >= effective_from AND order_date < effective_to`。
2. **無狀態確定性雜湊代理鍵 (`member_sk`) ＋ 落表 `attr_hash`**：
   - `member_sk = SHA-256(member_id || '|' || effective_from)[:32]`（重跑或插入早期會員皆不影響既有代理鍵）。
   - `attr_hash = SHA-256(member_level || '|' || COALESCE(city, '__NULL__'))[:32]` 落表供 SQL 直接做 `LAG(attr_hash)` 驗證。
3. **5 條自動化 SCD2 SQL 不變量斷言**：新增 [scd2_invariants.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/scd2_invariants.sql) 並整合進 [pipeline.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/pipeline.py)（`--verify-scd2`）與 [test_pipeline.py](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/tests/test_pipeline.py)。

### 驗證與推送結果
- **單元測試**：`3 / 3 PASS`（新增 `2026-05-30` vs `2026-05-31` 交界日測試與插入早期會員 `M000000` 之 SK 不變性測試）。
- **全量實跑與 5 條 SCD2 不變量**：**5 / 5 PASS（全部 0 違規）**，結果存於 [scd2_invariants_results.json](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/scd2_invariants_results.json)。
- **4 項冪等重跑驗證**：**PASS**，5 張星型與隔離表前後 SHA-256 100% 一致，詳見 [idempotency_proof.json](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/idempotency_proof.json) 與更新後的 [README.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/README.md)、[model_design.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/model_design.md)、[walkthrough.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/walkthrough.md)。
- **Git 狀態**：13 個檔案已推送至 `origin/main`（`5bf062c..ab434a6`），`working tree clean`。

接下來要一起處理 **Part B**、**Part C** 還是進階模組（D／E／F）呢？

## Turn 6 — User (2026-12-29T05:23:40Z)

這些都有做嗎?

A. 訂單檔（orders_base.csv ＋ orders_incremental_day1~3.csv）這組檔案是核心地雷區，請分別做單檔檢查與跨批次（base＋day1～3）時序檢查：檢查維度具體要掃的異常項目處置方向（工程 vs. 待業務確認）主鍵與重複1. 完全重複列（整列相同）2. 同 order_id 同更新時間但欄位值衝突3. 同一增量檔內同 order_id 出現多次狀態更新完全重複可直接去重；同時間衝突需檢查是否為系統重送並記錄規則增量時序與狀態機1. 狀態逆轉（如已取消／已退款又變回已付款／已完成）2. 亂序到達（day2 出現 updated_at 早於 base 或 day1 的舊事件）3. 孤兒更新（增量檔只有狀態更新，卻找不到初始建單紀錄）4. 跨批次重疊（day1 夾帶 2026-06-30 之前的資料）亂序到達可用事件時間戳（updated_at）保底；「狀態逆轉」與「未知狀態碼」務必列為「待業務確認」，並量化影響筆數與金額金額與計算一致1. 金額小於或等於 0（負數是退款調整列，還是資料錯誤？）2. 極端離群值（例如多打兩個零、單位錯置）3. 欄位間勾稽（如 total_amount 是否等於單價乘數量減折扣）負數金額／0 元訂單的語意（折讓、取消沖銷、或公關免費單）強烈建議標為「待業務確認」，量化「納入 vs. 排除」的總營收差額日期與格式1. 格式混雜（YYYY-MM-DD、YYYY/MM/DD、含時區或時間戳）2. 邏輯倒置（出發日早於下單日、更新時間早於建立時間）3. 未來異常日期或超出資料集時間窗格式統一屬工程處理；出發日早於下單日（補登單 vs. 錯植）可列為待業務確認文字與代碼正規化幣別／狀態大小寫混用（usd、USD）、前後空白、全形字元、非標準代碼（如 NTD vs. TWD）明確可映射的（如前後空白、NTD 轉 TWD）由工程正規化並留紀錄；語意不明代碼待業務確認參照完整性（FK）1. member_id 不存在於 members.csv（或下單時點早於該會員最早紀錄）2. product_id 不存在於 products.csv工程端不可直接 INNER JOIN 丟掉訂單！應改用 LEFT JOIN 並導向 Unknown 維度鍵（如 -1），確保事實表金額不蒸發B. 會員每日快照（members.csv）同日重複萃取：檢查 (member_id, extract_date) 是否唯一；若同日多筆，確認是完全重複還是屬性衝突。空值覆蓋陷阱：檢查某會員前一天有值（如等級、城市、email），隔天突然變 NULL 或 "N/A"／""——這常見於來源系統抽檔異常，若直接進 SCD2 會產生錯誤的歷史版本。無變動快照膨脹：確認有多少比率的列只是每日例行快照、實際上任何業務屬性都沒變（SCD2 必須過濾掉無變動列）。異常屬性值：生日在未來、年齡不合理、非法 email／電話格式。C. 產品主檔（products.csv）與每日匯率（fx_rates.csv）產品主檔：product_id 重複、定價小於等於 0、類別／目的地名稱拼字不一或編碼亂碼。匯率表三大經典雷：假日／週末缺口：旅遊訂單天天成立，但匯率表常只有營業日。必須檢查訂單日期對應不到匯率的筆數，並決定採用「最近前期匯率（forward-fill / ASOF JOIN）」還是「補缺告警」。本幣（TWD）缺漏：fx_rates.csv 往往不會列 TWD 對 TWD = 1.0，若沒特別處理會把所有台幣訂單 Join 成 NULL。匯率換算時點（必寫的業務確認題）：換算成 TWD 要用下單日匯率、付款日匯率、還是出發日／狀態更新日匯率？不同定義會直接影響財務報表金額，請量化兩種日期換算的總金額差異並標記「待業務確認」。匯率數值異常：檢查各幣別的 min/max，抓出匯率倒數寫反（如日圓寫成 4.7 而非 0.21）或小數點錯位（放大 10 倍／100 倍）。D. 「待業務確認」的高分寫法（對齊 Part A-3 評分點）每一個標記為「待業務確認」的問題，建議固定用這 4 欄呈現，閱卷官會立刻看出你的資深工程師思維：問題與現象（含偵測 SQL／Python 與受影響筆數）該問誰與問什麼（例如：問財務／會計確認匯率基準日；問訂單系統 PM 確認 CANCELLED 轉 PAID 是否為人工復單機制）不同解讀的量化影響（例如：若採解讀 A 總營收為 X 元，採解讀 B 為 Y 元，差異 Z%）本次管線的暫行假設（為了讓管線先跑起來暫採哪一種，並說明未來確認後只需改哪一處設定）

> **Tool activity**: `run_command`(Quantify FX rate date sensitivity and TWD coverage), `manage_task`, `run_command`(Fast SQL check of FX rate date sensitivity and TWD counts), `write_file`(check_fx_sensitivity.py), `run_command`(Run FX rate date sensitivity check)

### Assistant (2026-12-29T05:25:53Z)

逐項對照我們目前的實測結果、程式碼與 [data_quality_report.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/data_quality_report.md) 進行體檢，結果非常清楚——**絕大部分（含所有埋藏地雷）皆已掃描與實作，但確實有 3 個「寫進報告會直接拉開高分差距」的缺口值得補齊**！

---

### 一、逐項對照體檢表

#### A. 訂單檔（`orders_base.csv` ＋ `orders_incremental_day1~3.csv`）

| 檢查維度 | 您的檢核項目 | 目前狀態 | 實測結果與現況說明 |
|---|---|---|---|
| **主鍵與重複** | 1. 完全重複列<br>2. 同 `(order_id, updated_at)` 衝突<br>3. 同檔同 `order_id` 多次更新 | ✅ 已掃描＋實作<br>⚠️ Clean 項未明列 | 1. 完全重複：**0 筆**（已掃未列入報告）<br>2. 同時間衝突：**0 筆**（已掃未列入報告）<br>3. 同檔重複：**85 組**（`base` 40、`day1~3` 各 15，同 payload 僅 `updated_at` 差 2~29 秒）→ ✅ 已去重並入報告 (`DQ-03`) |
| **增量時序與狀態機** | 1. 狀態逆轉<br>2. 亂序到達<br>3. 孤兒更新（無初始建單）<br>4. 跨批次重疊 | ✅ 1,2,4 已完整入報告<br>⚠️ 3 角度可再補強 | 1. `cancelled → paid`：**20 筆**（6 筆已過出發日）→ ✅ 列為「待業務確認」並阻擋 (`DQ-10`)<br>2. `day2` 亂序早 30h：**25 筆** → ✅ 水位忽略 (`DQ-04`)<br>3. `day2` 60 筆遲到 6 月單 (`ORD00112001~00112060`) 首見即為 `paid`（無初始 `created`）→ ✅ `UPSERT` 已正確接納，建議於報告補註「同時具孤兒更新特徵」<br>4. 跨批次對 5~6 月舊單更新＋遲到 6 月新單 → ✅ 已入報告 (`DQ-05`) |
| **金額與計算一致** | 1. 金額 ≤ 0<br>2. 極端離群值<br>3. 欄位勾稽（單價×數量、折扣） | ✅ 已掃描＋實作＋入報告 | 1. `amount = 0`：**0 筆**；`amount < 0`：**50 筆**遍及 4 狀態 → ✅ 待業務確認＋隔離 (`DQ-09`)<br>2. **1000 倍離群值**：**40 筆**（109.9 億，佔原始 GMV 26.49%）→ ✅ 待業務確認＋隔離 (`DQ-08`)<br>3. `coupon_discount = -1`：**300 筆** → ✅ 清洗 (`DQ-06`)；`amount_twd / (base_price * qty)` 全量勾稽正常皆落 `[0.82, 1.27]` |
| **日期與格式** | 1. 格式／時區混雜<br>2. 邏輯倒置（出發＜下單、更新＜建立）<br>3. 超出時間窗 | ✅ 1,3 已入報告<br>⚠️ 2 Clean 項未明列 | 1. `Z`（3,001 筆、985 跨日）＋斜線無時區（3,001 筆）→ ✅ 標準化入報告 (`DQ-01`)<br>2. `departure < order`：**0 筆**；`updated < created`：**0 筆**（斜線若誤當 UTC 會生 329 筆）→ 已掃但建議補入「零異常清單」<br>3. `updated_at` 溢出至 `07-06` → ✅ 已入報告 (`DQ-17`) |
| **文字與代碼正規化** | 大小寫、前後空白、全形、`NTD` vs `TWD` | ✅ 已實作＋入報告<br>⚠️ Clean 項未明列 | `NTD`：**200 筆**（5,187 萬）→ ✅ 正規化入報告 (`DQ-02`)；`channel`/`order_status` 大小寫、空白、未知狀態碼皆實測 **0 筆**（`staging.py` 已做 `.strip()` 與白名單檢查） |
| **參照完整性 (FK)** | 1. `member_id` 缺失／早於最早快照<br>2. `product_id` 缺失 | ✅ 已實作＋入報告<br>⚠️ 1 Clean 項未明列 | 1. 孤兒會員與 Early-Arriving Fact 皆實測 **0 筆**（已補策略至 [model_design.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/model_design.md)）<br>2. 孤兒產品 `P9xxxx`：**120 筆訂單 / 118 代碼** → ✅ 採 Kimball Inferred Member 不掉單 (`DQ-07`) |

#### B. 會員每日快照（`members.csv`）

| 檢核項目 | 目前狀態 | 實測結果與現況說明 |
|---|---|---|
| 同日重複萃取（完全重複 vs 衝突） | ✅ 已實作＋入報告 | 完全重複 **0 筆**；`2026-04-30` 同日等級衝突 **30 人（60 列、429 單 / 1.18 億）** → 待業務確認 (`DQ-11`) |
| 空值覆蓋陷阱 (`真實值 → N/A`／`1900-01-01`) | ✅ 已實作＋入報告 | 縣市退化 **2 人** (`M004313`/`M007687`) 沿用前值保護 (`DQ-13`)；生日 `1900-01-01` 覆蓋真實生日已以 Type 1 跨快照回補 **17 人** (`DQ-12`) |
| 無變動快照膨脹 | ✅ 已實作＋入報告 | 透過 `attr_hash` 壓縮 **201 / 9,000 列（2.23%）**，且以 `[SCD2-03]` SQL 斷言保證 0 膨脹 (`DQ-14`) |
| 異常屬性值（未來生日、不合理年齡等） | ✅ 已掃描＋入報告 | `1900-01-01` 共 **80 列** (`DQ-12`)；其餘生日皆 `1960~2003`（22~66 歲）、`register < birth` **0 筆**、異常中文名 **0 筆**（無 email／電話欄） |

#### C. 產品主檔（`products.csv`）與每日匯率（`fx_rates.csv`）

| 檢核項目 | 目前狀態 | 實測結果與現況說明 |
|---|---|---|
| `products.csv`（重複、定價≤0、拼字亂碼） | ⚠️ 已掃描為 0，報告未明列 | `product_id` 重複 **0**、`base_price_twd <= 0` **0**（3,000~199,000）、`trip_days <= 0` 或與品名天數不符 **0**、國家／城市對應與字元 **0 異常**；僅 `is_active = 'N'` 18 筆於 7 月仍有 731 筆新單（已入報告 `DQ-16`） |
| `fx_rates.csv` 假日／週末缺口 | ⚠️ 已掃描為 0，報告未明列 | `2026-04-28 ~ 2026-07-03` 連續 67 天（含週末）**0 缺口**；但缺 `07-04 ~ 07-06`（若誤用 `updated_date` 會漏 1,859 列） |
| `fx_rates.csv` **本幣 (`TWD`) 缺漏** | 🔥 程式已補，報告未獨立列出 | `fx_rates.csv` 僅含 `USD`/`JPY`、**無 `TWD = 1.0`**；若未特處理會使 **74,683 筆台幣單（203.69 億 TWD，佔 66.75% GMV）** Join 成 NULL！（`dims.py` 已自動補齊） |
| `fx_rates.csv` **匯率換算時點（待業務確認＋量化）** | 🔥 **高分缺口，建議立即補上！** | 剛剛已為您實測出精確量化差異（37,287 筆外幣單中 30,993 筆下單日≠更新日）：<br>• **下單日 vs 狀態更新日（07-04~06 forward-fill）**：淨差 **`-5,977,248.42 TWD`**（`-0.020%`）、逐筆絕對匯差 **`28,886,037.36 TWD`**（需 forward-fill 1,850 筆）<br>• **下單日 vs 出發日（未來出發日以 07-03 估算）**：淨差 **`-63,731,110.99 TWD`**（`-0.209%`）、逐筆絕對匯差 **`154,950,284.33 TWD`**（29,377 筆尚未出發無當日匯率） |
| `fx_rates.csv` 匯率數值異常（倒數／10x） | ⚠️ 已掃描為 0，報告未明列 | USD `30.349~31.543`、JPY `0.20206~0.20856`，日跳動皆 `< 5%`，**0 筆異常** |

#### D. 「待業務確認」4 欄結構檢查

- 我們現有的 5 項待業務確認（`DQ-08`, `DQ-09`, `DQ-10`, `DQ-11`, `DQ-15`）皆已具備「問題＋SQL」「問誰與問什麼」「量化對照表」「暫採假設」，但可進一步統一補齊每一項的 **「未來業務確認後只需修改哪一處設定／程式碼（如 `config.py::PipelinePolicy`）」**。

---

### 二、建議立即補強的 3 個高分加值點

如果把以下 3 點補進 [data_quality_report.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/data_quality_report.md) 與 [dq_checks.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/dq_checks.sql)，您的 Part A-3 檢核報告就幾乎是無死角滿分水準：

1. **補入第 6 項「待業務確認」：`[DQ-18]` 匯率換算基準日（下單日 vs 狀態更新日 vs 出發日）**，附上完整 4 欄式分析、可執行 SQL 與上述精確匯差金額（-598 萬／-6,373 萬 TWD）。
2. **獨立補充 `[DQ-17b]` `fx_rates.csv` 本幣 `TWD = 1.0` 缺漏**（74,683 筆 / 203.69 億 TWD 風險），並於 `DQ-05` 補註 `day2` 60 筆遲到 6 月單同時具備「孤兒更新（首見即 `paid`、無初始 `created`）」特徵，同時統一強化全部 6 項待業務確認的「確認後一處切換路徑」。
3. **新增「已掃描確認為 0 筆異常清單（Verified Clean Checks）」**，讓閱卷官一眼看到您對訂單、會員、產品主檔、匯率表（含週末缺口與倒數／10x 檢查）皆已全面排查、並非漏看。

需要我現在直接補齊這 3 項、更新 `dq_checks.sql` 重跑驗證並 `git commit & push` 嗎？

## Turn 7 — User (2026-12-29T05:31:53Z)

ok

> **Tool activity**: `edit_file`(dq_checks.sql), `run_command`(Execute all 20 SQL DQ checks and 5 SCD2 invariants)

### Assistant (2026-12-29T05:31:53Z)

收到！先將 `[DQ-18]`（匯率換算基準日量化比較）、`[DQ-19]`（`fx_rates.csv` 缺漏本幣 `TWD`）與 `[DQ-20]`（已掃描零異常負面證據檢查）加入 [dq_checks.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/dq_checks.sql) 並實際執行驗證，再同步更新報告與推送至 Git。

### Assistant (2026-12-29T05:32:39Z)

已將 `[DQ-18]`～`[DQ-20]` 加入 `dq_checks.sql`，正等待 20 項 SQL 品質查詢與 5 條 SCD2 不變量執行完畢。

> **Tool activity**: `edit_file`(data_quality_report.md), `edit_file`(README.md), `edit_file`(walkthrough.md), `edit_file`(walkthrough.md)

### Assistant (2026-12-29T05:33:54Z)

20 項 SQL 品質查詢與 5 條 SCD2 不變量全部驗證通過（`[DQ-20]` 全部 9 項負面證據均為 0 違規）。接下來將上述 3 項高分補強更新至 `data_quality_report.md`、`README.md` 與 `walkthrough.md`。

> **Tool activity**: `read_file`(data_quality_report.md), `read_file`(data_quality_report.md), `edit_file`(data_quality_report.md), `run_command`(Stage Part A DQ report updates)

### Assistant (2026-12-29T05:35:28Z)

已完成報告與文件補強（編號與數據全數核對一致）。接下來將本次補強 `git commit & push` 至遠端。

> **Tool activity**: `run_command`(Stage Part A DQ report updates), `run_command`(Commit Part A DQ report polish), `run_command`(Commit Part A DQ report polish), `run_command`(Push DQ report polish to origin main), `run_command`(Push DQ report polish to origin main)

### Assistant (2026-12-29T05:38:25Z)

已完成本機 `git commit`（`8bc768b`），正在推送至 `origin/main`，稍候立即確認推送結果。

### Assistant (2026-12-29T05:38:41Z)

已全部補齊、驗證並推送至 `origin/main`（commit `8bc768b`）：

- **新增可執行 SQL 檢核**：[dq_checks.sql](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/dq_checks.sql)（擴充至 20 項，最新結果存於 [dq_checks_results.json](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/dq_checks_results.json)）
  - `[DQ-18]` 匯率換算基準日敏感度（下單日 vs 更新日 `-597.72 萬`／絕對匯差 `2,888.60 萬` vs 出發日 `-6,373.11 萬`／絕對匯差 `1.55 億`）
  - `[DQ-19]` `fx_rates.csv` 缺漏本幣 `TWD = 1.0`（保護 74,683 筆／203.69 億 TWD、佔有效 GMV 66.75%）
  - `[DQ-20]` 9 項負面證據（完全重複、同時間衝突、0 元金額、邏輯倒置、孤兒會員、產品主檔、匯率週末缺口與倒數異常）全數實測為 `0`
- **更新交付報告與說明**：
  - [data_quality_report.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/data_quality_report.md)：補入第 6 項「待業務確認」（匯率基準日）、`TWD` 缺漏、`day2` 60 筆遲到單兼孤兒更新特徵、全部 6 項「確認後單點切換位置」，以及第四節「已掃描確認為 0 筆異常清單」。
  - 同步更新 [README.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/README.md) 與 [walkthrough.md](file:///C:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/walkthrough.md)。

Part A 目前已相當完整且無死角！接下來準備好處理 **Part B**、**Part C** 或進階模組時再告訴我。
