# Module E｜語意層、元資料與平台架構改善建議（從源頭根絕錯誤）

評分守門機制（Evaluation Gate）本質上是**事後防線（Detection）**；要讓 Text-to-SQL 問數服務在生產環境長期可信，必須將守門抓出的每一類錯誤型態回流至資料平台與語意層，轉化為**事前防呆（Prevention by Construction）**。

本文件依據模組 E 守門實測抓出的 **5 大核心錯誤型態（E1～E5）** 與 **1 類資料／品質隱患（E6）**，提出具體可落地、且已在本目錄實作驗證的工程產出物。

---

## 1. 錯誤型態總覽與根治對應矩陣

| 錯誤編號 | 錯誤型態 | 命中案例 | 實測衝擊規模 | 原攔截層級 | 源頭根治要建什麼東西 |
|---|---|---|---|---|---|
| **E1** | 漏套權威指標過濾條件（營收／淨營收未排除 `cancelled`） | **A02, A12** | A02 高估 **+3,123.9 萬（+21.4%）**；A12 五、六月分別高估 **+1.02 億（+19.9%）／+1.04 億（+21.3%）** | LLM Judge (D1) | 認證語意視圖 [`vw_ai_order_metrics.sql`](../semantic/vw_ai_order_metrics.sql) 預建 `revenue_twd` / `net_revenue_twd` ＋ [`metrics_catalog.yaml`](../semantic/metrics_catalog.yaml) 負面約束 `NC-01` |
| **E2** | 複合指標公式誤用＋解釋不忠實（以總額充當淨額且謊稱已扣折扣） | **A07** | 台南市平均淨額高估 **+401.82 元/單**（`60,945` vs 正確 `60,543`），且解釋公然說謊 | LLM Judge (D1+D3) | 視圖更名原欄為 `order_gross_amount_twd`、預建 `valid_order_net_for_avg_twd`（`cancelled` 設 `NULL` 防稀釋 `AVG` 分母）＋ `NC-02` |
| **E3** | SCD Type 2 自然鍵誤 JOIN（1:N 資料膨脹 Fan-out） | **A05** | 80 位多版本會員訂單倍增 **+2,730 列（+16.4%）**，分母膨脹 **+1.66 億**，占比由 `0.5843` 扭曲為 `0.5808` | LLM Judge (D1) | 視圖預先完成 `member_sk` PIT 展開（`member_level_at_order`）與目前屬性（`member_level_current`）；**對 AI 角色隱藏底層 `dim_member` 與 `member_sk`** ＋ `NC-03` |
| **E4** | Schema 幻覺欄位＋執行失敗未 Fail-Closed（捏造數字與誇大結論） | **A04** | SQL 引用不存在的 `f.cancel_flag` 報錯；服務憑空捏造 `0.3147`（實測 `0.1757`，誇大 **1.79 倍**）且謊稱「明顯高於其他國家」（實測僅差 `+0.22 pp`） | Rule Layer (R2+R3) + LLM Judge (D3) | 視圖預建標準 0/1 旗標 `is_cancelled` / `is_completed` ＋ 執行前 Schema/AST 欄位白名單閘門 ＋ 服務層強制 **Fail-Closed（重試上限內修不好即拒答）** |
| **E5** | SQL 正確但宣稱結果竄改／幻覺（執行層與回覆層脫鉤） | **A10** | 5/5 筆金額虛增 **+14.1%～+21.9%**、第 1／2 名顛倒、甚至違背 `ORDER BY DESC` 單調遞減 | Rule Layer (R3) | **數值通道程式化綁定（Programmatic Result Grounding）**：查詢表格與數值由後端確定性渲染，禁止 LLM 自由轉錄數字 ＋ 回覆前 R3 數值校驗器 |
| **E6** | 潛在隱患預防（單年查詢、產品名陷阱、原始旗標與子問題遺漏） | **A01, A03, A06, A08, A09** ＋ 數倉實測 | `dim_product` 100 筆中有 **90 筆** `product_name` 前綴與 `destination_country` 不符（如 `泰國行程1` 實為 `日本`）；缺 `year` 條件跨年即錯 | Advisories + 資料剖析 | 視圖補 `order_year_month`、`day_type`（`'週末'/'平日'`）；[`value_synonyms.yaml`](../semantic/value_synonyms.yaml) 明文禁止 `product_name LIKE` 篩國別；回覆層補子問題覆蓋檢查 |

---

## 2. 具體要建的四大工程產出物

### 產出物一：AI 專用認證語意視圖 [`vw_ai_order_metrics.sql`](../semantic/vw_ai_order_metrics.sql)

**核心理念：不要期待 LLM 每次都記得手寫複雜過濾與 SCD2 JOIN，而是在資料模型層把「正確路徑」變成「最省力的唯一路徑」。**

針對本次 5 大錯誤，我們已實際撰寫並驗證可執行之視圖 DDL（[`module_e/semantic/vw_ai_order_metrics.sql`](../semantic/vw_ai_order_metrics.sql)），關鍵防呆設計如下：

