# Part B｜AI 產出程式碼審查報告與驗證測試說明

- **審查標的**：`candidate_package/part_b/buggy_pipeline.py`（Daily Order Fact Pipeline，目標環境：Microsoft Fabric Lakehouse / PySpark 4.1 + Delta Lake 4.3）
- **驗證測試**：`part_b/tests/test_buggy_pipeline.py`（5 條核心自動化 pytest；原版 `candidate_package/part_b/` 維持唯讀不改動）
- **量化基準**：對照 Part A 完整實測資料倉儲（`candidate_package/dataset/`：112,060 筆唯一訂單、111,970 筆有效訂單、有效總 GMV `30,514,924,554.45` TWD）與 `part_b/sample_data/` 實跑驗證
- **部署結論**：**⛔ 拒絕部署（REJECT / BLOCK DEPLOYMENT）**——存在 **6 項 P0 致命缺陷** 與 **4 項 P1 高風險缺陷**，上線首日即會造成近 67% 訂單蒸發、外幣營收誤差逾 700 億 TWD、多版本會員訂單倍增、晚到事件覆寫狀態，以及全表 `.collect()` 引發 Driver OOM。

---

## 1. 為什麼「已通過測試 ✅」是危險假象？

### 1.1 既有示範測試（`tests/test_example.py`）的 4 個盲區
`buggy_pipeline.py` 檔頭宣稱「已通過語法檢查與單元測試 ✅」，且隨附的 `tests/test_example.py` 確實 2/2 綠燈，但該測試僅覆蓋了被過度美化的 Happy Path：
1. **手動造假 `fx_rates` 掩蓋 `inner` join 掉單**：真實 `fx_rates.csv` 不含 `TWD`，但 `test_example.py` 刻意手動塞入 `{"currency": "TWD", "rate_to_twd": "1.0"}`。
2. **只測 `TWD` 掩蓋匯率乘除寫反**：對 `rate = 1.0` 而言，`5000 / 1.0 == 5000 * 1.0`，完全測不出外幣乘除方向顛倒與匯率基準日錯誤。
3. **只測單一版本會員與有效產品**：`M1` 只有 1 筆快照、`P1` 存在主檔，完全沒觸發 SCD2 區間未關帳、Point-in-Time Join 倍增與孤兒產品丟單。
4. **未測 `write_fact` 與 `main()`**：完全沒驗證 Delta `MERGE` 晚到亂序覆寫、隔離區寫出與 Driver 記憶體行為。

### 1.2 以隨附 `sample_data/` 實跑的端對端災難佐證
實際於 Spark 4.1 + Delta 4.3 對 `sample_data/landing/orders_incremental_2026-07-01.csv`（12 列 / 10 筆唯一訂單）逐段執行 `buggy_pipeline.py`：
- `clean_orders` 產出 **10 筆**唯一訂單（含 6 筆 `TWD`、1 筆 `NTD`、2 筆 `USD`、1 筆 `JPY`；其中 `ORD90000007` 標記 `non_positive_amount`）。
- 經過 `convert_currency` 後，**10 筆驟降至 3 筆**（全部 6 筆 `TWD` 與 1 筆 `NTD` 蒸發，連應進隔離區的負數單 `ORD90000007` 一起消失）：
  - `ORD80000456`（`920.50 USD`、下單日 `06-20`、更新日 `07-01`、折價券 `200 TWD`）被錯除成 `28.75 TWD`，扣除折價券後淨額竟變成 **`-171.25 TWD`**。
  - `ORD90000002`（`1,800 USD`）被錯除成 **`56.21 TWD`**（正確為 `57,636.00 TWD`）。
  - `ORD90000003`（`98,000 JPY`）被錯除成 **`480,863.59 TWD`**（正確為 `19,972.40 TWD`，暴增 24 倍）。
- 經過 `build_fact` 後，剩餘的 **3 筆訂單反向膨脹成 5 列**（因 `M000001` 有 3 個 SCD2 版本且全部 `is_current = true`，`ORD80000456` 被複製成 3 列）。

---

## 2. 問題總覽索引表

> 嚴重度定義：**P0（Blocker / Critical）**＝直接造成核心財務數據嚴重錯誤、大面積資料遺失／膨脹或破壞主鍵／冪等性，絕對禁止上線；**P1（High）**＝特定族群遺失、違規業務語意或正式環境必然引爆的穩定性問題，上線前必須修復；**P2（Medium / Low）**＝進階資料品質防禦、待業務確認之設計取捨與程式衛生。

