"""Incremental, idempotent loader for fact_order and fact_order_quarantine."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import (
    COUPON_SENTINEL,
    DEFAULT_POLICY,
    ORPHAN_AMOUNT_TWD_SANITY_LIMIT,
    PRICE_RATIO_OUTLIER_THRESHOLD,
    PipelinePolicy,
    TERMINAL_ORDER_STATUSES,
)
from .db import (
    compute_file_sha256,
    compute_table_sha256,
    log_anomalies_bulk,
    quantize_money,
)
from .dims import UNKNOWN_PRODUCT_ID, ensure_inferred_products
from .staging import stage_orders_csv


def _date_to_key(date_str: str) -> int:
    """Convert YYYY-MM-DD to YYYYMMDD integer date_key."""
    return int(date_str.replace("-", ""))


def _load_lookup_maps(conn: sqlite3.Connection) -> tuple[dict, dict, dict]:
    """Load fx_rates, dim_product, and dim_member SCD2 intervals into fast in-memory dicts."""
    fx_map: dict[tuple[str, str], float] = {
        (r["rate_date"], r["currency"]): float(r["rate_to_twd"])
        for r in conn.execute("SELECT rate_date, currency, rate_to_twd FROM ref_fx_rates").fetchall()
    }

    product_map: dict[str, tuple[int, float | None, int]] = {
        r["product_id"]: (
            int(r["product_sk"]),
            float(r["base_price_twd"]) if r["base_price_twd"] is not None else None,
            int(r["is_inferred"]),
        )
        for r in conn.execute("SELECT product_id, product_sk, base_price_twd, is_inferred FROM dim_product").fetchall()
    }

    member_intervals: dict[str, list[tuple[str, str, int]]] = {}
    for r in conn.execute(
        """
        SELECT member_id, effective_start_date, effective_end_date, member_sk
        FROM dim_member
        ORDER BY member_id, effective_start_date
        """
    ).fetchall():
        member_intervals.setdefault(r["member_id"], []).append(
            (r["effective_start_date"], r["effective_end_date"], int(r["member_sk"]))
        )

    return fx_map, product_map, member_intervals


def _resolve_member_sk_pit(
    member_intervals: dict[str, list[tuple[str, str, int]]],
    member_id: str,
    order_date_tw: str,
) -> int:
    """Point-in-Time SCD Type 2 lookup: find member_sk active on order_date_tw."""
    intervals = member_intervals.get(member_id)
    if not intervals:
        raise ValueError(f"Referential integrity error: member_id '{member_id}' not found in dim_member")
    for start_d, end_d, sk in intervals:
        if start_d <= order_date_tw <= end_d:
            return sk
    raise ValueError(
        f"SCD2 coverage error: no dim_member version for member_id='{member_id}' on order_date='{order_date_tw}'"
    )


def load_order_batch(
    conn: sqlite3.Connection,
    csv_path: Path,
    batch_name: str,
    policy: PipelinePolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """Execute a single atomic, idempotent incremental load into fact_order & fact_order_quarantine.

    Handles:
      - Within-batch duplicate order_id deduplication (latest updated_at_tw wins)
      - Mixed timezone/format normalization & NTD -> TWD currency normalization
      - Orphan product_id -> Kimball Inferred Dimension Member in dim_product
      - FX conversion using order_date_tw (+08:00)
      - SCD Type 2 Point-in-Time join using order_date_tw (handles late-arriving June orders)
      - Quarantine routing for financially unconfirmed orders (negative amount / 1000x outlier)
      - Watermark monotonicity guard: incoming.updated_at_tw > existing.updated_at_tw
        (ignores stale out-of-order events and makes repeated/out-of-order re-runs bit-for-bit NO-OP)
      - Terminal state transition guard: blocks cancelled -> paid pending business confirmation
    """
    file_sha256 = compute_file_sha256(csv_path)
    source_file = csv_path.name

    counts = {
        "inserted_fact": 0,
        "updated_fact": 0,
        "noop_idempotent": 0,
        "ignored_stale": 0,
        "blocked_transition": 0,
        "quarantined_upserted": 0,
        "quarantined_noop": 0,
    }

    with conn:
        deduped, raw_rows, within_batch_dups = stage_orders_csv(conn, csv_path, batch_name)

        # Ensure Kimball Inferred Dimension Members exist for any orphan product_ids
        ensure_inferred_products(conn, set(deduped["product_id"].unique()), source_file)

        # Load lookup tables & existing fact/quarantine watermarks
        fx_map, product_map, member_intervals = _load_lookup_maps(conn)

        existing_fact: dict[str, tuple[str, str, str]] = {
            r["order_id"]: (r["order_status"], r["updated_at_tw"], r["dq_flags"])
            for r in conn.execute("SELECT order_id, order_status, updated_at_tw, dq_flags FROM fact_order").fetchall()
        }
        existing_quarantine: dict[str, tuple[str, str]] = {
            r["order_id"]: (r["order_status"], r["updated_at_tw"])
            for r in conn.execute("SELECT order_id, order_status, updated_at_tw FROM fact_order_quarantine").fetchall()
        }

        fact_inserts: list[tuple] = []
        fact_updates: list[tuple] = []
        quarantine_inserts: list[tuple] = []
        quarantine_updates: list[tuple] = []
        anomalies: list[tuple[str, str, str, str, str, str, str]] = []

        for r in deduped.itertuples(index=False):
            oid: str = r.order_id
            order_date_tw: str = r.created_date_tw
            norm_curr: str = r.norm_currency
            qty: int = int(r.quantity_int)
            raw_amt_float: float = float(r.amount_float)
            raw_coupon_float: float = float(r.coupon_float)

            # 1. FX rate lookup on order_date_tw
            if norm_curr == "TWD":
                fx_rate = 1.0
            else:
                fx_rate_opt = fx_map.get((order_date_tw, norm_curr))
                if fx_rate_opt is None:
                    raise ValueError(f"Missing FX rate for ({order_date_tw}, {norm_curr}) on order {oid}")
                fx_rate = fx_rate_opt

            # Exact Decimal monetary math
            gross_twd_dec = quantize_money(Decimal(str(raw_amt_float)) * Decimal(str(fx_rate)))
            gross_twd = float(gross_twd_dec)

            is_coupon_missing = 1 if raw_coupon_float == COUPON_SENTINEL or raw_coupon_float < 0 else 0
            coupon_twd: float | None = None if is_coupon_missing else float(quantize_money(raw_coupon_float))
            discount_for_net = Decimal("0.00") if coupon_twd is None else quantize_money(coupon_twd)
            net_twd = float(quantize_money(gross_twd_dec - discount_for_net))

            # 2. Dimension lookups (SCD2 PIT join + Product SK)
            pid = r.product_id if r.product_id else UNKNOWN_PRODUCT_ID
            product_sk, base_price_twd, is_inferred_prod = product_map[pid]
            member_sk = _resolve_member_sk_pit(member_intervals, r.member_id, order_date_tw)

            order_date_key = _date_to_key(order_date_tw)
            dep_date_key = _date_to_key(r.departure_date)
            upd_date_key = _date_to_key(r.updated_date_tw)

            # 3. Evaluate non-blocking DQ flags
            flags: list[str] = []
            if r.currency != norm_curr:
                flags.append("CURRENCY_NTD_NORMALIZED")
            if is_coupon_missing:
                flags.append("COUPON_SENTINEL_MINUS_ONE")
            if is_inferred_prod:
                flags.append("ORPHAN_PRODUCT_INFERRED")
            if r.order_created_at.endswith("Z"):
                flags.append("TS_UTC_CONVERTED")
            elif "/" in r.order_created_at:
                flags.append("TS_SLASH_NAIVE_ASSUMED_TW")
            dq_flags_str = ";".join(sorted(flags))

            # 4. Evaluate quarantine-level amount anomalies (待業務確認)
            price_ratio: float | None = None
            quarantine_reason: str | None = None
            est_corrected_twd: float = gross_twd

            if base_price_twd is not None and base_price_twd > 0:
                price_ratio = round(gross_twd / (base_price_twd * qty), 4)

            if raw_amt_float < 0:
                quarantine_reason = "NEGATIVE_AMOUNT"
                est_corrected_twd = float(quantize_money(abs(gross_twd_dec)))
            elif (
                price_ratio is not None and price_ratio > PRICE_RATIO_OUTLIER_THRESHOLD
            ) or (
                price_ratio is None and gross_twd > ORPHAN_AMOUNT_TWD_SANITY_LIMIT
            ):
                quarantine_reason = "AMOUNT_1000X_OUTLIER"
                est_corrected_twd = float(quantize_money(gross_twd_dec / Decimal("1000")))

            if quarantine_reason and policy.quarantine_amount_anomalies:
                anomalies.append(
                    (
                        source_file,
                        "order",
                        oid,
                        quarantine_reason,
                        "QUARANTINE",
                        r.updated_at_tw,
                        f"Quarantined pending Finance/OMS confirmation: status={r.order_status}, "
                        f"raw_amt={raw_amt_float} {norm_curr}, raw_twd={gross_twd:.2f}, "
                        f"est_corrected_twd={est_corrected_twd:.2f}, price_ratio={price_ratio}",
                    )
                )
                if oid not in existing_quarantine:
                    quarantine_inserts.append(
                        (
                            oid, member_sk, product_sk, order_date_key, dep_date_key, upd_date_key,
                            r.channel, r.order_status, qty, norm_curr, raw_amt_float, fx_rate,
                            gross_twd, est_corrected_twd, coupon_twd, is_coupon_missing,
                            r.created_at_tw, r.updated_at_tw, quarantine_reason, price_ratio, source_file,
                        )
                    )
                    existing_quarantine[oid] = (r.order_status, r.updated_at_tw)
                    counts["quarantined_upserted"] += 1
                else:
                    q_status, q_upd_ts = existing_quarantine[oid]
                    if r.updated_at_tw > q_upd_ts:
                        quarantine_updates.append(
                            (r.order_status, upd_date_key, r.updated_at_tw, source_file, oid)
                        )
                        existing_quarantine[oid] = (r.order_status, r.updated_at_tw)
                        counts["quarantined_upserted"] += 1
                    else:
                        counts["quarantined_noop"] += 1
                continue

            # 5. Idempotent MERGE into fact_order
            if oid not in existing_fact:
                fact_inserts.append(
                    (
                        oid, member_sk, product_sk, order_date_key, dep_date_key, upd_date_key,
                        r.channel, r.order_status, qty, norm_curr, raw_amt_float, fx_rate,
                        gross_twd, coupon_twd, net_twd, is_coupon_missing,
                        r.created_at_tw, r.updated_at_tw, dq_flags_str, source_file,
                    )
                )
                existing_fact[oid] = (r.order_status, r.updated_at_tw, dq_flags_str)
                counts["inserted_fact"] += 1
            else:
                prev_status, prev_upd_ts, prev_flags = existing_fact[oid]
                if r.updated_at_tw < prev_upd_ts:
                    # Stale out-of-order event (e.g., day2 paid arriving 30h earlier than day1 cancelled)
                    counts["ignored_stale"] += 1
                    anomalies.append(
                        (
                            source_file,
                            "order",
                            oid,
                            "STALE_OUT_OF_ORDER_EVENT",
                            "WARN",
                            r.updated_at_tw,
                            f"Ignored stale event ({r.order_status} @ {r.updated_at_tw}) older than "
                            f"current state ({prev_status} @ {prev_upd_ts})",
                        )
                    )
                elif r.updated_at_tw == prev_upd_ts:
                    # Exact watermark match -> Idempotent NO-OP (preserves exact table bytes & hash)
                    counts["noop_idempotent"] += 1
                else:
                    # Incoming event is strictly newer -> enforce terminal state guard
                    if (
                        policy.block_cancelled_to_paid
                        and prev_status in TERMINAL_ORDER_STATUSES
                        and r.order_status != prev_status
                    ):
                        counts["blocked_transition"] += 1
                        anomalies.append(
                            (
                                source_file,
                                "order",
                                oid,
                                "ILLEGAL_STATUS_TRANSITION",
                                "BLOCKED",
                                r.updated_at_tw,
                                f"Blocked terminal transition {prev_status} (@ {prev_upd_ts}) -> "
                                f"{r.order_status} (@ {r.updated_at_tw}); departure_date={r.departure_date}, "
                                f"gross_twd={gross_twd:.2f} (pending business confirmation)",
                            )
                        )
                    else:
                        merged_flags = ";".join(
                            sorted({f for f in (prev_flags.split(";") + flags) if f})
                        )
                        fact_updates.append(
                            (
                                r.order_status,
                                upd_date_key,
                                r.updated_at_tw,
                                merged_flags,
                                source_file,
                                oid,
                            )
                        )
                        existing_fact[oid] = (r.order_status, r.updated_at_tw, merged_flags)
                        counts["updated_fact"] += 1

        # Apply batched DML inside the transaction
        if fact_inserts:
            conn.executemany(
                """
                INSERT INTO fact_order (
                    order_id, member_sk, product_sk, order_date_key, departure_date_key,
                    updated_date_key, channel, order_status, quantity, original_currency,
                    original_amount, fx_rate_to_twd, gross_amount_twd, coupon_discount_twd,
                    net_amount_twd, is_coupon_missing, order_created_at_tw, updated_at_tw,
                    dq_flags, last_loaded_batch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fact_inserts,
            )

        if fact_updates:
            conn.executemany(
                """
                UPDATE fact_order
                SET order_status = ?, updated_date_key = ?, updated_at_tw = ?,
                    dq_flags = ?, last_loaded_batch = ?
                WHERE order_id = ?
                """,
                fact_updates,
            )

        if quarantine_inserts:
            conn.executemany(
                """
                INSERT INTO fact_order_quarantine (
                    order_id, member_sk, product_sk, order_date_key, departure_date_key,
                    updated_date_key, channel, order_status, quantity, original_currency,
                    raw_original_amount, fx_rate_to_twd, raw_gross_amount_twd,
                    estimated_corrected_twd, coupon_discount_twd, is_coupon_missing,
                    order_created_at_tw, updated_at_tw, quarantine_reason,
                    price_ratio_vs_base, last_loaded_batch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                quarantine_inserts,
            )

        if quarantine_updates:
            conn.executemany(
                """
                UPDATE fact_order_quarantine
                SET order_status = ?, updated_date_key = ?, updated_at_tw = ?, last_loaded_batch = ?
                WHERE order_id = ?
                """,
                quarantine_updates,
            )

        log_anomalies_bulk(conn, anomalies)

        # Compute post-batch audit checksums inside same transaction
        agg = conn.execute(
            """
            SELECT
                COUNT(*) AS cnt,
                COALESCE(ROUND(SUM(gross_amount_twd), 2), 0.0) AS sum_gross,
                COALESCE(ROUND(SUM(net_amount_twd), 2), 0.0) AS sum_net
            FROM fact_order
            """
        ).fetchone()
        q_cnt = conn.execute("SELECT COUNT(*) FROM fact_order_quarantine").fetchone()[0]
        fact_sha256 = compute_table_sha256(conn, "fact_order", "order_id ASC")

        executed_at_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            """
            INSERT INTO etl_batch_audit (
                batch_name, source_file, file_sha256, executed_at_utc,
                raw_rows, deduped_rows, within_batch_dups,
                inserted_fact, updated_fact, noop_idempotent,
                ignored_stale, blocked_transition, quarantined_upserted,
                post_fact_rows, post_quarantine_rows,
                post_fact_gross_twd, post_fact_net_twd, post_fact_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_name, source_file, file_sha256, executed_at_utc,
                raw_rows, len(deduped), within_batch_dups,
                counts["inserted_fact"], counts["updated_fact"], counts["noop_idempotent"],
                counts["ignored_stale"], counts["blocked_transition"], counts["quarantined_upserted"],
                agg["cnt"], q_cnt, agg["sum_gross"], agg["sum_net"], fact_sha256,
            ),
        )

    return {
        "batch_name": batch_name,
        "source_file": source_file,
        "raw_rows": raw_rows,
        "deduped_rows": len(deduped),
        "within_batch_dups": within_batch_dups,
        **counts,
        "post_fact_rows": agg["cnt"],
        "post_quarantine_rows": q_cnt,
        "post_fact_gross_twd": agg["sum_gross"],
        "post_fact_net_twd": agg["sum_net"],
        "post_fact_sha256": fact_sha256,
    }