1. **預建已排除 `cancelled` 的可加總金額欄位（根治 E1）**：
   - `revenue_twd`：`CASE WHEN f.order_status <> 'cancelled' THEN f.amount_twd ELSE 0.0 END`
   - `net_revenue_twd`：`CASE WHEN f.order_status <> 'cancelled' THEN (f.amount_twd - f.coupon_discount_twd) ELSE 0.0 END`
   - 如此一來，無論 LLM 有沒有多寫 `WHERE order_status <> 'cancelled'`，`SUM(revenue_twd)` 與 `SUM(net_revenue_twd)` **永遠等於權威口徑**。
2. **為 `AVG()` 獨立設計 `NULL` 保護欄位並更名原始毛額（根治 E2）**：
   - 許多團隊會踩一個隱蔽陷阱：直接對 `net_revenue_twd`（內含 `cancelled = 0`）取 `AVG()`，會把取消單算進分母導致客單價被壓低 ~17%！
   - 因此本視圖刻意提供 `valid_order_net_for_avg_twd`（`cancelled` 設為 **`NULL`** 而非 `0`，SQL `AVG()` 自動忽略 `NULL`），並將原本易混淆的 `amount_twd` 明確更名為 `order_gross_amount_twd`。
3. **預先展開 SCD Type 2 歷史與當前雙版本屬性（根治 E3）**：
   - 在視圖內以 `INNER JOIN dim_member m_pit ON f.member_sk = m_pit.member_sk` 產出 `member_level_at_order`、`member_city_at_order`；同時以 `INNER JOIN dim_member m_cur ON f.member_id = m_cur.member_id AND m_cur.is_current = 'Y'` 產出 `member_level_current`、`member_city_current`。
   - **權限配套**：在資料庫層（如 Part C 的 Fabric Warehouse）僅授予 AI 查詢角色 `vw_ai_order_metrics` 的 `SELECT` 權限，**DENY 底層 `fact_order` 與 `dim_member`**，使 SCD2 自然鍵 Fan-out 在語法層完全不可能發生。
4. **補齊高頻標準旗標與語意時間／日別欄位（根治 E4 + E6）**：
   - 直接提供 `is_cancelled` (`0/1`)、`is_completed` (`0/1`)、`order_year_month` (`'2026-05'`)、`day_type` (`'週末'/'平日'`)，從源頭消滅 `cancel_flag` 幻覺欄位、單年 `month=5` 風險與 `'Y'/'N'` 未翻譯問題。

#### 實測驗證結果（已納入 [`test_gate.py`](../tests/test_gate.py) 自動化回歸測試）

將 `vw_ai_order_metrics.sql` 直接建置於 `candidate_package/module_E/warehouse/` 實測結果如下（總筆數嚴格維持 `20,000` 列，零 Fan-out）：

| 對應失敗案例 | 改查 `vw_ai_order_metrics` 之極簡 SQL（無需手寫 `cancelled` 過濾或 SCD2 JOIN） | 實測輸出 | 與權威正解比對 |
|---|---|---|---|
| **A02 (Q02)** | `SELECT ROUND(SUM(revenue_twd),0) FROM vw_ai_order_metrics WHERE order_year_month='2026-05' AND member_level_at_order='白金'` | `145,981,264` | **100% 精確**（根除 +3,123.9 萬誤差） |
| **A04 (Q04)** | `SELECT destination_country, ROUND(AVG(CAST(is_cancelled AS REAL)),4) FROM vw_ai_order_metrics GROUP BY 1 ORDER BY 2 DESC LIMIT 1` | `('台灣', 0.1757)` | **100% 精確**（根除幻覺欄位與偽造 0.3147） |
| **A05 (Q05)** | `SELECT ROUND(SUM(CASE WHEN member_level_at_order IN ('金卡','白金') THEN revenue_twd ELSE 0 END)/SUM(revenue_twd),4) FROM vw_ai_order_metrics` | `0.5843` | **100% 精確**（根除 +2,730 列倍增） |
| **A07 (Q07)** | `SELECT member_city_at_order, ROUND(AVG(valid_order_net_for_avg_twd),0) FROM vw_ai_order_metrics GROUP BY 1 ORDER BY 2 DESC LIMIT 1` | `('台南市', 60543.0)` | **100% 精確**（根除 +402 元漏扣折扣） |
| **A10 (Q10)** | `SELECT product_name, ROUND(SUM(revenue_twd),0) FROM vw_ai_order_metrics WHERE order_year_month='2026-06' GROUP BY 1 ORDER BY 2 DESC LIMIT 5` | `台灣行程77 (6,195,869)` 等前 5 名 | **100% 精確** |
| **A12 (Q14)** | `SELECT order_month, ROUND(SUM(net_revenue_twd),0) FROM vw_ai_order_metrics GROUP BY 1 ORDER BY 2 DESC` | `(5, 511196163.0); (6, 485953394.0)` | **100% 精確**（根除 >1 億誤差） |