| 編號 | 嚴重度 | 函式／位置 | 問題類型 | 問題摘要 | Part A 實測影響規模 | 對應 B-2 測試 |
|---|---|---|---|---|---|---|
| **B-01** | **P0** | `convert_currency` (`L121`) | 財務計算錯誤 | 匯率換算寫反：`amount / rate` 而非 `amount * rate` | USD 縮水 **962 倍**（蒸發 66.92 億）；JPY 暴增 **23.7 倍**（虛增 782.23 億）；淨誤差 **+715.31 億 TWD** | Test 1 |
| **B-02** | **P0** | `convert_currency` (`L113-117`) | 大量資料遺失 | `fx_rates` 用 `inner` join，且來源不含 `TWD` | **74,683 筆**台幣單（含 NTD）、**203.69 億 TWD（66.75% GMV）** 蒸發；`fx_missing` 與 `bad_timestamp` 提前消失 | Test 2 |
| **B-03** | **P0** | `update_dim_member` (`L164-166`) | SCD2 失效 | `valid_to` 硬編碼 `9999-12-31`，舊版未關帳、`is_current` 全為 `True` | **799 位**多版本會員（1,598 列）全為現行版、區間重疊，下游篩 `is_current` 重複計數 | Test 3 |
| **B-04** | **P0** | `build_fact` (`L184-188`) | 資料倍增／爆炸 | 關聯 `dim_member` 缺 Point-in-Time 時間區間條件 | **11,281 筆**訂單倍增，事實表膨脹 **+10.08%**、GMV 虛增 **+30.67 億 TWD**，並引爆 Delta MERGE 失敗 | Test 3 |
| **B-05** | **P0** | `build_fact` (`L195`) | 靜默丟單 | 與 `products` 用 `inner` join，孤兒產品未掛 `UNKNOWN` | **120 筆**訂單（118 個 `P9xxxx`）、**3,293.05 萬 TWD** 靜默遺失 | *(報告涵蓋)* |
| **B-06** | **P0** | `write_fact` (`L237-242`) | 狀態回滾／冪等 | Delta `MERGE` 缺 `updated_ts` 水位守門，晚到舊事件覆寫新狀態 | `day2` **25 筆**已取消單復活成 `paid`、虛增 **743.11 萬 TWD**；補跑舊批將回滾現況 | Test 5 |
| **B-07** | **P1** | `clean_orders` (`L67`) | 資料遺失／誤隔離 | 誤信上游合規 ISO 4217，未將 `NTD` 正規化為 `TWD` | **200 筆**訂單（204 列）、**5,187.35 萬 TWD** 遺失或誤判 `fx_missing` | Test 4 |
| **B-08** | **P1** | `convert_currency` (`L115`) | 語意違規＋掉單 | 匯率對齊日期誤用 `updated_ts` 而非 `order_date` | **30,993 筆**跨日外幣單金額漂移（絕對匯差 **2,888.60 萬**），且 **1,859 列（1,850 筆有效單）** 超出匯率表日期而缺匯率 | Test 1 |
| **B-09** | **P1** | `main` (`L277-279`) | 隔離資料遺失 | 算出 `bad` 後從未呼叫 `write_quarantine()` | **50 筆**負數金額單（`-1,211.91 萬`）及全部 `dq_reason` 異常列無聲蒸發 | *(報告涵蓋)* |
| **B-10** | **P1** | `write_fact` (`L246-250`) | 效能／穩定性 | 驗證筆數對整張歷史 `fact_order` 執行 `.collect()` | 正式環境（千萬～億列）必然 **Driver OOM Crash**，每日排程停擺 | *(報告涵蓋)* |

---

## 3. 逐項詳細審查（程式碼缺陷 B-01 ～ B-10）

### [B-01｜P0] 匯率換算公式寫反：`amount / rate` 而非 `amount * rate`
- **問題位置**：`convert_currency()` 第 121 行
  ```python
  converted = joined.withColumn("amount_twd", F.round(F.col("amount") / rate, 2).cast("decimal(18,2)"))
  ```
- **(a) 問題是什麼**：`fx_rates.csv` 的 `rate_to_twd` 語意為「1 單位原幣兌換多少台幣」（例如 `USD ≈ 31～32`、`JPY ≈ 0.20`），換算為 TWD 應為 `amount * rate_to_twd`。程式碼卻寫成除法，且因 `test_example.py` 僅測試 `TWD`（`rate = 1`），語法與單元測試完全無法察覺。
- **(b) 業務影響（Part A 實算）**：
  - **USD（24,768 筆有效單）**：正確毛額 `6,698,477,600.02` TWD → 誤除後僅剩 **`6,960,856.17` TWD**（縮水 **962 倍**、蒸發 66.92 億，扣除台幣 `coupon_discount` 後更會大量產生負淨額）。
  - **JPY（12,519 筆有效單）**：正確毛額 `3,447,574,452.43` TWD → 誤除後暴增至 **`81,670,410,627.72` TWD**（放大 **23.7 倍**、憑空虛增 782.23 億 TWD）。
  - 單此一項即造成外幣總毛額淨誤差 **+715.31 億 TWD**，徹底摧毀財務報表與下游 AI 問數結果。
