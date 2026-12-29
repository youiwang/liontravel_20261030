# Part C｜Microsoft Fabric 訂單域資料平台架構設計

## 1. 設計目標與核心原則

本架構延續 [Part A](../part_a/docs/model_design.md) 的旅遊訂單域星型模型與資料品質治理設計，以及 [Part B](../part_b/docs/code_review_report.md) 的 PySpark + Delta Lake 實戰護欄經驗，在 **Microsoft Fabric** 上建置統一資料平台，同時支撐三類工作負載：

1. **每日批次 BI 報表（Power BI）**：提供財務對帳、業績趨勢、會員分層（SCD Type 2 歷史歸因）與產品／通路分析。
2. **準即時訂單儀表板（分鐘級）**：提供營運與客服團隊即時監控下單量、付款轉換與異常取消激增。
3. **Text-to-SQL / RAG 問數服務**：讓業務人員以自然語言查詢訂單數據，確保口徑與 BI 報表一致、可追溯、不越權且不幻覺。

**三大設計原則**：

- **單一真實來源，路徑適材適用**：所有資料統一落地於 **OneLake（Delta Parquet）**；BI 與 AI 依據各自效能與安全特性分流消費，但透過 Git 版控的統一指標契約（`metrics_catalog.yaml`）與 CI 雙邊對帳，確保同一個「實收營收」在 BI 與 AI 算出完全一致的數字。
- **品質守門前置、異常隔離不遺失**：完整承襲 Part A 的隔離機制（`fact_order_quarantine`、終止狀態守門、`updated_at` 水位與 Inferred Product 推斷列），並納入 Part B 實測整理出的 PySpark／Delta CI 紅線，異常資料分流隔離並告警，絕不靜默丟棄，也不汙染分析層。
- **按 SLA 與 CU 成本務實選型、拒絕過度設計**：緊扣「分鐘級」需求與日均萬筆訂單量級，優先採用省 Fabric Capacity Unit (CU) 且共用清洗邏輯的微批次設計，並訂定可量化的演進門檻，避免過早維護雙引擎架構。

---

## 2. 整體系統架構圖與分層職責

### 2.1 整體架構圖

```mermaid
flowchart LR
    subgraph SRC["資料來源層"]
        OLTP["訂單系統 / CDC 事件流<br/>(下單、付款、完成、取消)"]
        BATCH["主檔與外部批次<br/>(members / products / fx_rates)"]
        DOCS["業務規則與指標文件<br/>(DQ-15 IFRS 15 / DQ-18 匯率 / 術語字典)"]
    end

    subgraph ING["擷取與編排層 (Microsoft Fabric)"]
        DF["Data Factory Pipeline<br/>(每日批次排程與相依觸發)"]
        ES["Eventstream<br/>(訂單狀態事件即時接入)"]
    end

    subgraph ONELAKE["OneLake 統一儲存層 (Delta Parquet)"]
        BRZ["Bronze Lakehouse<br/>原始檔與事件原樣落地<br/>(Append-only, 支援冪等重跑)"]
        SLV["Silver Lakehouse (PySpark)<br/>Spark DECIMAL 匯率 / NTD→TWD<br/>coupon -1→NULL / +08:00 時區<br/>終止狀態守門 + dim_member SCD2<br/>+ 財務 DQ Gate"]
        QRT["Quarantine 隔離區<br/>fact_order_quarantine<br/>(×1000倍 / 負數金額異常)"]
        GLD["Gold Serving Layer (Warehouse)<br/>實體星型表: fact_order / dim_member /<br/>dim_product / dim_date<br/>認證視圖: vw_ai_order_metrics (AI 專用)<br/>稽核視圖: vw_fact_order_all (僅稽核角色)"]
        RT["Speed Layer (Delta)<br/>Spark Job (Trigger.availableNow)<br/>每 3~5 分鐘共用清洗微批次<br/>rt_order_events_monitor"]
    end

    subgraph GOV["語意契約、安全與治理層"]
        CAT["統一指標契約 (Git + CI)<br/>metrics_catalog.yaml + Golden SQL<br/>(BI vs AI 自動口徑對帳)"]
        SEM["Power BI Semantic Model<br/>(Direct Lake 綁實體星型表<br/>+ 模型層 DAX RLS / OLS)"]
        SEC["安全與目錄治理<br/>Microsoft Purview 業務字典<br/>Entra ID OBO 透傳<br/>Warehouse SQL RLS・CLS・DDM"]
    end

    subgraph APP["消費與應用層"]
        PBI["每日批次 BI 報表<br/>(Power BI Direct Lake<br/>Workspace 僅限 Viewer)"]
        RTD["準即時營運看板<br/>(Power BI DirectQuery over<br/>SQL Analytics Endpoint, 1~5分刷新)"]
        AI["Text-to-SQL / RAG 問數服務<br/>(Orchestrator / Fabric Data Agent)<br/>sqlglot AST 守門 + 規則/LLM 雙層評測"]
    end

    BATCH --> DF --> BRZ
    OLTP --> ES --> BRZ
    BRZ --> SLV
    BRZ --> RT

    SLV -- "未過財務 DQ Gate" --> QRT
    SLV -- "通過 DQ Gate" --> GLD
    QRT -. "稽核視圖合併" .-> GLD
    GLD -. "每日批次對帳與次日校正" .-> RT

    GLD -- "實體星型表 (無 View / 無 SQL RLS)" --> SEM
    GLD -- "認證視圖 vw_ai_order_metrics" --> AI
    CAT -. "同步口徑定義與 CI 對帳" .-> SEM
    CAT -. "注入指標契約與 Few-shot" .-> AI
    SEC -. "Entra ID OBO + SQL RLS/CLS/DDM" .-> GLD
    SEC -. "欄位中文字典與血緣" .-> AI

    SEM --> PBI
    RT --> RTD
    DOCS --> AI
```

