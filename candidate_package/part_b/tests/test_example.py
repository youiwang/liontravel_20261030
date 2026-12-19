# -*- coding: utf-8 -*-
"""
示範測試：說明測試的寫法與格式。這兩個測試在 buggy_pipeline.py 上會通過（它們不是在抓瑕疵），
用來確認你的環境正常。你自己的測試請另外寫在 tests/test_*.py，每一條都應該在 buggy_pipeline.py 上失敗。

規則回顧（詳見考題卷 Part B）：
    - 用 conftest.py 的 make_* helper 自己建最小資料，不要讀 dataset/ 的 CSV、不要寫死題目資料的數值
    - 每條測試只驗一個性質，測試名稱說清楚在驗什麼（閱卷者會對照你的審查報告）
    - 需要寫 Delta 表的測試請用 tmp_lakehouse fixture，不要寫到固定路徑
"""

from pyspark.sql import functions as F

from buggy_pipeline import build_fact, clean_orders, convert_currency, update_dim_member


def test_example_clean_orders_keeps_one_row_per_order(make_orders):
    orders = make_orders([
        {"order_id": "A", "order_status": "paid", "updated_at": "2026-07-01T10:00:00+08:00"},
        {"order_id": "B", "order_status": "created", "updated_at": "2026-07-01T11:00:00+08:00"},
    ])
    out = clean_orders(orders, batch_date="2026-07-01")
    assert out.count() == 2
    assert "order_date" in out.columns and "dq_reason" in out.columns


def test_example_end_to_end_twd_order(make_orders, make_members, make_products, make_fx):
    orders = make_orders([{"order_id": "A", "member_id": "M1", "product_id": "P1", "currency": "TWD", "amount": "5000"}])
    members = make_members([{"member_id": "M1", "member_level": "金卡", "extract_date": "2026-04-30"}])
    products = make_products([{"product_id": "P1"}])
    fx = make_fx([
        {"rate_date": "2026-07-01", "currency": "USD", "rate_to_twd": "32.0"},
        {"rate_date": "2026-07-01", "currency": "TWD", "rate_to_twd": "1.0"},
    ])

    cleaned = clean_orders(orders, batch_date="2026-07-01")
    converted = convert_currency(cleaned, fx)
    dim = update_dim_member(members)
    fact = build_fact(converted, dim, products)

    row = fact.filter(F.col("order_id") == "A").first()
    assert row is not None
    assert float(row["amount_twd"]) == 5000.0
