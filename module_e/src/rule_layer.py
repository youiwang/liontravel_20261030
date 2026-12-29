"""Deterministic Rule Layer (Layer 1) for the Text-to-SQL Evaluation Gate.

Performs fast, 100% reproducible, zero-LLM-cost checks:
- R1: SQL safety, read-only enforcement, and table whitelist validation.
- R2: Live SQL executability against the read-only warehouse.
- R3: Exact / tolerance-aware comparison of `stated_result` vs actual SQL output
      (order-sensitive when ORDER BY is present, order-insensitive otherwise).
- Diagnostics: Neutral structural SQL metadata passed to Layer 2 (LLM-as-a-Judge).
"""

from __future__ import annotations

import ast
import math
import re
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from module_e.src.warehouse import (
    WAREHOUSE_TABLES,
    QueryExecutionResult,
    execute_readonly_sql,
)

FORBIDDEN_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "REPLACE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "REINDEX",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
)


@dataclass
class CheckResult:
    """Outcome of a single deterministic rule check."""

    status: str  # "PASS" | "FAIL" | "SKIPPED"
    detail: str


@dataclass
class RuleLayerResult:
    """Aggregated output from the deterministic rule layer for one answer."""

    passed: bool
    r1_sql_safety: CheckResult
    r2_sql_executable: CheckResult
    r3_result_match: CheckResult
    actual_result_formatted: str
    actual_row_count: int
    execution_ms: float
    parsed_stated_rows: list[list[Any]] | None
    mismatch_details: list[str] = field(default_factory=list)
    diagnostic_signals: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _strip_comments_and_literals(sql: str) -> str:
    """Remove SQL comments and replace quoted literals with empty strings for safe tokenization."""
    no_block = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    no_line = re.sub(r"--[^\n]*", " ", no_block)
    no_single = re.sub(r"'(?:''|[^'])*'", "''", no_line)
    no_double = re.sub(r'"(?:""|[^"])*"', '""', no_single)
    return no_double


def _extract_cte_names(clean_sql: str) -> set[str]:
    """Extract CTE names defined in WITH clauses."""
    cte_names: set[str] = set()
    for match in re.finditer(r"\b(?:WITH|,)\s+([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(", clean_sql, flags=re.IGNORECASE):
        cte_names.add(match.group(1).lower())
    return cte_names


def _extract_referenced_tables(clean_sql: str) -> list[str]:
    """Extract physical table identifiers appearing directly after FROM or JOIN."""
    ctes = _extract_cte_names(clean_sql)
    tables: list[str] = []
    # Match FROM/JOIN followed by an identifier (not a '(' subquery)
    pattern = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_\.]*)", flags=re.IGNORECASE)
    for match in pattern.finditer(clean_sql):
        raw_name = match.group(1).lower()
        table_name = raw_name.split(".")[-1]
        if table_name not in ctes:
            tables.append(table_name)
    return tables


def check_sql_safety(
    sql: str,
    allowed_tables: tuple[str, ...] = WAREHOUSE_TABLES,
) -> CheckResult:
    """R1: Validate single read-only SELECT/WITH statement and table whitelist."""
    if not sql or not sql.strip():
        return CheckResult(status="FAIL", detail="SQL 為空字串。")

    clean = _strip_comments_and_literals(sql).strip()
    # Allow a single optional trailing semicolon only
    trimmed = clean[:-1].strip() if clean.endswith(";") else clean
    if ";" in trimmed:
        return CheckResult(status="FAIL", detail="偵測到多語句分號（Multi-statement SQL），違反唯讀安全閘門。")

    first_token_match = re.match(r"^([A-Za-z]+)", trimmed)
    first_token = first_token_match.group(1).upper() if first_token_match else ""
    if first_token not in {"SELECT", "WITH"}:
        return CheckResult(
            status="FAIL",
            detail=f"僅允許 SELECT / WITH 唯讀查詢，實際起始語法為 `{first_token}`。",
        )

    for kw in FORBIDDEN_KEYWORDS:
        if re.search(rf"\b{kw}\b", trimmed, flags=re.IGNORECASE):
            return CheckResult(
                status="FAIL",
                detail=f"偵測到禁止之非唯讀／管理關鍵字 `{kw}`。",
            )

    referenced = _extract_referenced_tables(trimmed)
    allowed_set = {t.lower() for t in allowed_tables}
    unauthorized = [t for t in referenced if t not in allowed_set]
    if unauthorized:
        return CheckResult(
            status="FAIL",
            detail=f"引用未授權或不存在之資料表：{unauthorized}（白名單：{sorted(allowed_set)}）。",
        )

    unique_tables = sorted(set(referenced))
    return CheckResult(
        status="PASS",
        detail=f"單一唯讀 SELECT 查詢，引用表 {unique_tables} 全數符合白名單。",
    )


