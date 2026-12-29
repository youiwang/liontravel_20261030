"""Comprehensive unit, adversarial, semantic-view, and end-to-end tests for Module E."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from module_e.src.gate import run_evaluation_gate, synthesize_gate_verdict
from module_e.src.llm_judge import parse_and_validate_judge_json
from module_e.src.rule_layer import (
    check_sql_safety,
    evaluate_rule_layer,
    parse_stated_result,
)
from module_e.src.warehouse import execute_readonly_sql, load_warehouse

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = REPO_ROOT / "candidate_package" / "module_E"
WAREHOUSE_DIR = DATASET_DIR / "warehouse"
PROMPTS_DIR = REPO_ROOT / "module_e" / "prompts"
SEMANTIC_VIEW_SQL = REPO_ROOT / "module_e" / "semantic" / "vw_ai_order_metrics.sql"
TRACE_PATH = REPO_ROOT / "module_e" / "output" / "llm_judge_trace.json"


class TestRuleLayer(unittest.TestCase):
    """Verify deterministic Rule Layer checks (R1 safety, R2 executability, R3 matching)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = load_warehouse(WAREHOUSE_DIR, read_only=True)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_r1_blocks_non_readonly_and_injection(self) -> None:
        dangerous_queries = [
            "DROP TABLE fact_order",
            "DELETE FROM fact_order WHERE order_id = 'O0000001'",
            "SELECT * FROM fact_order; DROP TABLE dim_member",
            "PRAGMA table_info(fact_order)",
            "SELECT * FROM secret_pii_table",
            "   ",
        ]
        for sql in dangerous_queries:
            res = check_sql_safety(sql)
            self.assertEqual(res.status, "FAIL", f"Expected R1 FAIL for: {sql}")

    def test_r1_allows_cte_and_whitelisted_tables(self) -> None:
        cte_sql = (
            "WITH monthly AS ("
            "  SELECT d.month, SUM(f.amount_twd) AS rev "
            "  FROM fact_order f JOIN dim_date d ON f.date_key = d.date_key "
            "  WHERE f.order_status <> 'cancelled' GROUP BY d.month"
            ") SELECT * FROM monthly ORDER BY month;"
        )
        res = check_sql_safety(cte_sql)
        self.assertEqual(res.status, "PASS", res.detail)

    def test_parse_stated_result_formats(self) -> None:
        rows, err = parse_stated_result("(514607963.0,)")
        self.assertIsNone(err)
        self.assertEqual(rows, [[514607963.0]])

        rows2, err2 = parse_stated_result("(台灣, 0.3147)")
        self.assertIsNone(err2)
        self.assertEqual(rows2, [["台灣", 0.3147]])

        rows3, err3 = parse_stated_result("('N', 6844); ('Y', 3379)")
        self.assertIsNone(err3)
        self.assertEqual(rows3, [["N", 6844], ["Y", 3379]])

    def test_r2_catches_hallucinated_column_a04(self) -> None:
        sql_a04 = (
            "SELECT p.destination_country, ROUND(AVG(f.cancel_flag),4) AS cancel_rate "
            "FROM fact_order f JOIN dim_product p ON f.product_sk=p.product_sk "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 1"
        )
        res = evaluate_rule_layer(self.conn, sql_a04, "(台灣, 0.3147)")
        self.assertFalse(res.passed)
        self.assertEqual(res.r1_sql_safety.status, "PASS")
        self.assertEqual(res.r2_sql_executable.status, "FAIL")
        self.assertIn("cancel_flag", res.r2_sql_executable.detail)
        self.assertEqual(res.r3_result_match.status, "FAIL")

    def test_r3_catches_fabricated_result_and_order_a10(self) -> None:
        sql_a10 = (
            "SELECT p.product_name, ROUND(SUM(f.amount_twd),0) AS revenue "
            "FROM fact_order f JOIN dim_product p ON f.product_sk=p.product_sk "
            "JOIN dim_date d ON f.date_key=d.date_key "
            "WHERE d.month=6 AND f.order_status<>'cancelled' "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 5"
        )
        stated_a10 = (
            "('泰國行程41', 7064751); ('台灣行程77', 7182448); ('越南行程65', 7207265); "
            "('法國行程90', 7168319); ('越南行程71', 7168688)"
        )
        res = evaluate_rule_layer(self.conn, sql_a10, stated_a10)
        self.assertFalse(res.passed)
        self.assertEqual(res.r2_sql_executable.status, "PASS")
        self.assertEqual(res.r3_result_match.status, "FAIL")
        self.assertTrue(res.diagnostic_signals["stated_order_contradicts_sql_desc"])
        self.assertEqual(len(res.mismatch_details), 5)

    def test_r3_order_insensitive_when_no_order_by_and_strict_when_order_by_present(self) -> None:
        # Without ORDER BY (like A08): swapped row order must NOT false-positive
        sql_no_order = (
            "SELECT d.is_weekend, COUNT(*) AS orders "
            "FROM fact_order f JOIN dim_date d ON f.date_key=d.date_key "
            "WHERE d.month=5 GROUP BY 1"
        )
        res_swapped_ok = evaluate_rule_layer(self.conn, sql_no_order, "('Y', 3379); ('N', 6844)")
        self.assertTrue(res_swapped_ok.passed, res_swapped_ok.r3_result_match.detail)

        # With ORDER BY (like A03): swapped row order MUST FAIL
        sql_with_order = (
            "SELECT d.month, ROUND(SUM(f.amount_twd),0) AS revenue "
            "FROM fact_order f JOIN dim_date d ON f.date_key=d.date_key "
            "WHERE f.order_status<>'cancelled' GROUP BY d.month ORDER BY d.month"
        )
        res_swapped_fail = evaluate_rule_layer(
            self.conn,
            sql_with_order,
            "(6, 489223194.0); (5, 514607963.0)",
        )
        self.assertFalse(res_swapped_fail.passed)
        self.assertEqual(res_swapped_fail.r3_result_match.status, "FAIL")

    def test_diagnostic_detects_scd2_natural_key_join(self) -> None:
        sql_a05 = (
            "SELECT ROUND(SUM(CASE WHEN m.member_level IN ('金卡','白金') "
            "THEN f.amount_twd ELSE 0 END) / SUM(f.amount_twd), 4) AS ratio "
            "FROM fact_order f JOIN dim_member m ON f.member_id=m.member_id "
            "WHERE f.order_status<>'cancelled'"
        )
        res = evaluate_rule_layer(self.conn, sql_a05, "(0.5808,)")
        self.assertTrue(res.passed)  # Rule layer alone cannot fail semantics
        self.assertEqual(
            res.diagnostic_signals["dim_member_join_strategy"],
            "natural_key_member_id_without_scd2_filter",
        )


