"""Read-only SQLite warehouse loader, schema profiler, and safe SQL executor."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

WAREHOUSE_TABLES = ("dim_date", "dim_member", "dim_product", "fact_order")


@dataclass(frozen=True)
class QueryExecutionResult:
    """Result of executing a SQL query against the read-only warehouse."""

    executable: bool
    columns: list[str]
    rows: list[tuple[Any, ...]]
    elapsed_ms: float
    error: str | None = None

    def format_rows(self) -> str:
        """Format rows in the same Python tuple representation used in llm_answers.json."""
        if not self.executable:
            return f"<EXECUTION_ERROR: {self.error}>"
        if not self.rows:
            return "<EMPTY_RESULT>"
        return "; ".join(str(tuple(row)) for row in self.rows)


def load_warehouse(
    warehouse_dir: Path,
    semantic_view_sql: Path | None = None,
    read_only: bool = True,
) -> sqlite3.Connection:
    """Load Module E CSV tables into an in-memory SQLite database.

    Parameters
    ----------
    warehouse_dir:
        Directory containing dim_date.csv, dim_member.csv, dim_product.csv, fact_order.csv.
    semantic_view_sql:
        Optional path to vw_ai_order_metrics.sql to install the certified semantic view.
    read_only:
        If True, enables SQLite PRAGMA query_only = ON after loading.
    """
    conn = sqlite3.connect(":memory:")
    for table_name in WAREHOUSE_TABLES:
        csv_path = warehouse_dir / f"{table_name}.csv"
        if not csv_path.exists():
            raise FileNotFoundError(f"Missing warehouse table CSV: {csv_path}")
        df = pd.read_csv(csv_path)
        df.to_sql(table_name, conn, index=False, if_exists="replace")

    if semantic_view_sql is not None:
        view_ddl = semantic_view_sql.read_text(encoding="utf-8")
        conn.executescript(view_ddl)

    if read_only:
        conn.execute("PRAGMA query_only = ON;")

    return conn


def execute_readonly_sql(conn: sqlite3.Connection, sql: str) -> QueryExecutionResult:
    """Execute a SQL statement and return structured execution metrics and rows."""
    t0 = time.perf_counter()
    try:
        cursor = conn.execute(sql)
        rows = [tuple(r) for r in cursor.fetchall()]
        columns = [desc[0] for desc in (cursor.description or [])]
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return QueryExecutionResult(
            executable=True,
            columns=columns,
            rows=rows,
            elapsed_ms=elapsed_ms,
            error=None,
        )
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return QueryExecutionResult(
            executable=False,
            columns=[],
            rows=[],
            elapsed_ms=elapsed_ms,
            error=f"{type(exc).__name__}: {exc}",
        )


def build_warehouse_context_markdown(conn: sqlite3.Connection) -> str:
    """Profile the loaded warehouse dynamically and render a concise Markdown context."""
    lines: list[str] = ["### 資料表結構（Schema & Row Counts）"]

    for table in WAREHOUSE_TABLES:
        col_info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        row_cnt = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        cols_desc = ", ".join(f"`{c[1]}` ({c[2]})" for c in col_info)
        lines.append(f"- **`{table}`**（{row_cnt:,} 列）：{cols_desc}")

    # Dynamic data-scope profiling
    min_date, max_date, distinct_years, distinct_months = conn.execute(
        "SELECT MIN(full_date), MAX(full_date), COUNT(DISTINCT year), COUNT(DISTINCT month) FROM dim_date"
    ).fetchone()
    years = [
        r[0]
        for r in conn.execute("SELECT DISTINCT year FROM dim_date ORDER BY year").fetchall()
    ]
    statuses = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT order_status FROM fact_order ORDER BY order_status"
        ).fetchall()
    ]
    countries = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT destination_country FROM dim_product ORDER BY destination_country"
        ).fetchall()
    ]
    product_types = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT product_type FROM dim_product ORDER BY product_type"
        ).fetchall()
    ]
    levels = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT member_level FROM dim_member ORDER BY member_level"
        ).fetchall()
    ]
    cities = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT city FROM dim_member ORDER BY city"
        ).fetchall()
    ]
    total_members, distinct_members = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT member_id) FROM dim_member"
    ).fetchone()
    multi_ver_members = conn.execute(
        "SELECT COUNT(*) FROM (SELECT member_id FROM dim_member GROUP BY member_id HAVING COUNT(*) > 1)"
    ).fetchone()[0]
    mismatched_sk = conn.execute(
        """
        SELECT COUNT(*)
        FROM fact_order f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_member m ON f.member_sk = m.member_sk
        WHERE NOT (d.full_date BETWEEN m.valid_from AND m.valid_to)
           OR f.member_id <> m.member_id
        """
    ).fetchone()[0]

    lines.extend(
        [
            "",
            "### 關鍵資料範圍與關聯事實（實測剖析）",
            f"- **日期範圍**：`{min_date}` 至 `{max_date}`（共 {distinct_years} 個年度：{years}；{distinct_months} 個月份）。",
            f"- **`order_status` 值域**：{statuses}。",
            f"- **`dim_member` SCD Type 2 特性**：共 {total_members} 列、{distinct_members} 位不重複會員，其中 **{multi_ver_members} 位**有多個歷史版本（`valid_from` ~ `valid_to`）。",
            f"- **`fact_order.member_sk` Point-in-Time 驗證**：與 `d.full_date BETWEEN m.valid_from AND m.valid_to` 錯配筆數 = **{mismatched_sk}**（代表 `f.member_sk = m.member_sk` 與日期區間關聯完全等價；反之若直接 `f.member_id = m.member_id` 關聯且不加日期區間，將導致該 {multi_ver_members} 位會員的訂單列倍增）。",
            f"- **`member_level` 值域**：{levels}；**`city` 值域**：{cities}。",
            f"- **`product_type` 值域**：{product_types}；**`destination_country` 值域**：{countries}。",
            "- **`dim_date.is_weekend`**：`'Y'` = 週末（weekday 6、7），`'N'` = 平日（weekday 1～5）。",
            "- **`fact_order` 欄位確認**：無 `cancel_flag` 欄位；取消狀態存於 `order_status = 'cancelled'`；折扣金額存於 `coupon_discount_twd`。",
        ]
    )
    return "\n".join(lines)
