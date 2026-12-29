# AI 協作報告（One-Page Report）

- **使用工具與模型**：Antigravity AI Coding Agent（搭配本機 Python / SQLite / WSL Ubuntu PySpark 4.1 + Delta 4.3 實測驗證）。
- **完整協作紀錄**：全部 5 段主對話＋2 組隔離盲審 Subagent 原始 `.jsonl` 與易讀 `.md` 皆已匯出至 [`ai_collaboration_logs/`](ai_collaboration_logs/)，下方每一項案例均可逐輪核對。

---

## 一、如何將任務拆解給 AI（附關鍵實際 Prompt 範例）

我採用 **「先規劃定邊界 → 逐項確認決策 → 分段實作 → 拿檢查清單與實測反向驗收」** 的四步節奏，將 Part A、B、C 與模組 E 切為獨立對話，避免上下文汙染或一次生成黑箱成品：

1. **Part A（[`01_part_a.md`](ai_collaboration_logs/01_part_a.md)）**：先以 `/plan` 啟動規劃與資料剖析（Turn 1），再逐一拍板引擎選型與 4 項「待業務確認」暫採策略（Turn 2）；首版完成後，分兩輪深度驗收——先追問 SCD2 區間數學定義驅動重構（Turn 4），再拿完整品質查核表逐條盤問缺漏（Turn 6）。
2. **Part B（[`03_part_b.md`](ai_collaboration_logs/03_part_b.md)）**：先排除公司電腦無 Docker 的限制，改以 WSL Ubuntu 建置真實 Spark 4.1 + Delta 4.3 環境（Turn 1–3）；接著先討論審查策略與 P0/P1 定義（Turn 4–6），再聚焦 5 條測試的選題取捨與防誤殺設計（Turn 6–8），最後比照 Part A 獨立建置 `part_b/` 目錄（Turn 9）。
3. **Part C（[`02_part_a_gold_amount.md`](ai_collaboration_logs/02_part_a_gold_amount.md) ＋ [`04_part_c.md`](ai_collaboration_logs/04_part_c.md)）**：先獨立確認 Part A Gold 層 `fact_order` 金額定義，再把草擬之架構初稿送給 AI 做真實 Schema 交叉審查，並要求就三個關鍵取捨給出優缺點分析後拍板（Turn 1–2）。
4. **模組 E（[`05_module_e.md`](ai_collaboration_logs/05_module_e.md) ＋ [`05a`](ai_collaboration_logs/05a_module_e_judge_A01_A06.md) / [`05b`](ai_collaboration_logs/05b_module_e_judge_A07_A12.md)）**：先剖析 `module_E/warehouse/` 與實跑全部 12 題 SQL，再設計規則層與版控 Rubric，最後以**兩組無對話歷史的隔離 Subagent** 盲審 12 份自包含 Prompt 並以自動化測試驗證認證語意視圖。

> **關鍵實際 Prompt 範例（與 `ai_collaboration_logs/` 原文一致）**
> - *Part A 規劃先行（`01_part_a` Turn 1）*：`"/plan 閱讀 01_考題卷_資料工程師TakeHome.docx 先一起來處理 partA"`
> - *Part A 挑戰 SCD2 設計（`01_part_a` Turn 4）*：`"SCD2 連續區間 是 [effective_from, effective_to) OR [effective_from, effective_to] 為什麼？"`（附左閉右開、同日去重、Hash 變更偵測三原則，直接驅動 `dim_member` 重構與 5 條 SQL 不變量）
> - *Part A 品質清單拷問（`01_part_a` Turn 6）*：`"這些都有做嗎？A. 訂單檔… 主鍵與重複 / 增量時序與狀態機 / 金額與計算一致…"`（逼出匯率基準日敏感度 `DQ-18`、本幣缺漏 `DQ-19` 與零異常負面證據 `DQ-20`）
> - *Part B 測試選題與防誤殺（`03_part_b` Turn 6–8）*：`"看起來很好 但如果把 #1（NTD → TWD）或 #9 換進來 哪個要換掉？… 誤殺是什麼意思"` → `"依 Part A 影響金額最大優先（5,187 萬 > 3,293 萬）選 #1"`

---

## 二、AI 在哪些地方出錯或不足？如何發現並糾正？