### 2.2 各元件與分層職責

| 層級／元件 | 採用 Fabric 元件 | 核心職責與 Part A／Part B 邏輯對應 |
|---|---|---|
| **擷取層（批次）** | Data Factory Pipeline | 每日定時抽取 `members`、`products`、`fx_rates` 與日結增量檔，管理上下游相依、失敗重試與監控告警。 |
| **擷取層（串流）** | Eventstream | 接收訂單系統 CDC／事件匯流排的即時狀態變更，以零程式碼原生寫入（Append-only）落地至 Bronze Lakehouse Delta 表，作為單一不可變事件日誌。 |
| **Bronze 層** | Lakehouse (Delta) | 原始資料原樣留存（含 `_ingested_at`、`_batch_id`、`_source_file`），確保規則修正（如財務確認 DQ-08／DQ-15 後）皆可從頭冪等重跑。 |
| **Silver 層** | Lakehouse + PySpark (Spark Job Definition) | 執行確定性清洗、去重與業務不變量檢核（採 **Spark 原生 `DECIMAL(18,2)`／`DECIMAL(18,6)`**，避免 Python `Decimal` UDF 序列化瓶頸）：<br>1. 時區正規化（UTC `Z` 與斜線格式統一轉 `Asia/Taipei +08:00`）、幣別 `NTD → TWD`、`fx_rates` 自動補齊本幣 `TWD = 1.0` 並以 `LEFT JOIN` 依 `order_date_tw` 採 `amount * rate` 換算。<br>2. 哨兵值清洗：`coupon_discount = -1.0 → NULL`（標記 `is_coupon_missing = 1`）、`birth_date = 1900-01-01 → NULL`（Type 1 跨快照回補）、`city = 'N/A' → NULL`（防退化保護）。<br>3. 增量與狀態守門：批次內依 `updated_at_tw` 去重；Delta `MERGE` 強制水位條件 `s.updated_ts > t.updated_ts`（擋 `day2` 25 筆過期事件）；終止狀態守門阻擋 `cancelled → paid`（擋 `day3` 20 筆）。<br>4. 維護 `dim_member` SCD Type 2（`LEAD(valid_from)` 左閉右開關帳、`attr_hash` 抑制無異動版、確定性雜湊 `member_sk`）與 `dim_product` Inferred 推斷列（保住 120 筆 `P9xxxx` 孤兒單）；**DQ Gate** 將異常單（40 筆 ×1,000 倍、50 筆負數）分流寫入 `fact_order_quarantine`。 |
| **Gold 層** | Fabric Warehouse | 對外唯一分析服務層，提供兩種明確分流物件：<br>• **實體星型表**（`fact_order`、`dim_member`、`dim_product`、`dim_date`）：維持 `1 row per order_id` 與全狀態原額，`member_sk` 已於寫入時完成下單日 Point-in-Time 綁定，專供 **Direct Lake Semantic Model** 直接讀取。<br>• **認證／稽核 SQL 視圖**：`gold.vw_ai_order_metrics`（AI 問數專用防呆寬表，去 PII）、`gold.vw_order_bi_enriched`（分析師 SQL 查詢寬表）、`gold.vw_fact_order_all`（含隔離區共 112,060 筆，**嚴限稽核對帳角色**）。 |
| **Speed Layer** | Lakehouse + Spark Job (`Trigger.availableNow=True`) | 每 **3～5 分鐘**排程增量消費 Bronze 新事件，**複用 Silver 共用 PySpark 清洗模組**寫入 Delta 監控表 `rt_order_events_monitor`；定位為**營運趨勢與異常取消告警**（非財務結算依據），當日未收盤匯率暫用前日參考價（LOCF），每日由 Gold 批次完成對帳與最終一致性校正。 |
| **準即時看板消費** | Power BI (DirectQuery over Lakehouse SQL Analytics Endpoint) | 透過 SQL Analytics Endpoint 直連 `rt_order_events_monitor` 並設定 1～5 分鐘頁面自動重新整理（註記 SQL Analytics Endpoint metadata 同步存在秒～數十秒延遲，完全符合分鐘級 SLA）。 |
| **語意與治理層** | Power BI Semantic Model (Direct Lake) + Git `metrics_catalog.yaml` + Microsoft Purview | Semantic Model 採 Direct Lake 直讀 Gold 實體星型表並內建模型層 DAX RLS／OLS；`metrics_catalog.yaml` 以 Git 版控統一對齊 BI 與 AI 口徑；Purview 管欄位中文業務字典與血緣；Entra ID OBO 負責端對端身份透傳。 |
| **AI 問數層** | 自建 Orchestrator / Fabric Data Agent | 結合認證視圖 `vw_ai_order_metrics`、指標契約與 RAG 業務文件（DQ-15／DQ-18），搭配 `sqlglot` AST 靜態閘門與規則／LLM 雙層評測守門。 |