- **(c) 修正方式**：改為乘法（`decimal(18,2) * decimal(18,6)` 精度足夠不溢位，再四捨五入回 `decimal(18,2)`）：
  ```python
  converted = joined.withColumn("amount_twd", F.round(F.col("amount") * rate, 2).cast("decimal(18,2)"))
  ```

---

### [B-02｜P0] `convert_currency` 以 `inner` join 關聯匯率表，造成本幣訂單與異常列大量蒸發
- **問題位置**：`convert_currency()` 第 113～117 行
  ```python
  joined = orders.join(
      rates,
      (orders["currency"] == rates["fx_currency"]) & (F.to_date(orders["updated_ts"]) == rates["rate_date"]),
      "inner",
  )
  ```
- **(a) 問題是什麼**：
  1. `fx_rates.csv`（不論 `dataset/` 或 `sample_data/`）僅收錄 `USD` 與 `JPY`，**不含本幣 `TWD`**。
  2. 使用 `"inner"` join 後，所有 `TWD` 訂單、查無匯率的外幣訂單，以及在 `clean_orders` 已標記 `bad_timestamp`（時間為 `NULL`）準備送往隔離區的異常列，**全部在 join 階段被靜默過濾丟棄**。
  3. 導致後續第 119 行 `when(currency == "TWD", 1)` 與第 129 行 `when(amount_twd.isNull(), "fx_missing")` 成為永遠不會對未匹配列生效的 dead code，直接違反 docstring「TWD 本身匯率為 1；查不到匯率的列標記 `fx_missing`，不丟棄」。
- **(b) 業務影響（Part A 實算，`DQ-19`）**：
  - 全部 **74,683 筆**有效台幣訂單（含正規化後之 200 筆 `NTD`）、總毛額 **20,368,872,502.00 TWD（佔全體有效 GMV 66.75%）** 靜默蒸發。
  - 在 `sample_data/` 上直接讓 10 筆訂單蒸發掉 7 筆（70%），連應進隔離區的負數金額訂單 `ORD90000007` 亦一併消失。
- **(c) 修正方式**：將 `"inner"` 改為 `"left"`，並對 `rates` 依 `(fx_currency, rate_date)` 去重以防匯率表重複列造成訂單倍增（並整合 B-08 修正日期鍵）：
  ```python
  rates = (
      fx.select(
          F.upper(F.trim(F.col("currency"))).alias("fx_currency"),
          F.to_date(F.col("rate_date")).alias("rate_date"),
          F.expr("try_cast(rate_to_twd AS decimal(18,6))").alias("rate_to_twd"),
      )
      .dropDuplicates(["fx_currency", "rate_date"])
  )
  joined = orders.join(
      rates,
      (orders["currency"] == rates["fx_currency"]) & (orders["order_date"] == rates["rate_date"]),
      "left",
  )
  ```

---

### [B-03｜P0] `update_dim_member` 的 SCD Type 2 `valid_to` 寫死為 `9999-12-31`，舊版本完全未關帳
- **問題位置**：`update_dim_member()` 第 164～166 行
  ```python
  dim = changed.withColumn("valid_from", F.col("extract_date").cast("timestamp"))
  dim = dim.withColumn("valid_to", F.lit(OPEN_END).cast("timestamp"))
  dim = dim.withColumn("is_current", F.col("valid_to") == F.lit(OPEN_END).cast("timestamp"))
  ```
- **(a) 問題是什麼**：第 163 行註解雖正確描述「`valid_to = 下一版的 valid_from，最新版為 9999-12-31`」，但第 165 行直接將所有列寫死為 `OPEN_END`，導致同一會員的所有歷史版本區間互相重疊，且 `is_current` 永遠為 `True`。
- **(b) 業務影響（Part A 實算）**：
  - `dim_member` 中 **799 位多版本會員（1,598 列）** 的舊版與新版全數標為 `is_current = True`（如 `sample_data` 的 `M000001` 3 個版本全為 `true`）。
  - 任何 BI 報表查「現行會員卡別分佈（`WHERE is_current = TRUE`）」會將升等／搬家會員重複計數；即使下游修復了 Point-in-Time Join，重疊的 `[valid_from, 9999-12-31)` 仍會導致新版生效後的每筆訂單同時命中所有歷史版本而倍增。
