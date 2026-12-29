# -*- coding: utf-8 -*-
"""
Part B 驗證測試（針對 buggy_pipeline.py 審查發現的最嚴重缺陷，共 5 條）
==========================================================================
依業務影響規模（結合 Part A 實測數據）與核心資料倉儲不變量排序（編號對齊 code_review_report.md）：
  1. convert_currency：外幣換算乘除方向錯誤（B-01）＋ 匯率對齊日期誤用 updated_ts（B-08）
  2. convert_currency：inner join 導致 TWD 訂單蒸發且缺匯率列未保留標記 fx_missing（B-02）
  3. update_dim_member + build_fact：SCD2 valid_to 未關帳（B-03）＋ 缺少 Point-in-Time 區間條件造成訂單倍增（B-04）
  4. clean_orders -> convert_currency：非標準幣別 NTD 未依 TWD 換算導致遺失或誤隔離（B-07）
  5. write_fact：Delta MERGE 缺少 updated_ts 水位條件，晚到舊事件會覆蓋較新狀態（B-06）
"""

import pytest
from pyspark.sql import functions as F

from buggy_pipeline import (
    build_fact,
    clean_orders,
    convert_currency,
    update_dim_member,
    write_fact,
)


def test_convert_currency_multiplies_by_order_date_rate(make_orders, make_fx):
    """外幣應「乘以」而非「除以」rate_to_twd，且以訂單建立日（order_date）匯率換算，而非 updated_ts 日期。"""
    orders = make_orders([
        {
            "order_id": "ORD_FX_1",
            "currency": "USD",
            "amount": "100",
            "coupon_discount": "0",
            "order_created_at": "2026-06-20T10:00:00+08:00",
            "updated_at": "2026-07-01T10:00:00+08:00",
        }
    ])
    fx = make_fx([
        {"rate_date": "2026-06-20", "currency": "USD", "rate_to_twd": "30.0"},
        {"rate_date": "2026-07-01", "currency": "USD", "rate_to_twd": "32.0"},
    ])

    cleaned = clean_orders(orders, batch_date="2026-07-01")
    converted = convert_currency(cleaned, fx)

    rows = converted.collect()
    assert len(rows) == 1
    assert rows[0]["dq_reason"] is None
    assert float(rows[0]["amount_twd"]) == pytest.approx(3000.0)
    assert float(rows[0]["net_amount_twd"]) == pytest.approx(3000.0)


def test_convert_currency_preserves_twd_without_fx_row_and_flags_missing_fx(make_orders, make_fx):
    """fx_rates 不含 TWD 時，TWD 訂單仍須以匯率 1 保留；查無匯率的外幣不可丟棄，須標記 dq_reason='fx_missing'。"""
    orders = make_orders([
        {
            "order_id": "ORD_TWD",
            "currency": "TWD",
            "amount": "5000",
            "coupon_discount": "500",
            "order_created_at": "2026-07-01T10:00:00+08:00",
            "updated_at": "2026-07-01T10:05:00+08:00",
        },
        {
            "order_id": "ORD_NO_FX",
            "currency": "EUR",
            "amount": "200",
            "coupon_discount": "0",
            "order_created_at": "2026-07-01T10:00:00+08:00",
            "updated_at": "2026-07-01T10:05:00+08:00",
        },
    ])
    # 比照真實 fx_rates.csv：只含外幣（USD），不含 TWD 與 EUR
    fx = make_fx([
        {"rate_date": "2026-07-01", "currency": "USD", "rate_to_twd": "32.0"},
    ])

    cleaned = clean_orders(orders, batch_date="2026-07-01")
    converted = convert_currency(cleaned, fx)

    by_id = {r["order_id"]: r for r in converted.collect()}
    assert set(by_id.keys()) == {"ORD_TWD", "ORD_NO_FX"}

    assert by_id["ORD_TWD"]["dq_reason"] is None
    assert float(by_id["ORD_TWD"]["amount_twd"]) == pytest.approx(5000.0)
    assert float(by_id["ORD_TWD"]["net_amount_twd"]) == pytest.approx(4500.0)

    assert by_id["ORD_NO_FX"]["amount_twd"] is None
    assert by_id["ORD_NO_FX"]["dq_reason"] == "fx_missing"