### 2.3 承襲 Part B 的 Silver／Gold 工程護欄（CI/CD 必驗紅線）

延續 [Part B 審查報告](../part_b/docs/code_review_report.md) 實測揭露的 AI 生成程式碼高危缺陷，所有部署至 Fabric Silver／Gold 的 PySpark Job 均須通過以下 4 條自動化 CI 閘門方可合入 `main`：

1. **匯率與參照防丟單契約**：必驗 `amount * rate`（非除法）、以 `order_date_tw` 對齊匯率、`fx_rates` 與 `dim_product` 強制 `LEFT JOIN`、本幣 `TWD = 1.0` 自動補齊與 `NTD → TWD` 正規化（攔截 B-01、B-02、B-05、B-07、B-08）。
2. **SCD2 與 PIT 不變量斷言**：每次寫入 `dim_member` 後自動驗證 Part A 的 5 條 SQL 不變量（單一 `is_current`、無重疊無斷層、零無異動版本膨脹、PIT Join 零倍增，攔截 B-03、B-04）。
3. **Delta `MERGE` 水位與隔離寫出契約**：強制檢查 `whenMatchedUpdateAll(condition="s.updated_ts > t.updated_ts")` 冪等／防亂序條件，並驗證 `bad` 異常分流必須落表至 `fact_order_quarantine`（攔截 B-06、B-09）。
4. **效能靜態掃描紅線**：禁止在事實表或維度大表使用 `.collect()`、`.toPandas()` 或 Python UDF 處理金流計算，改用分散式聚合與原生 Spark SQL 運算，杜絕正式環境 Driver OOM（攔截 B-10）。

---

## 3. 關鍵架構取捨論證

### 取捨一：Lakehouse vs Warehouse，以及 Direct Lake 權限分流

- **決策**：**Bronze／Silver 與 Speed Layer 採用 Lakehouse（PySpark）；Gold Serving Layer 採用 Fabric Warehouse（T-SQL）；並且刻意切開 BI（Direct Lake 讀實體表＋模型層 RLS）與 Text-to-SQL（Warehouse 認證視圖＋SQL 層 RLS／CLS／DDM）兩條存取路徑。**
- **判斷依據**：
  1. **計算引擎適配度**：Bronze／Silver 涉及半結構化事件、複雜 SCD Type 2 歷史區間、跨快照生日回補、多規則 DQ Gate 與隔離分流，PySpark 在表達力與單元測試覆蓋率上遠優於純 T-SQL；而 Gold 服務分析師與 Text-to-SQL，Warehouse 提供完整多表 ACID Transaction、原生效能優化器與完整的 SQL RLS／CLS／DDM。
  2. **主動避開 Microsoft Fabric Direct Lake 的「靜默退化（DirectQuery Fallback）」陷阱**：Direct Lake 的極致效能來自直接將 OneLake Delta Parquet 載入 VertiPaq 記憶體。在 Fabric 實務中，若 Direct Lake 語意模型綁定**非實體化 SQL View**，或在 SSO 連線下命中 **Warehouse 層級 SQL RLS／CLS／DDM**，引擎會強制退化回 DirectQuery（嚴重模式甚至報錯），喪失 Direct Lake 優勢。
  3. **Workspace 角色防繞過原則**：在 Power BI／Fabric 中，任何擁有 Workspace **Admin／Member／Contributor** 權限的使用者都會**繞過 Semantic Model RLS**。
