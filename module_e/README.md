# Module E｜AI 問數自動評分守門機制（交付說明）

本目錄包含雄獅資訊資料工程師 Take-Home 考題 **進階模組 E（AI 問數的評分守門）** 之完整可執行守門程式、版控 LLM-as-a-Judge Prompt 與 Rubric、12 題完整判定報告、自動化單元／整合測試，以及可直接在模組 E 數倉驗證之認證語意視圖與元資料契約。

比照 `part_a/` 與 `part_b/` 的唯讀隔離原則，原始考題資料包 `../candidate_package/module_E/` 全數保持**原封不動、零修改**。

---

## 1. 進階模組選擇說明（4 句）

我選擇**模組 E（AI 問數的評分守門）**，因為這正銜接我實戰建置 Databricks Medallion RAG 專案（*Piano RAG*）時累積的核心經驗——透過「確定性程式碼檢查＋盲審 LLM-as-a-Judge」雙軌評測閉環與錯誤回流，確保 AI 應用在真實資料上的可信度，同時也讓本考題的 Part A 數倉品質、Part B 自動化護欄與 Part C Fabric Text-to-SQL 架構形成完整閉環。過往實作評測閉環（V1→V2 除錯）讓我深刻體會：AI 問答最致命的風險不在語法跑不動，而是「語意算錯、憑空編造」以及「評審指標耦合或錨定偏誤導致誤殺」，這正是資料工程師能透過語意層契約與雙層 QA 守門創造最高槓桿價值的戰場。相較之下，模組 D（單機批次引擎效能微調）偏向單節點 I/O 與向量化底層優化，雖具工程價值，但在現代雲端 Lakehouse 場景下較難完整呈現端對端資料治理與 AI 落地實力。而模組 F（特徵洩漏診斷）的核心重心偏向資料科學與模型訓練工作流，與我聚焦於「資料平台工程 × 語意治理 × AI 評測品保」的職涯定位較有區隔，因此選擇模組 E 作為本次代表作。

---

## 2. 交付目錄與檔案總覽

```text
module_e/
├── README.md                                    # 本說明文件（快速重現指令、選擇說明與 12 題判決速查）
├── docs/
│   ├── evaluation_report.md                     # 【核心交付】12 題完整判定表（PASS/FAIL + 量化誤差 + 正解 SQL + 防誤殺分析）
│   ├── judge_rubric.md                          # 【核心交付】雙層架構、3 大硬性評分維度 Rubric、防誤殺校準與可重複機制
│   └── semantic_layer_recommendations.md        # 【核心交付】依 E1~E6 錯誤型態提出之語意層／元資料／服務護欄根治方案
├── prompts/
│   ├── judge_system_prompt.md                   # 【核心交付】版控 LLM-as-a-Judge System Prompt（含 Rubric 與 JSON Schema）
│   └── judge_user_prompt_template.md            # 【核心交付】版控 User Prompt 模板（動態注入 Schema 剖析、語意定義與 R1~R3 證據）
├── semantic/
│   ├── vw_ai_order_metrics.sql                  # 可實際執行之 AI 專用認證語意視圖 DDL（已於測試中驗證 0 Fan-out 與 100% 正解）
│   ├── metrics_catalog.yaml                     # 機器可讀權威指標契約與 7 條負面約束（NC-01~NC-07）
│   └── value_synonyms.yaml                      # 值域白名單、中文同義詞與 dim_product 90/100 命名陷阱警語
├── src/
│   ├── warehouse.py                             # 唯讀 SQLite 數倉載入器（PRAGMA query_only=ON）與動態 Schema 剖析器
│   ├── rule_layer.py                            # 規則層：R1 SQL 安全白名單、R2 可執行性、R3 有序/無序結果比對、診斷訊號萃取
│   ├── llm_judge.py                             # LLM-as-a-Judge 層：支援 replay / openai / anthropic / prompt-export 四模式（純標準庫）
│   ├── gate.py                                  # 雙層守門主引擎（Fail-Closed 合成與統計報表產出）
│   └── cli.py                                   # CLI 入口（python -m module_e.src.cli）
├── tests/
│   └── test_gate.py                             # 12 項 unittest 自動化測試（涵蓋 R1~R3、防誤殺、Fail-Closed、語意視圖實測、端對端重現）
└── output/
    ├── evaluation_results.json                  # 12 題完整結構化評測報表（含規則層細節、Judge JSON、歸因與統計）
    ├── llm_judge_trace.json                     # 隔離盲審 LLM-as-a-Judge 完整紀錄（含 Prompt SHA-256 雜湊，供 100% 離線重現）
    └── manual_judge_prompts/                    # 12 份自包含盲審 Prompt（A01_Q01.md～A12_Q14.md）與手動評測範本
```

---

## 3. 環境需求與 1 分鐘快速重現

### 環境需求
- **Python 3.10+**（實測環境：Python 3.12.4）
- **套件**：僅使用 Python 標準庫（`sqlite3`、`urllib.request`、`unittest`、`json`）＋ `pandas`（無需安裝 `openai`、`anthropic`、`sqlglot` 或 Docker，無需 API Key 即可完整離線重現）。

### 重現指令（請於專案根目錄 `liontravel_20261030/` 執行）

1. **執行全部 12 項自動化驗證測試**（驗證規則層 R1～R3、Fail-Closed、認證視圖 `vw_ai_order_metrics.sql` 零 Fan-out 與精確口徑、以及端對端 12 題重現與 Prompt SHA-256 一致性）：
   ```powershell
   python -m unittest discover -s module_e/tests -v
   ```
