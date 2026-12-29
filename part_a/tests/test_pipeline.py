"""Unit and integration tests for Part A Star Schema & Idempotent Incremental ETL."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from part_a.src.db import compute_warehouse_snapshot, get_connection, init_schema
from part_a.src.dims import (
    build_dim_date,
    build_dim_member,
    build_dim_product,
    load_fx_rates,
    make_member_attr_hash,
    make_member_sk,
)
from part_a.src.fact_orders import load_order_batch
from part_a.src.pipeline import run_scd2_invariants


def _write_bom_csv(path: Path, header: str, rows: list[str]) -> Path:
    """Write a UTF-8 with BOM CSV file mimicking raw dataset format."""
    content = "\r\n".join([header] + rows) + "\r\n"
    path.write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8"))
    return path


class TestPartAPipeline(unittest.TestCase):
    """End-to-end synthetic unit tests verifying every engineering requirement & DQ rule."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.db_path = self.tmp / "test_wh.db"
        self.conn = get_connection(self.db_path)
        init_schema(self.conn)
        build_dim_date(self.conn, "2026-04-28", "2026-10-31")

        # Reference FX rates (including 2026-04-30 vs 2026-05-01 to verify UTC midnight shift)
        self.fx_csv = _write_bom_csv(
            self.tmp / "fx_rates.csv",
            "rate_date,currency,rate_to_twd",
            [
                "2026-04-30,USD,30.0",
                "2026-05-01,USD,32.0",
                "2026-05-15,USD,31.0",
                "2026-06-15,USD,31.5",
                "2026-07-01,USD,30.5",
                "2026-07-02,JPY,0.20",
                "2026-07-03,USD,30.4",
            ],
        )
        load_fx_rates(self.conn, self.fx_csv)

        # Master products
        self.prod_csv = _write_bom_csv(
            self.tmp / "products.csv",
            "product_id,product_name,product_type,destination_country,destination_city,trip_days,base_price_twd,is_active",
            [
                "P00001,東京5日自由行,自由行,日本,東京,5,50000,Y",
                "P00002,首爾4日機票,機票,韓國,首爾,4,20000,N",
            ],
        )
        build_dim_product(self.conn, self.prod_csv)

        # Members covering ALL SCD2 edge cases:
        # M1: upgrades 一般 -> 銀卡 on 2026-05-31, then upgrades 銀卡 -> 金卡 on 2026-06-30
        # M2: conflicting levels on 2026-04-30 (一般 vs 白金 -> picks 白金, conflict=1) + no-change 06-30
        # M3: birth_date=1900-01-01 on 04-30, real birth_date on 05-31 (no tracked change -> suppress!)
        # M4: valid city 台北市 on 04-30, regresses to N/A on 06-30 (carried forward -> suppress!)
        # M5: city N/A on 04-30 -> real city 高雄市 on 05-31 (legitimate SCD2 split!)
        self.mem_csv = _write_bom_csv(
            self.tmp / "members.csv",
            "member_id,member_name,member_level,city,birth_date,register_date,extract_date",
            [
                "M000001,王小明,一般,台北市,1990-01-01,2020-01-01,2026-04-30",
                "M000001,王小明,銀卡,台北市,1990-01-01,2020-01-01,2026-05-31",
                "M000001,王小明,金卡,新北市,1990-01-01,2020-01-01,2026-06-30",
                "M000002,林美華,一般,台中市,1985-05-05,2019-03-10,2026-04-30",
                "M000002,林美華,白金,台中市,1985-05-05,2019-03-10,2026-04-30",
                "M000002,林美華,白金,台中市,1985-05-05,2019-03-10,2026-06-30",
                "M000003,陳大文,銀卡,台南市,1900-01-01,2021-07-01,2026-04-30",
                "M000003,陳大文,銀卡,台南市,1988-08-08,2021-07-01,2026-05-31",
                "M000004,張雅婷,金卡,台北市,1992-02-02,2022-01-01,2026-04-30",
                "M000004,張雅婷,金卡,N/A,1992-02-02,2022-01-01,2026-06-30",
                "M000005,李冠宇,一般,N/A,1900-01-01,2023-05-05,2026-04-30",
                "M000005,李冠宇,一般,高雄市,1900-01-01,2023-05-05,2026-05-31",
            ],
        )
        self.mem_stats = build_dim_member(self.conn, self.mem_csv)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()

    def test_dim_member_scd2_integrity_and_cleaning(self) -> None:
        """Verify half-open SCD2 intervals [from, to), attr_hash, deterministic SK, conflict tie-breaker, and 5 invariants."""
        # M1: 3 contiguous half-open versions [effective_from, effective_to)
        m1 = self.conn.execute(
            "SELECT member_sk, member_level, city, attr_hash, effective_from, effective_to, is_current, version_num "
            "FROM dim_member WHERE member_id='M000001' ORDER BY version_num"
        ).fetchall()
        self.assertEqual(len(m1), 3)
        self.assertEqual(
            tuple(m1[0]),
            (make_member_sk("M000001", "2026-04-30"), "一般", "台北市", make_member_attr_hash("一般", "台北市"), "2026-04-30", "2026-05-31", 0, 1),
        )
        self.assertEqual(
            tuple(m1[1]),
            (make_member_sk("M000001", "2026-05-31"), "銀卡", "台北市", make_member_attr_hash("銀卡", "台北市"), "2026-05-31", "2026-06-30", 0, 2),
        )
        self.assertEqual(
            tuple(m1[2]),
            (make_member_sk("M000001", "2026-06-30"), "金卡", "新北市", make_member_attr_hash("金卡", "新北市"), "2026-06-30", "9999-12-31", 1, 3),
        )

        # M2: conflict resolved to highest (白金), has_source_conflict=1, 06-30 no-change suppressed
        m2 = self.conn.execute(
            "SELECT member_level, has_source_conflict, is_current FROM dim_member WHERE member_id='M000002'"
        ).fetchall()
        self.assertEqual(len(m2), 1)
        self.assertEqual(tuple(m2[0]), ("白金", 1, 1))

        # M3: birth_date 1900-01-01 recovered to 1988-08-08, no fake SCD2 version split
        m3 = self.conn.execute(
            "SELECT birth_date, effective_from, effective_to FROM dim_member WHERE member_id='M000003'"
        ).fetchall()
        self.assertEqual(len(m3), 1)
        self.assertEqual(tuple(m3[0]), ("1988-08-08", "2026-04-30", "9999-12-31"))

        # M4: valid city 台北市 carried forward over N/A regression -> 1 version
        m4 = self.conn.execute("SELECT city FROM dim_member WHERE member_id='M000004'").fetchall()
        self.assertEqual(len(m4), 1)
        self.assertEqual(m4[0]["city"], "台北市")

        # M5: N/A -> 高雄市 creates 2 half-open versions; unrecoverable 1900-01-01 -> NULL
        m5 = self.conn.execute(
            "SELECT city, birth_date, effective_from, effective_to "
            "FROM dim_member WHERE member_id='M000005' ORDER BY version_num"
        ).fetchall()
        self.assertEqual(len(m5), 2)
        self.assertEqual(tuple(m5[0]), (None, None, "2026-04-30", "2026-05-31"))
        self.assertEqual(tuple(m5[1]), ("高雄市", None, "2026-05-31", "9999-12-31"))

        # Stateless deterministic SK test: rebuilding with an earlier new member M000000 keeps M000001's SKs unchanged!
        sk_m1_before = [r["member_sk"] for r in m1]
        mem_with_m0 = _write_bom_csv(
            self.tmp / "members_with_m0.csv",
            "member_id,member_name,member_level,city,birth_date,register_date,extract_date",
            [
                "M000000,先來客,一般,台北市,1991-01-01,2018-01-01,2026-04-30",
                "M000001,王小明,一般,台北市,1990-01-01,2020-01-01,2026-04-30",
                "M000001,王小明,銀卡,台北市,1990-01-01,2020-01-01,2026-05-31",
                "M000001,王小明,金卡,新北市,1990-01-01,2020-01-01,2026-06-30",
            ],
        )
        conn2 = get_connection(self.tmp / "test_wh_stateless.db")
        try:
            init_schema(conn2)
            build_dim_member(conn2, mem_with_m0)
            sk_m1_after = [
                r["member_sk"]
                for r in conn2.execute(
                    "SELECT member_sk FROM dim_member WHERE member_id='M000001' ORDER BY version_num"
                ).fetchall()
            ]
            self.assertEqual(sk_m1_before, sk_m1_after)
        finally:
            conn2.close()

        # Run all 5 SQL SCD2 invariant assertions
        inv = run_scd2_invariants(self.conn)
        self.assertEqual(len(inv), 5)
        self.assertTrue(all(x["passed"] for x in inv))

    def test_timestamp_currency_coupon_orphan_and_quarantine(self) -> None:
        """Verify UTC midnight shift FX, slash naive TZ, NTD, coupon=-1, orphan product, 1000x & negative quarantine."""
        base_csv = _write_bom_csv(
            self.tmp / "orders_base.csv",
            "order_id,member_id,product_id,channel,order_status,quantity,currency,amount,coupon_discount,order_created_at,departure_date,updated_at",
            [
                # ORD1: UTC Z crossing midnight (2026-04-30T17:00:00Z -> 2026-05-01T01:00:00+08:00), must use 05-01 USD rate 32.0!
                "ORD00000001,M000001,P00001,web,paid,1,USD,1500.0,100.0,2026-04-30T17:00:00Z,2026-07-10,2026-05-01T02:00:00+08:00",
                # ORD2: Slash naive + NTD + coupon=-1 + within-batch duplicate (keep latest updated_at)
                "ORD00000002,M000001,P00001,app,created,1,NTD,50000.0,-1.0,2026/05/15 10:00:00,2026-08-01,2026-05-15T12:00:00+08:00",
                "ORD00000002,M000001,P00001,app,created,1,NTD,50000.0,-1.0,2026/05/15 10:00:00,2026-08-01,2026-05-15T12:00:15+08:00",
                # ORD3: Orphan product P99999 -> inferred dim_product
                "ORD00000003,M000002,P99999,門市,completed,1,TWD,45000.0,0.0,2026-05-15T14:00:00+08:00,2026-06-20,2026-05-16T09:00:00+08:00",
                # ORD4: 1000x inflated amount -> quarantined
                "ORD00000004,M000003,P00001,電銷,paid,1,TWD,50000000.0,200.0,2026-05-15T15:00:00+08:00,2026-08-15,2026-05-16T10:00:00+08:00",
                # ORD5: Negative amount -> quarantined
                "ORD00000005,M000004,P00001,web,paid,1,TWD,-50000.0,100.0,2026-05-15T16:00:00+08:00,2026-08-15,2026-05-16T11:00:00+08:00",
                # ORD6: Cancelled in base (will receive illegal cancelled->paid in day3)
                "ORD00000006,M000001,P00002,web,cancelled,1,TWD,20000.0,0.0,2026-05-15T11:00:00+08:00,2026-06-01,2026-05-16T11:00:00+08:00",
            ],
        )

        res = load_order_batch(self.conn, base_csv, "base")
        self.assertEqual(res["within_batch_dups"], 1)
        self.assertEqual(res["inserted_fact"], 4)
        self.assertEqual(res["quarantined_upserted"], 2)

        # Verify ORD1: shifted to 20260501, USD rate 32.0 -> 48000 gross, 47900 net, M1 level on 05-01 = 一般
        o1 = self.conn.execute(
            """
            SELECT f.order_date_key, f.fx_rate_to_twd, f.gross_amount_twd, f.net_amount_twd, m.member_level
            FROM fact_order f JOIN dim_member m ON f.member_sk = m.member_sk
            WHERE f.order_id = 'ORD00000001'
            """
        ).fetchone()
        self.assertEqual(o1["order_date_key"], 20260501)
        self.assertEqual(o1["fx_rate_to_twd"], 32.0)
        self.assertEqual(o1["gross_amount_twd"], 48000.0)
        self.assertEqual(o1["net_amount_twd"], 47900.0)
        self.assertEqual(o1["member_level"], "一般")

        # Verify ORD2: NTD -> TWD, coupon=-1 -> NULL & is_coupon_missing=1, net=50000 (NOT 50001!), updated_at latest
        o2 = self.conn.execute(
            "SELECT original_currency, coupon_discount_twd, is_coupon_missing, net_amount_twd, updated_at_tw "
            "FROM fact_order WHERE order_id = 'ORD00000002'"
        ).fetchone()
        self.assertEqual(o2["original_currency"], "TWD")
        self.assertIsNone(o2["coupon_discount_twd"])
        self.assertEqual(o2["is_coupon_missing"], 1)
        self.assertEqual(o2["net_amount_twd"], 50000.0)
        self.assertEqual(o2["updated_at_tw"], "2026-05-15T12:00:15+08:00")

        # Verify ORD3: orphan P99999 created inferred dim_product
        o3 = self.conn.execute(
            "SELECT p.product_id, p.is_inferred FROM fact_order f JOIN dim_product p ON f.product_sk = p.product_sk "
            "WHERE f.order_id = 'ORD00000003'"
        ).fetchone()
        self.assertEqual(o3["product_id"], "P99999")
        self.assertEqual(o3["is_inferred"], 1)

        # Verify quarantine table contents & estimated corrected amounts
        q = {
            r["order_id"]: dict(r)
            for r in self.conn.execute("SELECT order_id, quarantine_reason, estimated_corrected_twd FROM fact_order_quarantine").fetchall()
        }
        self.assertEqual(q["ORD00000004"]["quarantine_reason"], "AMOUNT_1000X_OUTLIER")
        self.assertEqual(q["ORD00000004"]["estimated_corrected_twd"], 50000.0)
        self.assertEqual(q["ORD00000005"]["quarantine_reason"], "NEGATIVE_AMOUNT")
        self.assertEqual(q["ORD00000005"]["estimated_corrected_twd"], 50000.0)

    def test_incremental_updates_pit_scd2_stale_guard_and_idempotency(self) -> None:
        """Verify incremental updates, late-arriving June order PIT SCD2, stale rejection, terminal guard, and idempotency."""
        base_csv = _write_bom_csv(
            self.tmp / "orders_base.csv",
            "order_id,member_id,product_id,channel,order_status,quantity,currency,amount,coupon_discount,order_created_at,departure_date,updated_at",
            [
                "ORD00000001,M000001,P00001,web,created,1,TWD,50000.0,0.0,2026-05-15T10:00:00+08:00,2026-08-01,2026-05-15T11:00:00+08:00",
                # Exact half-open boundary test: 2026-05-30 -> v1 (一般), 2026-05-31 -> v2 (銀卡) with zero inflation!
                "ORD00000002,M000001,P00001,web,paid,1,TWD,50000.0,0.0,2026-05-30T23:59:59+08:00,2026-08-01,2026-05-31T01:00:00+08:00",
                "ORD00000003,M000001,P00001,web,paid,1,TWD,50000.0,0.0,2026-05-31T00:00:00+08:00,2026-08-01,2026-05-31T01:00:00+08:00",
                "ORD00000006,M000001,P00002,web,cancelled,1,TWD,20000.0,0.0,2026-05-15T11:00:00+08:00,2026-06-01,2026-05-16T11:00:00+08:00",
                "ORD00000004,M000003,P00001,電銷,paid,1,TWD,50000000.0,200.0,2026-05-15T15:00:00+08:00,2026-08-15,2026-05-16T10:00:00+08:00",
            ],
        )
        day1_csv = _write_bom_csv(
            self.tmp / "orders_incremental_day1.csv",
            "order_id,member_id,product_id,channel,order_status,quantity,currency,amount,coupon_discount,order_created_at,departure_date,updated_at",
            [
                # Legitimate update: ORD1 created -> paid
                "ORD00000001,M000001,P00001,web,paid,1,TWD,50000.0,0.0,2026-05-15T10:00:00+08:00,2026-08-01,2026-07-01T10:00:00+08:00",
                # New order on 07-01 (already cancelled on 07-02) -> M1 is 金卡 on 07-01
                "ORD00000010,M000001,P00001,app,cancelled,1,USD,1500.0,0.0,2026-07-01T08:00:00+08:00,2026-09-01,2026-07-02T20:00:00+08:00",
                # Quarantined ORD4 status update paid -> completed
                "ORD00000004,M000003,P00001,電銷,completed,1,TWD,50000000.0,200.0,2026-05-15T15:00:00+08:00,2026-08-15,2026-07-01T09:00:00+08:00",
            ],
        )
        day2_csv = _write_bom_csv(
            self.tmp / "orders_incremental_day2.csv",
            "order_id,member_id,product_id,channel,order_status,quantity,currency,amount,coupon_discount,order_created_at,departure_date,updated_at",
            [
                # Stale out-of-order event: ORD10 paid at 07-01T14:00 (30h earlier than day1 cancelled) -> MUST IGNORE
                "ORD00000010,M000001,P00001,app,paid,1,USD,1500.0,0.0,2026-07-01T08:00:00+08:00,2026-09-01,2026-07-01T14:00:00+08:00",
                # Late-arriving June order for M1 (created 2026-06-15 -> MUST join M1's June SCD2 version = 銀卡, NOT 金卡!)
                "ORD00000020,M000001,P00001,web,paid,1,USD,1600.0,50.0,2026-06-15T09:00:00+08:00,2026-08-10,2026-07-02T10:00:00+08:00",
            ],
        )
        day3_csv = _write_bom_csv(
            self.tmp / "orders_incremental_day3.csv",
            "order_id,member_id,product_id,channel,order_status,quantity,currency,amount,coupon_discount,order_created_at,departure_date,updated_at",
            [
                # Forward-timestamp illegal cancelled -> paid on ORD6 -> MUST BLOCK and keep cancelled
                "ORD00000006,M000001,P00002,web,paid,1,TWD,20000.0,0.0,2026-05-15T11:00:00+08:00,2026-06-01,2026-07-03T15:00:00+08:00",
                # Legitimate update: ORD1 paid -> completed
                "ORD00000001,M000001,P00001,web,completed,1,TWD,50000.0,0.0,2026-05-15T10:00:00+08:00,2026-08-01,2026-07-03T16:00:00+08:00",
            ],
        )

        load_order_batch(self.conn, base_csv, "base")
        load_order_batch(self.conn, day1_csv, "day1")
        r2 = load_order_batch(self.conn, day2_csv, "day2")
        r3 = load_order_batch(self.conn, day3_csv, "day3")

        self.assertEqual(r2["ignored_stale"], 1)
        self.assertEqual(r3["blocked_transition"], 1)
        self.assertEqual(r3["updated_fact"], 1)

        # Verify statuses
        statuses = {
            r["order_id"]: r["order_status"]
            for r in self.conn.execute("SELECT order_id, order_status FROM fact_order").fetchall()
        }
        self.assertEqual(statuses["ORD00000001"], "completed")
        self.assertEqual(statuses["ORD00000006"], "cancelled")  # Blocked cancelled->paid!
        self.assertEqual(statuses["ORD00000010"], "cancelled")  # Ignored stale paid!
        self.assertEqual(statuses["ORD00000020"], "paid")

        # Verify quarantine ORD4 updated paid -> completed
        q4 = self.conn.execute("SELECT order_status FROM fact_order_quarantine WHERE order_id='ORD00000004'").fetchone()
        self.assertEqual(q4["order_status"], "completed")

        # Verify SCD2 Point-in-Time join across all 3 versions of M1:
        # ORD1 (05-15 -> 一般), ORD20 late-arriving (06-15 -> 銀卡), ORD10 (07-01 -> 金卡)
        pit = {
            r["order_id"]: (r["member_level"], r["city"], r["fx_rate_to_twd"])
            for r in self.conn.execute(
                """
                SELECT f.order_id, m.member_level, m.city, f.fx_rate_to_twd
                FROM fact_order f JOIN dim_member m ON f.member_sk = m.member_sk
                WHERE m.member_id = 'M000001'
                """
            ).fetchall()
        }
        self.assertEqual(pit["ORD00000001"], ("一般", "台北市", 1.0))
        self.assertEqual(pit["ORD00000002"], ("一般", "台北市", 1.0))  # 2026-05-30 -> v1 [04-30, 05-31)
        self.assertEqual(pit["ORD00000003"], ("銀卡", "台北市", 1.0))  # 2026-05-31 -> v2 [05-31, 06-30)
        self.assertEqual(pit["ORD00000020"], ("銀卡", "台北市", 31.5))  # June rate & June level!
        self.assertEqual(pit["ORD00000010"], ("金卡", "新北市", 30.5))  # July rate & July level!

        # Verify all 5 SQL SCD2 invariants pass (including SCD2-05 non-inflation PIT join on fact_order!)
        inv = run_scd2_invariants(self.conn)
        self.assertEqual(len(inv), 5)
        self.assertTrue(all(x["passed"] for x in inv))

        # Idempotency check: take full cryptographic snapshot, then re-run day3, day2, AND out-of-order day1!
        snap_before = compute_warehouse_snapshot(self.conn)
        self.assertEqual(snap_before["foreign_key_violations"], 0)

        load_order_batch(self.conn, day3_csv, "day3_rerun")
        load_order_batch(self.conn, day2_csv, "day2_rerun")
        load_order_batch(self.conn, day1_csv, "day1_replay")
        build_dim_member(self.conn, self.mem_csv)
        build_dim_product(self.conn, self.prod_csv)

        snap_after = compute_warehouse_snapshot(self.conn)
        core_before = {k: v for k, v in snap_before.items() if k != "audit_counts"}
        core_after = {k: v for k, v in snap_after.items() if k != "audit_counts"}
        self.assertEqual(core_before, core_after)


if __name__ == "__main__":
    unittest.main()
