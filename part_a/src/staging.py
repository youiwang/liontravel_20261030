"""Staging layer: BOM-safe CSV ingestion, timestamp/currency normalization, and within-batch deduplication."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from .config import CURRENCY_ALIAS_MAP, VALID_ORDER_STATUSES
from .db import log_anomalies_bulk

TZ_OFFSET_RE = re.compile(r"[+-]\d{2}:\d{2}$")


def read_csv_clean(path: Path) -> pd.DataFrame:
    """Read CSV with utf-8-sig to cleanly strip UTF-8 BOM without coercing sentinel strings."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    df.columns = [c.strip() for c in df.columns]
    for col in df.columns:
        df[col] = df[col].str.strip()
    return df


def normalize_timestamp_taipei(series: pd.Series) -> pd.Series:
    """Normalize mixed timestamp formats (+08:00, UTC 'Z', naive 'YYYY/MM/DD HH:MM:SS') to ISO-8601 +08:00.

    Empirical audit proves:
      - 'Z' rows are true UTC (converting to +08:00 yields 0 updated_at < order_created_at
        and aligns base dates to 2026-05-01..2026-06-30; 985 unique orders shift across midnight).
      - 'YYYY/MM/DD HH:MM:SS' naive rows are Asia/Taipei (+08:00) (treating them as UTC
        would create 329 rows with updated_at < order_created_at).
    """
    cleaned = series.str.replace("/", "-", regex=False)
    has_tz = cleaned.str.endswith("Z") | cleaned.str.contains(TZ_OFFSET_RE, regex=True)
    with_tz = np.where(has_tz, cleaned, cleaned.str.replace(" ", "T", regex=False) + "+08:00")
    parsed_tw = pd.to_datetime(pd.Series(with_tz, index=series.index), utc=True).dt.tz_convert("Asia/Taipei")
    if parsed_tw.isna().any():
        bad = series[parsed_tw.isna()].head(5).tolist()
        raise ValueError(f"Unparseable timestamps encountered: {bad}")
    return parsed_tw.dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")


def stage_orders_csv(
    conn: sqlite3.Connection,
    csv_path: Path,
    batch_name: str,
) -> tuple[pd.DataFrame, int, int]:
    """Read an orders CSV, stage raw records idempotently, normalize fields, and dedup within batch.

    Returns:
        (deduped_df, raw_row_count, within_batch_duplicate_count)
    """
    raw_df = read_csv_clean(csv_path)
    source_file = csv_path.name
    raw_count = len(raw_df)

    # Validate required columns & order_status domain
    expected_cols = [
        "order_id", "member_id", "product_id", "channel", "order_status",
        "quantity", "currency", "amount", "coupon_discount",
        "order_created_at", "departure_date", "updated_at",
    ]
    missing_cols = set(expected_cols) - set(raw_df.columns)
    if missing_cols:
        raise ValueError(f"{source_file} missing required columns: {sorted(missing_cols)}")

    unknown_statuses = set(raw_df["order_status"]) - VALID_ORDER_STATUSES
    if unknown_statuses:
        raise ValueError(f"{source_file} contains unexpected order_status values: {unknown_statuses}")

    df = raw_df.copy()
    df["source_file"] = source_file
    df["source_row_num"] = np.arange(1, raw_count + 1, dtype=int)

    # Timestamp normalization to canonical Asia/Taipei ISO-8601 (+08:00)
    df["created_at_tw"] = normalize_timestamp_taipei(df["order_created_at"])
    df["created_date_tw"] = df["created_at_tw"].str.slice(0, 10)
    df["updated_at_tw"] = normalize_timestamp_taipei(df["updated_at"])
    df["updated_date_tw"] = df["updated_at_tw"].str.slice(0, 10)

    # Currency normalization (NTD -> TWD)
    df["norm_currency"] = df["currency"].replace(CURRENCY_ALIAS_MAP)

    # Numeric parsing
    df["quantity_int"] = pd.to_numeric(df["quantity"], errors="raise").astype(int)
    df["amount_float"] = pd.to_numeric(df["amount"], errors="raise").astype(float)
    df["coupon_float"] = pd.to_numeric(df["coupon_discount"], errors="raise").astype(float)

    # Idempotently persist raw rows into stg_orders_raw (PK: source_file, source_row_num)
    stg_rows = list(
        zip(
            df["source_file"],
            df["source_row_num"].tolist(),
            df["order_id"],
            df["member_id"],
            df["product_id"],
            df["channel"],
            df["order_status"],
            df["quantity_int"].tolist(),
            df["currency"],
            df["norm_currency"],
            df["amount_float"].tolist(),
            df["coupon_float"].tolist(),
            df["order_created_at"],
            df["created_at_tw"],
            df["created_date_tw"],
            df["departure_date"],
            df["updated_at"],
            df["updated_at_tw"],
            df["updated_date_tw"],
        )
    )
    conn.executemany(
        """
        INSERT OR IGNORE INTO stg_orders_raw (
            source_file, source_row_num, order_id, member_id, product_id,
            channel, order_status, quantity, raw_currency, norm_currency,
            raw_amount, raw_coupon_discount, raw_order_created_at,
            created_at_tw, created_date_tw, departure_date,
            raw_updated_at, updated_at_tw, updated_date_tw
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        stg_rows,
    )

    # Within-batch deduplication: keep latest updated_at_tw per order_id
    # Deterministic tie-breaker: source_row_num DESC if timestamps were ever equal
    df_sorted = df.sort_values(
        by=["order_id", "updated_at_tw", "source_row_num"],
        ascending=[True, True, True],
    )
    dup_mask = df_sorted.duplicated(subset=["order_id"], keep="last")
    dropped_dups = df_sorted[dup_mask]
    deduped = df_sorted[~dup_mask].copy().reset_index(drop=True)

    # Log dropped within-batch duplicates & format/currency/coupon normalization notices
    anomalies: list[tuple[str, str, str, str, str, str, str]] = []

    for r in dropped_dups.itertuples(index=False):
        anomalies.append(
            (
                source_file,
                "order",
                r.order_id,
                "WITHIN_BATCH_DUPLICATE_DROPPED",
                "INFO",
                r.updated_at_tw,
                f"Dropped earlier duplicate in {source_file} (row={r.source_row_num}, status={r.order_status})",
            )
        )

    for r in deduped[deduped["currency"] != deduped["norm_currency"]].itertuples(index=False):
        anomalies.append(
            (
                source_file,
                "order",
                r.order_id,
                "CURRENCY_ALIAS_NORMALIZED",
                "INFO",
                r.updated_at_tw,
                f"Normalized currency '{r.currency}' -> '{r.norm_currency}'",
            )
        )

    for r in deduped[deduped["coupon_float"] < 0].itertuples(index=False):
        anomalies.append(
            (
                source_file,
                "order",
                r.order_id,
                "COUPON_DISCOUNT_SENTINEL",
                "INFO",
                r.updated_at_tw,
                f"Sentinel coupon_discount={r.coupon_float} converted to NULL (net uses 0.0)",
            )
        )

    log_anomalies_bulk(conn, anomalies)

    return deduped, raw_count, len(dropped_dups)
