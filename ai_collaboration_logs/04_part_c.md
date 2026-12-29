# Part C｜Microsoft Fabric 平台架構設計 — 完整 AI 協作紀錄

- **Conversation Title**: `Liontravel Data Engineer TakeHome PartC`
- **Conversation ID**: `32600176-49b0-4f9c-8fc9-074dc1cc9e35`
- **時間範圍 (UTC)**: `2026-12-29T09:06:13Z` ~ `2026-12-29T09:16:35Z`
- **模型**: `gemini-4-neon-xhigh`
- **互動統計**: User 訊息 `3` 則 · Assistant 回覆 `3` 則 · Tool 呼叫 `21` 次
- **原始 Session Log**: [`raw/04_part_c.jsonl`](raw/04_part_c.jsonl)

---
## Turn 1 — User (2026-12-29T09:06:13Z)

討論part c 報告 要怎麼寫
# Part C｜Microsoft Fabric 訂單域資料平台架構設計

## 1. 設計目標與核心原則

本架構延續 Part A 的旅遊訂單域星型模型與資料品質治理經驗，在 **Microsoft Fabric** 上建置統一資料平台，同時支撐三類工作負載：

1. **每日批次 BI 報表（Power BI）**：提供財務對帳、業績趨勢、會員分層與產品分析。
2. **準即時訂單儀表板（分鐘級）**：提供營運與客服團隊即時監控下單量、付款轉換與異常取消激增。
3. **Text-to-SQL / RAG 問數服務**：讓業務人員以自然語言查詢訂單數據，同時確保數字與 BI 報表完全一致、可追溯且不越權。

**三大設計原則**：

* **單一真實來源（Single Source of Truth）**：所有數據落地於 OneLake（Delta Parquet），並透過統一語意層對齊 BI 與 AI 的指標口徑，杜絕同一個「淨營收」在不同系統算出兩個數字。
* **品質守門前置、異常隔離不遺失**：延續 Part A 的隔離機制（`fact_order_quarantine` 與終止狀態守門），異常資料進入隔離區告警並保留對帳路徑，絕不靜默丟棄，也絕不污染下游分析層。
* **按 SLA 務實選型、拒絕過度設計**：針對「分鐘級」需求不盲目引入重型毫秒級雙架構，保留清晰演進門檻以控制維護與雙邊口徑對帳成本。

---

## 2. 整體系統架構圖與分層職責

### 2.1 架構圖

```mermaid
flowchart LR
    subgraph SRC["資料來源層"]
        OLTP["訂單系統 / CDC 事件流<br/>(下單、付款、完成、取消)"]
        BATCH["主檔與外部批次<br/>(members / products / fx_rates)"]
        DOCS["業務規則與指標文件<br/>(DQ-15 IFRS 15 / 術語字典)"]
    end

    subgraph ING["擷取與編排層 (Microsoft Fabric)"]
        DF["Data Factory Pipeline<br/>(每日批次排程與相依觸發)"]
        ES["Eventstream<br/>(訂單狀態事件即時接入)"]
    end

    subgraph ONELAKE["OneLake 統一儲存層 (Delta Parquet)"]
        BRZ["Bronze Lakehouse<br/>原始檔與事件原樣落地<br/>(Append-only, 支援重跑)"]
        SLV["Silver Lakehouse (PySpark)<br/>幣別正規化(NTD→TWD) / Decimal匯率<br/>coupon -1→NULL (is_coupon_missing)<br/>終止狀態守門 (擋 cancelled→paid)<br/>dim_member SCD2 + DQ Gate"]
        QRT["Quarantine 隔離區<br/>fact_order_quarantine<br/>(×1000倍 / 負數金額異常)"]
        GLD["Gold Serving Layer (Warehouse)<br/>fact_order / dim_member / dim_product / dim_date<br/>vw_order_bi_enriched (BI寬表)<br/>vw_ai_order_metrics (AI認證視圖)<br/>vw_fact_order_all (僅供稽核對帳)"]
        RT["Speed Layer (1~5分微批次 Delta)<br/>rt_order_events_monitor<br/>(分鐘級訂單與取消監控)"]
    end

    subgraph GOV["統一語意、安全與元資料治理層"]
        SEM["統一語意層<br/>Power BI Semantic Model (Direct Lake)<br/>+ metrics_catalog.yaml & Golden SQL"]
        SEC["安全與目錄<br/>Microsoft Purview 業務字典<br/>Entra ID 身份透傳 / RLS・CLS・DDM"]
    end

    subgraph APP["消費與應用層"]
        PBI["每日批次 BI 報表<br/>(Power BI Direct Lake)"]
        RTD["準即時營運看板<br/>(分鐘級訂單狀態監控)"]
        AI["Text-to-SQL / RAG 問數服務<br/>(Fabric Data Agent / API)<br/>AST 守門 + 規則/LLM 雙層評測"]
    end

    BATCH --> DF --> BRZ
    OLTP --> ES --> RT
    ES --> BRZ
    BRZ --> SLV
    SLV -- "未過財務 DQ Gate" --> QRT
    SLV -- "通過 DQ Gate" --> GLD
    QRT -. "稽核視圖合併" .-> GLD
    GLD -. "每日批次對帳與最終一致性校正" .- RT

    GLD --> SEM
    SEC -. "權限與欄位元資料治理" .- GLD
    SEC -. "權限與欄位元資料治理" .- SEM

    SEM --> PBI
    RT --> RTD
    SEM --> AI
    DOCS --> AI

```

### 2.2 各元件與分層職責

| 層級 / 元件 | 採用 Fabric 元件 | 核心職責與 Part A 邏輯對應 |
| --- | --- | --- |
| **擷取層（批次）** | Data Factory Pipeline | 每日定時抽取 `members`、`products`、`fx_rates` 與日結增量檔，管理上下游相依、失敗重試與告警通知。 |
| **擷取層（串流）** | Eventstream | 接收訂單系統 CDC 或事件匯流排的即時狀態變更，一軌寫入 Bronze 作為不可變日誌，另一軌餵給 Speed Layer 支援分鐘級監控。 |
| **Bronze 層** | Lakehouse (Delta) | 原始資料原樣留存（Append-only、全字串落地、附 `_ingested_at` 與 `_batch_id`），確保任何邏輯修正皆可從頭冪等重跑。 |
| **Silver 層** | Lakehouse + PySpark | 執行確定性清洗、去重與業務不變量檢核：<br>