---

### 產出物二：機器可讀權威指標契約 [`metrics_catalog.yaml`](../semantic/metrics_catalog.yaml)

將原本只存在口頭或分散文件的業務規則結構化、Git 版控，供「Text-to-SQL Prompt 注入」、「BI Semantic Model 對帳（參見 Part C）」與「LLM-as-a-Judge 裁判」**三處共用同一份真實來源**：
- 明確綁定每個業務指標名稱、同義詞（`aliases`）、對應視圖欄位與公式（`expression`）、以及是否排除 `cancelled`。
- 內建 7 條具名**負面約束（`NC-01`～`NC-07`）**，將本次實測踩過的坑固化為長期護欄（包含 `COUNT(DISTINCT member_id)` 禁改 `member_sk`、`AVG` 禁填 `0`、`year_month` 強制跨年篩選等）。

---

### 產出物三：值域白名單與資料陷阱字典 [`value_synonyms.yaml`](../semantic/value_synonyms.yaml)

1. **低基數枚舉值白名單與口語同義詞**：固化 `order_status`、`member_level_at_order`、`member_city_at_order`、`product_type`、`destination_country` 與 `is_weekend` 的精確字面值（例如「白金卡 → `白金`」、「跟團 → `團體旅遊`」、「台北 → `台北市`」），避免 LLM 猜錯中文值域導致查無資料。
2. **顯式登錄資料剖析發現的隱藏陷阱**：
   在剖析 `module_E/warehouse/dim_product.csv` 時發現，**100 筆商品中有高達 90 筆**的 `product_name` 國家前綴與 `destination_country` 不一致（例如 `P00001` 商品名稱為 `泰國行程1`，但 `destination_country` 實為 `日本`）。將此事實寫入元資料警語（`NC-06`），可杜絕未來 LLM 寫出 `WHERE product_name LIKE '日本%'` 造成嚴重錯誤。

---

### 產出物四：服務層執行護欄與數值通道隔離（根治 E4、E5 與 A03 UX 缺口）

單靠語意層無法解決 **E4（SQL 報錯卻編造答案）** 與 **E5（SQL 正確卻竄改結果）**，因此 Text-to-SQL 服務編排層（Orchestrator）必須補齊四道確定性護欄：

1. **執行前 AST 靜態驗證（Pre-Execution Gate）**：整合 SQL Parser（如 `sqlglot`）對照 Schema 白名單驗證表名、欄位名與唯讀性；像 `f.cancel_flag` 這類不存在欄位在送進資料庫前即被擋下並附帶正確欄位清單（`is_cancelled`）觸發自動修正。
2. **受限自動修正＋強制 Fail-Closed 政策**：SQL 執行失敗時，僅允許將精確 DB 錯誤訊息回餵給 LLM 重試最多 2 次；若仍失敗，**由程式碼直接回傳標準拒答訊息並記錄工單，絕對禁止進入自由文字生成階段**（從架構上消滅 A04 式憑空捏造）。
3. **程式化數值綁定（Programmatic Result Grounding，根治 A10）**：
   - 查詢回傳的結構化表格、排名與關鍵數值由後端程式直接渲染呈現（或使用具名佔位符如 `{{row_1_name}}`、`{{row_1_value}}` 由程式填入），**不讓 LLM 自由重抄數字**。
   - 若仍需 LLM 撰寫洞見摘要，摘要輸出前必經 **Deterministic Numerical Verifier（本守門 R3 延伸）** 驗證文字內引用的數字、排名與方向（如 5 月 → 6 月下降 `-4.93%`）與實際 DataFrame 完全吻合。
4. **子問題覆蓋提示與格式模板（改善 A03 / A08 表達完整度）**：
   - 針對多問句（如 Q03「各是多少？趨勢是上升還是下降？」）加入輸出檢核規則，要求明確口語回答每一個子問題並附變動幅（例：「5 月 514,607,963 元降至 6 月 489,223,194 元，呈現**下降趨勢（-4.93%）**」），並將 `is_weekend` 改讀視圖之 `day_type`（平日／週末）。

---

## 3. 與 Part C（Microsoft Fabric 平台架構）之閉環整合

本模組的交付物與 [Part C 架構設計](../../part_c/architecture_design.md) 第 4 節形成完整生產閉環：
- **發版前 CI 守門**：每次更動 `vw_ai_order_metrics.sql`、`metrics_catalog.yaml`、Prompt 或切換底層 LLM，CI Pipeline 自動執行 `python -m unittest discover -s module_e/tests -v` 與 Golden Benchmark 雙層守門（規則層門檻 **100%**、LLM Judge 層門檻 **≥ 95%**），未達標即阻擋合入 `main`。
- **上線後錯題回流**：線上使用者倒讚與執行失敗紀錄經去敏後每週覆核，屬於指標歧義者補入 `metrics_catalog.yaml`、屬於欄位缺失者擴充 `vw_ai_order_metrics.sql`、經典錯題永久納進 Golden Benchmark 防止未來回歸。