- **(c) 修正方式**：以 `Window.partitionBy("member_id").orderBy("valid_from")` 搭配 `F.lead("valid_from")` 關閉舊版區間：
  ```python
  w_ver = Window.partitionBy("member_id").orderBy(F.col("valid_from"))
  dim = (
      changed
      .withColumn("valid_from", F.col("extract_date").cast("timestamp"))
      .withColumn(
          "valid_to",
          F.coalesce(F.lead("valid_from").over(w_ver), F.lit(OPEN_END).cast("timestamp")),
      )
      .withColumn("is_current", F.col("valid_to") == F.lit(OPEN_END).cast("timestamp"))
  )
  ```

---

### [B-04｜P0] `build_fact` 關聯 `dim_member` 缺少 Point-in-Time 時間區間條件，造成訂單倍增與 MERGE 崩潰
- **問題位置**：`build_fact()` 第 184～188 行
  ```python
  with_member = converted.join(
      d,
      converted["member_id"] == d["member_id"],
      "left",
  ).drop(d["member_id"]).drop("valid_from", "valid_to", "is_current")
  ```
- **(a) 問題是什麼**：Docstring 要求「會員取訂單建立當下生效的 SCD2 版本」，但 join 條件只比對 `member_id`，完全漏掉半開區間條件 `(order_ts >= valid_from) & (order_ts < valid_to)`。
- **(b) 業務影響（Part A 實算）**：
  1. **事實表膨脹與營收虛增**：799 位多版本會員涵蓋 **11,281 筆有效訂單（3,066,684,807.33 TWD）**；缺少時間區間條件會使 `fact_order` 由 **111,970 列膨脹至 123,251 列（+10.08%）**，總 GMV 憑空虛增 **+30.67 億 TWD**（`sample_data` 的 `ORD80000456` 直接膨脹為 3 列）。
  2. **引發 Delta MERGE 執行期崩潰**：當同一 `order_id` 在 source `fact` 出現多列時，後續進 `write_fact()` 執行 `MERGE ON t.order_id = s.order_id` 會直接拋出 `DELTA_MULTIPLE_SOURCE_ROW_MATCHING_TARGET_ROW_IN_MERGE` 異常（或在首次寫入時將重複 `order_id` 寫入事實表，永久破壞主鍵粒度）。
  3. **不可偷懶改用 `is_current = True`**：Part A 實測有 **7,426 筆有效訂單（20.47 億 TWD）** 下單當下屬於歷史版本（`is_current = 0`），改用現行版會將 5 月舊單的業績錯歸到 6 月升等後的卡別。
- **(c) 修正方式**：補齊半開區間 Point-in-Time 條件（須配合 B-03 確保區間不重疊）：
  ```python
  with_member = (
      converted.join(
          d,
          (converted["member_id"] == d["member_id"])
          & (converted["order_ts"] >= d["valid_from"])
          & (converted["order_ts"] < d["valid_to"]),
          "left",
      )
      .drop(d["member_id"])
      .drop("valid_from", "valid_to", "is_current")
  )
  ```

---

### [B-05｜P0] `build_fact` 與 `products` 使用 `inner` join，導致孤兒產品訂單靜默遺失
- **問題位置**：`build_fact()` 第 195～196 行
  ```python
  with_product = with_member.join(p, with_member["product_id"] == p["p_product_id"], "inner")
  with_product = with_product.withColumn("product_key", F.coalesce(F.col("p_product_id"), F.lit(UNKNOWN_PRODUCT)))
  ```
- **(a) 問題是什麼**：第 19 行定義常數 `UNKNOWN_PRODUCT = "UNKNOWN"`，第 180 行 docstring 明定「孤兒產品掛 Unknown 成員，不丟單」，但第 195 行卻寫成 `"inner"` join，導致不存在於 `products.csv` 的訂單全部被丟棄，第 196 行的 `coalesce(..., UNKNOWN_PRODUCT)` 成為 dead code。
- **(b) 業務影響（Part A 實算，`DQ-07`）**：
  - **120 筆唯一訂單（121 列，涉及 118 個 `P9xxxx` 孤兒產品代碼）、有效毛額 32,930,494.54 TWD** 靜默消失（`sample_data` 中的 `ORD90000005` / `P99999` 亦遭丟棄），導致財務總營收與 OMS 對帳永遠少 3,293 萬。
- **(c) 修正方式**：將 `"inner"` 改為 `"left"`：
  ```python
  with_product = with_member.join(p, with_member["product_id"] == p["p_product_id"], "left")
  ```

---