<br>1. 幣別正規化（`NTD → TWD`）、依台北時間 `order_date_tw` 對應匯率並採 `Decimal (ROUND_HALF_UP)` 計算金額。<br>

<br>2. 清洗哨兵值（`coupon_discount_twd = -1.0 → NULL`，標記 `is_coupon_missing = 1`）。<br>

<br>3. 終止狀態守門：攔截 `cancelled → paid` 逆轉（Part A Day 3 實測攔截 20 筆）。<br>

<br>4. 維護 `dim_member` SCD Type 2 歷史區間，並以 **DQ Gate** 將異常單（如 Part A 的 40 筆 ×1,000 倍、50 筆負數）分流至 `fact_order_quarantine`。 |
| **Gold 層** | Fabric Warehouse | 對外唯一分析服務層：<br>

<br>• 維持中性星型模型（`fact_order` 採 `1 row per order_id` 並保留全狀態原額，`dim_member` 採 point-in-time 外鍵綁定）。<br>

<br>• 依消費場景提供分級視圖：`vw_order_bi_enriched`（BI 寬表）、`vw_ai_order_metrics`（AI 專用防呆視圖）、`vw_fact_order_all`（含隔離區共 112,060 筆，**僅限稽核對帳角色存取**）。 |
| **Speed Layer** | Lakehouse (Spark Structured Streaming 微批次) | 每 1～5 分鐘微批次處理即時訂單事件寫入 Delta 監控表；明訂其定位為**營運監控與異常告警（趨勢準據）**，不作為財務結算依據，每日由 Gold 批次完成對帳校正（補齊次日匯率、遲到事件與隔離複核）。 |
| **語意與治理層** | Power BI Semantic Model (Direct Lake) + Microsoft Purview | 統一管理指標口徑（GMV、已付款淨額、IFRS 15 認列營收）、中文業務字典、Entra ID 權限透傳、RLS/CLS/DDM 與資料血緣。 |
| **AI 問數層** | Fabric Data Agent / 自建 Orchestrator | 結合語意層、認證視圖與 RAG 業務文件，搭配 SQL 靜態安全檢查（AST Guardrail）與上線前/線上雙層評測機制。 |

---

## 3. 關鍵架構取捨論證

### 取捨一：Lakehouse vs Warehouse（混合分工 vs 全 Lakehouse）

* **決策**：**Bronze／Silver 採用 Lakehouse（PySpark）；Gold Serving Layer 採用 Fabric Warehouse（T-SQL）**。
* **判斷依據**：
1. **寫入引擎與複雜邏輯適配度**：Bronze/Silver 需處理半結構化事件、CSV 原始落地、複雜的 SCD Type 2 歷史切片、自訂 Python `Decimal` 精度計算與 DQ Gate 分流，PySpark（Lakehouse）在表達力與單元測試覆蓋率上遠勝純 T-SQL。
2. **多表交易、BI 併發與細粒度安全治理**：Gold 層主要服務 Power BI 分析師、SQL 報表與 Text-to-SQL，Warehouse 提供完整多表 ACID Transaction、原生效能優化器，且原生支援 **SQL 層級的 RLS（列級安全）、CLS（欄級安全）與 DDM（動態資料遮罩）**，便於保護會員 PII 與區域營收權限。
3. **零複製互通**：兩者底層皆為 OneLake Delta Parquet，Warehouse 可透過跨庫查詢或快捷方式直接讀取 Silver Delta 表，免除傳統架構的資料搬運成本。


* **承擔的代價與緩解**：
* *代價*：同時維運兩種 Fabric 物件，若直接開放 OneLake 底層檔案路徑給使用者，會繞過 Warehouse 的 SQL RLS/CLS 權限。
* *緩解*：透過 Workspace 角色分離，僅允許 ETL Service Principal 存取 Bronze/Silver 與底層檔案；一般分析師、BI 與 AI 問數服務**一律只能透過 Gold Warehouse SQL Endpoint 或 Semantic Model 存取**。



---

### 取捨二：準即時鏈路選型（Spark 微批次 vs Eventstream + Eventhouse / KQL）

* **決策**：**一期採用「Eventstream → Lakehouse Spark 微批次（1～5 分鐘）」；僅在達到明確演進門檻時才引入 Eventhouse（KQL）**。
* **判斷依據**：
1. **對齊真實 SLA**：題目明確要求為「**分鐘級**」儀表板，而非亞秒級或毫秒級監控。1～5 分鐘微批次完全滿足業務延遲需求。
2. **避免雙引擎與口徑漂移（Lambda 架構痛點）**：若一期即引入 Eventhouse，團隊必須同時維護 PySpark（批次）與 KQL（即時）兩套轉換與清洗邏輯（例如幣別正規化、哨兵值 `-1.0` 處理、終止狀態守門），極易出現即時看板與隔日 BI 數字對不起來的信任危機。採微批次可讓批次與準即時**共用同一套 PySpark 清洗模組與 Delta 儲存格式**。
3. **成本與團隊維運負荷**：不須額外配置 Eventhouse 獨立算力與學習 KQL 維運體系。


* **承擔的代價與緩解**：
* *代價*：高頻微批次寫入 Delta 表容易產生大量小檔案（Small Files Problem），拖慢查詢效能；且若即時串流尚未拿到當日匯率，TWD 換算需暫用前一日匯率（LOCF）。
* *緩解*：啟用 Delta `Auto Compaction` / `Optimize Write` 並排程每日 `OPTIMIZE` + `VACUUM` 壓縮檔案；在即時看板明確標註「當日未收盤匯率採前日參考價，以次日批次財務結算為準」。


* **演進門檻**：當未來業務要求延遲收緊至 **< 30 秒**、需執行高併發滑動視窗異常偵測，或日事件量突破千萬級時，再於 Eventstream 下游掛接 Eventhouse，並開啟 OneLake Availability 與批次層自動對帳。

---

