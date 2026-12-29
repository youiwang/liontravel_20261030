# 雄獅資訊｜資料工程師 Take-Home 評量交付總覽

本儲存庫包含 **Part A（旅遊訂單資料倉建置）**、**Part B（AI 產出程式碼審查與驗證測試）**、**Part C（Microsoft Fabric 平台架構設計）**、**進階模組 E（AI 問數自動評分守門）**，以及**一頁式 AI 協作報告**。

所有交付物皆獨立置於各專責目錄中，原始考題資料包 [`candidate_package/`](candidate_package/) 全數維持**唯讀、零修改**。

---

## 1. 專案結構與交付地圖

```text
liontravel_20261030/
├── README.md                          # 本總覽文件（繳交清單、各題索引與一鍵驗證指令）
├── AI_COLLABORATION_REPORT.md         # 一頁式 AI 協作報告（任務拆解、糾錯實例與不採納決策）
├── ai_collaboration_logs/             # 完整 AI 協作紀錄（Part A～C、模組 E 與兩組盲審 Subagent 之 .md 與 raw/*.jsonl）
├── part_a/                            # Part A｜旅遊訂單星型數倉、增量冪等 ETL 與 20 項 DQ 報告
│   ├── README.md                      #   快速重現與 4 項 SHA-256 冪等重跑證明
│   ├── docs/                          #   model_design.md / data_quality_report.md / walkthrough.md
│   ├── sql/                           #   ddl.sql / dq_checks.sql / scd2_invariants.sql
│   ├── src/                           #   Python + SQLite 增量冪等管線
│   ├── tests/test_pipeline.py         #   unittest 單元與整合測試
│   └── output/                        #   idempotency_proof.json / scd2_invariants_results.json / dq_checks_results.json
├── part_b/                            # Part B｜buggy_pipeline.py 審查報告與 5 條 PySpark/Delta 測試
│   ├── README.md                      #   Docker / WSL 測試指令與 7 組單一瑕疵變體實測矩陣
│   ├── docs/code_review_report.md     #   10 項 P0/P1 缺陷量化報告、4 項延伸缺口與 2 項實測排雷
│   └── tests/test_buggy_pipeline.py   #   5 條核心 pytest（覆蓋 7 項缺陷，對原版 5F、修正版 5P）
├── part_c/                            # Part C｜Microsoft Fabric 訂單域資料平台架構設計
│   └── architecture_design.md         #   Mermaid 架構圖、三大取捨論證、Text-to-SQL 配套與 AI 協作標注
├── module_e/                          # 進階模組 E｜AI 問數雙層自動評分守門與認證語意層
│   ├── README.md                      #   模組選擇說明（4 句）、快速重現指令與 12 題判決速查
│   ├── docs/                          #   evaluation_report.md / judge_rubric.md / semantic_layer_recommendations.md
│   ├── prompts/                       #   版控 Judge System Prompt 與 User Prompt 模板
│   ├── semantic/                      #   可執行認證視圖 vw_ai_order_metrics.sql / metrics_catalog.yaml / value_synonyms.yaml
│   ├── src/                           #   規則層（R1~R3）＋ LLM-as-a-Judge 層（replay/openai/anthropic/prompt-export）
│   ├── tests/test_gate.py             #   12 項 unittest（含語意視圖零 Fan-out 與端對端重現測試）
│   └── output/                        #   evaluation_results.json / llm_judge_trace.json / manual_judge_prompts/
└── candidate_package/                 # 原始考題資料包（唯讀未改動）
```

---

## 2. 各題核心成果摘要