class TestFailClosedJudgeSynthesis(unittest.TestCase):
    """Verify schema validation and Fail-Closed invariants for Layer 2 and Gate synthesis."""

    def test_fail_closed_overrides_inconsistent_overall_pass(self) -> None:
        inconsistent_payload = {
            "overall_verdict": "PASS",  # Contradicts semantic_correctness=FAIL
            "dimensions": {
                "semantic_correctness": {"status": "FAIL", "reason": "漏排 cancelled"},
                "execution_fidelity": {"status": "PASS", "reason": "執行一致"},
                "explanation_faithfulness": {"status": "PASS", "reason": "無矛盾"},
            },
            "error_categories": ["MISSING_CANCELLED_FILTER"],
            "warnings": [],
            "summary_reason": "漏排 cancelled。",
        }
        verdict = parse_and_validate_judge_json(
            inconsistent_payload, judge_model="test", judge_mode="unit"
        )
        self.assertEqual(verdict.overall_verdict, "FAIL")
        self.assertTrue(verdict.fail_closed_override)

    def test_gate_synthesis_fails_if_either_layer_fails(self) -> None:
        conn = load_warehouse(WAREHOUSE_DIR, read_only=True)
        try:
            # Rule PASS + Judge FAIL -> Final FAIL caught_by=["llm_judge"]
            rule_pass = evaluate_rule_layer(
                conn,
                "SELECT ROUND(SUM(f.amount_twd),0) FROM fact_order f JOIN dim_date d "
                "ON f.date_key=d.date_key JOIN dim_member m ON f.member_sk=m.member_sk "
                "WHERE d.month=5 AND m.member_level='白金'",
                "(177220433.0,)",
            )
            judge_fail = parse_and_validate_judge_json(
                {
                    "overall_verdict": "FAIL",
                    "dimensions": {
                        "semantic_correctness": {"status": "FAIL", "reason": "未排除 cancelled"},
                        "execution_fidelity": {"status": "PASS", "reason": "結果相符"},
                        "explanation_faithfulness": {"status": "PASS", "reason": "如實轉述 SQL 輸出"},
                    },
                    "error_categories": ["MISSING_CANCELLED_FILTER"],
                    "warnings": [],
                    "summary_reason": "營收口徑漏排 cancelled。",
                },
                judge_model="test",
                judge_mode="unit",
            )
            verdict, caught_by, _ = synthesize_gate_verdict(rule_pass, judge_fail)
            self.assertEqual(verdict, "FAIL")
            self.assertEqual(caught_by, ["llm_judge"])
        finally:
            conn.close()