### [B-06｜P0] `write_fact` 的 Delta `MERGE` 缺少 `updated_ts` 水位條件，晚到舊事件會覆蓋較新狀態
- **問題位置**：`write_fact()` 第 237～242 行
  ```python
  target.alias("t")
      .merge(fact.alias("s"), "t.order_id = s.order_id")
      .whenMatchedUpdateAll()
      .whenNotMatchedInsertAll()
      .execute()
  ```
- **(a) 問題是什麼**：Docstring 明定「只有更新的事件才能覆蓋（晚到的舊事件不得蓋掉較新狀態），重跑結果不變」，但 `.whenMatchedUpdateAll()` 未帶任何條件，只要 `order_id` 相同就無條件覆寫目標列。
- **(b) 業務影響（Part A 實算，`DQ-04`）**：
  - 在 `orders_incremental_day2.csv` 中，有 **25 筆**在 `day1` 已更新為 `cancelled` 的訂單，收到時間戳早 30 小時的過期 `paid` 事件。無條件覆寫會將這 25 筆已取消訂單復活為 `paid`，**憑空虛增 7,431,121.34 TWD 實收營收**。
  - 維運面：日後若需補跑歷史批次（Backfill）或重放過期檔案，所有較新的訂單狀態都會被整批覆寫回滾，破壞管線的亂序容錯與冪等性。
- **(c) 修正方式**：在 `whenMatchedUpdateAll` 加上時間水位條件（使用 `>` 在同批次重跑時亦可避免無謂重寫 Parquet 檔）：
  ```python
  (
      target.alias("t")
      .merge(fact.alias("s"), "t.order_id = s.order_id")
      .whenMatchedUpdateAll(condition="s.updated_ts > t.updated_ts")
      .whenNotMatchedInsertAll()
      .execute()
  )
  ```

---

### [B-07｜P1] `clean_orders` 誤信上游遵守 ISO 4217，未將非標準幣別 `NTD` 正規化為 `TWD`
- **問題位置**：`clean_orders()` 第 67 行
  ```python
  # 幣別代碼一律以上游為準（ISO 4217）
  ```
- **(a) 問題是什麼**：程式碼本身完全自洽，但對照真實資料（`dataset/orders_*.csv` 與 `sample_data/` 的 `ORD90000006`）可發現上游存在非標準台幣代碼 `NTD`。未正規化為 `TWD` 時，`convert_currency` 中的 `currency == "TWD"` 判斷與 `fx_rates` join 皆無法命中。
- **(b) 業務影響（Part A 實算，`DQ-02`）**：
  - **200 筆唯一訂單（204 列）、毛額 51,873,515.00 TWD**。現行版本下因 `inner` join 直接蒸發；即使修完 B-02（改為 `left` join），這 200 筆仍會被誤標為 `fx_missing` 丟進隔離區，造成正常營收短少 5,187 萬。
- **(c) 修正方式**：於 `clean_orders` 清洗時正規化大小寫空白並映射 `NTD → TWD`：
  ```python
  typed = typed.withColumn(
      "currency",
      F.when(F.upper(F.trim(F.col("currency"))) == "NTD", F.lit("TWD"))
      .otherwise(F.upper(F.trim(F.col("currency")))),
  )
  ```

---

### [B-08｜P1] `convert_currency` 以 `updated_ts` 日期而非 `order_date` 對齊匯率
- **問題位置**：`convert_currency()` 第 115 行
  ```python
  (orders["currency"] == rates["fx_currency"]) & (F.to_date(orders["updated_ts"]) == rates["rate_date"])
  ```
- **(a) 問題是什麼**：Docstring 明確規定「以『訂單建立日』匯率換算 TWD」，且 `clean_orders` 已衍生好台北時區的 `order_date`，第 115 行卻錯用 `F.to_date(orders["updated_ts"])`。
- **(b) 業務影響（Part A 實算，`DQ-17` & `DQ-18`）**：
  1. **歷史金額隨狀態變更漂移**：外幣有效單中有 **30,993 筆（83.1%）** 下單日 ≠ 更新日；每次訂單從 `created → paid → completed` 更新時，台幣金額會隨著更新日匯率浮動（與下單日口徑淨差 **`-5,977,248.42` TWD**、逐筆絕對匯差合計 **`28,886,037.36` TWD**）。
  2. **引發大量 `fx_missing` 異常隔離**：`orders_incremental_day1~3.csv` 中有 **1,859 列（1,850 筆有效外幣單）** 的 `updated_at` 落在 `2026-07-04 ~ 07-06`，超出 `fx_rates.csv` 涵蓋範圍（`04-28 ~ 07-03`），用 `updated_ts` 查表將直接查無匯率；反觀改用 `order_date` 則為 **0 筆缺匯率**。
