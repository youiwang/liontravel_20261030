# -*- coding: utf-8 -*-
"""
Part B 測試用 fixture（候選人請勿修改本檔；閱卷時會以原版 conftest.py 執行你的測試）
================================================================================
提供：
    spark            session 等級的 SparkSession（已啟用 Delta、時區 Asia/Taipei）
    tmp_lakehouse    每個測試獨立的暫存 lakehouse 目錄（傳給 write_fact / write_quarantine 等 I/O 函式）
    make_orders / make_members / make_products / make_fx
                     用 Python dict 建最小測試資料；沒給的欄位會套用合理預設值，
                     欄位型別一律是字串（與 load_sources 讀 CSV 的結果一致）

範例見 tests/test_example.py。
"""

import os
import sys

import pytest
from pyspark.sql import SparkSession
from pyspark.sql.types import StringType, StructField, StructType

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:  # 讓 `from buggy_pipeline import ...` 在任何工作目錄都成立
    sys.path.insert(0, HERE)

ORDER_COLS = [
    "order_id", "member_id", "product_id", "channel", "order_status", "quantity", "currency", "amount",
    "coupon_discount", "order_created_at", "departure_date", "updated_at",
]
MEMBER_COLS = ["member_id", "member_name", "member_level", "city", "birth_date", "register_date", "extract_date"]
PRODUCT_COLS = [
    "product_id", "product_name", "product_type", "destination_country", "destination_city", "trip_days",
    "base_price_twd", "is_active",
]
FX_COLS = ["rate_date", "currency", "rate_to_twd"]

ORDER_DEFAULT = {
    "order_id": "ORD00000001", "member_id": "M000001", "product_id": "P00001", "channel": "web",
    "order_status": "paid", "quantity": "1", "currency": "TWD", "amount": "10000", "coupon_discount": "0",
    "order_created_at": "2026-07-01T10:00:00+08:00", "departure_date": "2026-08-01",
    "updated_at": "2026-07-01T10:05:00+08:00",
}
MEMBER_DEFAULT = {
    "member_id": "M000001", "member_name": "王小明", "member_level": "一般", "city": "台北市",
    "birth_date": "1990-01-01", "register_date": "2020-01-01", "extract_date": "2026-04-30",
}
PRODUCT_DEFAULT = {
    "product_id": "P00001", "product_name": "東京5日自由行", "product_type": "自由行", "destination_country": "日本",
    "destination_city": "東京", "trip_days": "5", "base_price_twd": "30000", "is_active": "Y",
}
FX_DEFAULT = {"rate_date": "2026-07-01", "currency": "USD", "rate_to_twd": "32.0"}


@pytest.fixture(scope="session")
def spark():
    from delta import configure_spark_with_delta_pip

    builder = (
        SparkSession.builder.master("local[2]")
        .appName("part_b_tests")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
        .config("spark.sql.session.timeZone", "Asia/Taipei")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.default.parallelism", "2")
        .config("spark.ui.enabled", "false")
        .config("spark.driver.host", "127.0.0.1")
    )
    s = configure_spark_with_delta_pip(builder).getOrCreate()
    s.sparkContext.setLogLevel("ERROR")
    yield s
    s.stop()


@pytest.fixture
def tmp_lakehouse(tmp_path):
    """獨立的暫存 lakehouse 根目錄；底下的 fact/、dim/、quarantine/ 由管線自己建立。"""
    return str(tmp_path / "lakehouse")


def _df(spark, rows, cols, default):
    schema = StructType([StructField(c, StringType(), True) for c in cols])
    data = []
    for r in rows:
        unknown = set(r) - set(cols)
        if unknown:
            raise KeyError(f"未知欄位：{sorted(unknown)}；可用欄位：{cols}")
        merged = {**default, **r}
        data.append(tuple(None if merged[c] is None else str(merged[c]) for c in cols))
    return spark.createDataFrame(data, schema)


@pytest.fixture
def make_orders(spark):
    """make_orders([{"order_id": "A", "amount": "-50"}, ...]) → 字串欄位的訂單 DataFrame。"""
    return lambda rows: _df(spark, rows, ORDER_COLS, ORDER_DEFAULT)


@pytest.fixture
def make_members(spark):
    return lambda rows: _df(spark, rows, MEMBER_COLS, MEMBER_DEFAULT)


@pytest.fixture
def make_products(spark):
    return lambda rows: _df(spark, rows, PRODUCT_COLS, PRODUCT_DEFAULT)


@pytest.fixture
def make_fx(spark):
    return lambda rows: _df(spark, rows, FX_COLS, FX_DEFAULT)