- **具體分流與代價緩解**：
  - *BI 路徑*：Power BI Semantic Model（Direct Lake）直接綁定 Gold **實體星型 Delta 表**（不透過 SQL View、不對 BI 連線觸發 SQL RLS），在 Semantic Model 內以 DAX `USERPRINCIPALNAME()` 實作 RLS／OLS，終端業務使用者於 Workspace 嚴格限定為 **Viewer**。
  - *Text-to-SQL／SQL 路徑*：僅授權存取 Gold Warehouse 的認證視圖 `gold.vw_ai_order_metrics`，由 Warehouse 執行 SQL RLS／CLS／DDM，且完全隔離 OneLake 底層檔案路徑（僅 ETL Service Principal 可存取 Bronze／Silver 檔案），防止繞過安全策略。

---

### 取捨二：準即時鏈路選型（Spark `Trigger.availableNow` 微批次 vs 常駐 Streaming vs Eventhouse／KQL）

- **決策**：**一期採用「Eventstream 原生落地 Bronze Delta → Spark Job (`Trigger.availableNow=True`) 每 3～5 分鐘排程微批次」；暫不採用 7×24 常駐 Spark Streaming，亦不於一期引入 Eventhouse（KQL）。**
- **判斷依據**：
  1. **緊扣「分鐘級」真實 SLA 與 Fabric CU 成本紀律**：
     - 題目明確要求「**分鐘級**」儀表板而非亞秒級監控；旅遊訂單規模為日均數千至數萬筆，且夜間離峰流量極低。
     - 若採 7×24 常駐 Spark Structured Streaming（`processingTime='1 minute'`），即使半夜零訂單也持續佔用 Spark Executor 消耗 Fabric CU；改採 **Eventstream 原生無程式碼落地 Bronze + `Trigger.availableNow=True` 每 3～5 分鐘排程增量跑完即釋放**，延遲穩在 3～5 分鐘內且大幅節省 CU。
  2. **消滅 Lambda 雙引擎口徑漂移**：若一期即上 Eventhouse（KQL），團隊必須同時維護 PySpark（批次）與 KQL Update Policy（即時）兩套清洗規則（幣別 `NTD→TWD`、`-1.0` 哨兵、`cancelled→paid` 守門），極易發生「即時看板數字與隔日 BI 對不起來」的信任危機。採微批次可讓批次與準即時**直接 import 同一份 PySpark 清洗套件**。
- **承擔的代價與緩解**：
  - *代價 1（冷啟動與小檔案）*：排程微批次有每次 Spark 冷啟動時間（約 15～45 秒），且高頻小批寫入易產生 Delta 小檔案（Small Files Problem）。
  - *緩解 1*：啟用 Fabric Starter Pool 縮短啟動時間，並對監控表開啟 Delta `Optimize Write`／`Auto Compaction`＋每日離峰執行 `OPTIMIZE` 與 `VACUUM`。
  - *代價 2（即時匯率與查詢同步延遲）*：當日外幣匯率若尚未收盤，金額會暫採前日收盤匯率（LOCF）；且 SQL Analytics Endpoint 同步 Delta metadata 有秒～數十秒延遲。
  - *緩解 2*：看板頁首明示「即時營運趨勢參考（未收盤外幣採前日參考匯率），財務結算以次日 Gold 批次為準」。
- **明確演進門檻**：當未來業務要求滿足以下任一條件時，即無縫在 **Eventstream 下游分叉掛接 Eventhouse（KQL）＋ Real-Time Dashboard ＋ Fabric Activator**，並開啟 **OneLake Availability** 自動將事件同步回 OneLake，無須推翻既有架構：
  1. 儀表板或異常取消告警延遲收緊至 **< 30 秒**；
  2. 需要複雜時間滑動視窗偵測（例如「5 分鐘內單一通路取消率暴增 > 3 倍」即時推播至 Teams／客服系統）；
  3. 日事件量突破 **千萬級**，使 3～5 分鐘微批次與 DirectQuery 查詢延遲無法負荷。

---

### 取捨三：語意層落地位置與 BI／AI 單一口徑治理

