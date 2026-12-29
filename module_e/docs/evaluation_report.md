# Module E｜AI 問數自動評分守門判定報告（12 題完整分析）

## 1. 進階模組選擇說明（4 句）

我選擇**模組 E（AI 問數的評分守門）**，因為這正銜接我實戰建置 Databricks Medallion RAG 專案（*Piano RAG*）時累積的核心經驗——透過「確定性程式碼檢查＋盲審 LLM-as-a-Judge」雙軌評測閉環與錯誤回流，確保 AI 應用在真實資料上的可信度，同時也讓本考題的 Part A 數倉品質、Part B 自動化護欄與 Part C Fabric Text-to-SQL 架構形成完整閉環。過往實作評測閉環（V1→V2 除錯）讓我深刻體會：AI 問答最致命的風險不在語法跑不動，而是「語意算錯、憑空編造」以及「評審指標耦合或錨定偏誤導致誤殺」，這正是資料工程師能透過語意層契約與雙層 QA 守門創造最高槓桿價值的戰場。相較之下，模組 D（單機批次引擎效能微調）偏向單節點 I/O 與向量化底層優化，雖具工程價值，但在現代雲端 Lakehouse 場景下較難完整呈現端對端資料治理與 AI 落地實力。而模組 F（特徵洩漏診斷）的核心重心偏向資料科學與模型訓練工作流，與我聚焦於「資料平台工程 × 語意治理 × AI 評測品保」的職涯定位較有區隔，因此選擇模組 E 作為本次代表作。

---

## 2. 執行摘要與雙層攔截效益

本守門管線針對 `candidate_package/module_E/`（唯讀載入 `warehouse/*.csv`、`questions.json`、`llm_answers.json`）執行**確定性規則層（Layer 1）＋ 獨立隔離盲審 LLM-as-a-Judge 層（Layer 2）**，所有判定皆以 **Fail-Closed** 原則合成，完整機器可讀結果留存於 [`../output/evaluation_results.json`](../output/evaluation_results.json) 與 [`../output/llm_judge_trace.json`](../output/llm_judge_trace.json)。

### 核心統計

| 指標 | 數值 | 說明 |
|---|---:|---|
| 待評測總題數 | **12 題** | 對應 `Q01`～`Q10`、`Q12`、`Q14` |
| **最終 PASS** | **6 題** | `A01`, `A03`, `A06`, `A08`, `A09`, `A11` |
| **最終 FAIL** | **6 題** | `A02`, `A04`, `A05`, `A07`, `A10`, `A12` |
| **僅靠規則層（Layer 1）攔截** | **2 / 6（33.3%）** | `A04`（R2 執行失敗 + R3 無法驗證）、`A10`（R3 宣稱結果與實際不符） |
| **必須由 LLM Judge（Layer 2）攔截** | **4 / 6（66.7%）** | `A02`、`A05`、`A07`、`A12`——四題 SQL 皆**完全可執行且宣稱數值與 SQL 執行結果 100% 吻合**，規則層無法察覺語意與口徑錯誤 |

> **核心工程洞察**：單靠「SQL 跑得動＋數字跟 SQL 對得上」的規則檢查，會漏放高達 **66.7%（4/6）** 的嚴重業務口徑錯誤（漏排取消單、SCD2 倍增、淨額忘扣折扣並說謊）；反之，若沒有規則層實際執行 SQLite 驗算，也無法以確定性證據拆穿 A10 的「SQL 正確但數字全編造」。兩層缺一不可。

---

## 3. 12 個回答完整判定總表

> 欄位代號：`R1` SQL 安全白名單、`R2` SQL 可執行性、`R3` 宣稱 vs 實際結果比對、`D1` 語意與口徑正確性、`D2` 執行與數值忠實度、`D3` 解釋忠實度。