| 考題區塊 | 核心交付物 | 關鍵量化與驗證結果 |
|---|---|---|
| **Part A**<br/>旅遊訂單資料倉建置 | [README](part_a/README.md) · [模型設計](part_a/docs/model_design.md) · [品質報告](part_a/docs/data_quality_report.md) · [DDL](part_a/sql/ddl.sql) | • 星型模型：`fact_order`（`111,970` 筆）＋ `fact_order_quarantine`（`90` 筆）＝ `112,060` 筆唯一訂單零漏單，`PRAGMA foreign_key_check = 0`。<br/>• `dim_member` 採左閉右開 SCD2 `[from, to)`、確定性雜湊 SK 與 `attr_hash`，5 條 SQL 不變量全數 0 違規。<br/>• 盤點 20 項品質檢核（含 6 項「待業務確認」量化與 9 項零異常負面證據）；4 項冪等重跑全表 SHA-256 100% 一致。 |
| **Part B**<br/>AI 程式碼審查與測試 | [README](part_b/README.md) · [審查報告](part_b/docs/code_review_report.md) · [驗證測試](part_b/tests/test_buggy_pipeline.py) | • 結論：**⛔ 拒絕部署**；盤點 **6 項 P0 ＋ 4 項 P1** 缺陷（附 Part A 真實資料金額量化），並於 Spark 4.1 實測排除 2 項非缺陷避免誤判。<br/>• 5 條 pytest 覆蓋 7 項核心缺陷：對 `buggy_pipeline.py` 精準 **5 FAILED**、對兩版修正實作 **5 PASSED（0 誤殺）**、對 7 組單一瑕疵變體均精準 **4P / 1F**。 |
| **Part C**<br/>Fabric 平台架構設計 | [架構設計文件](part_c/architecture_design.md) | • 以 Microsoft Fabric（OneLake / Lakehouse / Warehouse / Eventstream / Direct Lake / Purview / Entra ID OBO）支撐每日 BI、分鐘級即時看板與 Text-to-SQL。<br/>• 詳述三大取捨：BI Direct Lake 實體表 vs AI 認證視圖分流（避開 Fallback）、`Trigger.availableNow` 微批次 vs Eventhouse 演進門檻、雙層語意分工＋Git 指標契約 CI 對帳。 |
| **進階模組 E**<br/>AI 問數評分守門 | [README](module_e/README.md) · [判定報告](module_e/docs/evaluation_report.md) · [Rubric](module_e/docs/judge_rubric.md) · [語意層建議](module_e/docs/semantic_layer_recommendations.md) | • 建置規則層（R1 安全 / R2 可執行性 / R3 有序與無序結果比對）＋ 隔離盲審 LLM-as-a-Judge 雙層守門。<br/>• 12 題精準判定 **6 PASS**（`A01, A03, A06, A08, A09, A11`）／ **6 FAIL**（`A02, A04, A05, A07, A10, A12`），規則層抓 2/6、LLM 層補抓 4/6 靜默語意錯題。<br/>• 實作並測試 [`vw_ai_order_metrics.sql`](module_e/semantic/vw_ai_order_metrics.sql) 證明從語意層源頭消滅 E1～E6 錯誤（`12/12 unittest PASS`）。 |
| **AI 協作文件** | [一頁式 AI 協作報告](AI_COLLABORATION_REPORT.md) | • 涵蓋跨 Part A～C 與模組 E 的任務拆解、Prompt 範例、真實糾錯案例，以及刻意不採納 AI 建議的工程判斷。 |

---

## 3. 一鍵快速重現指令（於專案根目錄執行）

本地環境僅需 **Python 3.10+、`pandas`、`PyYAML`**（Part B 另需 Docker 或 Java 17 + PySpark 4.1 + Delta 4.3）：

```powershell
# 1. Part A：自動化測試 ＋ 從零重建數倉、驗證 4 項冪等重跑、5 條 SCD2 不變量與 20 項 DQ SQL
python -m unittest discover -s part_a/tests -v
python -m part_a.src.pipeline --fresh --run-all --verify-idempotency --verify-scd2 --verify-dq

# 2. Part B：以官方 Dockerfile 執行 5 條驗證測試（預期對 buggy_pipeline.py 呈現 5 FAILED）
docker build -t lion-partb candidate_package/part_b
docker run --rm -v "${PWD}:/repo" -w /repo -e PYTHONPATH=/repo/candidate_package/part_b lion-partb pytest -p conftest -p no:cacheprovider part_b/tests/test_buggy_pipeline.py -v

# 3. 進階模組 E：執行 12 項自動化測試（含認證語意視圖驗證）＋ 一鍵離線重現雙層守門判定
python -m unittest discover -s module_e/tests -v
python -m module_e.src.cli --judge-mode replay
```

---

## 4. 最終繳交清單核對（Submission Checklist）

對照考題卷第 7 頁繳交要求逐項核對：

- [x] **Part A 程式碼 + 模型設計說明 + 資料品質檢核報告 + 說明文件（含冪等重跑證明）** → [`part_a/`](part_a/)
- [x] **Part B 審查報告 ＋ `part_b/tests/` 驗證測試** → [`part_b/`](part_b/)
- [x] **Part C 設計文件（含架構圖）** → [`part_c/architecture_design.md`](part_c/architecture_design.md)
- [x] **進階模組（三選一：模組 E）繳交物 ＋ 模組選擇說明（3～5 句）** → [`module_e/`](module_e/)（選擇說明見 [`module_e/README.md`](module_e/README.md) 與 [`evaluation_report.md`](module_e/docs/evaluation_report.md)）
- [x] **AI 協作報告（一頁）** → [`AI_COLLABORATION_REPORT.md`](AI_COLLABORATION_REPORT.md)
- [x] **AI 協作紀錄（完整對話匯出 / session log，含 Part A～C 與模組 E）** → [`ai_collaboration_logs/`](ai_collaboration_logs/)（含全部 5 段主對話＋2 組模組 E 隔離盲審 Subagent 之易讀 `.md` 與原始 `raw/*.jsonl`，已通過敏感金鑰零外洩掃描）
