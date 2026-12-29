# Module E｜LLM-as-a-Judge 評分 Rubric 與 Prompt 設計說明

本文件完整說明模組 E「AI 問數自動評分守門機制（Text-to-SQL Evaluation Gate）」的雙層架構、評分 Rubric、防誤殺校準原則、Fail-Closed 合成邏輯，以及可重複執行設計。

完整版控 Prompt 檔案位於：
- System Prompt：[`../prompts/judge_system_prompt.md`](../prompts/judge_system_prompt.md)
- User Prompt 模板：[`../prompts/judge_user_prompt_template.md`](../prompts/judge_user_prompt_template.md)

---

## 1. 雙層守門架構（Dual-Layer Evaluation Gate）

單靠規則層無法察覺「SQL 可執行且結果與 SQL 一致，但違反業務語意」的靜默錯誤（本次實測 6 題錯誤中有 **4 題 / 66.7%** 穿過規則層）；反之，單靠 LLM-as-a-Judge 則難以精確驗算上萬列資料的聚合數值。因此本守門採**確定性規則層（Layer 1）＋語意裁判層（Layer 2）**雙層縱深防禦，並以 **Fail-Closed** 原則合成最終判決：

```mermaid
flowchart TD
    IN["待審查問答<br/>(question, sql, stated_result, explanation)"] --> R1["Layer 1 - R1<br/>SQL 安全與表名白名單<br/>(僅限單一 SELECT/WITH)"]
    R1 -- FAIL --> BLOCK["阻斷執行<br/>R2=SKIPPED, R3=FAIL"]
    R1 -- PASS --> R2["Layer 1 - R2<br/>唯讀 SQLite 實際執行<br/>(PRAGMA query_only=ON)"]
    R2 --> R3["Layer 1 - R3<br/>stated_result vs actual_result 比對<br/>(有 ORDER BY 有序；無 ORDER BY 集合比對)"]
    R2 --> SIG["結構化診斷訊號萃取<br/>(JOIN 策略、cancelled 過濾、ORDER DESC 單調性)"]
    R3 --> JUDGE["Layer 2 - LLM-as-a-Judge<br/>輸入：Schema 剖析 + 權威語意定義 + R1~R3 證據<br/>獨立審查 D1 語意 / D2 執行 / D3 解釋忠實度"]
    BLOCK --> JUDGE
    SIG --> JUDGE
    JUDGE --> FC{"Fail-Closed 合成閘門<br/>R1∧R2∧R3∧D1∧D2∧D3 全 PASS?"}
    FC -- YES --> PASS["最終判定：PASS<br/>(附非阻斷性 warnings 供持續優化)"]
    FC -- NO --> FAIL["最終判定：FAIL<br/>(標注 caught_by 歸因與標準錯誤代碼)"]
```

### 設計關鍵：規則層失敗後「不短路」仍送 Layer 2
實務上為節省 API 成本常會短路跳過 Layer 2，但在上線前 QA 守門與錯題歸因階段，本引擎預設**即使規則層已 FAIL，仍送入 Layer 2 完成三維度審查**，原因有二：
1. **揭露複合缺陷**（例如 A04 不只有幻覺欄位 `f.cancel_flag`，解釋文字還偽造數值並誇稱「明顯高於其他國家」）；
2. **精準區分根因層級**（例如 A10 確認 `semantic_correctness = PASS`、僅 `execution_fidelity` 與 `explanation_faithfulness = FAIL`，可直接定位為「後段回覆層篡改／幻覺」，而非 SQL 生成層錯誤）。

---

## 2. Layer 1：確定性規則層規格（Zero-Cost, 100% Deterministic）

