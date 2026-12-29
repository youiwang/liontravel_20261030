"""LLM-as-a-Judge Layer (Layer 2) for the Text-to-SQL Evaluation Gate.

Supports four repeatable execution modes without requiring heavy SDK dependencies:
1. `openai`: Live API calls to OpenAI Chat Completions (or any OpenAI-compatible
   endpoint via OPENAI_BASE_URL) using Python stdlib `urllib.request`, with
   temperature=0, seed=42, and strict JSON output saved to a reproducible trace file.
2. `anthropic`: Live API calls to Anthropic Messages API (`ANTHROPIC_API_KEY`) using
   Python stdlib `urllib.request`, with temperature=0 and strict JSON output saved
   to a reproducible trace file.
3. `replay`: Deterministic offline replay from a versioned `llm_judge_trace.json`
   (produced by an earlier API run, isolated blind-judge subagent, or manual
   ChatGPT/Claude evaluation), enabling 100% reproducible verification without an API key.
4. `prompt-export`: Exports self-contained Markdown prompts per answer so reviewers
   can run the exact same prompt in an isolated subagent or ChatGPT / Claude Web UI
   and import responses back into `replay` mode.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from module_e.src.rule_layer import RuleLayerResult

VALID_ERROR_CATEGORIES = {
    "MISSING_CANCELLED_FILTER",
    "WRONG_METRIC_FORMULA",
    "SCD2_NATURAL_KEY_FANOUT",
    "SCD2_MISUSED_IS_CURRENT",
    "HALLUCINATED_COLUMN_OR_SQL_ERROR",
    "STATED_RESULT_MISMATCH",
    "UNFAITHFUL_EXPLANATION",
    "OTHER_SEMANTIC_ERROR",
}


@dataclass
class DimensionVerdict:
    status: str  # "PASS" | "FAIL"
    reason: str


@dataclass
class LLMJudgeVerdict:
    """Normalized, schema-validated judgment from Layer 2."""

    overall_verdict: str  # "PASS" | "FAIL"
    semantic_correctness: DimensionVerdict
    execution_fidelity: DimensionVerdict
    explanation_faithfulness: DimensionVerdict
    error_categories: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary_reason: str = ""
    judge_model: str = ""
    judge_mode: str = ""
    fail_closed_override: bool = False
    usage: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_verdict": self.overall_verdict,
            "dimensions": {
                "semantic_correctness": asdict(self.semantic_correctness),
                "execution_fidelity": asdict(self.execution_fidelity),
                "explanation_faithfulness": asdict(self.explanation_faithfulness),
            },
            "error_categories": self.error_categories,
            "warnings": self.warnings,
            "summary_reason": self.summary_reason,
            "judge_model": self.judge_model,
            "judge_mode": self.judge_mode,
            "fail_closed_override": self.fail_closed_override,
            "usage": self.usage,
        }


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def format_semantic_definitions(semantic_defs: dict[str, str]) -> str:
    return "\n".join(f"- **{k}**：{v}" for k, v in semantic_defs.items())


def render_user_prompt(
    template: str,
    warehouse_context: str,
    semantic_definitions: dict[str, str],
    answer_item: dict[str, Any],
    question_text: str,
    rule_result: RuleLayerResult,
) -> str:
    """Fill the versioned user prompt template with dynamic case context and rule evidence."""
    signals_json = json.dumps(
        rule_result.diagnostic_signals, ensure_ascii=False, indent=2
    )
    return template.format(
        warehouse_context=warehouse_context,
        semantic_definitions=format_semantic_definitions(semantic_definitions),
        answer_id=answer_item["answer_id"],
        question_id=answer_item["question_id"],
        question=question_text,
        sql=answer_item["sql"],
        stated_result=answer_item["stated_result"],
        explanation=answer_item["explanation"],
        r1_status=rule_result.r1_sql_safety.status,
        r1_detail=rule_result.r1_sql_safety.detail,
        r2_status=rule_result.r2_sql_executable.status,
        r2_detail=rule_result.r2_sql_executable.detail,
        actual_result=rule_result.actual_result_formatted,
        r3_status=rule_result.r3_result_match.status,
        r3_detail=rule_result.r3_result_match.detail,
        diagnostic_signals=f"```json\n{signals_json}\n```",
    )


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse strict JSON from an LLM response, stripping optional markdown fences."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return json.loads(cleaned)


def parse_and_validate_judge_json(
    raw_payload: dict[str, Any] | str,
    judge_model: str,
    judge_mode: str,
    usage: dict[str, Any] | None = None,
) -> LLMJudgeVerdict:
    """Validate LLM JSON payload and enforce Fail-Closed invariant."""
    data = _extract_json_object(raw_payload) if isinstance(raw_payload, str) else raw_payload
    if not isinstance(data, dict):
        raise ValueError("Judge response must be a JSON object.")

    dims = data.get("dimensions")
    if not isinstance(dims, dict):
        raise ValueError("Missing `dimensions` object in judge response.")

    def _parse_dim(name: str) -> DimensionVerdict:
        d = dims.get(name)
        if not isinstance(d, dict):
            raise ValueError(f"Missing dimension `{name}`.")
        status = str(d.get("status", "")).upper().strip()
        if status not in {"PASS", "FAIL"}:
            raise ValueError(f"Invalid status for `{name}`: {status!r}")
        reason = str(d.get("reason", "")).strip()
        return DimensionVerdict(status=status, reason=reason)

    sem = _parse_dim("semantic_correctness")
    exe = _parse_dim("execution_fidelity")
    exp = _parse_dim("explanation_faithfulness")

    raw_overall = str(data.get("overall_verdict", "")).upper().strip()
    if raw_overall not in {"PASS", "FAIL"}:
        raise ValueError(f"Invalid overall_verdict: {raw_overall!r}")

    # Enforce Fail-Closed consistency: ANY failing dimension forces overall FAIL
    any_dim_fail = "FAIL" in {sem.status, exe.status, exp.status}
    expected_overall = "FAIL" if any_dim_fail else "PASS"
    override = raw_overall != expected_overall
    final_overall = expected_overall

    raw_cats = data.get("error_categories", [])
    if not isinstance(raw_cats, list):
        raw_cats = []
    cats = [str(c).strip() for c in raw_cats if str(c).strip()]

    raw_warns = data.get("warnings", [])
    if not isinstance(raw_warns, list):
        raw_warns = []
    warns = [str(w).strip() for w in raw_warns if str(w).strip()]

    summary = str(data.get("summary_reason", "")).strip()
    if override:
        warns.append(
            f"[Gate Fail-Closed Override] 原始 overall_verdict={raw_overall} 與維度判定不一致，已強制修正為 {final_overall}。"
        )

    return LLMJudgeVerdict(
        overall_verdict=final_overall,
        semantic_correctness=sem,
        execution_fidelity=exe,
        explanation_faithfulness=exp,
        error_categories=cats,
        warnings=warns,
        summary_reason=summary,
        judge_model=judge_model,
        judge_mode=judge_mode,
        fail_closed_override=override,
        usage=usage or {},
    )


def call_openai_chat_json(
    system_prompt: str,
    user_prompt: str,
    model: str = "gpt-4o",
    api_key: str | None = None,
    base_url: str | None = None,
    temperature: float = 0.0,
    seed: int = 42,
    timeout_s: int = 60,
) -> tuple[str, dict[str, Any]]:
    """Call an OpenAI-compatible Chat Completions endpoint using Python stdlib only."""
    key = api_key or os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "OPENAI_API_KEY 未設定。請設定環境變數，或使用 `--judge-mode replay` 重現已存檔之評測紀錄，"
            "或使用 `--judge-mode prompt-export` 匯出 Prompt 手動執行。"
        )

    endpoint_base = (base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    url = f"{endpoint_base}/chat/completions"

    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
        "seed": seed,
    }
    # Some reasoning models disallow temperature=0; standard gpt-4o / gpt-4.1 accept it
    if not model.startswith(("o1", "o3", "o4")):
        payload["temperature"] = temperature

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenAI API HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"OpenAI API 連線失敗：{exc.reason}") from exc

    content = resp_data["choices"][0]["message"]["content"]
    usage = resp_data.get("usage", {})
    actual_model = resp_data.get("model", model)
    return content, {"resolved_model": actual_model, **usage}


def call_anthropic_messages_json(
    system_prompt: str,
    user_prompt: str,
    model: str = "claude-sonnet-4-20250514",
    api_key: str | None = None,
    base_url: str | None = None,
    temperature: float = 0.0,
    max_tokens: int = 1200,
    timeout_s: int = 60,
) -> tuple[str, dict[str, Any]]:
    """Call Anthropic Messages API using Python stdlib only."""
    key = api_key or os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY 未設定。請設定環境變數，或使用 `--judge-mode replay` 重現已存檔之評測紀錄，"
            "或使用 `--judge-mode prompt-export` 匯出 Prompt 手動執行。"
        )

    endpoint_base = (base_url or os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com/v1").rstrip("/")
    url = f"{endpoint_base}/messages"

    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "system": system_prompt,
        "messages": [
            {"role": "user", "content": user_prompt},
        ],
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Anthropic API HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Anthropic API 連線失敗：{exc.reason}") from exc

    blocks = resp_data.get("content", [])
    content = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    usage = resp_data.get("usage", {})
    actual_model = resp_data.get("model", model)
    return content, {"resolved_model": actual_model, **usage}


class LLMJudgeRunner:
    """Orchestrates Layer 2 LLM-as-a-Judge across openai / replay / prompt-export modes."""

    def __init__(
        self,
        system_prompt_path: Path,
        user_template_path: Path,
        mode: str = "replay",
        model: str = "gpt-4o",
        trace_path: Path | None = None,
        export_dir: Path | None = None,
    ) -> None:
        self.system_prompt = system_prompt_path.read_text(encoding="utf-8")
        self.user_template = user_template_path.read_text(encoding="utf-8")
        self.system_prompt_sha256 = sha256_text(self.system_prompt)
        self.user_template_sha256 = sha256_text(self.user_template)
        self.mode = mode
        self.model = model
        self.trace_path = trace_path
        self.export_dir = export_dir
        self._replay_entries: dict[str, dict[str, Any]] = {}
        self._recorded_entries: list[dict[str, Any]] = []

        if self.mode == "replay":
            if self.trace_path is None or not self.trace_path.exists():
                raise FileNotFoundError(
                    f"Replay mode requires existing trace file: {self.trace_path}"
                )
            trace_doc = json.loads(self.trace_path.read_text(encoding="utf-8"))
            self.replay_meta = trace_doc.get("metadata", {})
            for entry in trace_doc.get("entries", []):
                self._replay_entries[entry["answer_id"]] = entry

    def evaluate(
        self,
        warehouse_context: str,
        semantic_definitions: dict[str, str],
        answer_item: dict[str, Any],
        question_text: str,
        rule_result: RuleLayerResult,
    ) -> LLMJudgeVerdict:
        aid = answer_item["answer_id"]
        qid = answer_item["question_id"]
        user_prompt = render_user_prompt(
            template=self.user_template,
            warehouse_context=warehouse_context,
            semantic_definitions=semantic_definitions,
            answer_item=answer_item,
            question_text=question_text,
            rule_result=rule_result,
        )

        if self.mode == "openai":
            raw_content, usage = call_openai_chat_json(
                system_prompt=self.system_prompt,
                user_prompt=user_prompt,
                model=self.model,
            )
            resolved_model = str(usage.get("resolved_model", self.model))
            verdict = parse_and_validate_judge_json(
                raw_payload=raw_content,
                judge_model=resolved_model,
                judge_mode="openai",
                usage=usage,
            )
            self._recorded_entries.append(
                {
                    "answer_id": aid,
                    "question_id": qid,
                    "user_prompt_sha256": sha256_text(user_prompt),
                    "resolved_model": resolved_model,
                    "usage": usage,
                    "raw_response": _extract_json_object(raw_content),
                }
            )
            return verdict

        if self.mode == "anthropic":
            raw_content, usage = call_anthropic_messages_json(
                system_prompt=self.system_prompt,
                user_prompt=user_prompt,
                model=self.model,
            )
            resolved_model = str(usage.get("resolved_model", self.model))
            verdict = parse_and_validate_judge_json(
                raw_payload=raw_content,
                judge_model=resolved_model,
                judge_mode="anthropic",
                usage=usage,
            )
            self._recorded_entries.append(
                {
                    "answer_id": aid,
                    "question_id": qid,
                    "user_prompt_sha256": sha256_text(user_prompt),
                    "resolved_model": resolved_model,
                    "usage": usage,
                    "raw_response": _extract_json_object(raw_content),
                }
            )
            return verdict

        if self.mode == "replay":
            entry = self._replay_entries.get(aid)
            if entry is None:
                raise KeyError(f"Trace file does not contain entry for {aid}.")
            resolved_model = str(entry.get("resolved_model", self.replay_meta.get("model", "unknown")))
            return parse_and_validate_judge_json(
                raw_payload=entry["raw_response"],
                judge_model=resolved_model,
                judge_mode="replay",
                usage=entry.get("usage", {}),
            )

        if self.mode == "prompt-export":
            if self.export_dir is None:
                raise ValueError("export_dir is required for prompt-export mode.")
            self.export_dir.mkdir(parents=True, exist_ok=True)
            combined = (
                "<!-- SYSTEM PROMPT -->\n"
                + self.system_prompt
                + "\n\n---\n\n<!-- USER PROMPT -->\n"
                + user_prompt
            )
            (self.export_dir / f"{aid}_{qid}.md").write_text(combined, encoding="utf-8")
            self._recorded_entries.append(
                {
                    "answer_id": aid,
                    "question_id": qid,
                    "user_prompt_sha256": sha256_text(user_prompt),
                    "resolved_model": "MANUAL_PENDING",
                    "usage": {},
                    "raw_response": {
                        "overall_verdict": "PASS",
                        "dimensions": {
                            "semantic_correctness": {"status": "PASS", "reason": "<待人工/LLM 填寫>"},
                            "execution_fidelity": {"status": "PASS", "reason": "<待人工/LLM 填寫>"},
                            "explanation_faithfulness": {"status": "PASS", "reason": "<待人工/LLM 填寫>"},
                        },
                        "error_categories": [],
                        "warnings": [],
                        "summary_reason": "<待填寫>",
                    },
                }
            )
            return LLMJudgeVerdict(
                overall_verdict="PASS" if rule_result.passed else "FAIL",
                semantic_correctness=DimensionVerdict("PASS", "已匯出 Prompt 供手動評測。"),
                execution_fidelity=DimensionVerdict(
                    "PASS" if rule_result.passed else "FAIL",
                    "依規則層結果暫填。",
                ),
                explanation_faithfulness=DimensionVerdict("PASS", "已匯出 Prompt 供手動評測。"),
                summary_reason="Prompt 已匯出至 manual_judge_prompts/。",
                judge_model="prompt-export",
                judge_mode="prompt-export",
            )

        raise ValueError(f"Unsupported judge mode: {self.mode!r}")

    def save_trace(self, output_path: Path) -> None:
        """Persist recorded LLM judge trace for auditability and offline replay."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "metadata": {
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "mode": self.mode,
                "model": self.model,
                "temperature": 0.0,
                "seed": 42,
                "system_prompt_sha256": self.system_prompt_sha256,
                "user_template_sha256": self.user_template_sha256,
                "entry_count": len(self._recorded_entries),
            },
            "entries": self._recorded_entries,
        }
        output_path.write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