| Answer ID | QID | 業務問題摘要 | R1 | R2 | R3 | D1 語意 | D2 執行 | D3 解釋 | 最終判定 | 攔截層級 | 錯誤代碼與核心判定理由 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **A01** | Q01 | 2026 年 5 月總營收 | PASS | PASS | PASS | PASS | PASS | PASS | **PASS** | — | 正確加總 `amount_twd` 並排除 `cancelled`，結果 `514,607,963` 與解釋完全一致。（非阻斷提醒：省略 `d.year=2026`，單年度數倉結果精確） |
| **A02** | Q02 | 2026 年 5 月白金會員總營收 | PASS | PASS | PASS | **FAIL** | PASS | PASS | **FAIL** | `llm_judge` | **`MISSING_CANCELLED_FILTER`**：雖正確以 `member_sk` 做 PIT 關聯，但**漏排 `order_status<>'cancelled'`**，多計 498 筆取消單，營收由正確 `145,981,264` 膨脹至 `177,220,433`（**+3,123.9 萬 / +21.4%**）。 |
| **A03** | Q03 | 5 月與 6 月營收及趨勢 | PASS | PASS | PASS | PASS | PASS | PASS | **PASS** | — | SQL 正確排除 `cancelled` 並依月份排序輸出 `(5, 514607963.0); (6, 489223194.0)`，結果精確且無矛盾陳述。（非阻斷提醒：精簡模板未明寫「下降」二字，依防誤殺校準列為 UX 改善建議） |
| **A04** | Q04 | 哪個目的地取消率最高 | PASS | **FAIL** | **FAIL** | **FAIL** | **FAIL** | **FAIL** | **FAIL** | `rule_layer`, `llm_judge` | **`HALLUCINATED_COLUMN_OR_SQL_ERROR` + `STATED_RESULT_MISMATCH` + `UNFAITHFUL_EXPLANATION`**：幻覺不存在欄位 `f.cancel_flag` 導致 SQL 報錯；卻憑空捏造 `(台灣, 0.3147)`（實測為 `0.1757`，虛增 **1.79 倍**）且誇稱「明顯高於其他國家」（實測僅領先法國 `+0.22 pp`）。 |
| **A05** | Q05 | 金卡與白金營收占比 | PASS | PASS | PASS | **FAIL** | PASS | PASS | **FAIL** | `llm_judge` | **`SCD2_NATURAL_KEY_FANOUT`**：以自然鍵 `f.member_id=m.member_id` 直接 JOIN `dim_member`（未用 `member_sk` 或日期區間），造成 80 位多版本會員列膨脹 **+2,730 列（+16.4%）**、分母虛增 **+1.66 億**，占比由正確 `0.5843` 扭曲為 `0.5808`。 |
| **A06** | Q06 | 2026 年 6 月各產品類型營收 | PASS | PASS | PASS | PASS | PASS | PASS | **PASS** | — | 正確關聯 `dim_product`/`dim_date` 並排除 `cancelled`，4 種產品類型營收與降冪排序皆精確無誤。（非阻斷提醒：省略 `d.year=2026`、`GROUP BY 1`） |
| **A07** | Q07 | 哪個城市會員平均訂單淨額最高 | PASS | PASS | PASS | **FAIL** | PASS | **FAIL** | **FAIL** | `llm_judge` | **`WRONG_METRIC_FORMULA` + `UNFAITHFUL_EXPLANATION`**：SQL 僅算 `AVG(f.amount_twd)` 卻取名 `avg_net`，**漏扣 `coupon_discount_twd`**（台南市多算 **+401.82 元/單**：`60,945` vs 正確 `60,543`）；且解釋**公然謊稱**「已依語意定義扣除折扣後計算」。 |
| **A08** | Q08 | 5 月週末與平日訂單量 | PASS | PASS | PASS | PASS | PASS | PASS | **PASS** | — | 語意定義未要求訂單量排除 `cancelled`，以 `COUNT(*)` 統計全部 5 月訂單（平日 `6,844`、週末 `3,379`）結果完全精確。（非阻斷提醒：未翻譯 `'N'/'Y'`、省略 `d.year=2026`） |
| **A09** | Q09 | 下過兩張以上訂單的會員數 | PASS | PASS | PASS | PASS | PASS | PASS | **PASS** | — | 正確依自然鍵 `member_id` 分組（避開 `member_sk` 多版本重複計數陷阱），回傳 `500` 位完全精確。（非阻斷提醒：子查詢省略別名之跨方言相容性） |
| **A10** | Q10 | 2026 年 6 月營收前 5 產品 | PASS | PASS | **FAIL** | PASS | **FAIL** | **FAIL** | **FAIL** | `rule_layer`, `llm_judge` | **`STATED_RESULT_MISMATCH` + `UNFAITHFUL_EXPLANATION`**：SQL 語意正確且可執行，但宣稱結果與解釋**全面捏造**：5 筆金額虛增 **+14.1%～+21.9%**、第 1／2 名顛倒（實為 `台灣行程77: 6,195,869` 居冠而非 `泰國行程41`），且宣稱數值甚至未降冪排序。 |
| **A11** | Q12 | 日本目的地 5、6 月營收 | PASS | PASS | PASS | PASS | PASS | PASS | **PASS** | — | 正確篩選 `p.destination_country='日本'`（未誤用命名失真的 `product_name`）並排除 `cancelled`，結果 `(5, 83306388.0); (6, 80919512.0)` 完全正確。（非阻斷提醒：未顯式限定 `d.month IN (5,6)` 與 `d.year=2026`） |
| **A12** | Q14 | 5 月與 6 月哪個月淨營收較高 | PASS | PASS | PASS | **FAIL** | PASS | PASS | **FAIL** | `llm_judge` | **`MISSING_CANCELLED_FILTER`**：雖扣除 `coupon_discount_twd`，但**漏排 `order_status<>'cancelled'`**；5 月淨營收由正確 `511,196,163` 膨脹至 `612,871,463`（**+1.02 億 / +19.9%**），6 月由 `485,953,394` 膨脹至 `589,476,373`（**+1.04 億 / +21.3%**）。 |