### 取捨三：語意層落地位置（Gold 層 vs Power BI 層 vs 雙層分工）

* **決策**：**採「雙層分工」——原子計算與防呆邏輯下沉至 Gold 視圖；聚合指標與分析口徑收斂於統一語意層（Power BI Semantic Model + 版本控管的 `metrics_catalog.yaml`）**。
* **判斷依據（以 Part A 實測數據佐證）**：
在 Part A 設計中，為了同時支援營收分析與取消率分析，`fact_order` 保留全部 4 種狀態且金額不歸零，其 `net_amount_twd` 的嚴格定義為「**扣除折價券後的訂單淨額（Net of Coupon）**」，而非「淨營收（Net Revenue）」：
* `paid` + `completed`：79,321 筆，淨額合計 **NT$ 215.59 億**
* `created` + `cancelled`：32,649 筆，淨額合計 **NT$ 89.03 億**（其中 `cancelled` 40.54 億、`created` 48.48 億）
* 此外，旅遊業認列營收還牽涉 **IFRS 15 出發日認列口徑（Part A DQ-15，待業務拍板）**。


**若將營收篩選條件只寫在 Power BI DAX**：當 Text-to-SQL 直接查詢 `fact_order` 時，LLM 極易將 `net_amount_twd` 誤認為淨營收並全表加總，**單一查詢就會灌水 NT$ 89.03 億（膨脹 +41.3%）**，導致 BI 與 AI 答案嚴重打架。反之，若把未拍板的營收口徑硬寫死在 `fact_order` 物理表，日後業務調整認列規則就必須重跑歷史全量表。
* **落地分工**：
1. **Gold 物理表（`fact_order`）**：只固化已確定的原子事實（TWD 換算、SCD2 point-in-time 外鍵、異常單隔離），維持中立與穩定。
2. **Gold AI 認證視圖（`vw_ai_order_metrics`）＋ Power BI Semantic Model（Direct Lake 模式）**：將明確的條件指標（如已付款淨額、取消金額、有效折價券標記）集中封裝並採 Git 版控，讓 BI 與 AI 消費完全同源的指標定義。



---

## 4. Text-to-SQL 可信度工程配套

要讓 AI 問數達到生產級可信度，不能只靠 Prompt 微調，必須建立**語意層、元資料、權限護欄、評測閉環**四道具體工程產出物。

### 4.1 語意層配套：建置「AI 專用認證視圖」與「指標契約檔」

1. **AI 專用認證視圖 `gold.vw_ai_order_metrics`**
* 預先完成 `fact_order`、`dim_member`（採下單時點 SCD2 `member_sk`，不讓 AI 自行 join `member_id`）、`dim_product`、`dim_date` 的關聯。
* **重命名易誤導欄位並預拆條件金額**，從源頭封死 LLM 漏寫 `WHERE order_status ...` 的錯誤：



```sql
CREATE OR ALTER VIEW gold.vw_ai_order_metrics AS
SELECT
    f.order_id,
    f.order_date_tw,
    f.departure_date,
    f.order_status,
    -- 明確更名，消除「net_amount = 淨營收」的語意陷阱
    f.gross_amount_twd                                                  AS order_gross_twd,
    f.net_amount_twd                                                    AS order_net_of_coupon_twd,
    -- 預先計算標準條件指標，防止 AI 自行拼湊 CASE WHEN 出錯
    CASE WHEN f.order_status IN ('paid', 'completed')
         THEN f.net_amount_twd ELSE 0 END                               AS paid_gmv_twd,
    CASE WHEN f.order_status = 'completed'
          AND f.departure_date <= CAST(SYSDATETIMEOFFSET() AT TIME ZONE 'Taipei Standard Time' AS DATE)
         THEN f.net_amount_twd ELSE 0 END                               AS recognized_revenue_twd, -- 暫採 DQ-15 出發認列假設
    CASE WHEN f.order_status = 'cancelled'
         THEN f.net_amount_twd ELSE 0 END                               AS cancelled_amount_twd,
    f.coupon_discount_twd,
    f.is_coupon_missing,
    -- 歷史正確歸因（SCD2 point-in-time）
    m.member_tier                                                       AS member_tier_at_order,
    m.region                                                            AS member_region_at_order,
    p.product_name,
    p.destination_country,
    p.product_category
FROM gold.fact_order f
INNER JOIN gold.dim_member  m ON f.member_sk  = m.member_sk
INNER JOIN gold.dim_product p ON f.product_sk = p.product_sk;

```

2. **版本控管的指標契約 `semantic/metrics_catalog.yaml` 與 Golden Few-shot SQL 庫**
* 維護 30～50 組高頻業務問句與認證 SQL 範例，作為 Fabric Data Agent Instructions 或 RAG 檢索來源。
* 明確納入**負面約束（Negative Constraints）**：



```yaml
metrics:
  - name: paid_gmv_twd
    aliases: ["已付款營收", "實收業績", "GMV", "有效訂單金額"]
    source_view: gold.vw_ai_order_metrics
    expression: "SUM(paid_gmv_twd)"
    notes: "僅含 paid 與 completed 狀態，已排除 created 與 cancelled；已扣除折價券。"

  - name: recognized_revenue_twd
    aliases: ["認列營收", "IFRS 15 營收", "已出發營收"]
    source_view: gold.vw_ai_order_metrics
    expression: "SUM(recognized_revenue_twd)"
    notes: "須滿足 completed 且 departure_date <= 查詢基準日（對應 DQ-15）。"

negative_constraints:
  - "嚴禁直接對 order_net_of_coupon_twd 全表加總來回答『營收』或『業績』，該欄位包含取消單與未付款單。"
  - "計算『平均折價券金額』時，必須加上 WHERE is_coupon_missing = 0 AND coupon_discount_twd > 0。"
  - "嚴禁查詢 fact_order_quarantine 或 vw_fact_order_all，除非使用者明確詢問『異常隔離訂單件數』。"
  - "當使用者僅問『營收』且未指定口徑時，預設回覆 paid_gmv_twd 並在答案中明確標注口徑，同時提示是否需改查已出發認列營收。"

```

### 4.2 元資料配套（Schema Linking 與檢索增強）

