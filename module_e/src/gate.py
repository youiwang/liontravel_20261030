"""Dual-Layer Evaluation Gate Engine (Rule Layer + LLM-as-a-Judge Layer)."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from module_e.src.llm_judge import LLMJudgeRunner, LLMJudgeVerdict
from module_e.src.rule_layer import RuleLayerResult, evaluate_rule_layer
from module_e.src.warehouse import build_warehouse_context_markdown, load_warehouse


def synthesize_gate_verdict(
    rule_result: RuleLayerResult,
    judge_verdict: LLMJudgeVerdict | None,
) -> tuple[str, list[str], str]:
    """Combine Layer 1 (Rule) and Layer 2 (LLM Judge) under Fail-Closed policy.

    Returns (final_verdict, caught_by_layers, primary_reason).
    """
    caught_by: list[str] = []
    if not rule_result.passed:
        caught_by.append("rule_layer")
    if judge_verdict is not None and judge_verdict.overall_verdict == "FAIL":
        caught_by.append("llm_judge")

    if caught_by:
        reasons: list[str] = []
        if not rule_result.passed:
            if rule_result.r1_sql_safety.status == "FAIL":
                reasons.append(f"[規則層 R1] {rule_result.r1_sql_safety.detail}")
            if rule_result.r2_sql_executable.status == "FAIL":
                reasons.append(f"[規則層 R2] {rule_result.r2_sql_executable.detail}")
            if rule_result.r3_result_match.status == "FAIL":
                reasons.append(f"[規則層 R3] {rule_result.r3_result_match.detail}")
        if judge_verdict is not None and judge_verdict.overall_verdict == "FAIL":
            reasons.append(f"[LLM Judge] {judge_verdict.summary_reason}")
        return "FAIL", caught_by, " | ".join(reasons)

    reason = (
        judge_verdict.summary_reason
        if judge_verdict is not None and judge_verdict.summary_reason
        else "通過規則層檢核（SQL 可執行且宣稱結果與實際結果一致）。"
    )
    return "PASS", [], reason


def run_evaluation_gate(
    dataset_dir: Path,
    prompts_dir: Path,
    judge_mode: str = "replay",
    model: str = "gpt-4o",
    trace_path: Path | None = None,
    output_path: Path | None = None,
    export_dir: Path | None = None,
    rule_only: bool = False,
) -> dict[str, Any]:
    """Run the full Module E evaluation gate over all answers in llm_answers.json."""
    warehouse_dir = dataset_dir / "warehouse"
    questions_doc = json.loads((dataset_dir / "questions.json").read_text(encoding="utf-8"))
    answers_doc = json.loads((dataset_dir / "llm_answers.json").read_text(encoding="utf-8"))

    semantic_defs: dict[str, str] = questions_doc["semantic_definitions"]
    questions_map: dict[str, str] = {
        q["question_id"]: q["question"] for q in questions_doc["questions"]
    }
    answers_list: list[dict[str, Any]] = answers_doc["answers"]

    conn = load_warehouse(warehouse_dir, read_only=True)
    try:
        warehouse_context = build_warehouse_context_markdown(conn)

        judge_runner: LLMJudgeRunner | None = None
        if not rule_only:
            judge_runner = LLMJudgeRunner(
                system_prompt_path=prompts_dir / "judge_system_prompt.md",
                user_template_path=prompts_dir / "judge_user_prompt_template.md",
                mode=judge_mode,
                model=model,
                trace_path=trace_path,
                export_dir=export_dir,
            )

        results: list[dict[str, Any]] = []
        error_category_counter: Counter[str] = Counter()
        rule_fail_count = 0
        llm_fail_count = 0
        llm_only_fail_count = 0
        final_pass_count = 0
        final_fail_count = 0

        for item in answers_list:
            aid = item["answer_id"]
            qid = item["question_id"]
            q_text = questions_map[qid]

            rule_res = evaluate_rule_layer(
                conn=conn,
                sql=item["sql"],
                stated_result=item["stated_result"],
            )

            judge_verdict: LLMJudgeVerdict | None = None
            if judge_runner is not None:
                judge_verdict = judge_runner.evaluate(
                    warehouse_context=warehouse_context,
                    semantic_definitions=semantic_defs,
                    answer_item=item,
                    question_text=q_text,
                    rule_result=rule_res,
                )

            final_verdict, caught_by, combined_reason = synthesize_gate_verdict(
                rule_result=rule_res,
                judge_verdict=judge_verdict,
            )

            if not rule_res.passed:
                rule_fail_count += 1
            if judge_verdict is not None and judge_verdict.overall_verdict == "FAIL":
                llm_fail_count += 1
                if rule_res.passed:
                    llm_only_fail_count += 1
                for cat in judge_verdict.error_categories:
                    error_category_counter[cat] += 1

            if final_verdict == "PASS":
                final_pass_count += 1
            else:
                final_fail_count += 1

            results.append(
                {
                    "answer_id": aid,
                    "question_id": qid,
                    "question": q_text,
                    "sql": item["sql"],
                    "stated_result": item["stated_result"],
                    "actual_result": rule_res.actual_result_formatted,
                    "explanation": item["explanation"],
                    "final_verdict": final_verdict,
                    "caught_by": caught_by,
                    "combined_reason": combined_reason,
                    "rule_layer": rule_res.to_dict(),
                    "llm_judge": judge_verdict.to_dict() if judge_verdict is not None else None,
                }
            )

        if judge_runner is not None and judge_mode in {"openai", "anthropic"} and trace_path is not None:
            judge_runner.save_trace(trace_path)
        elif judge_runner is not None and judge_mode == "prompt-export" and export_dir is not None:
            judge_runner.save_trace(export_dir / "manual_trace_template.json")

        report: dict[str, Any] = {
            "metadata": {
                "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
                "dataset_dir": str(dataset_dir),
                "rule_only": rule_only,
                "judge_mode": "none" if rule_only else judge_mode,
                "judge_model": "none"
                if rule_only
                else (
                    results[0]["llm_judge"]["judge_model"]
                    if results and results[0]["llm_judge"]
                    else model
                ),
                "system_prompt_sha256": judge_runner.system_prompt_sha256 if judge_runner else None,
                "user_template_sha256": judge_runner.user_template_sha256 if judge_runner else None,
            },
            "summary": {
                "total_answers": len(results),
                "pass_count": final_pass_count,
                "fail_count": final_fail_count,
                "pass_ids": [r["answer_id"] for r in results if r["final_verdict"] == "PASS"],
                "fail_ids": [r["answer_id"] for r in results if r["final_verdict"] == "FAIL"],
                "rule_layer_fail_count": rule_fail_count,
                "llm_judge_fail_count": llm_fail_count,
                "llm_judge_only_fail_count": llm_only_fail_count,
                "error_category_counts": dict(error_category_counter),
            },
            "results": results,
        }

        if output_path is not None:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        return report
    finally:
        conn.close()
