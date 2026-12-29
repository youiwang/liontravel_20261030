"""Export Antigravity conversation transcripts into readable Markdown + audited raw JSONL.

Usage (from repository root):
  # Refresh directly from local Antigravity brain directory (requires read access to ~/.gemini/antigravity/brain):
  python ai_collaboration_logs/export_transcripts.py --source-brain

  # Or render from already-copied raw/ & full-dir (runs cleanly inside sandbox):
  python ai_collaboration_logs/export_transcripts.py --full-dir <path_to_full_jsonl_dir>
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
LOGS_DIR = REPO_ROOT / "ai_collaboration_logs"
RAW_DIR = LOGS_DIR / "raw"
DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"

SESSIONS: list[dict[str, str]] = [
    {
        "slug": "01_part_a",
        "stage": "Part A｜旅遊訂單資料倉建置",
        "title": "Liontravel Data Engineer TakeHome PartA",
        "id": "6f7569bc-6bd1-4660-ad1c-91b066d9e470",
    },
    {
        "slug": "02_part_a_gold_amount",
        "stage": "Part A 延伸追問｜Gold 層金額定義確認",
        "title": "Explain Gold layer fact_order amount definition",
        "id": "51bf2482-4510-4b76-9893-0b51b8af0468",
    },
    {
        "slug": "03_part_b",
        "stage": "Part B｜AI 產出程式碼審查與驗證測試",
        "title": "Liontravel Data Engineer TakeHome PartB",
        "id": "3f2f0d49-c326-4196-883d-2615db8ba406",
    },
    {
        "slug": "04_part_c",
        "stage": "Part C｜Microsoft Fabric 平台架構設計",
        "title": "Liontravel Data Engineer TakeHome PartC",
        "id": "32600176-49b0-4f9c-8fc9-074dc1cc9e35",
    },
    {
        "slug": "05_module_e",
        "stage": "進階模組 E｜AI 問數評分守門與專案彙整",
        "title": "Liontravel Data Engineer TakeHome ModuleE",
        "id": "b855d910-98f0-4b9c-976e-826d53c9f13a",
    },
    {
        "slug": "05a_module_e_judge_A01_A06",
        "stage": "進階模組 E｜隔離盲審 Subagent（A01–A06）",
        "title": "Blind QA Judge A01-A06",
        "id": "b674cce5-1b1d-4a7d-8ff6-ec9b07afbc86",
    },
    {
        "slug": "05b_module_e_judge_A07_A12",
        "stage": "進階模組 E｜隔離盲審 Subagent（A07–A12）",
        "title": "Blind QA Judge A07-A12",
        "id": "35902675-80bc-4270-ba28-656b6a4089fa",
    },
]

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI Key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("Anthropic Key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("GitHub Token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Bearer Token", re.compile(r"Bearer\s+[A-Za-z0-9._-]{25,}")),
]


def scan_and_redact(text: str) -> tuple[str, list[str]]:
    """Scan text for potential credentials and redact any match."""
    hits: list[str] = []
    redacted = text
    for label, pattern in SECRET_PATTERNS:
        matches = pattern.findall(redacted)
        if matches:
            hits.append(f"{label} ({len(matches)})")
            redacted = pattern.sub(f"<REDACTED_{label.upper().replace(' ', '_')}>", redacted)
    return redacted, hits


def _extract_user_request(raw_content: str) -> str:
    match = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw_content, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    return raw_content.strip()


def _summarize_tool_call(tc: dict[str, Any]) -> str:
    name = tc.get("name", "unknown")
    args = tc.get("args", {})
    if not isinstance(args, dict):
        return f"`{name}`"

    def _clean(val: Any, limit: int = 80) -> str:
        s = str(val).strip()
        if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
            s = s[1:-1]
        s = s.replace("\n", " ").strip()
        return s[:limit] + ("..." if len(s) > limit else "")

    if name in {"read_file", "write_file", "edit_file"} and "Path" in args:
        p = _clean(args["Path"], 120)
        return f"`{name}`({Path(p).name})"
    if name == "run_command":
        summary = _clean(args.get("toolSummary") or args.get("CommandLine", ""), 80)
        return f"`run_command`({summary})"
    if name == "invoke_subagent":
        role = _clean(args.get("Role", ""), 60)
        return f"`invoke_subagent`({role})"
    if name == "ask_question":
        return "`ask_question`"
    if name in {"update_focus", "update_steps"}:
        return ""  # Omit low-level UI status updates for readability
    return f"`{name}`"


def render_markdown(session: dict[str, str], jsonl_path: Path) -> tuple[str, dict[str, Any]]:
    """Convert a transcript JSONL file into a clean, human-readable Markdown log."""
    records = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_step = {r.get("step_index"): r for r in records}

    models: set[str] = set()
    timestamps: list[str] = []
    user_prompts: list[str] = []
    tool_count = 0
    assistant_turns = 0

    body_parts: list[str] = []
    pending_tools: list[str] = []
    turn_num = 0

    for rec in records:
        ts = rec.get("created_at")
        if ts:
            timestamps.append(ts)
        rtype = rec.get("type")

        if rtype == "USER_INPUT":
            if pending_tools:
                body_parts.append(f"> **Tool activity**: {', '.join(pending_tools)}\n")
                pending_tools.clear()
            turn_num += 1
            prompt = _extract_user_request(rec.get("content", ""))
            user_prompts.append(prompt)
            body_parts.append(f"## Turn {turn_num} — User ({ts or ''})\n\n{prompt}\n")

        elif rtype == "SYSTEM_MESSAGE" and rec.get("step_index") == 0:
            # Subagent initial assignment arrives as step 0 SYSTEM_MESSAGE
            content = (rec.get("content") or "").strip()
            if content:
                turn_num += 1
                user_prompts.append(content)
                body_parts.append(f"## Subagent Task Prompt ({ts or ''})\n\n{content}\n")

        elif rtype == "PLANNER_RESPONSE":
            if rec.get("model"):
                models.add(rec["model"])
            tcs = rec.get("tool_calls") or []
            for tc in tcs:
                tool_count += 1
                if tc.get("name") == "ask_question":
                    # Render interactive Q&A explicitly
                    if pending_tools:
                        body_parts.append(f"> **Tool activity**: {', '.join(pending_tools)}\n")
                        pending_tools.clear()
                    q_raw = tc.get("args", {}).get("questions", "")
                    q_text = q_raw
                    try:
                        q_parsed = json.loads(q_raw)
                        if isinstance(q_parsed, str):
                            q_parsed = json.loads(q_parsed)
                        if isinstance(q_parsed, list):
                            q_lines = []
                            for qi, qobj in enumerate(q_parsed, 1):
                                q_lines.append(f"**Q{qi}**: {qobj.get('question', '')}")
                                for opt in qobj.get("options", []):
                                    q_lines.append(f"  - {opt}")
                            q_text = "\n".join(q_lines)
                    except Exception:
                        pass
                    ans_rec = by_step.get(rec.get("step_index", -1) + 1, {})
                    ans_content = ans_rec.get("content", "")
                    ans_lines = [
                        ln for ln in ans_content.splitlines()
                        if not ln.startswith(("Created At:", "Completed At:", "Duration:"))
                    ]
                    ans_clean = "\n".join(ans_lines).strip()
                    body_parts.append(
                        f"### Interactive Clarification (`ask_question`)\n\n"
                        f"{q_text}\n\n"
                        f"**User Selection**:\n> {ans_clean.replace(chr(10), chr(10) + '> ')}\n"
                    )
                elif tc.get("name") == "send_message":
                    if pending_tools:
                        body_parts.append(f"> **Tool activity**: {', '.join(pending_tools)}\n")
                        pending_tools.clear()
                    msg_raw = tc.get("args", {}).get("Message", "")
                    try:
                        msg_parsed = json.loads(msg_raw)
                        if isinstance(msg_parsed, str):
                            msg_raw = msg_parsed
                    except Exception:
                        pass
                    assistant_turns += 1
                    body_parts.append(
                        f"### Subagent Result Sent to Caller (`send_message`, {ts or ''})\n\n{msg_raw}\n"
                    )
                else:
                    s = _summarize_tool_call(tc)
                    if s:
                        pending_tools.append(s)

            content = (rec.get("content") or "").strip()
            if content:
                if pending_tools:
                    # Deduplicate noisy repeated entries while preserving order
                    compact_tools = pending_tools if len(pending_tools) <= 18 else (
                        pending_tools[:12] + [f"... (+{len(pending_tools) - 15} more)"] + pending_tools[-3:]
                    )
                    body_parts.append(f"> **Tool activity**: {', '.join(compact_tools)}\n")
                    pending_tools.clear()
                assistant_turns += 1
                body_parts.append(f"### Assistant ({ts or ''})\n\n{content}\n")

        elif rtype == "GENERIC":
            # Surface explicit user permission denials & steering instructions
            content = rec.get("content", "")
            if "user denied permission" in content or "The following instruction was provided by the user" in content:
                if pending_tools:
                    body_parts.append(f"> **Tool activity**: {', '.join(pending_tools)}\n")
                    pending_tools.clear()
                clean_lines = [
                    ln for ln in content.splitlines()
                    if not ln.startswith(("Created At:", "Completed At:", "Duration:"))
                ]
                body_parts.append(
                    f"### User Intervention / Permission Steering ({ts or ''})\n\n"
                    f"```text\n{chr(10).join(clean_lines).strip()}\n```\n"
                )

    if pending_tools:
        body_parts.append(f"> **Tool activity**: {', '.join(pending_tools)}\n")

    start_ts = timestamps[0] if timestamps else "N/A"
    end_ts = timestamps[-1] if timestamps else "N/A"
    header = "\n".join(
        [
            f"# {session['stage']} — 完整 AI 協作紀錄",
            "",
            f"- **Conversation Title**: `{session['title']}`",
            f"- **Conversation ID**: `{session['id']}`",
            f"- **時間範圍 (UTC)**: `{start_ts}` ~ `{end_ts}`",
            f"- **模型**: {', '.join(f'`{m}`' for m in sorted(models)) or 'N/A'}",
            f"- **互動統計**: User 訊息 `{len(user_prompts)}` 則 · Assistant 回覆 `{assistant_turns}` 則 · Tool 呼叫 `{tool_count}` 次",
            f"- **原始 Session Log**: [`raw/{session['slug']}.jsonl`](raw/{session['slug']}.jsonl)",
            "",
            "---",
            "",
        ]
    )
    md_text = header + "\n".join(body_parts)
    stats = {
        "slug": session["slug"],
        "user_turns": len(user_prompts),
        "assistant_turns": assistant_turns,
        "tool_calls": tool_count,
        "user_prompts": user_prompts,
    }
    return md_text, stats


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Export Antigravity conversation logs cleanly.")
    parser.add_argument("--source-brain", action="store_true", help="Copy directly from ~/.gemini/antigravity/brain")
    parser.add_argument("--brain-dir", type=Path, default=DEFAULT_BRAIN_DIR)
    parser.add_argument("--full-dir", type=Path, default=None, help="Directory containing <slug>.full.jsonl files")
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    all_stats: list[dict[str, Any]] = []
    secret_findings: list[str] = []

    for sess in SESSIONS:
        slug = sess["slug"]
        raw_dest = RAW_DIR / f"{slug}.jsonl"

        if args.source_brain:
            src_logs = args.brain_dir / sess["id"] / ".system_generated" / "logs"
            shutil.copy2(src_logs / "transcript.jsonl", raw_dest)
            render_src = (
                src_logs / "transcript_full.jsonl"
                if (src_logs / "transcript_full.jsonl").exists()
                else raw_dest
            )
        else:
            if not raw_dest.exists():
                raise FileNotFoundError(f"Missing copied raw transcript: {raw_dest}")
            candidate_full = (args.full_dir / f"{slug}.full.jsonl") if args.full_dir else None
            render_src = candidate_full if (candidate_full and candidate_full.exists()) else raw_dest

        # Secret scan & redact raw JSONL in place
        raw_text = raw_dest.read_text(encoding="utf-8")
        clean_raw, raw_hits = scan_and_redact(raw_text)
        if raw_hits:
            raw_dest.write_text(clean_raw, encoding="utf-8")
            secret_findings.append(f"raw/{slug}.jsonl: {', '.join(raw_hits)}")

        # Render readable Markdown + secret scan
        md_text, stats = render_markdown(sess, render_src)
        clean_md, md_hits = scan_and_redact(md_text)
        if md_hits:
            secret_findings.append(f"{slug}.md: {', '.join(md_hits)}")

        md_dest = LOGS_DIR / f"{slug}.md"
        md_dest.write_text(clean_md, encoding="utf-8")
        all_stats.append(stats)
        print(
            f"[OK] {slug}: user_turns={stats['user_turns']}, "
            f"assistant_turns={stats['assistant_turns']}, tool_calls={stats['tool_calls']}, "
            f"raw={raw_dest.stat().st_size // 1024}KB, md={md_dest.stat().st_size // 1024}KB"
        )

    if secret_findings:
        print("SECRET REDACTIONS APPLIED:", secret_findings)
    else:
        print("SECRET SCAN: 0 sensitive tokens detected across all raw JSONL and Markdown files.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