- **決策**：**採「實體中性事實表 ＋ 雙層語意分工 ＋ Git 單一契約對帳」——Gold 實體表固化已確定的原子事實，BI 聚合指標收斂於 Power BI Semantic Model，Text-to-SQL 走專屬認證視圖 `gold.vw_ai_order_metrics`，兩者由 Git 版控的 `metrics_catalog.yaml` 同步約束。**
- **判斷依據（以 Part A 實測數據佐證）**：
  在 Part A 模型中，為了同時支撐「營收分析」與「取消率分析（`cancelled / 全部訂單`）」，`fact_order` 保留全部 4 種訂單狀態且金額不歸零，其 `net_amount_twd` 嚴格代表「**扣除折價券後的訂單淨額（Net of Coupon）**」，而非「淨營收」：
  - `paid`（49,710 筆）＋ `completed`（29,611 筆）＝ **79,321 筆**，淨額合計 **215.59 億 TWD**（`21,559,143,377.38`）
  - `created`（17,800 筆）＋ `cancelled`（14,849 筆）＝ **32,649 筆**，淨額合計 **89.03 億 TWD**（`8,902,733,877.07`，其中 `created` 48.48 億、`cancelled` 40.54 億）
  - 此外，旅遊業認列營收還涉及 **[DQ-15] IFRS 15 出發日認列口徑**（截至 2026-07-03，`completed` 全額為 80.37 億，疊加已出發條件僅 19.68 億，差異達 **-75.5%**）以及 **[DQ-18] 匯率基準日口徑**，皆屬待業務最終拍板之口徑。

  **為何不能只放 Power BI 層，也不能硬寫死在 `fact_order` 物理表？**
  - 若業務口徑只寫在 Power BI DAX，當 Text-to-SQL 直接對 `fact_order` 產 SQL 時，LLM 極易將 `net_amount_twd` 誤認為淨營收並全表加總，**單一查詢就會灌水 89.03 億 TWD（膨脹 +41.3%）**，導致 BI 與 AI 結果嚴重打架。
  - 若將未定案的營收認列規則硬寫死在 `fact_order` 物理表（例如把 `cancelled` 金額歸零或預先過濾 `created`），將破壞取消金額分析，且日後業務修改 IFRS 15 口徑時必須重跑歷史全量表。
- **承擔的代價與緩解**：
  - *代價*：同時維護 Power BI Semantic Model（DAX）與 Warehouse AI 認證視圖，若靠人工各自修改，久了仍可能出現定義漂移。
  - *緩解*：
    1. 以 Git 版控的 `semantic/metrics_catalog.yaml` 作為唯一定義來源（Single Definition Source），透過 CI 檢查認證視圖與 Semantic Model（TMDL）定義一致，並於每次發版執行 **BI vs AI 黃金指標對帳測試（誤差容忍度 = 0.00）**。
    2. 針對高頻固定 KPI（如月度實收業績、取消率），架構亦保留未來讓 **Fabric Data Agent** 直接呼叫 Power BI Semantic Model（DAX）的互補路徑，而彈性探索與明細查詢持續走認證視圖。

---

## 4. Text-to-SQL 可信度工程配套

要讓自然語言問數達到生產級可信度，不能只靠 Prompt 工程，必須在資料平台建立**語意層、元資料、權限與執行護欄、雙層評測閉環**四項具體可交付的工程產出物。

### 4.1 語意層配套：「AI 專用認證視圖」與「版本控管指標契約」

1. **AI 專用認證視圖 `gold.vw_ai_order_metrics`（嚴格對齊 [Part A DDL](../part_a/sql/ddl.sql) 真實欄位）**
   - 預先完成 `fact_order` 與 `dim_date`（下單日／出發日／更新日三角色）、`dim_member`（強制走下單時點 SCD2 `member_sk`，杜絕 AI 自行用 `member_id` join 導致多版本倍增）、`dim_product` 的關聯。
   - **刻意排除會員 PII**（`member_name`、`birth_date` 不進入 AI 視圖），從 Schema 層即做到最小揭露。
   - **重命名易混淆欄位並預拆標準條件金額**，從源頭封死 LLM 漏寫 `WHERE order_status ...` 的錯誤；同時**不在 View 內寫死 `SYSDATETIMEOFFSET()`**，保留 `departure_date` 供查詢依報表基準日（as-of date）動態篩選，避免歷史月報隨查詢當天日期漂移：

```sql
CREATE OR ALTER VIEW gold.vw_ai_order_metrics AS
SELECT
    f.order_id,
    -- Role-Playing dim_date（全部為台北時間 +08:00）
    od.full_date                                                        AS order_date_tw,
    od.year_month                                                       AS order_year_month,
    od.is_weekend                                                       AS order_is_weekend,
    dd.full_date                                                        AS departure_date,
    ud.full_date                                                        AS updated_date_tw,
    f.channel,
    f.order_status,
    f.quantity,
    -- 明確更名，消除「net_amount_twd = 淨營收」的語意陷阱
    f.gross_amount_twd                                                  AS order_gross_twd,
    f.net_amount_twd                                                    AS order_net_of_coupon_twd,
    -- 預先計算標準條件金額，避免 AI 自行拼湊 CASE WHEN 漏濾狀態
    CASE WHEN f.order_status IN ('paid', 'completed')
         THEN f.net_amount_twd ELSE CAST(0.00 AS DECIMAL(18, 2)) END    AS paid_gmv_twd,
    CASE WHEN f.order_status = 'completed'
         THEN f.net_amount_twd ELSE CAST(0.00 AS DECIMAL(18, 2)) END    AS completed_order_net_twd,
    CASE WHEN f.order_status = 'cancelled'
         THEN f.net_amount_twd ELSE CAST(0.00 AS DECIMAL(18, 2)) END    AS cancelled_amount_twd,
    CASE WHEN f.order_status = 'cancelled' THEN 1 ELSE 0 END            AS is_cancelled,
    f.coupon_discount_twd,
    f.is_coupon_missing,
    -- 歷史正確歸因（下單當下 SCD2 版本，不含姓名/生日 PII）
    m.member_id,
    m.member_level                                                      AS member_level_at_order,
    COALESCE(m.city, 'Unknown')                                         AS member_city_at_order,
    m.has_source_conflict                                               AS member_has_source_conflict,
    -- 產品維度屬性（保留孤兒推斷標記）
    p.product_id,
    p.product_name,
    p.product_type,
    p.destination_country,
    p.destination_city,
    p.is_inferred                                                       AS product_is_inferred
FROM gold.fact_order        f
INNER JOIN gold.dim_date    od ON f.order_date_key     = od.date_key
INNER JOIN gold.dim_date    dd ON f.departure_date_key = dd.date_key
INNER JOIN gold.dim_date    ud ON f.updated_date_key   = ud.date_key
INNER JOIN gold.dim_member  m  ON f.member_sk          = m.member_sk
INNER JOIN gold.dim_product p  ON f.product_sk         = p.product_sk;
```