- **(c) 修正方式**：將 join 條件改為 `orders["order_date"] == rates["rate_date"]`（見 B-02 修正片段）。

---

### [B-09｜P1] `main()` 分流出異常資料 `bad` 後未呼叫 `write_quarantine()`，隔離資料無聲遺失
- **問題位置**：`main()` 第 277～279 行
  ```python
  good = fact.filter(F.col("dq_reason").isNull()).drop("dq_reason")
  bad = fact.filter(F.col("dq_reason").isNotNull())
  write_fact(good, lakehouse)
  print("🎉 管線執行成功。")
  ```
- **(a) 問題是什麼**：管線實作了 `write_quarantine()`（第 255～264 行）並於多處註解承諾「異常列進隔離區而不是直接丟棄」，但 `main()` 篩出 `bad` 後卻完全沒有呼叫 `write_quarantine(bad, batch_date, lakehouse)`，就印出成功訊息結束。
- **(b) 業務影響（Part A 實算，`DQ-09`）**：
  - 所有被標記 `dq_reason` 的異常單（包含 Part A 的 **50 筆負數金額訂單 / `-12,119,132.93` TWD**，以及未來任何 `bad_timestamp`、`amount_not_numeric`、`updated_at_tie`、`fx_missing`）全部無聲蒸發，下游品質報告與財務人工覆核完全失明，違反資料不丟失與可稽核原則。
- **(c) 修正方式**：於 `main()` 補上隔離區寫出（並可加上 `bad.count()` 監控告警）：
  ```python
  write_fact(good, lakehouse)
  write_quarantine(bad, batch_date, lakehouse)
  ```

---

### [B-10｜P1] `write_fact` 結尾對整張歷史事實表執行 `.collect()`，必然引發 Driver OOM
- **問題位置**：`write_fact()` 第 246～250 行
  ```python
  all_rows = spark.read.format("delta").load(path).collect()
  counts = {}
  for row in all_rows:
      counts[row["order_date"]] = counts.get(row["order_date"], 0) + 1
  print(f"✅ 寫入完成，共 {len(all_rows)} 筆，分區數 {len(counts)}")
  ```
- **(a) 問題是什麼**：典型的 Spark 反模式（Anti-pattern）。每次增量寫入後，竟把整張累積數年的歷史 `fact_order` 全部欄位透過 `.collect()` 拉進單一 Driver 節點的 Python 記憶體，再以單執行緒迴圈逐列計數。
- **(b) 業務影響**：本地數十筆測試資料完全無感，但上了 Microsoft Fabric 正式環境（數千萬至上億列）會立即觸發 **Driver OutOfMemoryError (OOM)** 崩潰；且因發生在 Delta `MERGE` 之後，會導致排程誤判失敗並反覆重試，造成計算資源浪費與下游 Power BI 重新整理延誤。
- **(c) 修正方式**：改為分散式聚合（僅傳回 1 列統計結果到 Driver），或於超大表上直接讀取 Delta Transaction Log 指標：
  ```python
  summary = (
      spark.read.format("delta").load(path)
      .groupBy("order_date").count()
      .agg(
          F.coalesce(F.sum("count"), F.lit(0)).alias("total_rows"),
          F.count("*").alias("num_partitions"),
      )
      .first()
  )
  print(f"✅ 寫入完成，共 {summary['total_rows']} 筆，分區數 {summary['num_partitions']}")
  ```

---

## 4. 延伸觀察：對照 Part A 真實資料的進階品質缺口（P2）與實測排雷

