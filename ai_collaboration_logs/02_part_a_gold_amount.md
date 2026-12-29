# Part A 延伸追問｜Gold 層金額定義確認 — 完整 AI 協作紀錄

- **Conversation Title**: `Explain Gold layer fact_order amount definition`
- **Conversation ID**: `51bf2482-4510-4b76-9893-0b51b8af0468`
- **時間範圍 (UTC)**: `2026-12-29T08:48:28Z` ~ `2026-12-29T08:49:02Z`
- **模型**: `gemini-4-neon-xhigh`
- **互動統計**: User 訊息 `1` 則 · Assistant 回覆 `1` 則 · Tool 呼叫 `11` 次
- **原始 Session Log**: [`raw/02_part_a_gold_amount.jsonl`](raw/02_part_a_gold_amount.jsonl)

---
## Turn 1 — User (2026-12-29T08:48:28Z)

你的 Part A 最後在 Gold 層是怎麼定義 fact_order 金額（例如取消單是留存打標記，還是拆出淨營收欄位）

> **Tool activity**: `run_command`(List workspace files), `read_file`(ddl.sql), `read_file`(fact_orders.py), `read_file`(model_design.md), `read_file`(data_quality_report.md), `read_file`(dq_checks.sql), `read_file`(fact_order.csv), `read_file`(README.md), `read_file`(walkthrough.md), `read_file`(buggy_pipeline.py), `read_file`(implementation_plan.md)

### Assistant (2026-12-29T08:49:02Z)

在 Part A 的設計中，`fact_order`（以及 BI 視圖 `vw_order_bi_enriched`）採用的是**「取消單全數留存、金額照原訂單金額保留不歸零，靠 `order_status` 欄位區分；並未另外拆出排除取消單的實收／淨營收欄位」**。

具體定義如下（見 [ddl.sql](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql#L118-L140)、[fact_orders.py](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/src/fact_orders.py#L140-L157)、[model_design.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/model_design.md#L106-L119)）：

### 1. `fact_order` 金額欄位定義（訂單本身的毛額與扣券後淨額）
| 欄位 | 定義與公式 |
|---|---|
| `original_currency` | 正規化後原幣別（`TWD` / `USD` / `JPY`，`NTD` 已轉 `TWD`） |
| `original_amount` | 原幣別訂單金額（`CHECK (original_amount > 0)`） |
| `fx_rate_to_twd` | 依下單日台北時間 `order_date_tw` 關聯之匯率（`TWD = 1.0`） |
| `gross_amount_twd` | `ROUND(original_amount * fx_rate_to_twd, 2)`（Python `Decimal` `ROUND_HALF_UP`） |
| `coupon_discount_twd` | 折價券折扣（原本即為 TWD、不乘匯率；`-1.0` 哨兵值清洗為 `NULL` 並標 `is_coupon_missing = 1`） |
| `net_amount_twd` | `ROUND(gross_amount_twd - COALESCE(coupon_discount_twd, 0), 2)` |

> **關鍵語意**：這裡的 `net_amount_twd` 是**「扣除折價券後的訂單淨額（Net of Coupon）」**，**不是**「排除取消單後的淨營收（Net Revenue）」。

### 2. 取消單 (`cancelled`) 與其他狀態的處理方式
- **留存且金額不歸零**：`fact_order` 粒度為 `1 row per order_id`（訂單現況），4 種狀態（`created`、`paid`、`completed`、`cancelled`）全部保留在表內，且金額維持原始正值（例如 [fact_order.csv](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/output/csv/fact_order.csv#L2) 的 `ORD00000001` 狀態為 `cancelled`，`gross_amount_twd = 119010.0`、`net_amount_twd = 118860.0`）。
- **未額外拆出狀態條件營收欄位**：無論是 `fact_order` 還是 [vw_order_bi_enriched](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql#L261-L299)，都只暴露 `gross_amount_twd`、`net_amount_twd`、`order_status` 與 `departure_date`，沒有額外建立像 `recognized_revenue_twd` 或 `is_cancelled` 欄位；要算實收／認列營收須在下游查詢或語意層以 `order_status`（及依 IFRS 15 是否要求 `departure_date <= 基準日`，見 [data_quality_report.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/docs/data_quality_report.md#L165-L195) 的 DQ-15）過濾。
- **目前各狀態在 `fact_order` 中的分佈**（見 [README.md](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/README.md#L74-L83)）：
  - `paid`：49,710 筆 / 淨額 `13,535,641,438.38`
  - `completed`：29,611 筆 / 淨額 `8,023,501,939.00`
  - `created`：17,800 筆 / 淨額 `4,848,330,980.37`
  - `cancelled`：14,849 筆 / 淨額 `4,054,402,896.70`

### 3. 另外隔離的金額異常與狀態異常
- **90 筆財務異常單不進 `fact_order`**：40 筆 ×1,000 倍與 50 筆負數金額（待業務確認）改進 [fact_order_quarantine](file:///c:/Users/youi.wang/dev/personal/liontravel_20261030/part_a/sql/ddl.sql#L152-L176)，並提供 `vw_fact_order_all` 供完整對帳（`111,970 + 90 = 112,060` 筆）。
- **`day3` 的 20 筆 `cancelled → paid`**：由終止狀態守門維持在 `cancelled`，避免未確認就混入已付款口徑。

---

如果你是為了後面模組（例如 BI 語意層 / Text-to-SQL / Part C~E）評估口徑風險：目前這樣設計的好處是可以算「取消率與取消金額」，但缺點是若下游使用者或 LLM 直接對 `fact_order` 執行 `SUM(net_amount_twd)` 而忘記篩選 `order_status`，會把 `cancelled`（40.54 億）與 `created`（48.48 億）都算進營收。如果有需要在 Gold 視圖補拆 `paid_net_revenue_twd` / `is_cancelled` 之類的防呆欄位，我可以幫你加上。