2. **Git 版控指標契約 `semantic/metrics_catalog.yaml` 與 Golden Few-shot SQL 庫**
   - 維護 30～50 組經分析師簽核的「高頻業務問句 ↔ 認證 SQL」範例，供 Orchestrator／Fabric Data Agent 動態檢索（RAG Few-shot），並強制納入**負面約束（Negative Constraints）**：

```yaml
metrics:
  - name: paid_gmv_twd
    aliases: ["已付款營收", "實收業績", "有效訂單淨額", "GMV"]
    source_view: gold.vw_ai_order_metrics
    expression: "SUM(paid_gmv_twd)"
    notes: "僅含 paid 與 completed 狀態，已排除 created 與 cancelled；已扣除折價券。"

  - name: recognized_revenue_twd
    aliases: ["認列營收", "IFRS 15 營收", "已出發營收"]
    source_view: gold.vw_ai_order_metrics
    expression: "SUM(CASE WHEN order_status = 'completed' AND departure_date <= :as_of_date THEN order_net_of_coupon_twd ELSE 0 END)"
    notes: "對應 Part A DQ-15；須明確帶入報表基準日 :as_of_date（預設為最新資料水位日），不可寫死系統當日導致歷史查詢漂移。"

  - name: cancellation_rate
    aliases: ["取消率", "訂單取消率"]
    source_view: gold.vw_ai_order_metrics
    expression: "CAST(SUM(is_cancelled) AS FLOAT) / NULLIF(COUNT(*), 0)"
    notes: "分子為 cancelled 訂單數，分母為全部有效訂單數。"

negative_constraints:
  - "嚴禁對 order_net_of_coupon_twd 全表加總來回答『營收』或『業績』；該欄位包含 created 與 cancelled（合計 89.03 億 TWD）。"
  - "計算『平均折價券金額』時，必須明確區分並加上 WHERE is_coupon_missing = 0（若問『有用券平均折扣』須再加 coupon_discount_twd > 0）。"
  - "查詢會員等級／城市業績時，預設使用 member_level_at_order / member_city_at_order（下單當時版本）；僅在使用者明確要求『會員目前最新等級』時才另查 dim_member (is_current = 1)。"
  - "嚴禁查詢 fact_order_quarantine 或 vw_fact_order_all，除非提問者具稽核權限且明確詢問『異常隔離訂單』。"
  - "當使用者僅問『營收』未指定口徑時，預設回覆 paid_gmv_twd 並於回答中標注口徑，同時提示是否改查已出發認列營收（DQ-15）。"
```

### 4.2 元資料與詞彙映射配套（Schema Linking + RAG 知識庫）

針對 Part A 真實資料內容建置三份機器可讀元資料，避免 LLM 猜錯中文值域或複合業務詞：

1. **Microsoft Purview 欄位級業務字典（同步至 SQL Extended Properties）**：為 `vw_ai_order_metrics` 每個欄位補齊繁體中文別名、單位（TWD）、時區（UTC+8 台北時間）與計算公式。
2. **低基數值域白名單與業務同義詞表 `semantic/value_synonyms.yaml`**（全數對應 Part A 真實值域）：
   - 固化精確枚舉值：`order_status ∈ {'created', 'paid', 'completed', 'cancelled'}`、`channel ∈ {'web', 'app', '門市', '電銷'}`、`member_level_at_order ∈ {'一般', '銀卡', '金卡', '白金'}`、`product_type ∈ {'團體旅遊', '自由行', '機票', '訂房', '票券', 'Unknown'}`、`destination_country ∈ {'台灣', '日本', '韓國', '泰國', '越南', '土耳其', '法國', '義大利', '美國', 'Unknown'}`。
   - 建立複合詞與口語映射索引，防堵真實問句翻譯錯誤：
     - 「**日本團**」→ `destination_country = '日本' AND product_type = '團體旅遊'`（而非只篩國家或誤猜 `'JP'`）；
     - 「**線上通路**」→ `channel IN ('web', 'app')`、「**線下通路**」→ `channel IN ('門市', '電銷')`；
     - 「**白金卡／白金會員**」→ `member_level_at_order = '白金'`（避免寫成 `'白金卡'` 或 `'Platinum'` 查無資料）。