def test_scd2_dim_member_closes_intervals_and_fact_uses_point_in_time_join(
    make_orders, make_members, make_products, make_fx
):
    """SCD2 舊版本 valid_to 須關帳為下一版 valid_from（is_current=False），且 build_fact 須依下單時間關聯不倍增。"""
    members = make_members([
        {"member_id": "M1", "member_level": "一般", "city": "台北市", "extract_date": "2026-04-30"},
        {"member_id": "M1", "member_level": "銀卡", "city": "台北市", "extract_date": "2026-06-01"},
    ])
    orders = make_orders([
        {
            "order_id": "ORD_MAY",
            "member_id": "M1",
            "product_id": "P1",
            "currency": "TWD",
            "amount": "10000",
            "order_created_at": "2026-05-15T10:00:00+08:00",
            "updated_at": "2026-05-15T10:05:00+08:00",
        },
        {
            "order_id": "ORD_JUN",
            "member_id": "M1",
            "product_id": "P1",
            "currency": "TWD",
            "amount": "20000",
            "order_created_at": "2026-06-15T10:00:00+08:00",
            "updated_at": "2026-06-15T10:05:00+08:00",
        },
    ])
    products = make_products([{"product_id": "P1"}])
    # 補入 TWD 匯率，使本測試嚴格隔離於 convert_currency 的 inner join 問題
    fx = make_fx([
        {"rate_date": "2026-05-15", "currency": "TWD", "rate_to_twd": "1.0"},
        {"rate_date": "2026-06-15", "currency": "TWD", "rate_to_twd": "1.0"},
    ])

    dim = update_dim_member(members)
    dim_rows = dim.orderBy("valid_from").collect()
    assert len(dim_rows) == 2
    v1, v2 = dim_rows
    assert v1["valid_to"] == v2["valid_from"]
    assert v1["is_current"] is False
    assert v2["is_current"] is True

    cleaned = clean_orders(orders, batch_date="2026-07-01")
    converted = convert_currency(cleaned, fx)
    fact = build_fact(converted, dim, products)

    fact_rows = fact.collect()
    assert len(fact_rows) == 2
    by_id = {r["order_id"]: r for r in fact_rows}
    assert by_id["ORD_MAY"]["member_level"] == "一般"
    assert by_id["ORD_MAY"]["member_sk"] == v1["member_sk"]
    assert by_id["ORD_JUN"]["member_level"] == "銀卡"
    assert by_id["ORD_JUN"]["member_sk"] == v2["member_sk"]


def test_ntd_currency_alias_converted_as_twd_without_error(make_orders, make_fx):
    """上游非標準幣別 NTD 應等同 TWD（匯率 1）換算，不可遺失或被誤判為 fx_missing。"""
    orders = make_orders([
        {
            "order_id": "ORD_NTD",
            "currency": "NTD",
            "amount": "15000",
            "coupon_discount": "0",
            "order_created_at": "2026-07-01T10:00:00+08:00",
            "updated_at": "2026-07-01T10:05:00+08:00",
        }
    ])
    # 補入 TWD 匯率以隔離 inner join 瑕疵，專注驗證 NTD 別名處理（不論於 clean_orders 或 convert_currency 實作皆通過）
    fx = make_fx([
        {"rate_date": "2026-07-01", "currency": "USD", "rate_to_twd": "32.0"},
        {"rate_date": "2026-07-01", "currency": "TWD", "rate_to_twd": "1.0"},
    ])

    cleaned = clean_orders(orders, batch_date="2026-07-01")
    converted = convert_currency(cleaned, fx)

    rows = converted.collect()
    assert len(rows) == 1
    assert rows[0]["dq_reason"] is None
    assert float(rows[0]["amount_twd"]) == pytest.approx(15000.0)
    assert float(rows[0]["net_amount_twd"]) == pytest.approx(15000.0)


def test_write_fact_ignores_late_stale_event_and_is_idempotent(
    spark, tmp_lakehouse, make_orders, make_members, make_products, make_fx
):
    """Delta MERGE 須比對 updated_ts：晚到的較舊事件不得覆蓋既有較新狀態，且同事件重跑結果冪等。"""
    members = make_members([{"member_id": "M1", "member_level": "金卡", "extract_date": "2026-04-30"}])
    products = make_products([{"product_id": "P1"}])
    fx = make_fx([{"rate_date": "2026-07-01", "currency": "TWD", "rate_to_twd": "1.0"}])
    dim = update_dim_member(members)

    def _make_good_fact(order_status: str, updated_at: str, batch_date: str):
        orders = make_orders([
            {
                "order_id": "ORD_MERGE",
                "member_id": "M1",
                "product_id": "P1",
                "currency": "TWD",
                "amount": "10000",
                "order_status": order_status,
                "order_created_at": "2026-07-01T09:00:00+08:00",
                "updated_at": updated_at,
            }
        ])
        cleaned = clean_orders(orders, batch_date=batch_date)
        converted = convert_currency(cleaned, fx)
        return build_fact(converted, dim, products).filter(F.col("dq_reason").isNull()).drop("dq_reason")

    newer = _make_good_fact("paid", "2026-07-01T15:00:00+08:00", batch_date="2026-07-01")
    expected_ts = newer.first()["updated_ts"]
    stale = _make_good_fact("created", "2026-07-01T10:00:00+08:00", batch_date="2026-07-02")

    # 1. 先寫較新事件 (15:00 paid)
    write_fact(newer, lakehouse=tmp_lakehouse)
    # 2. 重跑同一筆較新事件應維持冪等（仍為 1 列）
    write_fact(newer, lakehouse=tmp_lakehouse)
    # 3. 晚到的較舊事件 (10:00 created) 不得覆蓋既有的較新狀態
    write_fact(stale, lakehouse=tmp_lakehouse)

    result = spark.read.format("delta").load(f"{tmp_lakehouse}/fact/fact_order").collect()
    assert len(result) == 1
    assert result[0]["order_id"] == "ORD_MERGE"
    assert result[0]["order_status"] == "paid"
    assert result[0]["updated_ts"] == expected_ts