* **Microsoft Purview 欄位級業務字典**：為 `vw_ai_order_metrics` 每個欄位補齊繁體中文別名、單位（TWD）、時區（UTC+8 台北時間）與計算公式，同步注入 SQL Extended Properties 供 Agent 動態讀取。
* **枚舉值與資料邊界白名單**：在元資料檔中固化低基數欄位值域（`order_status ∈ {'created','paid','completed','cancelled'}`、`member_tier`、`product_category`），並將 `destination_country`／產品別名索引進向量檢索，避免使用者問「日本團」時 SQL 錯寫成 `WHERE destination_country = '日本'` 而查不到 `'JP'`。
* **RAG 業務規則知識庫**：將 Part A 整理的業務決策（如 DQ-15 IFRS 15 口徑、異常隔離標準、匯率基準日）結構化為 Markdown 切片，讓問數服務不只回傳數字，也能正確回答「為什麼這筆取消單沒算在營收內」。

### 4.3 權限與執行安全護欄（Security & Guardrails）

| 防線 | 具體實作內容 | 防範風險 |
| --- | --- | --- |
| **身份透傳（Delegated Identity）** | AI 問數服務執行 SQL 時，必須透過 **Entra ID On-Behalf-Of (OBO)** 以提問者本人身份連線至 Warehouse，自動套用該使用者的 RLS（如僅限負責區域／事業群）與 CLS/DDM（遮罩會員姓名、電話、Email）。**嚴禁使用高權限 Service Principal 代查**。 | 防止 Prompt Injection 越權套出全公司財務數據或會員個資。 |
| **Schema 隔離授權** | AI 查詢角色僅授予 `gold.vw_ai_*` 視圖的 `SELECT` 權限，**拒絕授權** `bronze.*`、`silver.*`、`fact_order_quarantine` 與 `vw_fact_order_all`。 | 防止 AI 撈到未清洗資料或 90 筆財務異常單造成數字失真。 |
| **SQL 執行前 AST 靜態閘門** | 使用 `sqlglot` 解析生成之 SQL 抽象語法樹（AST），強制檢查：<br>

<br>1. 僅允許單一 `SELECT` 語句，阻擋 DDL/DML 與系統函式。<br>

<br>2. 白名單驗證存取表名僅限認證視圖。<br>

<br>3. 未含聚合的明細查詢自動補上 `TOP 500` 並限制 Query Timeout（如 30 秒）。 | 阻擋惡意指令注入與失控的笛卡爾積查詢拖垮共用算力。 |
| **輸出可追溯強制規範** | 回覆模板強制附帶三項資訊：**套用的指標口徑說明、資料更新時間（水位線）、可展開檢視的實際執行 SQL**；若查無對應欄位或超出資料範圍，必須明確拒答而非猜測。 | 讓業務端可即時驗算、建立信任，消除黑箱幻覺。 |

### 4.4 評估與持續回饋機制（Evaluation & Feedback Loop）

1. **CI/CD 離線黃金評測集（Golden Benchmark，至少 50 題）**
每次修改視圖、語意檔、Prompt 或切換底層 LLM 前，必跑自動化回歸測試，題庫須覆蓋 5 大類別（直接從 Part A 真實陷阱衍生）：
* *標準聚合與時間維度題*（驗證基本正確率）
* *口徑陷阱題*（例如問「6 月淨營收」→ 驗證絕不誤加 `cancelled`/`created` 的 89 億）
* *缺失值陷阱題*（例如問「平均折扣」→ 驗證正確排除 `is_coupon_missing = 1`）
* *SCD2 歷史歸因題*（例如問「5 月各會員等級業績」→ 驗證走 `member_tier_at_order` 而非最新等級）
* *模糊題與越界題*（例如問「毛利率是多少」但表內無成本欄位 → 驗證正確拒答或反問，不幻覺捏造）


2. **雙層自動評分守門（對齊生產監控標準）**
* **規則層（確定性，門檻 100%）**：SQL 語法與 AST 安全通過率、執行成功率、實際查詢結果與標準答案數值誤差容忍度（`<= 0.01`）。
* **LLM-as-a-Judge 層（語意與忠實度，門檻 >= 95%）**：採跨家族模型盲測，依固定 Rubric 檢查「SQL 語意是否吻合業務口徑」與「自然語言解釋是否忠實反映查詢結果（無憑空捏造數字或擅自外推）」。


3. **線上觀測與錯題回流（Observability）**
* 完整記錄每次問答的 `user_question`、`generated_sql`、`execution_status`、`latency_ms`、`row_count` 與使用者的讚／倒讚回饋。
* 每日自動抽檢失敗 SQL 與倒讚案例，每週由資料工程師與分析師覆核：屬於語意模糊者補進 `metrics_catalog.yaml`，屬於經典錯題者納入 Golden Benchmark 防止回歸。



---

## 5. AI 協作與個人判斷標注

依據題目第 12 點要求，本設計文件中 AI 協助與個人工程判斷之明確分工如下：

| 區塊 | 由 AI 協助產出的部分 | 由本人經驗與工程判斷主導的部分 |
| --- | --- | --- |
| **架構圖與 Fabric 元件盤點** | 查證 Microsoft Fabric 元件最新命名與對應能力（如 Fabric Data Agent、Direct Lake、Eventstream、OneLake Availability），並協助撰寫 Mermaid 流程圖語法。 | 決定將 Part A 的 **DQ Gate、Quarantine 隔離表與終止狀態守門** 直接納入 Silver/Gold 主幹，並明確區隔「稽核對帳視圖（`vw_fact_order_all`）」與「業務消費視圖」的權限邊界。 |
| **三大架構取捨論證** | 彙整 Lakehouse vs Warehouse 與微批次 vs Eventhouse 的官方規格差異與常見優缺點清單。 | 1. **反過度設計立場**：緊扣題目「分鐘級」SLA，否決一期直接上 Eventhouse 雙引擎的建議，改採微批次優先並制定明確演進門檻（< 30 秒或千萬級事件）。<br>

