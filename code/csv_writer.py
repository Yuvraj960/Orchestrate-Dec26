"""UTF-8 LF CSV serializer and output contract validator."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from schemas import CaseOutputRecord

OUTPUT_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


def _compact_json(obj: object) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def write_output_csv(records: list[CaseOutputRecord], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(OUTPUT_COLUMNS)
        for rec in records:
            unalloc = rec.unallocated_budget_usd
            if isinstance(unalloc, float) and abs(unalloc - round(unalloc)) < 1e-6:
                unalloc = int(round(unalloc))
            writer.writerow(
                [
                    rec.case_id,
                    _compact_json([a.model_dump() for a in rec.allocations_json]),
                    unalloc,
                    _compact_json([d.model_dump() for d in rec.decision_metrics_json]),
                    _compact_json([c.model_dump(exclude_none=False) for c in rec.creative_recommendations_json]),
                    _compact_json(rec.comparisons_json),
                    _compact_json([e.model_dump() for e in rec.evidence_refs_json]),
                    rec.rationale.replace("\r\n", " ").replace("\n", " ").strip(),
                ]
            )