### 4.1 程式碼規格未涵蓋、但在真實資料中存在的重大風險（建議與業務確認後補強）
1. **未偵測 `amount` 異常放大 1,000 倍（`DQ-08`）**：`clean_orders` 僅檢查 `amount <= 0`，未比對商品定價合理性。Part A 實測存在 **40 筆（41 列）金額放大 1,000 倍**的訂單（達 `base_price_twd * quantity` 的 863～1,241 倍），原始總額高達 **109.90 億 TWD（佔原始總 GMV 26.49%）**，放行入倉會嚴重扭曲財報。建議於 `build_fact` 關聯 `products.base_price_twd` 後加掛合理性守門（例如比值 `> 10x` 進隔離區待財務確認）。
2. **未攔截時間向前之異常狀態轉移 `cancelled → paid`（`DQ-10`）**：即便修完 B-06（`s.updated_ts > t.updated_ts`），仍會放行 `day3` 中 **20 筆已取消單於較新時間點變回 `paid`（543.34 萬 TWD，其中 6 筆已過出發日）**。建議與業務確認終止狀態規則後，於 `MERGE` 加入狀態機條件（例如 `AND NOT (t.order_status = 'cancelled' AND s.order_status = 'paid')`）並記錄隔離。
3. **`dim_member` 衝突剔除與哨兵值處理盲點（`DQ-11` / `DQ-12` / `DQ-13`）**：
   - `update_dim_member` 第 147～152 行對同日衝突採 `left_anti` 整日剔除；在 Part A 中 `2026-04-30` 有 **30 位**等級衝突會員（其中 **29 人**無其他月份快照），整日剔除會害這 29 人在 `dim_member` 徹底消失，導致他們的 **429 筆訂單（1.18 億 TWD）** 關聯失敗（`member_sk = NULL`）。建議先向 CRM 確認衝突仲裁規則，而非直接刪除整日。
   - 未清洗 `birth_date = '1900-01-01'`（80 人）與 `city = 'N/A'`（70 人，含 2 人由真縣市退化為 `N/A`，會誤開無意義的假 SCD2 版本）。
   - 第 155 行 `F.concat_ws("|", F.col("member_level"), F.col("city"))` 會自動跳過 `NULL`，極端情況下 `("金卡", NULL)` 與 `(NULL, "金卡")` 會產生相同字串，建議改用 `F.struct("member_level", "city")` 或顯式補哨兵值比對。
4. **程式碼整潔**：第 15 行 `from pyspark.sql.types import DoubleType` 未使用，應移除。

### 4.2 實測確認「非缺陷」項目（Verified Non-Bugs，避免誤判）
為了避免僅憑靜態閱讀臆測 Spark 行為，已於本地 WSL Spark 4.1 實測驗證以下兩項**目前運作正常**：
- **`parse_ts()` 解析三種時間格式（含 UTC `Z`）**：實測 Spark 4.1 的 `try_to_timestamp(col, "yyyy-MM-dd'T'HH:mm:ssXXX")` **可同時正確解析 `+08:00` 與尾碼 `Z`**，且在 `Asia/Taipei` session 時區下，能正確將 `2026-07-01T17:45:00Z` 轉為 `2026-07-02 01:45:00`（跨日 `order_date = 2026-07-02`）。
- **CSV UTF-8 BOM**：實測 Spark 4.1 `spark.read.option("header", True).csv(...)` 讀取含 BOM 的 `dataset/orders_base.csv` 時會自動剝除 BOM，首欄名稱正常為 `'order_id'`，無 `\ufefforder_id` 問題。

---

## 5. 整體部署結論與修改要求

### 結論：**⛔ 不可部署（Block Merge to `main`）**
這段 AI 生成程式碼雖然語法無誤、註解工整，但存在 **「註解說一套、程式做另一套」**（B-02, B-03, B-04, B-05, B-06, B-08, B-09）與 **「脫離真實資料與欄位語意」**（B-01, B-07）兩大典型 AI Coding 失效模式，加上嚴重的 Spark Driver OOM 炸彈（B-10），若直接部署將造成不可接受的財務錯誤與系統中斷。

### 若我是審查者，會要求 AI / 工程師依下列清單修正後再送審：
1. **Must-Fix Before Merge（全部 P0 + P1）**：
   - 依序修復 **B-01 ～ B-10**（特別檢視所有 `join` 類型是否與保留語意一致、匯率公式與日期鍵、SCD2 `lead` 關帳與 PIT Join、Delta `MERGE` 水位、`main()` 補呼叫 `write_quarantine()`、移除 `.collect()`）。
2. **補齊自動化回歸測試門檻（CI Gate）**：
   - 將本報告隨附的 `part_b/tests/test_buggy_pipeline.py`（5 條核心測試）與其餘邊界測試（孤兒產品、`main()` 隔離區寫出）納入 CI，要求全數綠燈且不得修改原版 `conftest.py`。
   - 禁止測試只用「TWD + 單一版本會員 + 造假 `fx` 含 TWD」的玩具資料冒充高覆蓋率。
3. **與業務對齊後納入下個迭代（Follow-up / P2）**：
   - 針對 `DQ-08`（1,000x 金額異常）、`DQ-10`（`cancelled → paid`）與 `DQ-11`（會員同日等級衝突）取得財務／CRM 確認後，補上跨表異常守門與衝突仲裁策略。

---

## 6. B-2 驗證測試設計與實測驗證摘要