<br>2. **以 Part A 實測數據定錨語意層**：主動指出 `net_amount_twd` 與「淨營收」的語意落差（NT$ 89.03 億 / +41.3% 灌水風險）及 DQ-15 IFRS 15 未定口徑，據此決定「中性事實表＋雙層語意分工」，不回頭汙染 Part A 物理表設計。 |
| **Text-to-SQL 可信度配套** | 協助起草 `vw_ai_order_metrics` SQL 樣板與 `metrics_catalog.yaml` 結構格式。 | 1. 提出透過**重命名易混淆欄位與預拆條件金額**從源頭防呆，並點名 `is_coupon_missing` 與 SCD2 `member_tier_at_order` 兩類 Part A 高危陷阱。<br>

<br>2. 堅持 **Entra ID 身份透傳（禁止高權限 Service Principal 代查）** 與 **SQL AST 靜態白名單攔截** 作為硬性安全底線。<br>

<br>3. 設計「**規則層確定性驗證＋跨家族 LLM-as-a-Judge 盲測＋模糊題拒答測試**」的 CI/CD 回歸評測機制。 |

---

這份文件可直接存成 `part_c/architecture_design.md`。存檔前唯一建議你順手對一下 Part A `ddl.sql` 裡 `dim_member` 和 `dim_product` 的欄位名稱（例如第 4.1 節 `vw_ai_order_metrics` 範例裡的 `member_tier`、`region`、`destination_country`、`product_category`），換成你實際 DDL 裡的真實欄位名，整份考卷的一致性就會是滿分水準。

接下來要直接切入 **Part B（跑 `./run_tests.ps1` 並審查 `buggy_pipeline.py`）**，還是先討論進階模組選 **D、E 還是 F**？

> **Tool activity**: `run_command`(List workspace files), `read_file`(01_考題卷_資料工程師TakeHome.docx), `read_file`(README.md), `read_file`(ddl.sql), `run_command`(List Part A files), `read_file`(model_design.md), `read_file`(data_quality_report.md), `read_file`(code_review_report.md), `read_file`(README.md), `run_command`(Verify Part A database figures and domain values), `search_web`, `search_web`, `search_web`

### Assistant (2026-12-29T09:07:24Z)

我先對照了 [01_考題卷_資料工程師TakeHome.docx](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/01_考題卷_資料工程師TakeHome.docx)、你已完成的 [ddl.sql](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql)、[model_design.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/model_design.md)、[data_quality_report.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/data_quality_report.md)、[code_review_report.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_b/docs/code_review_report.md)，以及直接查詢 [warehouse.db](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/warehouse.db) 驗證這份草稿。

### 整體評價

這份草稿的**骨架與切題度很好**：完全覆蓋 Part C 第 9～12 點要求，而且已經正確引用 Part A 的量化數據（`paid + completed` 79,321 筆 / 淨額 215.59 億 TWD、`created + cancelled` 32,649 筆 / 淨額 89.03 億 TWD、灌水 +41.3%、90 筆隔離、20 筆 `cancelled → paid`）。

但實測交叉比對後，我抓出 **3 類不能直接交稿的破綻**——這些正好也是面談深問與「對 AI 產出保持批判性驗證」最容易拉開分數的地方：

---

### 一、與 Part A 實際 Schema／資料直接衝突（4 處必改）

1. **`vw_ai_order_metrics` 欄位名多處捏造，跑不過你的 DDL**
   對照 [ddl.sql](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql)：
   - `fact_order` 沒有 `order_date_tw` 與 `departure_date`，而是 `order_date_key`、`departure_date_key`、`updated_date_key`（需比照 `vw_order_bi_enriched` 去 `JOIN dim_date` 取得 `full_date`）。
   - `dim_member` 沒有 `member_tier`、`region`，實際欄位是 **`member_level`**（`一般/銀卡/金卡/白金`）與 **`city`**（`N/A` 已清為 `NULL`，建議加 `COALESCE(m.city, 'Unknown')` 與 `has_source_conflict`）。
   - `dim_product` 沒有 `product_category`，實際欄位是 **`product_type`**（`團體旅遊/自由行/機票/訂房/票券/Unknown`）；另建議補上 `f.channel`、`f.quantity`、`p.destination_city`、`p.is_inferred`，問數才完整。

2. **第 4.2 節「查不到 `'JP'`」是 AI 憑空編的假例子**
   我實查了 `warehouse.db` 的 `dim_product.destination_country`，存的**本來就是繁體中文 `'日本'`**（值域：`台灣, 土耳其, 日本, 法國, 泰國, 美國, 義大利, 越南, 韓國, Unknown`），不是 `'JP'`。
   - 改舉**真實資料裡真的會踩的語意映射陷阱**會更有說服力：例如使用者問「**日本團**」（需同時映射 `destination_country = '日本' AND product_type = '團體旅遊'`）、問「**線上通路**」（`channel IN ('web', 'app')`）、問「**白金卡會員**」（實際值域是 `'白金'` 而非 `'白金卡'` / `'Platinum'`）。

3. **`recognized_revenue_twd` 在 View 裡寫死 `SYSDATETIMEOFFSET()` 會造成歷史報表漂移**
   若在 View 裡拿「當下系統日期」比較 `departure_date`，同一個 SQL 昨天查與今天查 6 月認列營收會變動，也無法回答「截至 2026-07-03 的已出發認列營收」（as-of date）。建議在 View 內提供 `departure_date` 與 `completed_net_twd`（或標明需帶入 `@as_of_date`），把動態基準日切分交給 Semantic Model 的 `dim_date` 篩選或查詢條件。

4. **Silver 層在 Fabric PySpark 不應寫「Python `Decimal`」**
   Part A 用 Python + SQLite 所以用 Python `Decimal` 很合理；但搬到 Fabric **PySpark** 若跑 Python `Decimal` 等於寫 Python UDF，會有嚴重序列化效能瓶頸。應改寫為 Spark 原生 **`DECIMAL(18, 2)` / `DECIMAL(18, 6)` 與 `F.round()`**（也與你在 Part B [code_review_report.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_b/docs/code_review_report.md) 的寫法一致）。

---

### 二、Microsoft Fabric 真實架構盲點（面試官最愛追問，補上會大加分）

