"""Read-only dataset loader indexing all 8 SQLite DBs, briefs, and request CSVs in memory."""

from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

import config
from schemas import (
    ABTestRow,
    AdLimitRecord,
    AdRecord,
    DeliveryRecord,
    MarketingRequest,
    OutcomeReportRecord,
    ScopeRecord,
    SecondaryReportRecord,
    VideoSegmentRecord,
)

T = TypeVar("T", bound=BaseModel)


def _read_sqlite_table(db_path: Path, table_name: str, model_cls: type[T]) -> list[T]:
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(f'SELECT * FROM "{table_name}"').fetchall()
        return [model_cls.model_validate(dict(r)) for r in rows]
    finally:
        conn.close()


def _parse_float(val: str) -> float | None:
    s = (val or "").strip()
    return float(s) if s != "" else None


def load_requests_csv(csv_path: Path) -> list[MarketingRequest]:
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        out: list[MarketingRequest] = []
        for r in reader:
            out.append(
                MarketingRequest(
                    case_id=r["case_id"].strip(),
                    campaign_id=r["campaign_id"].strip(),
                    question=r["question"],
                    as_of=r["as_of"].strip(),
                    decision_deadline=r["decision_deadline"].strip(),
                    budget_usd=float(r["budget_usd"]),
                    objective=r["objective"].strip(),  # type: ignore[arg-type]
                    success_event=r["success_event"].strip(),
                    outcome_value_usd=_parse_float(r.get("outcome_value_usd", "")),
                    incentive_cost_usd=_parse_float(r.get("incentive_cost_usd", "")),
                    secondary_metric=r["secondary_metric"].strip(),
                    secondary_operator=r["secondary_operator"].strip(),  # type: ignore[arg-type]
                    secondary_limit_pct=float(r["secondary_limit_pct"]),
                )
            )
        return out


def load_campaign_briefs(briefs_dir: Path) -> dict[str, str]:
    briefs: dict[str, str] = {}
    for md_path in sorted(briefs_dir.glob("*.md")):
        text = md_path.read_text(encoding="utf-8")
        m = re.search(r"`(campaign_\d+)`", text)
        if m:
            briefs[m.group(1)] = text
    return briefs


class DatasetRepository:
    """In-memory read-only index over the immutable dataset directory."""

    def __init__(self, dataset_dir: Path = config.DATASET_DIR) -> None:
        self.dataset_dir = dataset_dir
        self.briefs_by_campaign = load_campaign_briefs(dataset_dir / "campaign_briefs")

        self.scopes = _read_sqlite_table(dataset_dir / "case_scopes.sqlite", "case_scopes", ScopeRecord)
        self.ads = _read_sqlite_table(dataset_dir / "ads.sqlite", "ads", AdRecord)
        self.ad_limits = _read_sqlite_table(dataset_dir / "ad_limits.sqlite", "ad_limits", AdLimitRecord)
        self.deliveries = _read_sqlite_table(dataset_dir / "delivery_report.sqlite", "delivery_report", DeliveryRecord)
        self.outcome_reports = _read_sqlite_table(
            dataset_dir / "outcome_reports.sqlite", "outcome_reports", OutcomeReportRecord
        )
        self.secondary_reports = _read_sqlite_table(
            dataset_dir / "secondary_reports.sqlite", "secondary_reports", SecondaryReportRecord
        )
        self.ab_tests = _read_sqlite_table(dataset_dir / "ab_tests.sqlite", "ab_tests", ABTestRow)
        self.video_segments = _read_sqlite_table(
            dataset_dir / "video_segment_metrics.sqlite", "video_segment_metrics", VideoSegmentRecord
        )

        # Build fast lookup indexes
        self.scope_by_id: dict[str, ScopeRecord] = {s.scope_id: s for s in self.scopes}
        self.scopes_by_case_id: dict[str, list[ScopeRecord]] = {}
        self.peer_scopes_all: list[ScopeRecord] = []
        for s in self.scopes:
            if s.case_id is None:
                self.peer_scopes_all.append(s)
            else:
                self.scopes_by_case_id.setdefault(s.case_id, []).append(s)

        self.ad_by_id: dict[str, AdRecord] = {a.ad_id: a for a in self.ads}
        self.ads_by_campaign_id: dict[str, list[AdRecord]] = {}
        for a in self.ads:
            self.ads_by_campaign_id.setdefault(a.campaign_id, []).append(a)

        self.delivery_by_id: dict[str, DeliveryRecord] = {d.delivery_id: d for d in self.deliveries}
        self.deliveries_by_scope_id: dict[str, list[DeliveryRecord]] = {}
        self.deliveries_by_ad_id: dict[str, list[DeliveryRecord]] = {}
        for d in self.deliveries:
            self.deliveries_by_scope_id.setdefault(d.scope_id, []).append(d)
            self.deliveries_by_ad_id.setdefault(d.ad_id, []).append(d)

        self.ad_limits_by_scope_id: dict[str, list[AdLimitRecord]] = {}
        self.ad_limit_by_id: dict[str, AdLimitRecord] = {}
        for al in self.ad_limits:
            self.ad_limit_by_id[al.limit_id] = al
            self.ad_limits_by_scope_id.setdefault(al.scope_id, []).append(al)

        self.outcomes_by_delivery_id: dict[str, list[OutcomeReportRecord]] = {}
        self.outcome_by_id: dict[str, OutcomeReportRecord] = {}
        for o in self.outcome_reports:
            self.outcome_by_id[o.report_id] = o
            self.outcomes_by_delivery_id.setdefault(o.delivery_id, []).append(o)

        self.secondaries_by_delivery_id: dict[str, list[SecondaryReportRecord]] = {}
        self.secondary_by_id: dict[str, SecondaryReportRecord] = {}
        for sr in self.secondary_reports:
            self.secondary_by_id[sr.report_id] = sr
            self.secondaries_by_delivery_id.setdefault(sr.delivery_id, []).append(sr)

        self.ab_rows_by_delivery_id: dict[str, list[ABTestRow]] = {}
        self.ab_rows_by_comparison_id: dict[str, list[ABTestRow]] = {}
        for ab in self.ab_tests:
            self.ab_rows_by_delivery_id.setdefault(ab.delivery_id, []).append(ab)
            self.ab_rows_by_comparison_id.setdefault(ab.comparison_id, []).append(ab)

        self.segments_by_delivery_id: dict[str, list[VideoSegmentRecord]] = {}
        self.segment_by_id: dict[str, VideoSegmentRecord] = {}
        for vs in self.video_segments:
            self.segment_by_id[vs.segment_report_id] = vs
            self.segments_by_delivery_id.setdefault(vs.delivery_id, []).append(vs)
