"""Dimension & reference table builders: dim_date, ref_fx_rates, dim_product (incl. inferred), dim_member (SCD2)."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .config import (
    BIRTH_DATE_SENTINEL,
    CITY_SENTINEL,
    DEFAULT_POLICY,
    DIM_DATE_END,
    DIM_DATE_START,
    MEMBER_LEVEL_RANK,
    PipelinePolicy,
    SCD2_END_OF_TIME,
)
from .db import log_anomalies_bulk
from .staging import read_csv_clean

UNKNOWN_PRODUCT_SK = -1
UNKNOWN_PRODUCT_ID = "UNKNOWN"
INFERRED_PRODUCT_SK_START = 1001


def make_member_sk(member_id: str, effective_from: str) -> str:
    """Stateless deterministic surrogate key: SHA-256(member_id || '|' || effective_from)[:32]."""
    return hashlib.sha256(f"{member_id}|{effective_from}".encode("utf-8")).hexdigest()[:32]


def make_member_attr_hash(member_level: str, city: str | None) -> str:
    """Deterministic hash of SCD2-tracked attributes (member_level, city)."""
    city_token = city if city is not None else "__NULL__"
    return hashlib.sha256(f"{member_level}|{city_token}".encode("utf-8")).hexdigest()[:32]


def build_dim_date(
    conn: sqlite3.Connection,
    start_date: str = DIM_DATE_START,
    end_date: str = DIM_DATE_END,
) -> int:
    """Populate dim_date idempotently across [start_date, end_date]."""
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    rows = []
    cur = start
    while cur <= end:
        iso_cal = cur.isocalendar()
        dow = cur.isoweekday()  # 1=Mon..7=Sun
        rows.append(
            (
                int(cur.strftime("%Y%m%d")),
                cur.isoformat(),
                cur.year,
                (cur.month - 1) // 3 + 1,
                cur.month,
                cur.strftime("%B"),
                cur.day,
                dow,
                cur.strftime("%A"),
                int(iso_cal.week),
                1 if dow >= 6 else 0,
                cur.strftime("%Y-%m"),
            )
        )
        cur += timedelta(days=1)

    with conn:
        conn.executemany(
            """
            INSERT OR IGNORE INTO dim_date (
                date_key, full_date, year, quarter, month, month_name,
                day, day_of_week, day_name, week_of_year, is_weekend, year_month
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
    return len(rows)


def load_fx_rates(conn: sqlite3.Connection, fx_csv_path: Path) -> int:
    """Load fx_rates.csv idempotently into ref_fx_rates (and insert TWD=1.0 for every rate_date)."""
    df = read_csv_clean(fx_csv_path)
    df["rate_num"] = pd.to_numeric(df["rate_to_twd"], errors="raise").astype(float)

    rows = list(zip(df["rate_date"], df["currency"], df["rate_num"].tolist()))
    # Explicitly add TWD = 1.0 for every date so SQL joins work uniformly for all currencies
    for rdate in sorted(df["rate_date"].unique()):
        rows.append((rdate, "TWD", 1.0))

    with conn:
        conn.executemany(
            """
            INSERT INTO ref_fx_rates (rate_date, currency, rate_to_twd)
            VALUES (?, ?, ?)
            ON CONFLICT(rate_date, currency) DO UPDATE SET
                rate_to_twd = excluded.rate_to_twd
            """,
            rows,
        )
    return len(rows)


def build_dim_product(conn: sqlite3.Connection, products_csv_path: Path) -> int:
    """Load products.csv idempotently into dim_product with deterministic SKs and Unknown member (-1)."""
    df = read_csv_clean(products_csv_path).sort_values("product_id").reset_index(drop=True)
    df["trip_days_int"] = pd.to_numeric(df["trip_days"], errors="raise").astype(int)
    df["base_price_float"] = pd.to_numeric(df["base_price_twd"], errors="raise").astype(float)

    with conn:
        # Reserve product_sk = -1 for truly missing/null product references
        conn.execute(
            """
            INSERT OR IGNORE INTO dim_product (
                product_sk, product_id, product_name, product_type,
                destination_country, destination_city, trip_days,
                base_price_twd, is_active, is_inferred
            ) VALUES (?, ?, 'Unknown Product', 'Unknown', 'Unknown', 'Unknown', NULL, NULL, 'U', 1)
            """,
            (UNKNOWN_PRODUCT_SK, UNKNOWN_PRODUCT_ID),
        )

        # Upsert known products with deterministic product_sk = 1..N (if not already assigned)
        existing = {
            r["product_id"]: r["product_sk"]
            for r in conn.execute("SELECT product_id, product_sk FROM dim_product").fetchall()
        }
        next_known_sk = max([sk for sk in existing.values() if 0 < sk < INFERRED_PRODUCT_SK_START], default=0) + 1

        for r in df.itertuples(index=False):
            if r.product_id in existing:
                conn.execute(
                    """
                    UPDATE dim_product
                    SET product_name = ?, product_type = ?, destination_country = ?,
                        destination_city = ?, trip_days = ?, base_price_twd = ?,
                        is_active = ?, is_inferred = 0
                    WHERE product_id = ?
                    """,
                    (
                        r.product_name,
                        r.product_type,
                        r.destination_country,
                        r.destination_city,
                        r.trip_days_int,
                        r.base_price_float,
                        r.is_active,
                        r.product_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO dim_product (
                        product_sk, product_id, product_name, product_type,
                        destination_country, destination_city, trip_days,
                        base_price_twd, is_active, is_inferred
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        next_known_sk,
                        r.product_id,
                        r.product_name,
                        r.product_type,
                        r.destination_country,
                        r.destination_city,
                        r.trip_days_int,
                        r.base_price_float,
                        r.is_active,
                    ),
                )
                existing[r.product_id] = next_known_sk
                next_known_sk += 1

    return len(df)


def ensure_inferred_products(
    conn: sqlite3.Connection,
    product_ids: set[str],
    source_file: str,
) -> int:
    """Create Kimball Inferred Dimension Members for orphan product_ids (e.g., P9xxxx) idempotently.

    Must be called inside an active transaction or standalone. Returns count of newly inferred rows.
    """
    if not product_ids:
        return 0
    existing = {r[0] for r in conn.execute("SELECT product_id FROM dim_product").fetchall()}
    missing = sorted(pid for pid in product_ids if pid and pid not in existing)
    if not missing:
        return 0

    max_sk_row = conn.execute("SELECT MAX(product_sk) FROM dim_product").fetchone()[0]
    next_sk = max(INFERRED_PRODUCT_SK_START, (max_sk_row or 0) + 1)

    insert_rows = []
    anomalies = []
    for pid in missing:
        insert_rows.append(
            (
                next_sk,
                pid,
                f"Unknown Product ({pid} - Inferred)",
                "Unknown",
                "Unknown",
                "Unknown",
                None,
                None,
                "U",
                1,
            )
        )
        anomalies.append(
            (
                source_file,
                "product",
                pid,
                "ORPHAN_PRODUCT_INFERRED",
                "WARN",
                "",
                f"Product '{pid}' missing from products.csv; created inferred dim_product row (product_sk={next_sk})",
            )
        )
        next_sk += 1

    conn.executemany(
        """
        INSERT OR IGNORE INTO dim_product (
            product_sk, product_id, product_name, product_type,
            destination_country, destination_city, trip_days,
            base_price_twd, is_active, is_inferred
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        insert_rows,
    )
    log_anomalies_bulk(conn, anomalies)
    return len(missing)


def build_dim_member(
    conn: sqlite3.Connection,
    members_csv_path: Path,
    policy: PipelinePolicy = DEFAULT_POLICY,
) -> dict[str, int]:
    """Build SCD Type 2 dim_member from monthly snapshots in members.csv using half-open [effective_from, effective_to).

    Handles:
      1. Conflicting same-date (member_id, extract_date) member_level pairs (30 members on 2026-04-30).
      2. Sentinel birth_date = '1900-01-01' -> NULL, backfilled from valid snapshot as SCD1 attribute.
      3. Sentinel city = 'N/A' -> NULL, preventing valid city -> N/A regression from overwriting valid city.
      4. Change detection via attr_hash = SHA-256(member_level || '|' || COALESCE(city, '__NULL__'))[:32],
         suppressing consecutive no-change snapshots.
      5. Contiguous, non-overlapping half-open intervals [effective_from, effective_to) with
         effective_to = next_effective_from (or '9999-12-31' for current).
      6. Stateless deterministic surrogate key member_sk = SHA-256(member_id || '|' || effective_from)[:32].
    """
    raw_df = read_csv_clean(members_csv_path)
    raw_df["source_row_num"] = range(1, len(raw_df) + 1)

    anomalies: list[tuple[str, str, str, str, str, str, str]] = []

    # 1. Stage raw rows idempotently into stg_members_raw
    stg_rows = list(
        zip(
            raw_df["source_row_num"].tolist(),
            raw_df["member_id"],
            raw_df["member_name"],
            raw_df["member_level"],
            raw_df["city"],
            raw_df["birth_date"],
            raw_df["register_date"],
            raw_df["extract_date"],
        )
    )

    # 2. Detect & resolve same-(member_id, extract_date) conflicts deterministically
    df = raw_df.copy()
    df["level_rank"] = df["member_level"].map(MEMBER_LEVEL_RANK)
    if df["level_rank"].isna().any():
        bad_lvls = df.loc[df["level_rank"].isna(), "member_level"].unique().tolist()
        raise ValueError(f"Unexpected member_level values: {bad_lvls}")

    ascending_rank = policy.conflict_member_level_strategy == "lowest"
    df_sorted = df.sort_values(
        by=["member_id", "extract_date", "level_rank", "source_row_num"],
        ascending=[True, True, ascending_rank, True],
    )

    dup_mask = df_sorted.duplicated(subset=["member_id", "extract_date"], keep="first")
    conflict_rows = df_sorted[dup_mask]
    conflict_member_ids = set(conflict_rows["member_id"])

    for (mid, edate), grp in df_sorted[df_sorted.duplicated(subset=["member_id", "extract_date"], keep=False)].groupby(
        ["member_id", "extract_date"]
    ):
        levels = grp["member_level"].tolist()
        chosen = levels[0]
        anomalies.append(
            (
                "members_master",
                "member",
                mid,
                "MEMBER_CONFLICT_SAME_DATE",
                "WARN",
                edate,
                f"Conflicting member_level on {edate}: {levels}; interim tie-breaker ({policy.conflict_member_level_strategy}) chose '{chosen}'",
            )
        )

    dedup = df_sorted[~dup_mask].copy()

    # 3. Clean birth_date = '1900-01-01' (Type 1 immutable attribute; backfill across snapshots)
    bad_bd_mask = dedup["birth_date"] == BIRTH_DATE_SENTINEL
    for r in dedup[bad_bd_mask].itertuples(index=False):
        anomalies.append(
            (
                "members_master",
                "member",
                r.member_id,
                "MEMBER_BIRTHDATE_SENTINEL",
                "INFO",
                r.extract_date,
                f"Sentinel birth_date '{BIRTH_DATE_SENTINEL}' cleaned to NULL (backfilled if another valid snapshot exists)",
            )
        )
    dedup["clean_birth_date"] = dedup["birth_date"].where(~bad_bd_mask, None)

    valid_bd_map: dict[str, str] = (
        dedup.dropna(subset=["clean_birth_date"])
        .groupby("member_id")["clean_birth_date"]
        .first()
        .to_dict()
    )

    # 4. Clean city = 'N/A' -> NULL
    na_city_mask = dedup["city"] == CITY_SENTINEL
    for r in dedup[na_city_mask].itertuples(index=False):
        anomalies.append(
            (
                "members_master",
                "member",
                r.member_id,
                "MEMBER_CITY_NA_SENTINEL",
                "INFO",
                r.extract_date,
                "Sentinel city 'N/A' standardized to NULL",
            )
        )
    dedup["clean_city"] = dedup["city"].where(~na_city_mask, None)

    # 5. Build SCD Type 2 versions per member_id (sorted chronologically by extract_date)
    dedup = dedup.sort_values(["member_id", "extract_date"]).reset_index(drop=True)
    scd_records: list[dict] = []
    suppressed_no_change = 0
    city_regressions_fixed = 0

    for mid, grp in dedup.groupby("member_id", sort=True):
        raw_bd = valid_bd_map.get(mid, None)
        canonical_bd = None if raw_bd is None or pd.isna(raw_bd) else str(raw_bd)
        has_conflict = 1 if mid in conflict_member_ids else 0
        member_versions: list[dict] = []

        for r in grp.itertuples(index=False):
            city_val = None if pd.isna(r.clean_city) else str(r.clean_city)
            level_val = str(r.member_level)

            if not member_versions:
                attr_h = make_member_attr_hash(level_val, city_val)
                member_versions.append(
                    {
                        "member_sk": make_member_sk(mid, r.extract_date),
                        "member_id": mid,
                        "member_name": r.member_name,
                        "member_level": level_val,
                        "city": city_val,
                        "birth_date": canonical_bd,
                        "register_date": r.register_date,
                        "attr_hash": attr_h,
                        "effective_from": r.extract_date,
                        "effective_to": SCD2_END_OF_TIME,
                        "is_current": 1,
                        "version_num": 1,
                        "has_source_conflict": has_conflict,
                    }
                )
                continue

            prev = member_versions[-1]

            # Prevent valid city -> N/A (NULL) extraction regression from overwriting valid city
            if policy.carry_forward_city_on_na_regression and city_val is None and prev["city"] is not None:
                city_regressions_fixed += 1
                anomalies.append(
                    (
                        "members_master",
                        "member",
                        mid,
                        "MEMBER_CITY_REGRESSION_CARRIED_FORWARD",
                        "WARN",
                        r.extract_date,
                        f"City regressed from '{prev['city']}' to 'N/A' on {r.extract_date}; carried forward '{prev['city']}'",
                    )
                )
                city_val = prev["city"]

            attr_h = make_member_attr_hash(level_val, city_val)

            # Suppress no-change snapshot via attr_hash comparison
            if attr_h == prev["attr_hash"]:
                suppressed_no_change += 1
                continue

            # Half-open interval [effective_from, effective_to): close previous at exact new extract_date
            prev["effective_to"] = r.extract_date
            prev["is_current"] = 0

            member_versions.append(
                {
                    "member_sk": make_member_sk(mid, r.extract_date),
                    "member_id": mid,
                    "member_name": r.member_name,
                    "member_level": level_val,
                    "city": city_val,
                    "birth_date": canonical_bd,
                    "register_date": r.register_date,
                    "attr_hash": attr_h,
                    "effective_from": r.extract_date,
                    "effective_to": SCD2_END_OF_TIME,
                    "is_current": 1,
                    "version_num": len(member_versions) + 1,
                    "has_source_conflict": has_conflict,
                }
            )

        scd_records.extend(member_versions)

    # 6. Stateless idempotent UPSERT keyed by deterministic member_sk
    upsert_rows = [
        (
            rec["member_sk"],
            rec["member_id"],
            rec["member_name"],
            rec["member_level"],
            rec["city"],
            rec["birth_date"],
            rec["register_date"],
            rec["attr_hash"],
            rec["effective_from"],
            rec["effective_to"],
            rec["is_current"],
            rec["version_num"],
            rec["has_source_conflict"],
        )
        for rec in scd_records
    ]

    with conn:
        conn.executemany(
            """
            INSERT OR IGNORE INTO stg_members_raw (
                source_row_num, member_id, member_name, member_level,
                city, birth_date, register_date, extract_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            stg_rows,
        )

        conn.executemany(
            """
            INSERT INTO dim_member (
                member_sk, member_id, member_name, member_level, city,
                birth_date, register_date, attr_hash, effective_from,
                effective_to, is_current, version_num, has_source_conflict
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(member_sk) DO UPDATE SET
                member_name = excluded.member_name,
                member_level = excluded.member_level,
                city = excluded.city,
                birth_date = excluded.birth_date,
                register_date = excluded.register_date,
                attr_hash = excluded.attr_hash,
                effective_to = excluded.effective_to,
                is_current = excluded.is_current,
                version_num = excluded.version_num,
                has_source_conflict = excluded.has_source_conflict
            """,
            upsert_rows,
        )

        log_anomalies_bulk(conn, anomalies)

    return {
        "raw_rows": len(raw_df),
        "unique_members": len(dedup["member_id"].unique()),
        "same_date_conflicts_resolved": len(conflict_member_ids),
        "suppressed_no_change_snapshots": suppressed_no_change,
        "city_regressions_carried_forward": city_regressions_fixed,
        "final_scd2_rows": len(scd_records),
    }
