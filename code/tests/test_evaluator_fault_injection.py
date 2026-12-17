"""Fault-injection tests ensuring the evaluator passes all 37 gold samples and catches injected bugs."""

import copy

import config
from data_loader import DatasetRepository, load_requests_csv
from evaluation.checks import run_deterministic_checks
from evaluation.main import load_output_csv
from schemas import AllocationItem, EvidenceRefItem, ScopeRef


def test_evaluator_passes_all_37_sample_gold_rows():
    repo = DatasetRepository(config.DATASET_DIR)
    samples = load_requests_csv(config.SAMPLE_INPUT_CSV)
    gold = load_output_csv(config.SAMPLE_OUTPUT_CSV)

    failures = []
    for req in samples:
        res = run_deterministic_checks(repo, req, gold[req.case_id])
        if res.verdict != "PASS":
            failures.append(
                f"{req.case_id}: ev={res.evidence_notes}, re={res.reasoning_notes}, de={res.decision_notes}"
            )
    assert not failures, "Gold sample failures:\n" + "\n".join(failures)


def test_evaluator_catches_injected_violations():
    repo = DatasetRepository(config.DATASET_DIR)
    reqs = {r.case_id: r for r in load_requests_csv(config.DEFAULT_INPUT_CSV)}
    samples = {r.case_id: r for r in load_requests_csv(config.SAMPLE_INPUT_CSV)}
    gold = load_output_csv(config.SAMPLE_OUTPUT_CSV)

    # 1. Inject future-dated source_id into case_59
    r59 = reqs["case_59"]
    from schemas import CaseOutputRecord

    bad_future = CaseOutputRecord(
        case_id="case_59",
        allocations_json=[AllocationItem(ad_variant_id="ad_101", scope=ScopeRef(scope_id="scope_340"), allocation_usd=135)],
        unallocated_budget_usd=0,
        decision_metrics_json=[],
        creative_recommendations_json=[],
        comparisons_json=[],
        evidence_refs_json=[EvidenceRefItem(source_id="outcome-report_1669", detail="Future leaked report")],
        rationale="Leaked future report.",
    )
    res_future = run_deterministic_checks(repo, r59, bad_future)
    assert res_future.verdict == "FAIL" and not res_future.evidence_ok

    # 2. Inject budget mismatch into case_01
    bad_budget = copy.deepcopy(gold["case_01"])
    bad_budget.unallocated_budget_usd = 999
    res_budget = run_deterministic_checks(repo, samples["case_01"], bad_budget)
    assert res_budget.verdict == "FAIL" and not res_budget.decision_ok

    # 3. Inject allocation exceeding cap into case_01
    bad_cap = copy.deepcopy(gold["case_01"])
    bad_cap.allocations_json[0].allocation_usd = 99
    bad_cap.unallocated_budget_usd = 0
    res_cap = run_deterministic_checks(repo, samples["case_01"], bad_cap)
    assert res_cap.verdict == "FAIL" and not res_cap.decision_ok

    # 4. Inject wrong meets_limit into case_01
    bad_metric = copy.deepcopy(gold["case_01"])
    bad_metric.decision_metrics_json[0].secondary.meets_limit = True
    res_metric = run_deterministic_checks(repo, samples["case_01"], bad_metric)
    assert res_metric.verdict == "FAIL" and not res_metric.reasoning_ok

    # 5. Inject unknown source_id into case_01
    bad_src = copy.deepcopy(gold["case_01"])
    bad_src.evidence_refs_json.append(EvidenceRefItem(source_id="outcome-report_999999", detail="Fake"))
    res_src = run_deterministic_checks(repo, samples["case_01"], bad_src)
    assert res_src.verdict == "FAIL" and not res_src.evidence_ok