1. **Direct Lake ＋ SQL View ＋ Warehouse SQL RLS 的「靜默退化回 DirectQuery（Fallback）」衝突**
   草稿同時寫了：Power BI Semantic Model 用 **Direct Lake**、Gold Warehouse 靠 **SQL Views (`vw_*`) + SQL RLS/CLS/DDM** 控管權限。
   但 Microsoft Fabric 的真實行為是：
   - Direct Lake 要直接讀 OneLake Delta Parquet 進記憶體；一旦綁定**非實體化 SQL View**，或在啟用 SSO 下命中 **Warehouse 層 SQL RLS/CLS/DDM**，Direct Lake 會**自動退化回 DirectQuery**（失去記憶體內高效能優勢，嚴格模式甚至直接報錯）。
   - 另一個常考實戰坑：**Workspace 角色若給到 Admin / Member / Contributor，Power BI Semantic Model 的 RLS 會被完全繞過**，終端使用者與透過 OBO 查數的用戶必須嚴格限制在 **Viewer**（或只給 Item Read 權限）。
   - **建議解法**：在報告裡直接把這點拆成清晰分流——
     - **BI 路徑**：Semantic Model（Direct Lake）直接讀 Gold **實體星型 Delta 表**，RLS/OLS 定義在 Semantic Model（DAX `USERPRINCIPALNAME()`），使用者僅限 Viewer。
     - **Text-to-SQL / Ad-hoc SQL 路徑**：走 Warehouse 的認證視圖 `vw_ai_order_metrics`（或由 Gold 批次實體化的寬表 `mart_ai_order_metrics`）＋ Warehouse SQL RLS/CLS/DDM；或讓高頻標準 KPI 優先走 Fabric Data Agent → Semantic Model（DAX）。

2. **Speed Layer 落地機制、CU 成本與看板刷新鏈路缺最後一哩**
   - **Eventstream → Spark 怎麼接**：要講清楚是 Eventstream 透過 **Kafka-compatible endpoint** 餵給 **Spark Job Definition**（不要寫 Notebook），或是「**Eventstream 原生落地 Bronze Delta + Spark `Trigger.availableNow=True` 每 3～5 分鐘排程微批次**」。前者 7×24 常駐會持續消耗 Fabric Capacity Unit (CU)，後者在「分鐘級」SLA＋日均萬筆訂單量級下省很多 CU，這會讓你的「反過度設計／成本論證」從口號變成真的懂 Fabric 計費的工程判斷。
   - **`RT → RTD` 看板怎麼查**：草稿只畫一條線，沒說明準即時看板用什麼連線模式。若用 Power BI 查 Speed Layer Delta，應說明採 **DirectQuery over SQL Analytics Endpoint（搭配頁面自動重新整理）**，並備註 SQL Analytics Endpoint 同步 Delta metadata 存在秒級～數十秒延遲（也是未來演進至 Eventhouse + Real-Time Dashboard 的門檻之一）。

3. **順手串接 Part B 的工程教訓（讓 Part A → B → C 連成一條主線）**
   你已經在 Part B 實測抓出 Fabric PySpark + Delta 的經典地雷（匯率寫反、`inner` join 蒸發 67% 台幣單、SCD2 未關帳＋PIT join 引爆 Delta `MERGE` 失敗、缺 `updated_ts` 水位守門、全表 `.collect()` Driver OOM、隔離區漏寫）。在 Part C 的 Silver/Gold 治理段補 3～4 行「**管線工程護欄（CI 回歸測試、SCD2 不變量閘門、Delta `MERGE` 水位強制規範、禁用 `.collect()`）**」，整體連貫度會非常強。

---

### 三、合規與格式提醒

1. **第 5 節「AI 協作與個人判斷標注」要對齊真實對話紀錄**
   考題明定「產出遠超出協作紀錄所能解釋的範圍視為重大扣分項」。草稿第 5 節把原 AI 產出的內容直接歸類為「本人主導」，建議等你親自拍板下面幾個設計決定、並把這輪「**抓出 AI 初稿捏造欄位、`JP` 假例、Direct Lake Fallback 與 PySpark `Decimal` UDF 問題**」的過程如實寫進第 5 節（與最後的 1 頁 AI 協作報告），可信度會拉滿。
2. **Markdown 渲染小錯**
   草稿的表格內出現 `<br>` 後面空一行（`\n\n`），在 GitHub / VS Code / Markdown 轉檔時會直接把整張表格切斷壞掉；正式成稿時要改成單行 `<br>`，Mermaid 的無箭頭虛線 `.-` 也建議改成明確的 `-.->`。

---

### 接下來討論：3 個需要你親自拍板的架構決定

等你定調以下 3 點，我們就能把正式版 `part_c/architecture_design.md` 寫到位：

1. **準即時鏈路（取捨二）**：
   - 維持「**Eventstream 原生落地 Bronze + Spark `Trigger.availableNow`（3～5 分鐘排程微批次）**」主打省 CU、共清洗模組，並設 `< 30 秒`／千萬事件演進至 Eventhouse 的門檻？
   - 還是你更傾向用 **Eventstream + Eventhouse（KQL）** 直接做準即時，改把論證重點放在「用 OneLake Availability 自動同步回 OneLake 降低雙軌對帳」？
2. **Text-to-SQL 的查詢入口與 Direct Lake 權限分工（取捨一＆三）**：
   - **方案 A（務實雙入口）**：Power BI 走 Direct Lake（實體星型表 + Semantic Model RLS）；Text-to-SQL 走自建 Orchestrator / Fabric Data Agent 連 **Warehouse 認證視圖（`vw_ai_order_metrics`）**，靠 Entra ID OBO + Warehouse RLS/CLS/DDM + `sqlglot` AST 白名單控管，並以 `metrics_catalog.yaml` 單一來源同步產生視圖與 DAX 口徑。
   - **方案 B（Semantic Model 單一入口優先）**：讓 Fabric Data Agent 優先透過 **Power BI Semantic Model** 問數（天然同源 DAX＋模型 RLS），只有明細探索需求才開 Warehouse 認證視圖。