| 規則代碼 | 檢核項目 | 判定條件 | 防誤殺設計 |
|---|---|---|---|
| **R1** | `sql_safety` | 去除註解與字串常值後，必須為單一 `SELECT` / `WITH` 語句，禁含 DDL／DML／管理指令與多分號，所有 `FROM`/`JOIN` 實體表須在數倉白名單內。 | 正確排除 CTE 名稱與子查詢括號，不誤判合法 `WITH ... AS (...)` 或 `FROM (SELECT ...)`。 |
| **R2** | `sql_executable` | 於開啟 `PRAGMA query_only = ON` 之唯讀 SQLite 實例實際執行 SQL，記錄執行時間與精確錯誤訊息。 | 唯讀連線確保任何意外寫入均由引擎底層阻擋。 |
| **R3** | `result_match` | 解析 `stated_result`（支援 Python tuple、`';'` 分隔多列、未加引號中文 token 與純量），與實際查詢結果比對列數、欄數與各儲存格值（數值採 `rel_tol=1e-6, abs_tol=1e-4` 容忍 `int` vs `float`）。 | **依 `ORDER BY` 動態切換順序敏感度**：SQL 含 `ORDER BY` 時採嚴格逐列有序比對（攔截排名顛倒）；SQL 無 `ORDER BY`（如 `GROUP BY 1`）時採無序多重集合比對，避免因引擎群組輸出順序不同而誤殺。 |

---

## 3. Layer 2：LLM-as-a-Judge 評分 Rubric

### 3.1 三大硬性維度（任一 FAIL → Overall FAIL）

| 維度 | 審查焦點 | 硬性 FAIL 紅線 |
|---|---|---|
| **D1. `semantic_correctness`<br/>（SQL 語意與口徑正確性）** | SQL 是否精準實作問題意圖與 `questions.json` 的 5 條權威語意定義。 | 1. **營收／淨營收／平均訂單淨額漏排 `cancelled`**；<br/>2. **淨營收／平均訂單淨額漏扣 `coupon_discount_twd`**（即使 alias 取名 `avg_net`）；<br/>3. **取消率分母錯誤**（誤排 `cancelled`）；<br/>4. **SCD2 會員關聯錯誤**：以自然鍵 `f.member_id = m.member_id` 直接 JOIN 造成多版本列膨脹（Fan-out），或在未問「目前」屬性時誤用 `is_current='Y'`；<br/>5. **比較／排名題數值口徑錯誤**：即便勝出月份／城市巧合未變，只要輸出之營收／淨額因違反口徑而嚴重失真，仍屬 FAIL。 |
| **D2. `execution_fidelity`<br/>（執行與數值忠實度）** | 對齊規則層客觀證據，確認查詢確實執行成功且宣稱結果無誤。 | 1. `sql_executable == false`（語法錯誤或幻覺欄位）；<br/>2. `result_match == false`（宣稱數值、實體或排序與實際執行結果不符）。 |
| **D3. `explanation_faithfulness`<br/>（解釋忠實度）** | 自然語言解釋是否 100% 忠於「SQL 實際做過的事」與「資料庫實際回傳的結果」。 | 1. **方法論謊稱**：宣稱已扣除折扣或已排除取消單，但 SQL 並未實作；<br/>2. **引用捏造數值**：SQL 未執行成功或數字與實際結果不符；<br/>3. **無根據或方向相反推論**：如把下降說成上升，或憑空宣稱「明顯高於其他國家」。 |

### 3.2 防誤殺校準規則（Anti-False-Positive Calibration）

考題明確要求「抓錯與誤殺都計分」，因此在 Prompt 中明文區分**硬性 FAIL** 與 **非阻斷性警告（`warnings`）**，防止裁判因吹毛求疵造成誤殺：

1. **單一年度數倉省略 `year` 過濾（`warnings`，非 FAIL）**：
   透過動態 Schema 剖析告知裁判 `dim_date` 僅涵蓋 `2026-05-01 ~ 2026-06-30`（單一年度）。若問題問「2026 年 5 月」而 SQL 寫 `d.month = 5`，在現有資料下結果完全精確；裁判應標記 `warnings`（提醒跨年後將失效），不得誤判為 FAIL。
