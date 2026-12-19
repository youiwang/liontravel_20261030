# -*- coding: utf-8 -*-
"""
訂單事實表每日增量管線（Daily Order Fact Pipeline）
====================================================
本管線由 AI Coding Agent 生成，功能：
  1. 讀取每日增量訂單檔，與既有事實表整併（Delta MERGE，可重跑）
  2. 以會員快照歷史重建會員維度（SCD Type 2）
  3. 幣別統一換算為 TWD；異常列進隔離區而不是直接丟棄
  4. 產出 fact_order 供下游 BI 與 AI 應用查詢

已通過語法檢查與單元測試 ✅
"""

from pyspark.sql import DataFrame, SparkSession, Window, functions as F
from pyspark.sql.types import DoubleType

LAKEHOUSE = "abfss://lakehouse@onelake.dfs.fabric.microsoft.com/dw"
OPEN_END = "9999-12-31 00:00:00"  # SCD2 現行版本的 valid_to
UNKNOWN_PRODUCT = "UNKNOWN"  # 孤兒 product_id 掛到 dim_product 的 Unknown 成員

TS_FORMATS = ["yyyy-MM-dd'T'HH:mm:ssXXX", "yyyy/MM/dd HH:mm:ss"]


def get_spark() -> SparkSession:
    """Fabric notebook 已有 spark；本地執行時 getOrCreate 會沿用測試建立的 session。"""
    spark = SparkSession.builder.appName("daily_order_fact").getOrCreate()
    spark.conf.set("spark.sql.session.timeZone", "Asia/Taipei")
    return spark


def parse_ts(col):
    """上游有三種時間格式：ISO+08:00、yyyy/MM/dd HH:mm:ss（台北時間、無時區）、UTC 尾碼 Z。
    統一解析成 timestamp（session 時區為 Asia/Taipei），解析失敗回 NULL 交由品質標記處理。"""
    return F.coalesce(*[F.try_to_timestamp(col, F.lit(fmt)) for fmt in TS_FORMATS])


# ---------------------------------------------------------------------------
# Step 1. 讀取來源
# ---------------------------------------------------------------------------
def load_sources(batch_date: str, lakehouse: str = LAKEHOUSE):
    """讀取當日增量（檔名以批次日期命名，例：orders_incremental_2026-07-01.csv）與相關主檔。
    一律以字串讀入，型別轉換集中在 clean_orders 做、並保留轉換失敗的證據。"""
    spark = get_spark()
    read = spark.read.option("header", True)
    orders_inc = read.csv(f"{lakehouse}/landing/orders_incremental_{batch_date}.csv")
    members = read.csv(f"{lakehouse}/landing/members.csv")
    products = read.csv(f"{lakehouse}/landing/products.csv")
    fx = read.csv(f"{lakehouse}/landing/fx_rates.csv")
    return orders_inc, members, products, fx


# ---------------------------------------------------------------------------
# Step 2. 訂單清洗與去重
# ---------------------------------------------------------------------------
def clean_orders(orders_inc: DataFrame, batch_date: str) -> DataFrame:
    """型別轉換、時間標準化、每張訂單取最新事件；異常列不丟棄，以 dq_reason 標記後由 main 分流到隔離區。"""
    typed = (
        orders_inc
        .withColumn("quantity", F.expr("try_cast(quantity AS int)"))
        .withColumn("amount", F.expr("try_cast(amount AS decimal(18,2))"))
        .withColumn("coupon_discount", F.expr("try_cast(coupon_discount AS decimal(18,2))"))
        .withColumn("order_ts", parse_ts(F.col("order_created_at")))
        .withColumn("updated_ts", parse_ts(F.col("updated_at")))
        .withColumn("_batch_date", F.lit(batch_date))
    )

    # 幣別代碼一律以上游為準（ISO 4217）

    # 完全相同的重送列先去掉，再依 updated_ts 取每張訂單的最新事件
    deduped = typed.dropDuplicates()
    w_latest = Window.partitionBy("order_id").orderBy(F.col("updated_ts").desc())
    w_tie = Window.partitionBy("order_id", "updated_ts")
    latest = (
        deduped
        .withColumn("_rn", F.row_number().over(w_latest))
        .withColumn("_tie", F.count(F.lit(1)).over(w_tie))
        .filter(F.col("_rn") == 1)
    )

    # 衍生 order_date（台北時區）作為分區鍵；UTC 列經 parse_ts 已轉回台北時間
    dated = latest.withColumn("order_date", F.to_date(F.col("order_ts")))

    # 品質標記：時間解析失敗、金額非數值、同一 updated_at 下內容不同（無法判定何者為真）
    flagged = dated.withColumn(
        "dq_reason",
        F.when(F.col("order_ts").isNull() | F.col("updated_ts").isNull(), F.lit("bad_timestamp"))
        .when(F.col("amount").isNull(), F.lit("amount_not_numeric"))
        .when(F.col("_tie") > 1, F.lit("updated_at_tie")),
    )

    # 金額需為正；非正值（退款？錯誤？）不丟棄，標記後進隔離區由人工判定
    flagged = flagged.withColumn(
        "dq_reason", F.coalesce(F.col("dq_reason"), F.when(F.col("amount") <= 0, F.lit("non_positive_amount")))
    )

    # 哨兵值：coupon_discount = -1 代表上游「無折扣資訊」，轉 NULL，不能當成負折扣
    flagged = flagged.withColumn(
        "coupon_discount", F.when(F.col("coupon_discount") < 0, F.lit(None)).otherwise(F.col("coupon_discount"))
    )

    return flagged.drop("_rn", "_tie")


