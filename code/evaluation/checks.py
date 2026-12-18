"""Deterministic Evidence, Reasoning, and Decision checks for the independent evaluator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from allocator import compute_allocations, compute_test_feasibility
from cutoff_resolver import resolve_case_evidence
from data_loader import DatasetRepository
from metrics_engine import compute_cohorts
from question_parser import parse_question_spec
from schemas import CaseOutputRecord, MarketingRequest


@dataclass
class CaseAuditResult:
    case_id: str
    evidence_ok: bool = True
    reasoning_ok: bool = True
    decision_ok: bool = True
    evidence_notes: list[str] = field(default_factory=list)
    reasoning_notes: list[str] = field(default_factory=list)
    decision_notes: list[str] = field(default_factory=list)
    semantic_verdict: str = "PASS"
    semantic_issues: list[str] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if not (self.evidence_ok and self.reasoning_ok and self.decision_ok):
            return "FAIL"
        if self.semantic_verdict == "FAIL":
            return "FAIL"
        if self.semantic_verdict == "WARN":
            return "WARN"
        return "PASS"


def run_deterministic_checks(
    repo: DatasetRepository,
    req: MarketingRequest,
    output: CaseOutputRecord,
    trace_data: dict[str, Any] | None = None,
) -> CaseAuditResult:
    res = CaseAuditResult(case_id=req.case_id)
    bundle = resolve_case_evidence(repo, req)
    spec = parse_question_spec(req, bundle.ad_limits)
    cohorts = compute_cohorts(bundle, spec)

    # ---- 1. EVIDENCE CHECKS ----
    if not bundle.brief_text:
        res.evidence_ok = False
        res.evidence_notes.append(f"Missing campaign brief for {req.campaign_id}")

    if not output.evidence_refs_json:
        res.evidence_ok = False
        res.evidence_notes.append("evidence_refs_json is empty")

    for ref in output.evidence_refs_json:
        if ref.source_id in bundle.future_excluded_source_ids:
            res.evidence_ok = False
            res.evidence_notes.append(f"Future-dated source_id cited (> as_of {req.as_of}): {ref.source_id}")
        elif ref.source_id not in bundle.valid_source_ids:
            res.evidence_ok = False
            res.evidence_notes.append(f"Unknown or out-of-scope source_id: {ref.source_id}")

    for cr in output.creative_recommendations_json:
        if cr.source_id:
            if cr.source_id in bundle.future_excluded_source_ids:
                res.evidence_ok = False
                res.evidence_notes.append(f"Future-dated creative source_id: {cr.source_id}")
            elif cr.source_id not in bundle.valid_source_ids:
                res.evidence_ok = False
                res.evidence_notes.append(f"Unknown creative source_id: {cr.source_id}")

    # ---- 2. REASONING CHECKS ----
    cohort_by_key = {(c.ad_variant_id, c.scope_id): c for c in cohorts}
    for dm in output.decision_metrics_json:
        key = (dm.ad_variant_id, dm.scope.scope_id)
        if key not in cohort_by_key:
            res.reasoning_ok = False
            res.reasoning_notes.append(f"Decision metric references unknown cohort {key}")
            continue
        c = cohort_by_key[key]
        if dm.primary.status != c.primary.status:
            res.reasoning_ok = False
            res.reasoning_notes.append(
                f"{key} primary status {dm.primary.status} != expected {c.primary.status}"
            )
        elif dm.primary.value is not None and c.primary.value is not None:
            if abs(float(dm.primary.value) - float(c.primary.value)) > 0.02:
                res.reasoning_ok = False
                res.reasoning_notes.append(
                    f"{key} primary value {dm.primary.value} != expected {c.primary.value}"
                )
        elif dm.primary.value != c.primary.value:
            res.reasoning_ok = False
            res.reasoning_notes.append(f"{key} primary null mismatch")

        if dm.secondary.status != c.secondary.status or dm.secondary.meets_limit != c.secondary.meets_limit:
            res.reasoning_ok = False
            res.reasoning_notes.append(
                f"{key} secondary status/meets_limit mismatch ({dm.secondary.status}/{dm.secondary.meets_limit} vs {c.secondary.status}/{c.secondary.meets_limit})"
            )
        elif dm.secondary.value is not None and c.secondary.value is not None:
            if abs(float(dm.secondary.value) - float(c.secondary.value)) > 0.02:
                res.reasoning_ok = False
                res.reasoning_notes.append(
                    f"{key} secondary value {dm.secondary.value} != expected {c.secondary.value}"
                )

    # Check comparisons_json structure & test feasibility math
    valid_comp_ids = {ab.comparison_id for ab in bundle.ab_comparisons}
    _, expected_unalloc = compute_allocations(bundle, cohorts, spec)
    test_feas = compute_test_feasibility(bundle, spec, output.unallocated_budget_usd)

    if test_feas and not any(c.get("status") == "proposed" for c in output.comparisons_json):
        res.reasoning_ok = False
        res.reasoning_notes.append("Test feasibility quote present but comparisons_json lacks proposed test")

    for comp in output.comparisons_json:
        st = comp.get("status")
        if st == "analyzed":
            cid = comp.get("comparison_id")
            if cid not in valid_comp_ids:
                res.reasoning_ok = False
                res.reasoning_notes.append(f"Invalid or post-cutoff analyzed comparison_id: {cid}")
        elif st == "proposed":
            for req_key in ("arms", "varied", "held_fixed", "decision_rule"):
                if not comp.get(req_key):
                    res.reasoning_ok = False
                    res.reasoning_notes.append(f"Proposed test missing {req_key}")
            if test_feas and "estimated_cost_usd" in comp:
                if abs(float(comp["estimated_cost_usd"]) - float(test_feas["estimated_cost_usd"])) > 1e-4:
                    res.reasoning_ok = False
                    res.reasoning_notes.append(
                        f"Proposed test estimated_cost_usd {comp['estimated_cost_usd']} != {test_feas['estimated_cost_usd']}"
                    )
                if "fits_budget" in comp and comp["fits_budget"] != test_feas["fits_budget"]:
                    res.reasoning_ok = False
                    res.reasoning_notes.append(
                        f"Proposed test fits_budget {comp['fits_budget']} != {test_feas['fits_budget']}"
                    )
        else:
            res.reasoning_ok = False
            res.reasoning_notes.append(f"Invalid comparison status: {st}")

    # ---- 3. DECISION CHECKS ----
    alloc_sum = sum(float(a.allocation_usd) for a in output.allocations_json)
    if abs(alloc_sum + float(output.unallocated_budget_usd) - req.budget_usd) > 1e-4:
        res.decision_ok = False
        res.decision_notes.append(
            f"Budget mismatch: allocs ({alloc_sum}) + unallocated ({output.unallocated_budget_usd}) != {req.budget_usd}"
        )

    scope_map = {s.scope_id: s for s in bundle.client_scopes}
    spend_by_scope: dict[str, float] = {}
    spend_by_ad: dict[str, float] = {}

    for a in output.allocations_json:
        amt = float(a.allocation_usd)
        if amt <= 0:
            res.decision_ok = False
            res.decision_notes.append(f"Non-positive allocation {amt} for {a.ad_variant_id}")
        sc = scope_map.get(a.scope.scope_id)
        if not sc or sc.eligible != 1:
            res.decision_ok = False
            res.decision_notes.append(f"Allocated to ineligible/unknown scope {a.scope.scope_id}")
        spend_by_scope[a.scope.scope_id] = spend_by_scope.get(a.scope.scope_id, 0.0) + amt
        spend_by_ad[a.ad_variant_id] = spend_by_ad.get(a.ad_variant_id, 0.0) + amt

        c = cohort_by_key.get((a.ad_variant_id, a.scope.scope_id))
        if not c:
            res.decision_ok = False
            res.decision_notes.append(f"Allocated to cohort without delivery evidence: {(a.ad_variant_id, a.scope.scope_id)}")
        else:
            if c.secondary.status != "confirmed" or c.secondary.meets_limit is not True:
                res.decision_ok = False
                res.decision_notes.append(
                    f"Allocated to placement failing/pending secondary limit: {(a.ad_variant_id, a.scope.scope_id)}"
                )
            if c.effective_ad_cap_usd is not None and amt > c.effective_ad_cap_usd + 1e-4:
                res.decision_ok = False
                res.decision_notes.append(
                    f"Allocation {amt} exceeds ad_limit {c.effective_ad_cap_usd} for {(a.ad_variant_id, a.scope.scope_id)}"
                )
            if spec.min_confirmed_outcomes is not None and (c.qualifying_outcomes or 0) < spec.min_confirmed_outcomes:
                res.decision_ok = False
                res.decision_notes.append(
                    f"Allocation violates min_confirmed_outcomes {spec.min_confirmed_outcomes} for {(a.ad_variant_id, a.scope.scope_id)}"
                )

    for sid, tot in spend_by_scope.items():
        sc = scope_map.get(sid)
        if sc and sc.max_spend_usd is not None and tot > sc.max_spend_usd + 1e-4:
            res.decision_ok = False
            res.decision_notes.append(f"Scope {sid} total spend {tot} exceeds cap {sc.max_spend_usd}")

    for rule in spec.shared_caps:
        sh_tot = sum(spend_by_ad.get(ad_id, 0.0) for ad_id in rule.ad_ids)
        if sh_tot > rule.cap_usd + 1e-4:
            res.decision_ok = False
            res.decision_notes.append(f"Shared cap {rule.ad_ids} spend {sh_tot} exceeds cap {rule.cap_usd}")

    # Trace check (optional extra audit when trace file is present)
    if trace_data is not None:
        if trace_data.get("verifier_errors"):
            res.reasoning_notes.append(f"Agent recorded verifier warnings: {trace_data['verifier_errors']}")

    return res