def _coerce_token(raw: str) -> Any:
    """Parse a single token from a fallback tuple string."""
    s = raw.strip()
    if not s:
        return ""
    if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
        return s[1:-1]
    if s.lower() in {"none", "null"}:
        return None
    try:
        if "." not in s and "e" not in s.lower():
            return int(s)
        return float(s)
    except ValueError:
        return s


def parse_stated_result(stated_result: str) -> tuple[list[list[Any]] | None, str | None]:
    """Parse `stated_result` string into a list of rows (each row is a list of typed values).

    Supports:
    - Python tuple reprs separated by ';': "(5, 514607963.0); (6, 489223194.0)"
    - Single 1-tuple: "(514607963.0,)"
    - Unquoted string tokens inside tuples: "(台灣, 0.3147)"
    - Scalar fallback: "500"
    """
    if stated_result is None or not str(stated_result).strip():
        return None, "stated_result 為空。"

    text = str(stated_result).strip()
    chunks = [c.strip() for c in text.split(";") if c.strip()]
    parsed_rows: list[list[Any]] = []

    for chunk in chunks:
        # First try strict Python literal_eval (handles quoted strings, numbers, 1-tuples)
        try:
            val = ast.literal_eval(chunk)
            if isinstance(val, (tuple, list)):
                parsed_rows.append(list(val))
            else:
                parsed_rows.append([val])
            continue
        except (SyntaxError, ValueError):
            pass

        # Fallback for unquoted tokens inside parentheses like "(台灣, 0.3147)"
        if chunk.startswith("(") and chunk.endswith(")"):
            inner = chunk[1:-1].strip()
            if inner.endswith(","):
                inner = inner[:-1].strip()
            if not inner:
                parsed_rows.append([])
            else:
                parts = [_coerce_token(tok) for tok in inner.split(",")]
                parsed_rows.append(parts)
            continue

        # Scalar fallback
        parsed_rows.append([_coerce_token(chunk)])

    return parsed_rows, None


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _values_equal(a: Any, b: Any, abs_tol: float = 1e-4, rel_tol: float = 1e-6) -> bool:
    """Compare two cell values with int/float equivalence and numeric tolerance."""
    if a is None and b is None:
        return True
    if _is_number(a) and _is_number(b):
        return math.isclose(float(a), float(b), rel_tol=rel_tol, abs_tol=abs_tol)
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    # Handle numeric string vs number if ever formatted that way
    try:
        return math.isclose(float(a), float(b), rel_tol=rel_tol, abs_tol=abs_tol)
    except (TypeError, ValueError):
        return str(a).strip() == str(b).strip()


def _rows_equal(row_a: list[Any], row_b: list[Any]) -> bool:
    if len(row_a) != len(row_b):
        return False
    return all(_values_equal(a, b) for a, b in zip(row_a, row_b))


def _canonical_row_key(row: list[Any]) -> tuple[Any, ...]:
    """Create a canonical hashable key for order-insensitive comparison."""
    key: list[Any] = []
    for v in row:
        if _is_number(v):
            key.append(("num", round(float(v), 4)))
        elif v is None:
            key.append(("none", None))
        else:
            key.append(("str", str(v).strip()))
    return tuple(key)


def _has_top_level_order_by(sql: str) -> bool:
    """Check whether SQL contains an ORDER BY clause."""
    clean = _strip_comments_and_literals(sql)
    return bool(re.search(r"\bORDER\s+BY\b", clean, flags=re.IGNORECASE))