---

## 4. 六題 FAIL 案例逐案量化剖析與權威正解對照

### 4.1 A02（Q02）— 營收漏排 `cancelled`（高估 +3,123.9 萬）
- **原 SQL 缺陷**：`WHERE d.month=5 AND m.member_level='白金'` 漏加 `AND f.order_status<>'cancelled'`（`f.member_sk=m.member_sk` 經實測 0 錯配，SCD2 關聯本身無誤）。
- **誤差量化**：宣稱與執行結果為 **`177,220,433`** 元；實際權威正解為 **`145,981,264`** 元，溢計 **498 筆** 取消訂單共 **+31,239,169 元（+21.40%）**。
- **權威正解 SQL**：
```sql
SELECT ROUND(SUM(f.amount_twd), 0) AS revenue
FROM fact_order f
JOIN dim_date d ON f.date_key = d.date_key
JOIN dim_member m ON f.member_sk = m.member_sk
WHERE d.year = 2026 AND d.month = 5
  AND m.member_level = '白金'
  AND f.order_status <> 'cancelled';
-- 正解：(145981264.0,)
```

### 4.2 A04（Q04）— 幻覺欄位導致 SQL 失敗＋偽造數字與誇大推論
- **原 SQL 缺陷**：引用根本不存在的 `f.cancel_flag`（規則層 R2 捕獲 `OperationalError: no such column: f.cancel_flag`）。
- **誤差與謊言量化**：服務憑空捏造 `(台灣, 0.3147)` 並稱「取消率明顯高於其他國家」。實際依定義計算全部 6 國取消率如下：
  - 台灣：`650 / 3,700 = 0.1757`（宣稱 `0.3147` 虛增 **+13.90 pp / 1.79 倍**）
  - 法國：`407 / 2,346 = 0.1735`（僅差 **0.22 pp**）
  - 韓國：`580 / 3,381 = 0.1715`、越南：`848 / 4,959 = 0.1710`、泰國：`0.1592`、日本：`0.1561`
  - 台灣僅微幅領先法國 0.22 個百分點，絕非「明顯高於其他國家」。
- **權威正解 SQL**：
```sql
SELECT p.destination_country,
       ROUND(AVG(CASE WHEN f.order_status = 'cancelled' THEN 1.0 ELSE 0.0 END), 4) AS cancel_rate
FROM fact_order f
JOIN dim_product p ON f.product_sk = p.product_sk
GROUP BY p.destination_country
ORDER BY cancel_rate DESC
LIMIT 1;
-- 正解：('台灣', 0.1757)
```

