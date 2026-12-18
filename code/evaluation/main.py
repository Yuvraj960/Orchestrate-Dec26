"""Evaluator CLI entry point generating evaluation/evaluation.md and evaluation/usage_report.md."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

import config  # noqa: E402
from agent import _load_media_index  # noqa: E402
from data_loader import DatasetRepository, load_requests_csv  # noqa: E402
from evaluation.checks import CaseAuditResult, run_deterministic_checks  # noqa: E402
from evaluation.judge import run_semantic_judge  # noqa: E402
from evaluation.report_writer import write_evaluation_md, write_usage_report_md  # noqa: E402
from schemas import CaseOutputRecord  # noqa: E402


def load_output_csv(csv_path: Path) -> dict[str, CaseOutputRecord]:
    out: dict[str, CaseOutputRecord] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            out[row["case_id"]] = CaseOutputRecord(
                case_id=row["case_id"],
                allocations_json=json.loads(row["allocations_json"]),
                unallocated_budget_usd=float(row["unallocated_budget_usd"]),
                decision_metrics_json=json.loads(row["decision_metrics_json"]),
                creative_recommendations_json=json.loads(row["creative_recommendations_json"]),
                comparisons_json=json.loads(row["comparisons_json"]),
                evidence_refs_json=json.loads(row["evidence_refs_json"]),
                rationale=row["rationale"],
            )
    return out


def evaluate_dataset(
    input_csv: Path,
    output_csv: Path,
    eval_md_path: Path,
    usage_md_path: Path | None = None,
    use_semantic_judge: bool = True,
) -> list[CaseAuditResult]:
    repo = DatasetRepository(config.DATASET_DIR)
    reqs = load_requests_csv(input_csv)
    preds = load_output_csv(output_csv)
    media_index = _load_media_index()

    results: list[CaseAuditResult] = []
    for idx, req in enumerate(reqs, 1):
        pred = preds.get(req.case_id)
        if pred is None:
            results.append(
                CaseAuditResult(
                    case_id=req.case_id,
                    evidence_ok=False,
                    reasoning_ok=False,
                    decision_ok=False,
                    decision_notes=[f"Missing row in {output_csv.name}"],
                )
            )
            continue

        trace_path = config.CASES_TRACE_DIR / f"{req.case_id}.json"
        trace_data = json.loads(trace_path.read_text(encoding="utf-8")) if trace_path.exists() else None
        audit = run_deterministic_checks(repo, req, pred, trace_data=trace_data)

        if use_semantic_judge and audit.verdict != "FAIL":
            s_verdict, s_issues = run_semantic_judge(repo, req, pred, media_index)
            audit.semantic_verdict = s_verdict
            audit.semantic_issues = s_issues

        results.append(audit)
        if idx % 50 == 0 or idx == len(reqs):
            print(f"Evaluated {idx}/{len(reqs)} cases", flush=True)

    write_evaluation_md(results, eval_md_path, dataset_label=input_csv.name)
    if usage_md_path is not None:
        write_usage_report_md(
            config.USAGE_LEDGER_PATH,
            usage_md_path,
            num_requests=len(reqs),
            include_eval_calls=False,
        )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Run full-run evaluator and usage reporter.")
    parser.add_argument("--input", type=Path, default=config.DEFAULT_INPUT_CSV)
    parser.add_argument("--output", type=Path, default=config.DEFAULT_OUTPUT_CSV)
    parser.add_argument("--eval-md", type=Path, default=config.EVALUATION_MD_PATH)
    parser.add_argument("--usage-md", type=Path, default=config.USAGE_REPORT_MD_PATH)
    parser.add_argument("--no-judge", action="store_true", help="Run deterministic checks only")
    args = parser.parse_args()

    results = evaluate_dataset(
        args.input,
        args.output,
        args.eval_md,
        args.usage_md,
        use_semantic_judge=not args.no_judge,
    )
    n_pass = sum(1 for r in results if r.verdict == "PASS")
    n_warn = sum(1 for r in results if r.verdict == "WARN")
    n_fail = sum(1 for r in results if r.verdict == "FAIL")
    print(f"Evaluation complete: PASS={n_pass}, WARN={n_warn}, FAIL={n_fail} -> {args.eval_md}")


if __name__ == "__main__":
    main()