3. **RAG 業務規則知識庫（Markdown 切片索引）**：將 Part A 品質報告的決策紀錄（如 DQ-15 IFRS 15 認列差異、DQ-18 匯率基準日、90 筆異常單隔離原則、118 個 `P9xxxx` 推斷商品）結構化建索引，讓 AI 不只給數字，還能準確解釋「為何取消單未計入實收業績」或「為何部分產品顯示 `Unknown`」。

### 4.3 權限與執行安全護欄（Security & Guardrails）

| 防線 | 具體建置內容 | 防範風險 |
|---|---|---|
| **身份透傳（Delegated Identity）** | AI 問數服務執行 SQL 必須透過 **Entra ID On-Behalf-Of (OBO)** 以提問者本人身份連線 Warehouse，自動套用該使用者的 SQL RLS（如所屬事業群／通路／地區）與 CLS／DDM；**嚴禁以高權限 Service Principal 代查**。若走 Semantic Model 輔助路徑，亦須限制使用者為 Workspace **Viewer**。 | 防止 Prompt Injection 越權套出全公司財務數據或會員個資。 |
| **Schema 最小授權隔離** | AI 專用查詢角色僅授予 `gold.vw_ai_*` 視圖的 `SELECT` 權限，明確 **DENY** `bronze.*`、`silver.*`、`fact_order_quarantine`、`vw_fact_order_all` 與含 PII 的 `dim_member` 原表。 | 防止 AI 撈到未清洗原檔、會員個資或 90 筆財務異常單（109.9 億灌水風險）。 |
| **SQL 執行前 AST 靜態閘門** | 於 Orchestrator 整合 `sqlglot` 解析生成 SQL 之抽象語法樹（AST），強制檢查：<br>1. 僅允許單一 `SELECT`（含 CTE），阻擋所有 DDL／DML、多語句分號注入與系統預存程序。<br>2. 嚴格驗證所有引用表名皆在認證視圖白名單內。<br>3. 未含聚合的明細查詢自動補上 `TOP 500`，連線強制設定 Query Timeout（30 秒）。 | 阻擋惡意指令注入與失控的笛卡爾積查詢拖垮共用 Fabric CU。 |
| **強制可追溯輸出與拒答機制** | 回答模板固定附帶四項資訊：**套用的指標口徑說明、資料最新水位時間（如 `2026-07-03`）、實際執行的 SQL（可展開驗算）、是否涉及隔離／衝突資料提示**；若提問超出 Schema（如詢問「毛利率」但無成本欄位），強制拒答並說明缺漏欄位。 | 讓業務端可即時驗算、建立信任，消除黑箱幻覺。 |

### 4.4 評估守門與持續回饋機制（Evaluation Gate & Feedback Loop）

1. **CI/CD 離線黃金評測集（Golden Benchmark，至少 50 題）**
   每次修改視圖、指標契約、Prompt 或升級底層 LLM 前必跑自動化回歸測試，題庫涵蓋 5 大高危類別（直接由 Part A 實測陷阱衍生）：
   - **標準聚合與時間維度題**：月度趨勢、通路拆分、週末 vs 平日訂單量（驗 `order_is_weekend`）。
   - **口徑陷阱題**：如問「6 月淨營收」→ 驗絕不誤加 `cancelled`／`created` 的 89.03 億 TWD。
   - **缺失值與分母陷阱題**：如問「平均折扣金額」→ 驗正確排除 `is_coupon_missing = 1` 且分母定義無偏差。
   - **SCD2 歷史歸因題**：如問「5 月各會員等級貢獻」→ 驗走 `member_level_at_order`（而非最新等級，避免 7,426 筆 / 20.47 億 TWD 歷史歸因錯置）。
   - **模糊題與越界拒答題**：如問「毛利率」或「哪位客戶買最多（涉 PII）」→ 驗正確拒答或反問口徑，絕不捏造數字。