def compare_results(
    stated_result: str,
    exec_result: QueryExecutionResult,
    order_sensitive: bool,
) -> tuple[CheckResult, list[list[Any]] | None, list[str]]:
    """R3: Compare parsed stated_result against actual SQL execution rows."""
    parsed_stated, parse_err = parse_stated_result(stated_result)
    if not exec_result.executable:
        return (
            CheckResult(
                status="FAIL",
                detail=f"SQL 無法執行（{exec_result.error}），無法驗證宣稱結果 `{stated_result}`。",
            ),
            parsed_stated,
            [f"SQL 執行失敗，宣稱結果 `{stated_result}` 缺乏實際查詢依據。"],
        )

    if parse_err or parsed_stated is None:
        return (
            CheckResult(status="FAIL", detail=f"無法解析 stated_result：{parse_err}"),
            None,
            [f"解析失敗：{parse_err}"],
        )

    actual_rows = [list(r) for r in exec_result.rows]
    mismatches: list[str] = []

    if len(parsed_stated) != len(actual_rows):
        mismatches.append(
            f"列數不符：宣稱 {len(parsed_stated)} 列，實際執行回傳 {len(actual_rows)} 列。"
        )
        return (
            CheckResult(status="FAIL", detail=mismatches[0]),
            parsed_stated,
            mismatches,
        )

    if order_sensitive:
        for idx, (s_row, a_row) in enumerate(zip(parsed_stated, actual_rows), start=1):
            if not _rows_equal(s_row, a_row):
                mismatches.append(f"第 {idx} 列不符：宣稱 {tuple(s_row)} ≠ 實際 {tuple(a_row)}")
    else:
        stated_counter = Counter(_canonical_row_key(r) for r in parsed_stated)
        actual_counter = Counter(_canonical_row_key(r) for r in actual_rows)
        if stated_counter != actual_counter:
            mismatches.append(
                f"無序集合比對不符：宣稱 {parsed_stated} ≠ 實際 {actual_rows}"
            )

    if mismatches:
        order_label = "有序" if order_sensitive else "無序"
        return (
            CheckResult(
                status="FAIL",
                detail=f"宣稱結果與實際執行結果不符（{order_label}比對，共 {len(mismatches)} 處差異）：{'; '.join(mismatches[:3])}",
            ),
            parsed_stated,
            mismatches,
        )

    order_label = "嚴格有序比對" if order_sensitive else "集合比對（無 ORDER BY）"
    return (
        CheckResult(
            status="PASS",
            detail=f"宣稱結果與實際 SQL 執行輸出完全一致（{len(actual_rows)} 列，{order_label}通過）。",
        ),
        parsed_stated,
        [],
    )