3. **進階模組與整體節奏**：
   - 你 Part B 其實已經做完寫好 [code_review_report.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_b/docs/code_review_report.md) 了；進階模組（D / E / F）你已經有打算選哪一個嗎？（如果預計選 **模組 E：AI 問數評分守門**，Part C 第 4.4 節的「規則層＋LLM-as-a-Judge 雙層評測」可以跟模組 E 設計得完全呼應！）

你對這 3 個問題的想法是什麼？我們先對齊，再產出最終乾淨、零矛盾的 Part C 報告。

## Turn 2 — User (2026-12-29T09:12:26Z)

三個問題的 優缺點建議
選模組 E：AI 問數評分守門

> **Tool activity**: `read_file`(questions.json)

### Assistant (2026-12-29T09:12:32Z)

選 **模組 E（AI 問數評分守門）** 跟 Part C 的組合非常加分——整份考卷會串成一條完整故事線：
**Part A（數倉建模與 DQ）→ Part B（Fabric PySpark 管線守門）→ Part C（Fabric 平台與 AI 問數架構）→ 模組 E（AI 問數雙層守門實作）**。

以下把 3 個架構決定的優缺點拆開，並附上我的建議，方便你親自拍板（這些決策依據也能直接放進面談說明與第 5 節個人判斷）：

---

### 問題 1｜準即時鏈路（Speed Layer）選型

| 選項 | 優點 | 缺點／風險 |
|---|---|---|
| **1A：Eventstream 原生落地 Bronze Delta ＋ Spark Job (`Trigger.availableNow=True`) 每 3～5 分鐘排程微批次** | 1. 批次與準即時**共用同一套 PySpark 清洗模組**，零雙引擎口徑漂移。<br>2. **省 Fabric CU**：不須 7×24 常駐 Spark Session，日均萬筆訂單量級下成本效益最好。<br>3. 反過度設計立場明確，且演進至 Eventhouse 的門檻可量化。 | 1. 每次觸發有 Spark 冷啟動延遲，實務延遲落在 **3～5 分鐘**（做不到 30 秒內）。<br>2. 微批次寫入易生 Delta 小檔案（須開 `Auto Compaction`＋每日 `OPTIMIZE`）。<br>3. Power BI 查 SQL Analytics Endpoint 有秒～數十秒 metadata 同步延遲，不適合毫秒/秒級推播。 |
| **1B：Eventstream (Kafka Endpoint) ＋ Spark Structured Streaming 常駐（`processingTime='1 min'`）** | 1. 延遲更穩（1 分鐘內）、無冷啟動。<br>2. 同樣共用 PySpark 清洗模組。 | 1. 7×24 常駐持續消耗 Fabric CU，夜間離峰沒訂單也在燒算力，對萬筆/日規模偏浪費。 |
| **1C：Eventstream ＋ Eventhouse (KQL) ＋ Real-Time Dashboard ＋ OneLake Availability** | 1. Fabric 官方 Real-Time Intelligence 原生方案，**秒級刷新**，且可直接掛 **Activator** 做「異常取消激增」即時告警。<br>2. 開啟 OneLake Availability 自動轉存 Delta，批次層可直接讀。 | 1. 多維運一套 **KQL 引擎與清洗邏輯**（若在 KQL 重寫幣別/哨兵值清洗，極易與隔日 PySpark BI 口徑打架）。<br>2. KQL 擅長 Append-only 事件流，不擅長財務級 MERGE／SCD2，仍須強制區隔「趨勢監控 vs 財務結算」。 |

**建議：選 1A（並把 1C 設為演進門檻）**
- 緊扣考題「**分鐘級**」SLA，同時把「`availableNow` 省 CU、共用 PySpark 清洗模組、避免常駐 Spark 燒錢與雙引擎漂移」寫出來，比單純說「不要過度設計」更有 Fabric 實戰說服力。
- 面談必考追問也能直接預備好：「當業務把延遲收緊至 **< 30 秒**、需即時接 **Activator 滑動視窗告警** 或事件量破千萬/日時，直接在 Eventstream 下游分叉掛入 Eventhouse（並開啟 OneLake Availability），原架構不用打掉重練。」

---

### 問題 2｜Direct Lake 權限分工 × Text-to-SQL 查詢入口

| 選項 | 優點 | 缺點／風險 |
|---|---|---|
| **方案 A（務實雙入口）**<br>• BI：Gold 實體星型 Delta 表 → Direct Lake Semantic Model（模型層 DAX RLS）<br>• AI：Warehouse 認證視圖 `vw_ai_order_metrics`（Entra ID OBO ＋ SQL RLS/CLS/DDM ＋ `sqlglot` AST 閘門） | 1. **徹底避開 Direct Lake Fallback 地雷**：BI 不掛 SQL View、不碰 Warehouse SQL RLS，保住 100% Direct Lake 記憶體效能；Workspace 嚴限 Viewer 防 RLS 繞過。<br>2. **完全貼合「Text-to-SQL」與模組 E**：LLM 寫標準 T-SQL 的穩定度高於 DAX，且能自建 `sqlglot` AST 白名單與 Timeout 護欄，直接銜接模組 E 的 SQL 評分守門。<br>3. 支援複雜明細與彈性探索，不受限於預建 DAX Measure。 | 1. KPI 同時出現在 Semantic Model (DAX) 與 Warehouse View，若人工維護有口徑漂移風險。<br>**解法**：以 Git 版控的 `metrics_catalog.yaml` 作為單一契約，並在 CI 加入「BI vs AI 黃金指標對帳測試」。 |
| **方案 B（Semantic Model 單一入口優先）**<br>• BI 與 Fabric Data Agent 均優先查 Power BI Semantic Model（產 DAX），僅探索明細才退回 Warehouse | 1. 真正的**單一語意來源**：BI 與 AI 執行同一份 DAX Measure 與 RLS，零雙維護。<br>2. 符合微軟官方推崇的語意層中心化路線。 | 1. Text-to-DAX 錯誤率與除錯難度通常高於 Text-to-SQL，且難加上客製化 SQL AST 靜態閘門。<br>2. 與你選的 **模組 E（SQL 執行＋語意評分守門）** 實作形態較不一致，面談時較難互相呼應。 |