2. **雙層自動評分守門（規則層 ＋ LLM-as-a-Judge 層）**
   - **規則層（確定性守門，上線門檻 100%）**：
     1. AST 安全白名單與 SQL 可執行性檢查；
     2. **宣稱結果 vs 實際執行結果數值比對**：獨立重新執行生成之 SQL，比對回答所宣稱數值與真實查詢結果（容忍誤差 `<= 0.01`），直接抓出「SQL 寫對但 LLM 報錯數字」或「未執行就編造數字」的幻覺。
   - **LLM-as-a-Judge 層（語意與忠實度守門，上線門檻 >= 95%）**：
     採固定評分 Rubric（建議採跨家族模型盲測以降低同源偏好），逐題檢核：(a) **SQL 語意正確性**（是否符合 `metrics_catalog.yaml` 的狀態排除、時間基準與 SCD2 歸因規範）；(b) **解釋忠實度**（自然語言推論、比較方向與摘要是否 100% 忠於實際查詢結果，無過度解讀或遺漏口徑前提）。
   - *註：本節所述之「規則層＋LLM-as-a-Judge 雙層自動化評分守門」已於**進階模組 E** 建置完整可執行程式、Judge Prompt、評分 Rubric 與錯誤回流語意層改善方案。*

3. **線上觀測與錯題回流（Observability）**
   - 完整紀錄每次問答的 `user_question`、`generated_sql`、`execution_status`、`latency_ms`、`row_count` 與使用者讚／倒讚回饋（去敏後存檔）。
   - 每日自動彙整執行失敗與倒讚樣本，每週由資料工程師與分析師覆核：屬於口語別名缺漏者補進 `value_synonyms.yaml`，屬於指標歧義者修訂 `metrics_catalog.yaml`，屬於經典錯題者納進 Golden Benchmark 防止未來回歸。

---

## 5. AI 協作與個人判斷標注

依據考題第 12 點要求，本設計文件係透過多輪「AI 產生初稿／查證規格 → 本人比對 Part A／B 實作並批判性修正」完成，明確分工如下：

| 區塊 | 由 AI 協助產出的部分 | 由本人驗證、糾錯與工程判斷主導的部分 |
|---|---|---|
| **架構初稿與 Fabric 規格查證** | 彙整 Microsoft Fabric 元件命名與技術機制（Eventstream、Spark `Trigger.availableNow`、Direct Lake Fallback 條件、Fabric Data Agent OBO 行為），起草初版架構圖與文件骨架。 | 1. 親自跨查 [Part A DDL](../part_a/sql/ddl.sql) 與 `part_a/output/warehouse.db`，抓出 AI 初稿中 4 處與實作衝突的錯誤並全數修正：捏造欄位名（`member_tier`／`region`／`product_category` 及漏 `JOIN dim_date`）、編造「查不到 `'JP'`」假例（實測 `destination_country` 本就存中文 `'日本'`）、在 SQL View 寫死 `SYSDATETIMEOFFSET()` 破壞歷史查詢重現性，以及在 Fabric PySpark 誤寫 Python `Decimal`（改為原生 `DECIMAL(18,2)`）。<br>2. 將 [Part B](../part_b/docs/code_review_report.md) 實測的 4 條 PySpark／Delta CI 紅線納入平台治理主幹。 |
| **三大架構取捨論證** | 整理 Lakehouse vs Warehouse、Spark 微批次 vs Eventhouse、以及單雙入口語意層的技術優缺點對照表。 | 1. **解決 Direct Lake Fallback 衝突**：拍板採「方案 A 雙入口分流」——BI Direct Lake 直讀 Gold 實體星型表搭配模型層 DAX RLS（且 Workspace 僅限 Viewer），Text-to-SQL 走 Warehouse 認證視圖搭配 SQL RLS／CLS／DDM，並以 Git `metrics_catalog.yaml` ＋ CI 對帳鎖定單一口徑。<br>2. **準即時選型與 CU 紀律**：拍板採「1A：`Eventstream → Bronze Delta + Spark Trigger.availableNow`（3～5 分鐘微批次）」，拒絕 7×24 常駐 Spark CU 浪費與一期雙引擎維護，並訂定 `< 30 秒`／Fabric Activator／千萬事件的 Eventhouse 演進門檻。<br>3. **以 Part A 真實風險定錨**：堅持維持中性星型物理表，以實測 89.03 億（+41.3%）灌水風險與 DQ-15（-75.5%）佐證雙層語意分工。 |
| **Text-to-SQL 配套與模組 E 聯動** | 協助撰寫 `vw_ai_order_metrics` T-SQL 與 `metrics_catalog.yaml` 結構範例。 | 1. 決定在認證視圖直接剔除會員 PII 並改以實測真實詞彙（`日本團`、`線上通路`、`白金`）建置值域與同義詞白名單。<br>2. 確立 Entra ID OBO（禁 Service Principal 代查）＋ `sqlglot` AST 白名單 ＋ 規則／LLM 雙層評測守門為上線硬門檻，並選擇 **進階模組 E** 實際落地該評分守門原型，使 Part A～C 與模組 E 形成完整閉環。 |