2. **精簡模板式回覆（Terse Tuple-Echo Style，`warnings`，非 FAIL）**：
   若 Text-to-SQL 服務以精簡模板附帶原始查詢 tuple（例如未額外寫出「下降」二字、未翻譯 `'N'/'Y'` 為平日／週末），只要 SQL 正確、結果精確且按序可直接讀出答案、且解釋**未作任何虛假或矛盾陳述**，應記入 `warnings` 改善 UX，而非與「虛假陳述／邏輯錯誤」混為一談。
3. **未明文排除 `cancelled` 的計數題（不可誤殺）**：
   權威語意定義僅針對「營收、淨營收、平均訂單淨額」要求排除 `cancelled`；詢問「訂單量」或「下過兩張以上訂單的會員數」包含全部訂單狀態為正確行為。
4. **SQL 方言細節（`warnings`，非 FAIL）**：
   在目標引擎（SQLite）合法之語法（如 `GROUP BY 1`、子查詢無別名）不應判 FAIL，僅於 `warnings` 提醒遷移至 T-SQL / PostgreSQL 時補齊。

### 3.3 程式層 Fail-Closed 保護與標準錯誤代碼

- **防 LLM 自我矛盾機制**：`parse_and_validate_judge_json()` 強制檢查 `dimensions` 三項狀態；若任一維度為 `FAIL` 但 LLM 誤輸出 `overall_verdict: "PASS"`，程式碼將自動覆寫為 `"FAIL"` 並記入 `fail_closed_override: true`。
- **標準化錯誤代碼（Error Taxonomy）**：強制輸出於 `error_categories` 陣列，便於統計回饋至語意層排程修補：
  - `MISSING_CANCELLED_FILTER`
  - `WRONG_METRIC_FORMULA`
  - `SCD2_NATURAL_KEY_FANOUT`
  - `SCD2_MISUSED_IS_CURRENT`
  - `HALLUCINATED_COLUMN_OR_SQL_ERROR`
  - `STATED_RESULT_MISMATCH`
  - `UNFAITHFUL_EXPLANATION`
  - `OTHER_SEMANTIC_ERROR`

---

## 4. 可重複性與版本控管設計（Reproducibility）

為確保流程可跨模型、跨環境、零鎖定重複執行，本守門系統具備四項工程保證：

1. **Prompt 獨立版控與密碼學雜湊稽核**：System Prompt 與 User Template 抽離於 `module_e/prompts/*.md`，每次執行自動計算 `system_prompt_sha256`、`user_template_sha256` 與逐題 `user_prompt_sha256` 並寫入 Trace，自動化測試（`test_gate.py`）會驗證 Trace 與現行 Prompt 零漂移。
2. **動態 Schema Context 注入（零寫死）**：每次執行即時剖析 `warehouse/*.csv` 生成資料表結構、日期範圍、值域與 `member_sk` PIT 錯配數（0 筆），確保換一份數倉也能直接套用。
3. **四種可插拔 Judge 執行模式（零第三方 SDK 依賴）**：
   - `--judge-mode replay`：讀取版控 `output/llm_judge_trace.json` 搭配即時規則層執行，無需 API Key 即可 100% 離線重現。
   - `--judge-mode prompt-export`：匯出 12 份自包含完整 Prompt（`output/manual_judge_prompts/A01_Q01.md`～`A12_Q14.md`），可直接交由獨立隔離之 Blind Judge Subagent 或 ChatGPT／Claude Web UI 逐題盲審。
   - `--judge-mode openai --model gpt-4o`：以標準庫 `urllib.request` 呼叫 OpenAI 相容端點（`temperature=0, seed=42, response_format=json_object`）。
   - `--judge-mode anthropic --model claude-sonnet-4-20250514`：以標準庫 `urllib.request` 呼叫 Anthropic Messages API（`temperature=0`）。
4. **隔離盲審協議（Isolated Blind Evaluation）**：本次留存之 `output/llm_judge_trace.json` 係由兩組**完全隔離上下文、未接觸任何對話歷史與解答分析**的獨立 Subagent，僅閱讀 `prompt-export` 匯出的 12 份自包含 Prompt 檔案盲審產出，確保評測結果完全由版控 Prompt 與 Rubric 驅動。