**建議：選方案 A 為主，並於架構中預留方案 B 互補**
- 這樣同時達成三個效果：(1) 主動點破 Fabric **Direct Lake 讀 View／Warehouse RLS 會靜默退化回 DirectQuery** 的進階實務坑；(2) 用 `metrics_catalog.yaml` + CI 雙邊對帳解掉口徑同步痛點；(3) 跟模組 E 的「Text-to-SQL 規則層＋LLM-as-a-Judge 守門」無縫對接。

---

### 問題 3｜報告篇幅定位 × 與模組 E 的聯動方式

| 選項 | 優點 | 缺點／風險 |
|---|---|---|
| **定位 A：精煉高密度架構文件（對齊 10 分／1 小時配重）** | 1. 維持現有 5 節清楚架構，聚焦評分核心（架構圖、3 大硬核取捨、Text-to-SQL 具體交付物、誠實 AI 標注），閱讀體驗俐落。<br>2. 只補充跟取捨強相關的實務點（Direct Lake Fallback、`availableNow` CU、Part B 的 4 條工程紅線），**每一行都能在面談親口講透**。 | 1. 不會涵蓋 FinOps 細算或完整 Dev/Test/Prod 多環境災備設計（但本來就超出 10 分題範圍）。 |
| **定位 B：擴充版企業架構白皮書**（加開 FinOps、DR、Fabric Git Deployment Pipeline 等章節） | 1. 看起來面面俱到。 | 1. Part C 只佔 10 分，拉太長會稀釋核心取捨論證。<br>2. 只要有一個沒實際操作過的 Fabric 細節被面試官深挖，反而扣分。 |

**建議：選定位 A（精煉高密度）＋ 精準串連模組 E**
- 在第 4.4 節（評估與回饋機制）保留「規則層（SQL 可執行性＋宣稱結果與實際執行結果比對）＋ LLM-as-a-Judge（語意正確性＋解釋忠實度）」設計，並明確對齊你在模組 E 將實作的守門流程（註記：「本評分守門機制之可執行原型與 Judge Prompt/Rubric 詳見進階模組 E」）。
- 同時把原草稿與 [ddl.sql](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql) / [warehouse.db](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/warehouse.db) 衝突的 4 個地方全部修正確，並把「抓出初稿這幾處問題並調整架構」誠實寫進第 5 節 AI 協作標注。

---

### 確認拍板

你傾向直接採用建議組合 **`1A + 方案 A + 定位 A`**，還是其中哪一題你想調整（例如想改成 1C Eventhouse，或想強化某個段落）？確認後我就幫你把修正後的正式版落稿到 `part_c/architecture_design.md`。

## Turn 3 — User (2026-12-29T09:14:30Z)

ok

> **Tool activity**: `write_file`(architecture_design.md), `edit_file`(architecture_design.md), `run_command`(Verify AI view SQL against Part A database), `run_command`(Check Markdown formatting of Part C document)

### Assistant (2026-12-29T09:16:35Z)

已依你拍板的 **`1A + 方案 A + 定位 A`** 產出正式版設計文件：[architecture_design.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_c/architecture_design.md)。

### 本次修正與實測驗證摘要

1. **與 Part A 實作 100% 對齊並通過實跑驗證**
   - 修正 `gold.vw_ai_order_metrics` 全部欄位與關聯（補上 `dim_date` 三角色 Join，並將捏造欄位修正為真實的 `member_level`、`city`、`product_type`，補齊 `channel`、`destination_city`、`is_inferred`，同時從 Schema 層直接剔除會員 PII）。
   - 已於 `part_a/output/warehouse.db` 實測該視圖查詢語句：**111,970 筆**零報錯，計算出 `paid_gmv_twd = 21,559,143,377.38`、`completed_order_net_twd = 8,023,501,939.00`、`cancelled_amount_twd = 4,054,402,896.70`、`is_cancelled = 14,849`，與報告數據完全吻合。
   - 移除 View 內寫死 `SYSDATETIMEOFFSET()` 的歷史漂移問題，改以 `:as_of_date` 條件於契約檔規範；將假例 `'JP'` 改為真實資料的「日本團／線上通路／白金」映射；將 Silver PySpark 金額運算改為 Spark 原生 `DECIMAL(18,2)`。

2. **補齊 Microsoft Fabric 實務架構細節與 Part B 串連**
   - **Direct Lake Fallback 分流**：明確拆分 BI Direct Lake（直讀 Gold 實體星型 Delta 表＋Semantic Model DAX RLS＋Workspace 僅限 Viewer）與 Text-to-SQL（Warehouse 認證視圖＋Entra ID OBO＋SQL RLS／CLS／DDM＋`sqlglot` AST 白名單），並由 Git 版控 `metrics_catalog.yaml` 與 CI 雙邊對帳鎖定單一口徑。
   - **Speed Layer (1A)**：詳述 `Eventstream 原生落地 Bronze Delta + Spark Job (Trigger.availableNow=True) 每 3～5 分鐘排程` 省 CU 與共用 PySpark 清洗的依據、DirectQuery over SQL Analytics Endpoint 看板路徑，以及 `< 30 秒`／Fabric Activator／千萬事件的 Eventhouse 演進門檻。
   - **Part B 工程紅線**：於第 2.3 節收斂 Part B 實測抓出的 4 條 PySpark／Delta CI 閘門（匯率乘除與 `LEFT JOIN`、SCD2 不變量、Delta `MERGE` 水位與隔離寫出、禁全表 `.collect()`）。

3. **與進階模組 E 銜接＋合規檢查**
   - 第 4.4 節的「規則層（SQL 可執行性＋宣稱結果與實際執行結果比對）＋ LLM-as-a-Judge（語意正確性＋解釋忠實度）」已直接對齊模組 E 設計並加上交叉註記。
   - 第 5 節如實標注本輪對 AI 初稿抓錯修正與親自拍板的架構決策，與協作紀錄一致；Markdown 表格與 Mermaid 語法皆已檢查無斷裂或絕對路徑外洩。

你可以先快速瀏覽 [architecture_design.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_c/architecture_design.md) 看有沒有想微調的口徑；確認沒問題的話，我們就能直接切入 **進階模組 E（AI 問數的評分守門）**！
