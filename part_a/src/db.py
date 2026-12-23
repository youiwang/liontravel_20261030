"""SQLite database management, DDL initialization, and cryptographic checksum utilities."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from .config import SQL_DIR


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and WAL journal enabled."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def init_schema(conn: sqlite3.Connection, ddl_path: Path | None = None) -> None:
    """Execute DDL script idempotently to initialize all warehouse tables and views."""
    ddl_file = ddl_path or (SQL_DIR / "ddl.sql")
    sql = ddl_file.read_text(encoding="utf-8")
    conn.executescript(sql)
    conn.execute("PRAGMA foreign_keys = ON;")


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def quantize_money(value: float | Decimal | str) -> Decimal:
    """Round monetary amount using standard financial half-up rounding to 2 decimal places."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_table_sha256(conn: sqlite3.Connection, table_name: str, order_by_cols: str) -> str:
    """Compute deterministic SHA-256 digest of a table's full sorted contents (fast tuple stream)."""
    cursor = conn.cursor()
    cursor.row_factory = None
    cursor.execute(f"SELECT * FROM {table_name} ORDER BY {order_by_cols}")
    col_names = [d[0] for d in cursor.description]
    h = hashlib.sha256()
    h.update(repr(tuple(col_names)).encode("utf-8"))
    while True:
        chunk = cursor.fetchmany(10000)
        if not chunk:
            break
        h.update(("\n" + "\n".join(repr(row) for row in chunk)).encode("utf-8"))
    cursor.close()
    return h.hexdigest()


def compute_warehouse_snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    """Compute comprehensive row counts, financial sums, status breakdown, and SHA-256 hashes."""
    fact_row = conn.execute(
        """
        SELECT
            COUNT(*) AS row_count,
            COUNT(DISTINCT order_id) AS distinct_order_ids,
            COALESCE(ROUND(SUM(gross_amount_twd), 2), 0.0) AS sum_gross_twd,
            COALESCE(ROUND(SUM(COALESCE(coupon_discount_twd, 0)), 2), 0.0) AS sum_discount_twd,
            COALESCE(ROUND(SUM(net_amount_twd), 2), 0.0) AS sum_net_twd
        FROM fact_order
        """
    ).fetchone()

    quarantine_row = conn.execute(
        """
        SELECT
            COUNT(*) AS row_count,
            COALESCE(ROUND(SUM(raw_gross_amount_twd), 2), 0.0) AS sum_raw_gross_twd,
            COALESCE(ROUND(SUM(estimated_corrected_twd), 2), 0.0) AS sum_estimated_corrected_twd
        FROM fact_order_quarantine
        """
    ).fetchone()

    status_rows = conn.execute(
        """
        SELECT
            order_status,
            COUNT(*) AS cnt,
            ROUND(SUM(gross_amount_twd), 2) AS sum_gross_twd,
            ROUND(SUM(net_amount_twd), 2) AS sum_net_twd
        FROM fact_order
        GROUP BY order_status
        ORDER BY order_status
        """
    ).fetchall()

    dim_counts = {
        "dim_date": conn.execute("SELECT COUNT(*) FROM dim_date").fetchone()[0],
        "dim_product": conn.execute("SELECT COUNT(*) FROM dim_product").fetchone()[0],
        "dim_member": conn.execute("SELECT COUNT(*) FROM dim_member").fetchone()[0],
        "stg_orders_raw": conn.execute("SELECT COUNT(*) FROM stg_orders_raw").fetchone()[0],
    }

    audit_counts = {
        "dq_anomaly_log": conn.execute("SELECT COUNT(*) FROM dq_anomaly_log").fetchone()[0],
        "etl_batch_audit": conn.execute("SELECT COUNT(*) FROM etl_batch_audit").fetchone()[0],
    }

    fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()

    hashes = {
        "fact_order_sha256": compute_table_sha256(conn, "fact_order", "order_id ASC"),
        "fact_order_quarantine_sha256": compute_table_sha256(conn, "fact_order_quarantine", "order_id ASC"),
        "dim_member_sha256": compute_table_sha256(conn, "dim_member", "member_sk ASC"),
        "dim_product_sha256": compute_table_sha256(conn, "dim_product", "product_sk ASC"),
        "dim_date_sha256": compute_table_sha256(conn, "dim_date", "date_key ASC"),
    }

    return {
        "fact_order": dict(fact_row),
        "fact_order_quarantine": dict(quarantine_row),
        "total_unique_orders": fact_row["row_count"] + quarantine_row["row_count"],
        "status_breakdown": [dict(r) for r in status_rows],
        "table_counts": dim_counts,
        "foreign_key_violations": len(fk_violations),
        "table_hashes": hashes,
        "audit_counts": audit_counts,
    }


def log_anomaly(
    conn: sqlite3.Connection,
    *,
    source_file: str,
    entity_type: str,
    entity_id: str,
    anomaly_code: str,
    severity: str,
    details: str,
    event_timestamp: str = "",
) -> None:
    """Idempotently record a single data quality anomaly row keyed by source_file."""
    conn.execute(
        """
        INSERT OR IGNORE INTO dq_anomaly_log (
            source_file, entity_type, entity_id, anomaly_code, severity, event_timestamp, details
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (source_file, entity_type, entity_id, anomaly_code, severity, event_timestamp, details),
    )


def log_anomalies_bulk(conn: sqlite3.Connection, rows: list[tuple[str, str, str, str, str, str, str]]) -> None:
    """Idempotently bulk-insert anomaly records keyed by source_file."""
    if not rows:
        return
    conn.executemany(
        """
        INSERT OR IGNORE INTO dq_anomaly_log (
            source_file, entity_type, entity_id, anomaly_code, severity, event_timestamp, details
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
