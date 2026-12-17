"""Tests for strict as_of cutoff filtering, replacement snapshots, and ad_limits resolution."""

import config
from cutoff_resolver import resolve_case_evidence
from data_loader import DatasetRepository, load_requests_csv


def test_future_records_excluded_across_scored_cases():
    repo = DatasetRepository(config.DATASET_DIR)
    reqs = load_requests_csv(config.DEFAULT_INPUT_CSV)
    total_future = 0
    for req in reqs:
        bundle = resolve_case_evidence(repo, req)
        assert bundle.valid_source_ids.isdisjoint(bundle.future_excluded_source_ids)
        total_future += len(bundle.future_excluded_source_ids)
        for omap in bundle.outcome_reports.values():
            for o in omap.values():
                assert o.reported_on <= req.as_of
        for smap in bundle.secondary_reports.values():
            for s in smap.values():
                assert s.reported_on <= req.as_of
        for al in bundle.ad_limits.values():
            assert al.reported_on <= req.as_of
            assert al.effective_on <= req.as_of
    assert total_future > 0


def test_case_164_operational_export_does_not_overwrite_signed_reconciliation():
    repo = DatasetRepository(config.DATASET_DIR)
    reqs = {r.case_id: r for r in load_requests_csv(config.DEFAULT_INPUT_CSV)}
    bundle = resolve_case_evidence(repo, reqs["case_164"])
    rec = bundle.outcome_reports["delivery_923"]["confirmed_eligible_kit_request"]
    assert rec.report_id == "outcome-report_1879"
    assert rec.count == 23


def test_case_59_cutoff_excludes_future_replacement_and_future_limit():
    repo = DatasetRepository(config.DATASET_DIR)
    reqs = {r.case_id: r for r in load_requests_csv(config.DEFAULT_INPUT_CSV)}
    bundle = resolve_case_evidence(repo, reqs["case_59"])
    rec = bundle.outcome_reports["delivery_831"]["fulfilled_paid_featured_tiramisu_drink_order"]
    assert rec.report_id == "outcome-report_1666"
    assert rec.count == 220
    assert "outcome-report_1669" in bundle.future_excluded_source_ids
    assert "ad-limit_738" in bundle.future_excluded_source_ids