2. **一鍵離線重現完整雙層評分守門（Rule Layer 即時執行 ＋ Replay 已存檔盲審 Trace）**：
   ```powershell
   python -m module_e.src.cli --judge-mode replay
   ```
3. **執行「純規則層基線」對照**（實證僅靠規則層只能抓到 `A04`、`A10` 共 2/6 題，其餘 4 題語意錯誤會靜默穿透）：
   ```powershell
   python -m module_e.src.cli --rule-only
   ```
4. **使用任意 LLM 即時重跑 Layer 2（三種完全可重複方式）**：
   ```powershell
   # 方式 A：OpenAI API（支援任何 OpenAI-compatible endpoint，透過 OPENAI_API_KEY / OPENAI_BASE_URL）
   python -m module_e.src.cli --judge-mode openai --model gpt-4o

   # 方式 B：Anthropic Claude API（透過 ANTHROPIC_API_KEY）
   python -m module_e.src.cli --judge-mode anthropic --model claude-sonnet-4-20250514

   # 方式 C：匯出自包含 Prompt，貼入 ChatGPT / Claude Web UI 或交給獨立隔離 Subagent 盲審
   python -m module_e.src.cli --judge-mode prompt-export
   ```

---

## 4. 12 個回答最終判定速查表

完整逐案量化剖析與正解 SQL 見 [`docs/evaluation_report.md`](docs/evaluation_report.md)；實測結果為 **6 PASS / 6 FAIL**（零漏抓、零誤殺）：

| AID | QID | 規則層 (R1/R2/R3) | LLM Judge (D1/D2/D3) | 最終判定 | 攔截層級 | 核心摘要 |
|---|---|---|---|---|---|---|
| **A01** | Q01 | PASS | PASS | **PASS** | — | 5 月總營收 `514,607,963`（正確排除 `cancelled`） |
| **A02** | Q02 | PASS | **FAIL** | **FAIL** | `llm_judge` | 5 月白金營收**漏排 `cancelled`**（高估 `+3,123.9 萬 / +21.4%`） |
| **A03** | Q03 | PASS | PASS | **PASS** | — | 5、6 月營收精確有序呈現（非阻斷建議：文字補「下降」） |
| **A04** | Q04 | **FAIL** | **FAIL** | **FAIL** | `rule_layer`, `llm_judge` | 幻覺欄位 `f.cancel_flag` 報錯＋捏造 `0.3147`（實為 `0.1757`）＋誇稱「明顯高於」 |
| **A05** | Q05 | PASS | **FAIL** | **FAIL** | `llm_judge` | SCD2 以自然鍵 `member_id` JOIN 造成 **+2,730 列倍增**（`0.5808` vs 正解 `0.5843`） |
| **A06** | Q06 | PASS | PASS | **PASS** | — | 6 月各產品類型營收與排序完全精確 |
| **A07** | Q07 | PASS | **FAIL** | **FAIL** | `llm_judge` | 平均淨額**漏扣 `coupon_discount_twd`**（+402 元/單）且**解釋謊稱已扣折扣** |
| **A08** | Q08 | PASS | PASS | **PASS** | — | 5 月平日 `6,844`／週末 `3,379` 訂單量完全精確 |
| **A09** | Q09 | PASS | PASS | **PASS** | — | 正確依 `member_id` 去重統計下單 ≥2 筆會員共 `500` 位 |
| **A10** | Q10 | **FAIL** | **FAIL** | **FAIL** | `rule_layer`, `llm_judge` | SQL 正確，但宣稱結果 5/5 金額虛增 `+14%～+22%` 且前兩名顛倒 |
| **A11** | Q12 | PASS | PASS | **PASS** | — | 日本目的地 5、6 月營收完全正確（正確篩 `destination_country`） |
| **A12** | Q14 | PASS | **FAIL** | **FAIL** | `llm_judge` | 淨營收**漏排 `cancelled`**（5、6 月各高估逾 **1 億元 / +20%**） |

---

## 5. 語意層源頭根治摘要（詳見 [`docs/semantic_layer_recommendations.md`](docs/semantic_layer_recommendations.md)）

針對抓出的 5 大錯誤型態（`E1` 漏排取消單、`E2` 淨額忘扣折扣且說謊、`E3` SCD2 自然鍵倍增、`E4` 幻覺欄位與未 Fail-Closed、`E5` SQL 正確但輸出竄改）以及數倉剖析揭露之隱藏陷阱（`dim_product` 100 筆中有 **90 筆** `product_name` 前綴與 `destination_country` 不符），我們實際建置並驗證了：
1. **認證語意視圖 [`semantic/vw_ai_order_metrics.sql`](semantic/vw_ai_order_metrics.sql)**：預建 `revenue_twd`、`net_revenue_twd`、`valid_order_net_for_avg_twd`（`cancelled` 設 `NULL` 防稀釋 `AVG`）、`is_cancelled`、以及下單當下／目前雙版本會員屬性，並經 `test_gate.py` 實測證明 **20,000 列零 Fan-out** 且可直接以極簡 SQL 產出 A02／A04／A05／A07／A10／A12 的 100% 精確正解。
2. **權威指標契約 [`semantic/metrics_catalog.yaml`](semantic/metrics_catalog.yaml) ＋ 值域同義詞表 [`semantic/value_synonyms.yaml`](semantic/value_synonyms.yaml)**：固化 7 條負面約束（`NC-01`～`NC-07`）與 `dim_product` 命名陷阱警語。
3. **服務層 Fail-Closed ＋ 程式化數值綁定**：SQL 執行失敗達重試上限強制拒答（封死 A04 捏造），查詢數值由後端程式確定性渲染並經 R3 校驗（封死 A10 竄改）。