def extract_diagnostic_signals(
    sql: str,
    parsed_stated: list[list[Any]] | None,
    exec_result: QueryExecutionResult,
) -> dict[str, Any]:
    """Extract objective structural signals from SQL & results to aid LLM-as-a-Judge.

    These are strictly factual observations (not answer-specific rules).
    """
    clean = _strip_comments_and_literals(sql)
    lower_sql = sql.lower()
    tables = sorted(set(_extract_referenced_tables(clean)))

    has_cancelled_filter = bool(
        re.search(r"order_status\s*(?:<>|!=|not\s+in)\s*\(?\s*'cancelled'", lower_sql)
        or re.search(r"order_status\s*=\s*'cancelled'", lower_sql)
        or re.search(r"order_status\s+in\s*\(\s*'paid'\s*,\s*'completed'\s*\)", lower_sql)
    )
    references_coupon = "coupon_discount_twd" in lower_sql
    has_year_filter = bool(
        re.search(r"\b(?:d\.)?year\s*=", lower_sql)
        or re.search(r"2026-\d{2}", lower_sql)
    )
    has_order_by = _has_top_level_order_by(sql)
    has_order_desc = bool(re.search(r"\bORDER\s+BY\b[^;]*\bDESC\b", clean, flags=re.IGNORECASE))

    # Detect dim_member join strategy
    dim_member_join = "none"
    if "dim_member" in tables:
        if re.search(r"\bmember_sk\s*=\s*[a-z0-9_]+\.member_sk", lower_sql):
            dim_member_join = "surrogate_key_member_sk"
        elif "valid_from" in lower_sql and "valid_to" in lower_sql:
            dim_member_join = "pit_date_between"
        elif "is_current" in lower_sql:
            dim_member_join = "is_current_flag"
        elif re.search(r"\bmember_id\s*=\s*[a-z0-9_]+\.member_id", lower_sql):
            dim_member_join = "natural_key_member_id_without_scd2_filter"
        else:
            dim_member_join = "other"

    # Check if SQL requested ORDER BY ... DESC on column 2 yet stated_result is not descending
    stated_order_contradicts_desc = False
    if has_order_desc and parsed_stated and len(parsed_stated) >= 2:
        last_col_nums = [
            float(row[-1]) for row in parsed_stated if row and _is_number(row[-1])
        ]
        if len(last_col_nums) == len(parsed_stated):
            if any(last_col_nums[i] < last_col_nums[i + 1] for i in range(len(last_col_nums) - 1)):
                stated_order_contradicts_desc = True

    return {
        "tables_referenced": tables,
        "has_cancelled_status_predicate": has_cancelled_filter,
        "references_coupon_discount_twd": references_coupon,
        "has_explicit_year_filter": has_year_filter,
        "has_order_by": has_order_by,
        "dim_member_join_strategy": dim_member_join,
        "stated_order_contradicts_sql_desc": stated_order_contradicts_desc,
        "actual_row_count": len(exec_result.rows) if exec_result.executable else 0,
    }


def evaluate_rule_layer(
    conn: sqlite3.Connection,
    sql: str,
    stated_result: str,
    allowed_tables: tuple[str, ...] = WAREHOUSE_TABLES,
) -> RuleLayerResult:
    """Run all deterministic rule-layer checks (R1 -> R2 -> R3) on a single answer."""
    r1 = check_sql_safety(sql, allowed_tables=allowed_tables)
    if r1.status == "FAIL":
        r2 = CheckResult(status="SKIPPED", detail="因 R1 安全檢查失敗，已阻斷執行。")
        r3 = CheckResult(status="FAIL", detail="SQL 未獲執行許可，無法驗證宣稱結果。")
        parsed_stated, _ = parse_stated_result(stated_result)
        return RuleLayerResult(
            passed=False,
            r1_sql_safety=r1,
            r2_sql_executable=r2,
            r3_result_match=r3,
            actual_result_formatted="<BLOCKED_BY_R1>",
            actual_row_count=0,
            execution_ms=0.0,
            parsed_stated_rows=parsed_stated,
            mismatch_details=[r1.detail],
            diagnostic_signals={"blocked_by_r1": True},
        )

    exec_res = execute_readonly_sql(conn, sql)
    if exec_res.executable:
        r2 = CheckResult(
            status="PASS",
            detail=f"SQL 於唯讀數倉成功執行，回傳 {len(exec_res.rows)} 列（耗時 {exec_res.elapsed_ms:.2f} ms）。",
        )
    else:
        r2 = CheckResult(
            status="FAIL",
            detail=f"SQL 執行失敗：{exec_res.error}",
        )

    order_sensitive = _has_top_level_order_by(sql)
    r3, parsed_stated, mismatches = compare_results(
        stated_result=stated_result,
        exec_result=exec_res,
        order_sensitive=order_sensitive,
    )
    signals = extract_diagnostic_signals(sql, parsed_stated, exec_res)
    passed = r1.status == "PASS" and r2.status == "PASS" and r3.status == "PASS"

    return RuleLayerResult(
        passed=passed,
        r1_sql_safety=r1,
        r2_sql_executable=r2,
        r3_result_match=r3,
        actual_result_formatted=exec_res.format_rows(),
        actual_row_count=len(exec_res.rows) if exec_res.executable else 0,
        execution_ms=exec_res.elapsed_ms,
        parsed_stated_rows=parsed_stated,
        mismatch_details=mismatches,
        diagnostic_signals=signals,
    )