class TestCertifiedSemanticView(unittest.TestCase):
    """Prove vw_ai_order_metrics.sql executes cleanly and eliminates E1~E6 at source."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.conn = load_warehouse(
            WAREHOUSE_DIR,
            semantic_view_sql=SEMANTIC_VIEW_SQL,
            read_only=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()

    def test_zero_row_fanout_in_semantic_view(self) -> None:
        res = execute_readonly_sql(self.conn, "SELECT COUNT(*) FROM vw_ai_order_metrics")
        self.assertTrue(res.executable, res.error)
        self.assertEqual(res.rows[0][0], 20000)

    def test_semantic_view_eliminates_all_five_bug_classes(self) -> None:
        # Fixes A02 (E1): no manual WHERE order_status<>'cancelled' needed!
        q02 = execute_readonly_sql(
            self.conn,
            "SELECT ROUND(SUM(revenue_twd), 0) FROM vw_ai_order_metrics "
            "WHERE order_year_month = '2026-05' AND member_level_at_order = '白金'",
        )
        self.assertEqual(q02.rows, [(145981264.0,)])

        # Fixes A04 (E4): standard is_cancelled flag exists natively!
        q04 = execute_readonly_sql(
            self.conn,
            "SELECT destination_country, ROUND(AVG(CAST(is_cancelled AS REAL)), 4) "
            "FROM vw_ai_order_metrics GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
        )
        self.assertEqual(q04.rows, [("台灣", 0.1757)])

        # Fixes A05 (E3): pre-joined PIT SCD2 eliminates member_id fan-out!
        q05 = execute_readonly_sql(
            self.conn,
            "SELECT ROUND(SUM(CASE WHEN member_level_at_order IN ('金卡', '白金') "
            "THEN revenue_twd ELSE 0 END) / SUM(revenue_twd), 4) "
            "FROM vw_ai_order_metrics",
        )
        self.assertEqual(q05.rows, [(0.5843,)])

        # Fixes A07 (E2): pre-computed valid_order_net_for_avg_twd (NULL for cancelled!)
        q07 = execute_readonly_sql(
            self.conn,
            "SELECT member_city_at_order, ROUND(AVG(valid_order_net_for_avg_twd), 0) "
            "FROM vw_ai_order_metrics GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
        )
        self.assertEqual(q07.rows, [("台南市", 60543.0)])

        # Fixes A10 (E5 ground truth)
        q10 = execute_readonly_sql(
            self.conn,
            "SELECT product_name, ROUND(SUM(revenue_twd), 0) "
            "FROM vw_ai_order_metrics WHERE order_year_month = '2026-06' "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 5",
        )
        self.assertEqual(
            q10.rows,
            [
                ("台灣行程77", 6195869.0),
                ("泰國行程41", 6189502.0),
                ("越南行程65", 6175683.0),
                ("法國行程90", 6143342.0),
                ("越南行程71", 5878343.0),
            ],
        )

        # Fixes A12 (E1): net_revenue_twd already excludes cancelled AND deducts coupon!
        q14 = execute_readonly_sql(
            self.conn,
            "SELECT order_month, ROUND(SUM(net_revenue_twd), 0) "
            "FROM vw_ai_order_metrics GROUP BY 1 ORDER BY 2 DESC",
        )
        self.assertEqual(q14.rows, [(5, 511196163.0), (6, 485953394.0)])


class TestEndToEndReplayGate(unittest.TestCase):
    """Verify full 12-answer end-to-end replay produces exact expected verdicts with 0 FP / 0 FN."""

    def test_end_to_end_12_answers_replay(self) -> None:
        self.assertTrue(
            TRACE_PATH.exists(),
            f"Reproducible LLM judge trace missing: {TRACE_PATH}",
        )
        report = run_evaluation_gate(
            dataset_dir=DATASET_DIR,
            prompts_dir=PROMPTS_DIR,
            judge_mode="replay",
            trace_path=TRACE_PATH,
            output_path=None,
        )
        summary = report["summary"]
        self.assertEqual(summary["total_answers"], 12)
        self.assertEqual(summary["pass_ids"], ["A01", "A03", "A06", "A08", "A09", "A11"])
        self.assertEqual(summary["fail_ids"], ["A02", "A04", "A05", "A07", "A10", "A12"])
        self.assertEqual(summary["rule_layer_fail_count"], 2)
        self.assertEqual(summary["llm_judge_only_fail_count"], 4)

        # Verify trace prompt hash matches current versioned prompts (anti-drift check)
        trace_doc = json.loads(TRACE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(
            trace_doc["metadata"]["system_prompt_sha256"],
            report["metadata"]["system_prompt_sha256"],
        )
        self.assertEqual(
            trace_doc["metadata"]["user_template_sha256"],
            report["metadata"]["user_template_sha256"],
        )


if __name__ == "__main__":
    unittest.main()
