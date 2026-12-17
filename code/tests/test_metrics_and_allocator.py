"""Verify deterministic metrics, allocator, and test feasibility on all 37 sample cases."""

import csv
import json

import config
from allocator import compute_allocations, compute_test_feasibility
from cutoff_resolver import resolve_case_evidence
from data_loader import DatasetRepository, load_requests_csv
from metrics_engine import compute_cohorts
from question_parser import parse_question_spec


def test_deterministic_engine_matches_all_37_sample_allocations():
    repo = DatasetRepository(config.DATASET_DIR)
    samples = load_requests_csv(config.SAMPLE_INPUT_CSV)
    with config.SAMPLE_OUTPUT_CSV.open("r", encoding="utf-8", newline="") as f:
        gold = {r["case_id"]: r for r in csv.DictReader(f)}

    mismatches = []
    for req in samples:
        bundle = resolve_case_evidence(repo, req)
        spec = parse_question_spec(req, bundle.ad_limits)
        cohorts = compute_cohorts(bundle, spec)
        allocs, unalloc = compute_allocations(bundle, cohorts, spec)

        pred_alloc_set = sorted(
            (a.ad_variant_id, a.scope.scope_id, float(a.allocation_usd)) for a in allocs
        )
        gold_allocs = json.loads(gold[req.case_id]["allocations_json"])
        gold_alloc_set = sorted(
            (a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
            for a in gold_allocs
        )
        gold_unalloc = float(gold[req.case_id]["unallocated_budget_usd"])

        if pred_alloc_set != gold_alloc_set or abs(float(unalloc) - gold_unalloc) > 1e-6:
            mismatches.append(
                f"{req.case_id}: pred={pred_alloc_set} (unalloc={unalloc}) vs gold={gold_alloc_set} (unalloc={gold_unalloc})"
            )

    assert not mismatches, "Allocation mismatches:\n" + "\n".join(mismatches)


def test_deterministic_decision_metrics_match_37_samples():
    repo = DatasetRepository(config.DATASET_DIR)
    samples = load_requests_csv(config.SAMPLE_INPUT_CSV)
    with config.SAMPLE_OUTPUT_CSV.open("r", encoding="utf-8", newline="") as f:
        gold = {r["case_id"]: r for r in csv.DictReader(f)}

    for req in samples:
        bundle = resolve_case_evidence(repo, req)
        spec = parse_question_spec(req, bundle.ad_limits)
        cohorts = compute_cohorts(bundle, spec)
        by_key = {(c.ad_variant_id, c.scope_id): c for c in cohorts}

        gold_metrics = json.loads(gold[req.case_id]["decision_metrics_json"])
        for gm in gold_metrics:
            key = (gm["ad_variant_id"], gm["scope"]["scope_id"])
            assert key in by_key, f"{req.case_id} missing cohort {key}"
            c = by_key[key]
            assert c.primary.status == gm["primary"]["status"], f"{req.case_id} {key} primary status"
            if gm["primary"]["value"] is None:
                assert c.primary.value is None
            else:
                assert abs(float(c.primary.value) - float(gm["primary"]["value"])) <= 0.02, (
                    f"{req.case_id} {key} primary val {c.primary.value} vs {gm['primary']['value']}"
                )
            assert c.secondary.status == gm["secondary"]["status"], f"{req.case_id} {key} sec status"
            assert c.secondary.meets_limit == gm["secondary"]["meets_limit"], f"{req.case_id} {key} meets_limit"
            if gm["secondary"]["value"] is not None:
                assert abs(float(c.secondary.value) - float(gm["secondary"]["value"])) <= 0.02


def test_case_636_637_test_feasibility():
    repo = DatasetRepository(config.DATASET_DIR)
    samples = {r.case_id: r for r in load_requests_csv(config.SAMPLE_INPUT_CSV)}
    for cid, expected_fit in [("case_636", True), ("case_637", False)]:
        req = samples[cid]
        bundle = resolve_case_evidence(repo, req)
        spec = parse_question_spec(req, bundle.ad_limits)
        cohorts = compute_cohorts(bundle, spec)
        _, unalloc = compute_allocations(bundle, cohorts, spec)
        feas = compute_test_feasibility(bundle, spec, unalloc)
        assert feas["estimated_cost_usd"] == 50
        assert feas["fits_budget"] is expected_fit