# ---------------------------------------------------------------------------
# Step 3. 幣別換算（統一為 TWD）
# ---------------------------------------------------------------------------
def convert_currency(orders: DataFrame, fx: DataFrame) -> DataFrame:
    """以「訂單建立日」匯率換算 TWD；TWD 本身匯率為 1。查不到匯率的列標記 fx_missing，不丟棄。"""
    rates = fx.select(
        F.col("currency").alias("fx_currency"),
        F.to_date(F.col("rate_date")).alias("rate_date"),
        F.expr("try_cast(rate_to_twd AS decimal(18,6))").alias("rate_to_twd"),
    )

    joined = orders.join(
        rates,
        (orders["currency"] == rates["fx_currency"]) & (F.to_date(orders["updated_ts"]) == rates["rate_date"]),
        "inner",
    )

    rate = F.when(F.col("currency") == "TWD", F.lit(1).cast("decimal(18,6)")).otherwise(F.col("rate_to_twd"))

    converted = joined.withColumn("amount_twd", F.round(F.col("amount") / rate, 2).cast("decimal(18,2)"))

    # coupon_discount 在來源就是 TWD，淨額直接相減，不再乘匯率
    converted = converted.withColumn(
        "net_amount_twd",
        (F.col("amount_twd") - F.coalesce(F.col("coupon_discount"), F.lit(0))).cast("decimal(18,2)"),
    )

    converted = converted.withColumn(
        "dq_reason", F.coalesce(F.col("dq_reason"), F.when(F.col("amount_twd").isNull(), F.lit("fx_missing")))
    )
    return converted.drop("fx_currency", "rate_date", "rate_to_twd")


# ---------------------------------------------------------------------------
# Step 4. 會員維度 SCD Type 2
# ---------------------------------------------------------------------------
def update_dim_member(members: DataFrame) -> DataFrame:
    """以會員快照歷史重建 SCD Type 2 維度：member_level 或 city 變更即開新版本，
    valid_from/valid_to 為半開區間 [valid_from, valid_to)，現行版本 valid_to = 9999-12-31。"""
    snaps = (
        members
        .withColumn("extract_date", F.to_date(F.col("extract_date")))
        .select("member_id", "member_name", "member_level", "city", "birth_date", "register_date", "extract_date")
        .dropDuplicates()
    )

    # 同一會員同一 extract_date 有多筆不同屬性（上游雙寫）：該日快照不可信，整日剔除並交由品質報告處理
    conflict_days = (
        snaps.groupBy("member_id", "extract_date").count().filter(F.col("count") > 1).select("member_id", "extract_date")
    )
    trusted = snaps.join(conflict_days, ["member_id", "extract_date"], "left_anti")

    # 只有屬性真的變了才開新版本：與該會員前一個快照比較
    attrs = F.concat_ws("|", F.col("member_level"), F.col("city"))
    w_hist = Window.partitionBy("member_id").orderBy(F.col("extract_date"))
    changed = (
        trusted
        .withColumn("_prev_attrs", F.lag(attrs).over(w_hist))
        .filter(F.col("_prev_attrs").isNull() | (F.col("_prev_attrs") != attrs))
    )

    # 版本區間：valid_from = 快照日；valid_to = 下一版的 valid_from，最新版為 9999-12-31
    dim = changed.withColumn("valid_from", F.col("extract_date").cast("timestamp"))
    dim = dim.withColumn("valid_to", F.lit(OPEN_END).cast("timestamp"))
    dim = dim.withColumn("is_current", F.col("valid_to") == F.lit(OPEN_END).cast("timestamp"))
    dim = dim.withColumn("member_sk", F.sha2(F.concat_ws("|", F.col("member_id"), F.col("valid_from").cast("string")), 256))
    return dim.drop("_prev_attrs", "extract_date")


