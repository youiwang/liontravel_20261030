"""CLI entrypoint for Part A Travel Order Data Warehouse ETL pipeline."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import pandas as pd

from .config import (
    DATASET_DIR,
    DEFAULT_DB_PATH,
    DEFAULT_POLICY,
    ORDER_BATCHES,
    OUTPUT_DIR,
    PipelinePolicy,
    SQL_DIR,
)
from .db import compute_warehouse_snapshot, get_connection, init_schema
from .dims import build_dim_date, build_dim_member, build_dim_product, load_fx_rates
from .fact_orders import load_order_batch

EXPORT_TABLES = [
    "dim_date",
    "dim_product",
    "dim_member",
    "fact_order",
    "fact_order_quarantine",
    "dq_anomaly_log",
    "etl_batch_audit",
]


def load_dimensions(
    conn: sqlite3.Connection,
    dataset_dir: Path = DATASET_DIR,
    policy: PipelinePolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """Initialize schema and load all master/reference dimensions idempotently."""
    init_schema(conn)
    date_cnt = build_dim_date(conn)
    fx_cnt = load_fx_rates(conn, dataset_dir / "fx_rates.csv")
    prod_cnt = build_dim_product(conn, dataset_dir / "products.csv")
    mem_stats = build_dim_member(conn, dataset_dir / "members.csv", policy=policy)
    return {
        "dim_date_rows": date_cnt,
        "ref_fx_rates_rows": fx_cnt,
        "dim_product_known_rows": prod_cnt,
        "dim_member_stats": mem_stats,
    }


def run_all_batches(
    conn: sqlite3.Connection,
    dataset_dir: Path = DATASET_DIR,
    policy: PipelinePolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """Run full pipeline: dimensions -> orders_base -> day1 -> day2 -> day3."""
    dim_summary = load_dimensions(conn, dataset_dir=dataset_dir, policy=policy)
    batch_results = []
    for batch_name, filename in ORDER_BATCHES:
        res = load_order_batch(conn, dataset_dir / filename, batch_name, policy=policy)
        batch_results.append(res)
    snapshot = compute_warehouse_snapshot(conn)
    return {
        "dimensions": dim_summary,
        "batches": batch_results,
        "snapshot": snapshot,
    }


def export_warehouse_csvs(conn: sqlite3.Connection, export_dir: Path) -> list[str]:
    """Export star schema and audit tables to CSV files (UTF-8 without BOM)."""
    export_dir.mkdir(parents=True, exist_ok=True)
    exported = []
    for tbl in EXPORT_TABLES:
        df = pd.read_sql_query(f"SELECT * FROM {tbl}", conn)
        out_path = export_dir / f"{tbl}.csv"
        df.to_csv(out_path, index=False, encoding="utf-8")
        exported.append(str(out_path))
    return exported


def verify_idempotency(
    conn: sqlite3.Connection,
    dataset_dir: Path = DATASET_DIR,
    policy: PipelinePolicy = DEFAULT_POLICY,
    output_json_path: Path | None = None,
) -> dict[str, Any]:
    """Prove idempotency by re-running incremental batches (same-day repeat & out-of-order replay)
    and asserting 100% equality of row counts, monetary sums, status breakdown, and SHA-256 table hashes.
    """
    before = compute_warehouse_snapshot(conn)

    # Test 1: Re-run day3 (repeat latest batch immediately)
    rerun_day3 = load_order_batch(conn, dataset_dir / "orders_incremental_day3.csv", "day3_rerun_1", policy=policy)
    after_day3 = compute_warehouse_snapshot(conn)

    # Test 2: Re-run day2 twice (contains stale events + late-arriving June orders + within-batch dups)
    rerun_day2_a = load_order_batch(conn, dataset_dir / "orders_incremental_day2.csv", "day2_rerun_1", policy=policy)
    rerun_day2_b = load_order_batch(conn, dataset_dir / "orders_incremental_day2.csv", "day2_rerun_2", policy=policy)
    after_day2 = compute_warehouse_snapshot(conn)

    # Test 3: Out-of-order historical replay of day1 after day3 is already loaded
    rerun_day1 = load_order_batch(conn, dataset_dir / "orders_incremental_day1.csv", "day1_replay_after_day3", policy=policy)
    after_day1 = compute_warehouse_snapshot(conn)

    # Test 4: Re-run dimensions (dim_date, fx_rates, dim_product, dim_member SCD2)
    load_dimensions(conn, dataset_dir=dataset_dir, policy=policy)
    after_dims = compute_warehouse_snapshot(conn)

    def _warehouse_core(snap: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in snap.items() if k != "audit_counts"}

    checks = [
        ("after_day3_rerun", _warehouse_core(before) == _warehouse_core(after_day3)),
        ("after_day2_double_rerun", _warehouse_core(before) == _warehouse_core(after_day2)),
        ("after_day1_out_of_order_replay", _warehouse_core(before) == _warehouse_core(after_day1)),
        ("after_dimensions_rerun", _warehouse_core(before) == _warehouse_core(after_dims)),
    ]
    all_passed = all(ok for _, ok in checks)

    report = {
        "idempotency_passed": all_passed,
        "checks": {name: ok for name, ok in checks},
        "baseline_snapshot": before,
        "final_snapshot_after_all_reruns": after_dims,
        "rerun_batch_metrics": [rerun_day3, rerun_day2_a, rerun_day2_b, rerun_day1],
    }

    if output_json_path is not None:
        output_json_path.parent.mkdir(parents=True, exist_ok=True)
        output_json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    if not all_passed:
        raise AssertionError(f"Idempotency verification FAILED: {checks}")
    return report


def run_dq_checks_sql(conn: sqlite3.Connection, sql_path: Path | None = None) -> list[dict[str, Any]]:
    """Parse and execute every tagged `-- [DQ-XX]` query in dq_checks.sql."""
    path = sql_path or (SQL_DIR / "dq_checks.sql")
    text = path.read_text(encoding="utf-8")

    pattern = re.compile(r"^--\s*\[(DQ-\d+)\]\s*(.+)$", re.MULTILINE)
    matches = list(pattern.finditer(text))
    results: list[dict[str, Any]] = []

    for idx, m in enumerate(matches):
        code = m.group(1)
        title = m.group(2).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        query = text[start:end].strip().rstrip(";").strip()
        rows = [dict(r) for r in conn.execute(query).fetchall()]
        results.append({"code": code, "title": title, "rows": rows})

    return results


def run_scd2_invariants(conn: sqlite3.Connection, sql_path: Path | None = None) -> list[dict[str, Any]]:
    """Execute all 5 mandatory SCD2 invariant SQL assertions; raise AssertionError if any returns > 0 rows."""
    path = sql_path or (SQL_DIR / "scd2_invariants.sql")
    text = path.read_text(encoding="utf-8")

    pattern = re.compile(r"^--\s*\[(SCD2-\d+)\]\s*(.+)$", re.MULTILINE)
    matches = list(pattern.finditer(text))
    results: list[dict[str, Any]] = []
    failures: list[str] = []

    for idx, m in enumerate(matches):
        code = m.group(1)
        title = m.group(2).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        query = text[start:end].strip().rstrip(";").strip()
        rows = [dict(r) for r in conn.execute(query).fetchall()]
        passed = len(rows) == 0
        results.append({"code": code, "title": title, "violation_count": len(rows), "passed": passed})
        if not passed:
            failures.append(f"{code} ({title}): {len(rows)} violations (sample: {rows[:3]})")

    if failures:
        raise AssertionError("SCD2 invariant assertions FAILED:\n  - " + "\n  - ".join(failures))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Part A Travel Order Data Warehouse ETL Pipeline")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="SQLite DB output path")
    parser.add_argument("--dataset-dir", type=Path, default=DATASET_DIR, help="Path to dataset CSV directory")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR, help="Directory for CSV & JSON outputs")
    parser.add_argument("--run-all", action="store_true", help="Rebuild from scratch (base -> day1 -> day2 -> day3)")
    parser.add_argument("--fresh", action="store_true", help="Remove existing SQLite DB before --run-all")
    parser.add_argument(
        "--batch",
        choices=["base", "day1", "day2", "day3"],
        help="Run or re-run a single specific order batch idempotently",
    )
    parser.add_argument("--export-csv", action="store_true", help="Export star schema & audit tables to CSV")
    parser.add_argument("--verify-idempotency", action="store_true", help="Run idempotency re-run proof suite")
    parser.add_argument("--verify-scd2", action="store_true", help="Run all 5 mandatory SCD2 invariant assertions")
    parser.add_argument("--verify-dq", action="store_true", help="Run dq_checks.sql and print all audit metrics")
    args = parser.parse_args()

    if args.fresh and args.db.exists():
        args.db.unlink()
        for suffix in ("-wal", "-shm"):
            wal = Path(f"{args.db}{suffix}")
            if wal.exists():
                wal.unlink()

    conn = get_connection(args.db)
    try:
        if args.run_all:
            result = run_all_batches(conn, dataset_dir=args.dataset_dir)
            print("=== FULL ETL PIPELINE COMPLETE ===", flush=True)
            print(f"Dimensions: {json.dumps(result['dimensions'], ensure_ascii=False)}")
            for b in result["batches"]:
                print(
                    f"  [{b['batch_name']:4s}] raw={b['raw_rows']:6d} dedup={b['deduped_rows']:6d} "
                    f"ins={b['inserted_fact']:6d} upd={b['updated_fact']:4d} noop={b['noop_idempotent']:4d} "
                    f"stale={b['ignored_stale']:2d} blocked={b['blocked_transition']:2d} "
                    f"quarantine={b['quarantined_upserted']:2d} | "
                    f"fact_rows={b['post_fact_rows']} gross_twd={b['post_fact_gross_twd']:,.2f}"
                )
            snap = result["snapshot"]
            print(
                f"Final: fact_order={snap['fact_order']['row_count']}, "
                f"quarantine={snap['fact_order_quarantine']['row_count']}, "
                f"total_unique={snap['total_unique_orders']}, "
                f"fk_violations={snap['foreign_key_violations']}"
            )
            print(f"fact_order SHA-256: {snap['table_hashes']['fact_order_sha256']}")

        if args.batch:
            batch_file_map = dict(ORDER_BATCHES)
            load_dimensions(conn, dataset_dir=args.dataset_dir)
            res = load_order_batch(conn, args.dataset_dir / batch_file_map[args.batch], args.batch)
            print(f"=== SINGLE BATCH [{args.batch}] COMPLETE ===")
            print(json.dumps(res, indent=2, ensure_ascii=False))

        if args.verify_idempotency:
            proof_path = args.output_dir / "idempotency_proof.json"
            proof = verify_idempotency(conn, dataset_dir=args.dataset_dir, output_json_path=proof_path)
            print("\n=== IDEMPOTENCY PROOF: PASSED ===")
            for k, v in proof["checks"].items():
                print(f"  {k}: {'PASS' if v else 'FAIL'}")
            print(f"  fact_order SHA-256 (before == after): {proof['baseline_snapshot']['table_hashes']['fact_order_sha256']}")
            print(f"  Proof saved to: {proof_path}")

        if args.verify_scd2 or args.verify_idempotency or args.verify_dq:
            scd2_results = run_scd2_invariants(conn)
            scd2_json_path = args.output_dir / "scd2_invariants_results.json"
            scd2_json_path.parent.mkdir(parents=True, exist_ok=True)
            scd2_json_path.write_text(json.dumps(scd2_results, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"\n=== SCD2 INVARIANT ASSERTIONS ({len(scd2_results)}/5 PASSED) ===", flush=True)
            for item in scd2_results:
                print(f"  [{item['code']}] violations={item['violation_count']} PASS — {item['title']}")

        if args.verify_dq:
            dq_results = run_dq_checks_sql(conn)
            dq_json_path = args.output_dir / "dq_checks_results.json"
            dq_json_path.parent.mkdir(parents=True, exist_ok=True)
            dq_json_path.write_text(json.dumps(dq_results, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"\n=== DQ SQL VERIFICATION ({len(dq_results)} checks) ===")
            for item in dq_results:
                print(f"[{item['code']}] {item['title']}")
                for row in item["rows"]:
                    print("   ", json.dumps(row, ensure_ascii=False))

        if args.export_csv or args.run_all:
            exported = export_warehouse_csvs(conn, args.output_dir / "csv")
            print(f"\nExported {len(exported)} CSV tables to {args.output_dir / 'csv'}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