### 6.1 5 條測試選題策略（嚴格控制 5 條，依 Part A 量化影響優先）
依據考題規則（**最多計分前 5 條；在官方正確版失敗即 0 分；需能抓出單一瑕疵變體**），將測試檔案命名為 `part_b/tests/test_buggy_pipeline.py`（放入原版 `tests/` 執行時，於 pytest 收集順序排在 `test_example.py` 之前），挑選出業務殺傷力最高且契約介面 100% 無歧義的 5 條測試，一口氣覆蓋 **7 個核心缺陷（B-01, B-02, B-03, B-04, B-06, B-07, B-08）**：

| 測試順序與名稱 | 涵蓋缺陷 | 設計重點與防誤殺考量 |
|---|---|---|
| 1. `test_convert_currency_multiplies_by_order_date_rate` | **B-01 + B-08** | 建 1 筆下單日（匯率 30）≠ 更新日（匯率 32）的 `100 USD` 單，驗 `amount_twd == 3000.0`，自然同時攔截「乘除反」與「對錯日期」兩個單一瑕疵變體。 |
| 2. `test_convert_currency_preserves_twd_without_fx_row_and_flags_missing_fx` | **B-02** | `fx` 刻意不含 `TWD`（對齊真實 `fx_rates.csv`），同時放入 `TWD` 與查無匯率的 `EUR`，驗兩列皆保留、`TWD` 正常換算、`EUR` 標記 `dq_reason == "fx_missing"`。 |
| 3. `test_scd2_dim_member_closes_intervals_and_fact_uses_point_in_time_join` | **B-03 + B-04** | 建單一會員 2 版快照＋兩時期各 1 筆訂單（補齊 `TWD` 匯率以隔離 B-02），先驗 `dim_member` 區間閉合與 `is_current`，再驗 `build_fact` 僅 2 列且各自對應正確歷史卡別。 |
| 4. `test_ntd_currency_alias_converted_as_twd_without_error` | **B-07** | 依 Part A 影響金額優先（5,187 萬 > 孤兒產品 3,293 萬）納入；**防誤殺設計**：串跑 `clean_orders → convert_currency` 只驗 `amount_twd == 15000.0` 且 `dq_reason is None`，不論官方於 Step 2 或 Step 3 處理 `NTD` 皆可綠燈通過。 |
| 5. `test_write_fact_ignores_late_stale_event_and_is_idempotent` | **B-06** | 使用 `tmp_lakehouse` 依序寫入「較新事件 (15:00 `paid`) → 重跑同事件（驗冪等 1 列）→ 晚到舊事件 (10:00 `created`)」，驗最終仍維持 `paid (15:00)` 不被覆寫（刻意避開 `cancelled`，以免與潛在終止狀態規則耦合）。 |

### 6.2 實測結果矩陣（於 PySpark 4.1.1 + Delta 4.3.1 + OpenJDK 17 實跑）

| 測試對象 | `test_buggy_pipeline.py` (5 條) | `test_example.py` (2 條) | 結果說明 |
|---|---|---|---|
| **原版 `buggy_pipeline.py`** | **5 FAILED / 0 PASSED** | **2 PASSED** | 5 條測試全數精準抓錯 |
| **修正版 A**（`NTD → TWD` 修於 `clean_orders`） | **5 PASSED / 0 FAILED** | 2 PASSED | **0 誤殺** |
| **修正版 B**（`NTD` 處理於 `convert_currency`） | **5 PASSED / 0 FAILED** | 2 PASSED | **0 誤殺**（驗證防誤殺設計有效） |
| **7 組單一瑕疵變體**（逐一僅還原 B-01 / B-02 / B-03 / B-04 / B-06 / B-07 / B-08） | **每組均精準 `4 PASSED / 1 FAILED`** | — | **7/7 單一瑕疵全數精準命中，無交叉干擾** |

### 6.3 重現測試指令（詳見 [`part_b/README.md`](../README.md)）
- **Docker（專案根目錄 `liontravel_20261030/` 執行，免複製原檔）**：
  ```powershell
  docker build -t lion-partb candidate_package/part_b
  docker run --rm -v "${PWD}:/repo" -w /repo -e PYTHONPATH=/repo/candidate_package/part_b lion-partb pytest -p conftest -p no:cacheprovider part_b/tests/test_buggy_pipeline.py -v
  ```
- **WSL Ubuntu（無 Docker 環境，專案根目錄執行）**：
  ```bash
  cd /mnt/c/Users/youi.wang/dev/personal/liontravel_20261030
  PYTHONPATH=candidate_package/part_b \
  JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 \
  PYSPARK_PYTHON="$HOME/.venvs/lion-partb/bin/python" \
  SPARK_LOCAL_IP=127.0.0.1 \
  ~/.venvs/lion-partb/bin/pytest -p conftest -p no:cacheprovider part_b/tests/test_buggy_pipeline.py -v
  ```