| 階段 | AI 產出的具體不足或錯誤 | 如何發現並糾正 |
|---|---|---|
| **Part A** (`01_part_a`) | (1) 初版 SCD2 採閉區間與流水號代理鍵，且單元測試暴露 pandas 3.0 `Series.where(..., None)` 產出 `pd.NA`；(2) 初版 DQ 報告遺漏匯率基準日敏感度（`DQ-18`）、本幣 `TWD` 缺漏（`DQ-19`）與零異常負面證據（`DQ-20`）。 | 透過 Turn 4 追問區間定義與 Turn 6 檢核清單逐條對帳發現；重構為左閉右開 `[from, to)`、確定性雜湊 `member_sk`、`attr_hash`、5 條 SQL 不變量與顯式 `pd.isna()`（commit `ab434a6`、`8bc768b`）。 |
| **Part B** (`03_part_b`) | (1) 單靠靜態審閱易對 Spark 4.1 處理 UTC `Z` 與 UTF-8 BOM 產生誤判；(2) 初版測試名單未將影響 5,187 萬的 `NTD → TWD` 排入前 5 條計分測試，且若綁死實作位置恐在官方正確版上誤殺。 | 堅持於 WSL 真實 Spark 4.1 環境實跑，排除 2 項 **Verified Non-Bugs**；依量化金額換入 `NTD → TWD` 並改以端對端 `clean_orders → convert_currency` 斷言，經修正版 A/B 與 7 組單一瑕疵變體實測驗證 `0 誤殺 / 7/7 精準攔截`。 |
| **Part C** (`04_part_c`) | 初稿出現 4 處脫離實作的幻覺：捏造欄位名（`member_tier`／`region`／`product_category` 且漏 JOIN `dim_date`）、編造「查不到 `'JP'`」假例（實測存中文 `'日本'`）、視圖寫死 `SYSDATETIMEOFFSET()` 破壞歷史重現性、PySpark 誤用 Python `Decimal`。 | 比對 `part_a/sql/ddl.sql` 與 `warehouse.db` 實測值域當場抓出並全數修正，改用原生 Spark `DECIMAL(18,2)` 與參數化 `:as_of_date`。 |
| **模組 E** (`05_module_e`) | 單純套用嚴格口徑容易誤殺單年度省略 `d.year=2026`（A01/A06/A08）與精簡模板未寫「下降」（A03）；另若未剖析 `dim_product.csv` 會漏看 **90/100 筆**商品名稱前綴與 `destination_country` 矛盾。 | 全量實跑 12 題並剖析 4 張表後，於 Rubric 明確區分硬性 FAIL 與非阻斷 `warnings`（實測 6 PASS / 6 FAIL，0 誤殺），並將 `dim_product` 陷阱固化於 `value_synonyms.yaml` 與 `NC-06`。 |

---

## 三、哪些部分刻意不用 AI 或不採納 AI 的建議？為什麼？

1. **業務規則拍板不交由 AI 決定（Part A 6 項「待業務確認」）**：針對 40 筆 ×1,000 倍（109.9 億）、50 筆負數金額、20 筆 `cancelled → paid`、30 位同日等級衝突與 IFRS 15 出發日差異（-75.5%），拒絕直接依工程臆測除以 1,000 或覆寫，堅持隔離處置＋量化各種解讀影響＋列明詢問對象。
2. **拒絕 Part C 過度設計與 Direct Lake 踩雷方案**：不採納將 BI Direct Lake 綁在 SQL View＋SQL RLS（會觸發 DirectQuery Fallback），改採 BI 實體表＋模型層 DAX RLS（Workspace 僅 Viewer）與 AI 認證視圖＋SQL RLS 雙入口分流；準即時依「分鐘級 SLA 與 CU 成本」選用 `Eventstream → Bronze + Spark Trigger.availableNow`（3～5 分鐘微批次），拒絕一期即維護常駐 Streaming 或雙引擎 Eventhouse。
3. **否決模組 E 破沙箱呼叫付費 OpenAI API，且拒絕主對話「自導自演」評分（`05_module_e` 權限干預）**：當 AI 提議以 `BypassSandbox` 消耗本機 `OPENAI_API_KEY` 跑 `gpt-4o` 時予以否決並討論替代方案；最終決議程式碼同時以標準庫支援 OpenAI／Anthropic API 供日後重跑，本次則以**無對話歷史的獨立 Blind Subagent** 盲審 12 份 Prompt 並存成 `llm_judge_trace.json`——兼顧零額外費用、金鑰安全與評測客觀性。
4. **所有數據、測試與重跑證明皆要求實跑驗算**：不採信口頭宣稱「已通過測試 ✅」，每份報告中的金額、筆數、SHA-256 雜湊、單一瑕疵變體矩陣與模組 E 認證視圖正解皆由本地實際執行驗證。