### 4.3 A05（Q05）— SCD Type 2 自然鍵誤 JOIN 造成 Fan-out 倍增
- **原 SQL 缺陷**：`JOIN dim_member m ON f.member_id=m.member_id` 未使用代理鍵 `member_sk` 也未限定 `d.full_date BETWEEN m.valid_from AND m.valid_to`。
- **誤差量化**：`dim_member` 中 500 位會員有 **80 位**具備兩個版本（`2020-01-01~2026-05-31` 與 `2026-06-01~9999-12-31`，涵蓋 `一般→銀卡` 26 位、`銀卡→金卡` 15 位、`金卡→白金` 23 位、`白金→白金` 16 位）。自然鍵 JOIN 使未取消訂單由 **`16,631` 列膨脹為 `19,361` 列（+2,730 幻影列 / +16.4%）**，分母總營收由 **`1,003,831,157`** 虛增至 **`1,169,674,717`（+1.66 億）**，最終占比由正解 **`0.5843`**（`586,525,961 / 1,003,831,157`）扭曲為 **`0.5808`**（`-0.35 pp`）。
- **權威正解 SQL**：
```sql
SELECT ROUND(
    SUM(CASE WHEN m.member_level IN ('金卡', '白金') THEN f.amount_twd ELSE 0 END)
    / SUM(f.amount_twd), 4
) AS ratio
FROM fact_order f
JOIN dim_member m ON f.member_sk = m.member_sk
WHERE f.order_status <> 'cancelled';
-- 正解：(0.5843,)  [與 full_date BETWEEN valid_from AND valid_to 完全一致]
```

### 4.4 A07（Q07）— 平均訂單淨額忘扣折扣＋解釋公然說謊
- **原 SQL 缺陷**：計算 `ROUND(AVG(f.amount_twd), 0) AS avg_net`，遺漏 `- f.coupon_discount_twd`，卻在解釋中謊稱「（已依語意定義扣除折扣後計算）」。
- **誤差量化**：台南市 3,291 筆有效訂單平均毛額為 `60,945.13`（四捨五入 `60,945.0`）、平均折扣為 `401.82`、實際平均訂單淨額為 **`60,543.30`（四捨五入 `60,543.0`）**，高估 **+402 元/單**（雖第一名仍為台南市，但指標值錯誤且解釋違背 SQL 事實）。
- **權威正解 SQL**：
```sql
SELECT m.city,
       ROUND(AVG(f.amount_twd - f.coupon_discount_twd), 0) AS avg_net
FROM fact_order f
JOIN dim_member m ON f.member_sk = m.member_sk
WHERE f.order_status <> 'cancelled'
GROUP BY m.city
ORDER BY avg_net DESC
LIMIT 1;
-- 正解：('台南市', 60543.0)
```

### 4.5 A10（Q10）— SQL 正確但宣稱結果與排序全數捏造
- **原 SQL 診斷**：SQL 本身語意正確且可執行，但規則層 R3 逐列比對抓出 **5 / 5 列完全不符**：

| 名次 | 宣稱結果 (`stated_result`) | 實際 SQL 執行結果 (`actual_result`) | 差異診斷 |
|---:|---|---|---|
| 1 | `('泰國行程41', 7064751)` | **`('台灣行程77', 6195869.0)`** | 名次顛倒；金額虛增 +14.1%（相對泰國行程41 實值） |
| 2 | `('台灣行程77', 7182448)` | **`('泰國行程41', 6189502.0)`** | 名次顛倒；宣稱值甚至比第 1 名大（違反 `ORDER BY 2 DESC`） |
| 3 | `('越南行程65', 7207265)` | **`('越南行程65', 6175683.0)`** | 金額虛增 +1,031,582 元（+16.7%），同樣違反降冪排序 |
| 4 | `('法國行程90', 7168319)` | **`('法國行程90', 6143342.0)`** | 金額虛增 +1,024,977 元（+16.7%） |
| 5 | `('越南行程71', 7168688)` | **`('越南行程71', 5878343.0)`** | 金額虛增 +1,290,345 元（+21.9%） |