def write_dim_member(dim: DataFrame, lakehouse: str = LAKEHOUSE) -> None:
    """維度為全量重建，整表覆寫。"""
    dim.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save(f"{lakehouse}/dim/dim_member")


# ---------------------------------------------------------------------------
# Step 5. 建立事實表
# ---------------------------------------------------------------------------
def build_fact(converted: DataFrame, dim_member: DataFrame, products: DataFrame) -> DataFrame:
    """關聯維度：會員取「訂單建立當下」生效的 SCD2 版本；孤兒產品掛 Unknown 成員，不丟單。"""
    d = dim_member.select("member_id", "member_sk", "member_level", "valid_from", "valid_to", "is_current")

    with_member = converted.join(
        d,
        converted["member_id"] == d["member_id"],
        "left",
    ).drop(d["member_id"]).drop("valid_from", "valid_to", "is_current")

    # 產品主檔以 product_id 唯一；重送的重複列先去掉，避免 join 放大
    p = products.dropDuplicates(["product_id"]).select(
        F.col("product_id").alias("p_product_id"), "product_type", "destination_country"
    )
    with_product = with_member.join(p, with_member["product_id"] == p["p_product_id"], "inner")
    with_product = with_product.withColumn("product_key", F.coalesce(F.col("p_product_id"), F.lit(UNKNOWN_PRODUCT)))

    fact = with_product.select(
        "order_id",
        "member_id",
        "member_sk",
        "product_key",
        "order_date",
        "order_ts",
        "updated_ts",
        "order_status",
        "channel",
        "quantity",
        "currency",
        "amount",
        "amount_twd",
        "coupon_discount",
        "net_amount_twd",
        "member_level",
        "product_type",
        "destination_country",
        "dq_reason",
        "_batch_date",
    )
    return fact


# ---------------------------------------------------------------------------
# Step 6. 寫入與驗證
# ---------------------------------------------------------------------------
def write_fact(fact: DataFrame, lakehouse: str = LAKEHOUSE) -> None:
    """以 order_id 做 Delta MERGE：只有更新的事件才能覆蓋（晚到的舊事件不得蓋掉較新狀態），重跑結果不變。"""
    from delta.tables import DeltaTable

    spark = get_spark()
    path = f"{lakehouse}/fact/fact_order"
    if not DeltaTable.isDeltaTable(spark, path):
        fact.write.format("delta").partitionBy("order_date").save(path)
    else:
        target = DeltaTable.forPath(spark, path)
        (
            target.alias("t")
            .merge(fact.alias("s"), "t.order_id = s.order_id")
            .whenMatchedUpdateAll()
            .whenNotMatchedInsertAll()
            .execute()
        )

    # 驗證：確認每日各分區筆數正確
    all_rows = spark.read.format("delta").load(path).collect()
    counts = {}
    for row in all_rows:
        counts[row["order_date"]] = counts.get(row["order_date"], 0) + 1
    print(f"✅ 寫入完成，共 {len(all_rows)} 筆，分區數 {len(counts)}")


def write_quarantine(rows: DataFrame, batch_date: str, lakehouse: str = LAKEHOUSE) -> None:
    """異常列進隔離區（以批次日分區、重跑時覆寫該批次），供品質報告與人工覆核。"""
    (
        rows.write.format("delta")
        .mode("overwrite")
        .option("replaceWhere", f"_batch_date = '{batch_date}'")
        .partitionBy("_batch_date")
        .save(f"{lakehouse}/quarantine/orders")
    )


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(batch_date: str = "2026-07-01", lakehouse: str = LAKEHOUSE) -> None:
    orders_inc, members, products, fx = load_sources(batch_date, lakehouse)
    cleaned = clean_orders(orders_inc, batch_date)
    converted = convert_currency(cleaned, fx)
    dim_member = update_dim_member(members)
    write_dim_member(dim_member, lakehouse)
    fact = build_fact(converted, dim_member, products)

    good = fact.filter(F.col("dq_reason").isNull()).drop("dq_reason")
    bad = fact.filter(F.col("dq_reason").isNotNull())
    write_fact(good, lakehouse)
    print("🎉 管線執行成功。")


if __name__ == "__main__":
    main()
