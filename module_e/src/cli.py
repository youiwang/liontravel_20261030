"""Command-line interface for Module E Automated Text-to-SQL Evaluation Gate.

Usage examples (run from repository root):
  # 1. Deterministic offline reproduction using recorded LLM Judge trace
  python -m module_e.src.cli --judge-mode replay

  # 2. Live OpenAI LLM-as-a-Judge evaluation (requires OPENAI_API_KEY)
  python -m module_e.src.cli --judge-mode openai --model gpt-4o

  # 3. Live Anthropic Claude LLM-as-a-Judge evaluation (requires ANTHROPIC_API_KEY)
  python -m module_e.src.cli --judge-mode anthropic --model claude-sonnet-4-20250514

  # 4. Rule Layer only baseline (demonstrates why LLM Judge is necessary)
  python -m module_e.src.cli --rule-only

  # 5. Export standalone prompts for isolated subagent or manual ChatGPT / Claude Web UI execution
  python -m module_e.src.cli --judge-mode prompt-export
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from module_e.src.gate import run_evaluation_gate

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_DIR = REPO_ROOT / "candidate_package" / "module_E"
DEFAULT_PROMPTS_DIR = REPO_ROOT / "module_e" / "prompts"
DEFAULT_TRACE_PATH = REPO_ROOT / "module_e" / "output" / "llm_judge_trace.json"
DEFAULT_OUTPUT_PATH = REPO_ROOT / "module_e" / "output" / "evaluation_results.json"
DEFAULT_EXPORT_DIR = REPO_ROOT / "module_e" / "output" / "manual_judge_prompts"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Module E: Dual-Layer Text-to-SQL Evaluation Gate (Rule Layer + LLM-as-a-Judge)"
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=DEFAULT_DATASET_DIR,
        help="Path to candidate_package/module_E directory (read-only).",
    )
    parser.add_argument(
        "--prompts-dir",
        type=Path,
        default=DEFAULT_PROMPTS_DIR,
        help="Path to versioned judge prompt templates.",
    )
    parser.add_argument(
        "--judge-mode",
        choices=("openai", "anthropic", "replay", "prompt-export"),
        default="replay",
        help="LLM Judge execution backend (default: replay).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="gpt-4o",
        help="Model name when --judge-mode openai or anthropic is used (default: gpt-4o).",
    )
    parser.add_argument(
        "--trace-path",
        type=Path,
        default=DEFAULT_TRACE_PATH,
        help="Path to read/write LLM judge trace JSON.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Path to write full structured evaluation results JSON.",
    )
    parser.add_argument(
        "--export-dir",
        type=Path,
        default=DEFAULT_EXPORT_DIR,
        help="Directory for standalone prompts in --judge-mode prompt-export.",
    )
    parser.add_argument(
        "--rule-only",
        action="store_true",
        help="Run deterministic Rule Layer only (skip LLM-as-a-Judge) for baseline comparison.",
    )
    return parser


def _print_summary_table(report: dict) -> None:
    meta = report["metadata"]
    summary = report["summary"]
    print("=" * 100)
    print(
        f"Module E Evaluation Gate | mode={meta['judge_mode']} | model={meta['judge_model']} "
        f"| rule_only={meta['rule_only']}"
    )
    print("-" * 100)
    print(f"{'AID':<5} {'QID':<5} {'R1':<5} {'R2':<5} {'R3':<5} {'LLM':<6} {'FINAL':<6} {'CAUGHT_BY':<22} REASON")
    print("-" * 100)
    for row in report["results"]:
        rl = row["rule_layer"]
        r1 = rl["r1_sql_safety"]["status"]
        r2 = rl["r2_sql_executable"]["status"]
        r3 = rl["r3_result_match"]["status"]
        llm = row["llm_judge"]["overall_verdict"] if row["llm_judge"] else "-"
        caught = ",".join(row["caught_by"]) if row["caught_by"] else "-"
        short_reason = row["combined_reason"]
        if len(short_reason) > 72:
            short_reason = short_reason[:69] + "..."
        print(
            f"{row['answer_id']:<5} {row['question_id']:<5} {r1:<5} {r2:<5} {r3:<5} "
            f"{llm:<6} {row['final_verdict']:<6} {caught:<22} {short_reason}"
        )
    print("-" * 100)
    print(
        f"TOTAL={summary['total_answers']} | PASS={summary['pass_count']} ({summary['pass_ids']}) "
        f"| FAIL={summary['fail_count']} ({summary['fail_ids']})"
    )
    print(
        f"Rule Layer Caught={summary['rule_layer_fail_count']} | "
        f"LLM Judge Caught={summary['llm_judge_fail_count']} "
        f"(LLM-Only Semantic/Faithfulness Caught={summary['llm_judge_only_fail_count']})"
    )
    print("=" * 100)


def main(argv: list[str] | None = None) -> int:
    # Ensure UTF-8 console output on Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = _build_parser().parse_args(argv)
    output_path = None if args.rule_only else args.output
    report = run_evaluation_gate(
        dataset_dir=args.dataset_dir,
        prompts_dir=args.prompts_dir,
        judge_mode=args.judge_mode,
        model=args.model,
        trace_path=args.trace_path,
        output_path=output_path,
        export_dir=args.export_dir,
        rule_only=args.rule_only,
    )
    _print_summary_table(report)
    if output_path is not None:
        print(f"\nSaved full evaluation report to: {output_path}")
    if not args.rule_only and args.judge_mode in {"openai", "anthropic"}:
        print(f"Saved reproducible LLM judge trace to: {args.trace_path}")
    elif not args.rule_only and args.judge_mode == "prompt-export":
        print(f"Exported standalone manual judge prompts to: {args.export_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