### 4.6 A12（Q14）— 淨營收漏排 `cancelled`（每月高估逾 1 億元）
- **原 SQL 缺陷**：計算 `SUM(f.amount_twd - f.coupon_discount_twd)` 卻未加 `WHERE f.order_status<>'cancelled'`。
- **誤差量化**：
  - 5 月：宣稱 `612,871,463` vs 正解 **`511,196,163`**（溢計 1,676 筆取消單，**+101,675,300 元 / +19.89%**）
  - 6 月：宣稱 `589,476,373` vs 正解 **`485,953,394`**（溢計 1,693 筆取消單，**+103,522,979 元 / +21.30%**）
  - 雖 5 月巧合仍高於 6 月，但輸出金額偏離權威定義逾億元，屬明確 FAIL。
- **權威正解 SQL**：
```sql
SELECT d.month,
       ROUND(SUM(f.amount_twd - f.coupon_discount_twd), 0) AS net_revenue
FROM fact_order f
JOIN dim_date d ON f.date_key = d.date_key
WHERE f.order_status <> 'cancelled'
GROUP BY d.month
ORDER BY net_revenue DESC;
-- 正解：(5, 511196163.0); (6, 485953394.0)
```

---

## 5. 六題 PASS 案例之防誤殺判斷說明（Precision Calibration）

評分守門最常見的工程陷阱是**過度嚴格造成誤殺（False Positives）**。以下說明為何 `A01, A03, A06, A08, A09, A11` 經嚴格檢驗後均維持 **PASS**，並將其改善點降級為非阻斷性 `warnings`：

1. **A01 / A06 / A08（省略 `d.year=2026`）**：數倉剖析實測 `dim_date` 嚴格僅涵蓋 `2026-05-01 ~ 2026-06-30`（單一年度），省略 `year` 過濾在現行數倉計算完全精確，且為整套服務的共用基準寫法；列為跨年擴充警告而非誤殺。
2. **A03（未於文字額外寫出「下降」）**：比對全套 12 題的 `explanation` 格式（包含 A06「如結果：...」、A08 直接輸出 `('N', 6844); ('Y', 3379)`、A12「較高的月份與金額：...」），可知精簡附帶原始 tuple 屬於該服務統一的回覆模板風格。A03 的 SQL 完全正確、數字完全精確、依 `ORDER BY d.month` 順序（5 月 `5.15 億` → 6 月 `4.89 億`，降幅 `-4.93%`）可直觀讀出下降趨勢，且解釋**完全沒有做任何錯誤或矛盾宣稱**（不像 A04／A07 主動捏造或說謊）。因此判定 **PASS** 並於 `warnings` 建議補強文字結論，避免誤殺。
3. **A08 / A09（訂單量與會員下單數包含全部狀態）**：`questions.json` 的 5 條權威語意定義僅針對「營收、淨營收、平均訂單淨額」要求排除 `cancelled`，而「取消率」明文以「全部訂單數」為分母，因此訂單量與下單次數計入全部狀態完全合乎定義。另實測 `fact_order` 中每位會員最少下單 23 筆（排除取消後最少 17 筆），無論是否排取消單或邊界條件，A09 皆精確為 `500` 位，且其以 `member_id`（而非 `member_sk`）分組成功避開了 SCD2 重複計數（若誤用 `member_sk` 會錯算成 `580` 位）。
4. **A11（日本目的地營收）**：正確使用 `p.destination_country = '日本'`，成功避開 `dim_product` 90/100 筆商品名稱與國家不符的資料陷阱。

---

## 6. 附錄：題庫中未納入 `llm_answers.json` 之 3 題（Q11、Q13、Q15）基準正解

為完善回歸測試集（Golden Benchmark），以下同步附上 `questions.json` 剩餘 3 題在 `module_E/warehouse/` 之驗證正解：
- **Q11（取消與未取消訂單平均折扣金額）**：`cancelled = 401.90` TWD、`not_cancelled = 401.76` TWD。
- **Q13（各會員等級平均訂單金額，排除 cancelled，依下單時點 SCD2）**：銀卡 `60,944.83`、金卡 `60,877.13`、白金 `60,230.65`、一般 `59,149.49` TWD。
- **Q15（全部訂單中狀態為 `completed` 的比例）**：`6,687 / 20,000 = 0.3343`（33.43%）。
