"""Markdown report writers for evaluation/evaluation.md and evaluation/usage_report.md."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from evaluation.checks import CaseAuditResult


def write_evaluation_md(results: list[CaseAuditResult], out_path: Path, dataset_label: str = "marketing_requests.csv") -> None:
    total = len(results)
    n_pass = sum(1 for r in results if r.verdict == "PASS")
    n_warn = sum(1 for r in results if r.verdict == "WARN")
    n_fail = sum(1 for r in results if r.verdict == "FAIL")
    ev_pass = sum(1 for r in results if r.evidence_ok)
    re_pass = sum(1 for r in results if r.reasoning_ok)
    de_pass = sum(1 for r in results if r.decision_ok)

    lines = [
        "# Evaluation Report — HackerRank Orchestrate · December 2026",
        "",
        f"- **Dataset Evaluated:** `{dataset_label}` ({total} cases)",
        f"- **Overall Verdicts:** `PASS`: **{n_pass}** | `WARN`: **{n_warn}** | `FAIL`: **{n_fail}**",
        f"- **Pillar Pass Rates:** Evidence **{ev_pass}/{total}** | Reasoning **{re_pass}/{total}** | Decision **{de_pass}/{total}**",
        "",
        "## Per-Case Verdicts",
        "",
        "| `case_id` | Verdict | Evidence | Reasoning | Decision | Reason / Notes |",
        "| --- | --- | --- | --- | --- | --- |",
    ]

    for r in results:
        ev = "PASS" if r.evidence_ok else "FAIL"
        re_s = "PASS" if r.reasoning_ok else "FAIL"
        de = "PASS" if r.decision_ok else "FAIL"
        notes = r.evidence_notes + r.reasoning_notes + r.decision_notes + r.semantic_issues
        reason_str = "; ".join(notes) if notes else "All Evidence, Reasoning, and Decision checks passed."
        reason_str = reason_str.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{r.case_id}` | **{r.verdict}** | {ev} | {re_s} | {de} | {reason_str} |")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def write_usage_report_md(
    ledger_path: Path,
    out_path: Path,
    num_requests: int = 500,
    include_eval_calls: bool = True,
) -> None:
    rows = []
    if ledger_path.exists():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))

    if not include_eval_calls:
        rows = [r for r in rows if not str(r.get("stage", "")).startswith("eval_")]

    by_model: dict[tuple[str, str], dict[str, float | int]] = defaultdict(
        lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "cached_calls": 0}
    )

    for r in rows:
        key = (str(r.get("provider", "ollama")), str(r.get("model", "unknown")))
        st = by_model[key]
        st["calls"] += 1
        st["input_tokens"] += int(r.get("input_tokens", 0))
        st["output_tokens"] += int(r.get("output_tokens", 0))
        st["cost_usd"] += float(r.get("estimated_cost_usd", 0.0))
        if r.get("cached"):
            st["cached_calls"] += 1

    tot_calls = sum(int(v["calls"]) for v in by_model.values())
    tot_in = sum(int(v["input_tokens"]) for v in by_model.values())
    tot_out = sum(int(v["output_tokens"]) for v in by_model.values())
    tot_tok = tot_in + tot_out
    tot_cost = sum(float(v["cost_usd"]) for v in by_model.values())

    denom = max(1, num_requests)
    avg_tok = tot_tok / denom
    avg_cost = tot_cost / denom

    lines = [
        "# Token Usage and Cost Report",
        "",
        f"- **Scored Requests in Run:** {num_requests}",
        f"- **Total Model Calls Logged:** {tot_calls}",
        f"- **Total Input Tokens:** {tot_in:,}",
        f"- **Total Output Tokens:** {tot_out:,}",
        f"- **Total Tokens:** {tot_tok:,}",
        f"- **Average Tokens per Request:** {avg_tok:,.2f}",
        f"- **Estimated Total Cost (USD):** ${tot_cost:.4f} (local Ollama & faster-whisper inference)",
        f"- **Estimated Cost per Request (USD):** ${avg_cost:.6f}",
        "",
        "## Per-Model Breakdown",
        "",
        "| Provider | Model | Model Calls | Cached Hits | Input Tokens | Output Tokens | Total Tokens | Estimated Cost (USD) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    for (prov, mod), st in sorted(by_model.items()):
        m_tot = int(st["input_tokens"]) + int(st["output_tokens"])
        lines.append(
            f"| `{prov}` | `{mod}` | {int(st['calls']):,} | {int(st['cached_calls']):,} | "
            f"{int(st['input_tokens']):,} | {int(st['output_tokens']):,} | {m_tot:,} | ${float(st['cost_usd']):.4f} |"
        )

    lines.append(
        f"| **TOTAL** | **All Models** | **{tot_calls:,}** | — | **{tot_in:,}** | **{tot_out:,}** | "
        f"**{tot_tok:,}** | **${tot_cost:.4f}** |"
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
