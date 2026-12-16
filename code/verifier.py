"""Deterministic invariant verifier for CaseOutputRecord."""

from __future__ import annotations

from typing import Any

from schemas import (
    CaseEvidenceBundle,
    CaseOutputRecord,
    CohortMetrics,
    QuestionSpec,
)


def verify_case_output(
    record: CaseOutputRecord,
    bundle: CaseEvidenceBundle,
    cohorts: list[CohortMetrics],
    spec: QuestionSpec,
    expected_allocs: list[tuple[str, str, float]],
    expected_unalloc: float,
    test_feasibility: dict[str, Any],
) -> list[str]:
    """Return a list of invariant error strings (empty list means fully verified)."""
    errors: list[str] = []
    req = bundle.request

    # 1. Budget reconciliation
    alloc_sum = sum(float(a.allocation_usd) for a in record.allocations_json)
    if abs(alloc_sum + float(record.unallocated_budget_usd) - req.budget_usd) > 1e-4:
        errors.append(
            f"Budget mismatch: sum={alloc_sum} + unalloc={record.unallocated_budget_usd} != budget={req.budget_usd}"
        )

    actual_allocs = sorted(
        (a.ad_variant_id, a.scope.scope_id, float(a.allocation_usd))
        for a in record.allocations_json
    )
    if actual_allocs != sorted(expected_allocs):
        errors.append(f"Allocations {actual_allocs} deviate from deterministic optimum {expected_allocs}")
    if abs(float(record.unallocated_budget_usd) - expected_unalloc) > 1e-4:
        errors.append(f"Unallocated {record.unallocated_budget_usd} != expected {expected_unalloc}")

    # 2. Decision metrics consistency
    cohort_by_key = {(c.ad_variant_id, c.scope_id): c for c in cohorts}
    for dm in record.decision_metrics_json:
        key = (dm.ad_variant_id, dm.scope.scope_id)
        if key not in cohort_by_key:
            errors.append(f"Unknown cohort in decision_metrics_json: {key}")
            continue
        c = cohort_by_key[key]
        if dm.primary.status != c.primary.status or dm.primary.value != c.primary.value:
            errors.append(f"Primary metric mismatch for {key}: {dm.primary} vs {c.primary}")
        if dm.secondary.meets_limit != c.secondary.meets_limit or dm.secondary.status != c.secondary.status:
            errors.append(f"Secondary metric mismatch for {key}: {dm.secondary} vs {c.secondary}")

    # 3. Evidence refs validity & zero future leakage
    if not record.evidence_refs_json:
        errors.append("evidence_refs_json cannot be empty")
    for ref in record.evidence_refs_json:
        if ref.source_id in bundle.future_excluded_source_ids:
            errors.append(f"Future-dated source_id leaked in evidence_refs_json: {ref.source_id}")
        elif ref.source_id not in bundle.valid_source_ids:
            errors.append(f"Invalid/unknown source_id in evidence_refs_json: {ref.source_id}")

    # 4. Creative recommendations validation
    for cr in record.creative_recommendations_json:
        if cr.ad_variant_id is not None and cr.ad_variant_id not in bundle.ads_by_id:
            errors.append(f"Unknown ad_variant_id in creative_recommendations_json: {cr.ad_variant_id}")
        if cr.source_id:
            if cr.source_id in bundle.future_excluded_source_ids:
                errors.append(f"Future-dated source_id in creative_recommendations_json: {cr.source_id}")
            elif cr.source_id not in bundle.valid_source_ids:
                errors.append(f"Unknown source_id in creative_recommendations_json: {cr.source_id}")
        if not cr.element.strip() or not cr.proposed_change.strip():
            errors.append("Creative recommendation missing element or proposed_change")

    # 5. Comparisons validation
    valid_comp_ids = {ab.comparison_id for ab in bundle.ab_comparisons}
    has_proposed = False
    for comp in record.comparisons_json:
        st = comp.get("status")
        if st not in ("analyzed", "proposed"):
            errors.append(f"Invalid comparison status: {st}")
            continue
        for list_field in ("arms", "varied", "held_fixed"):
            val = comp.get(list_field)
            if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val) or not val:
                errors.append(f"Comparison {comp.get('comparison_id')} invalid/empty {list_field}")
        if st == "analyzed":
            cid = comp.get("comparison_id")
            if cid not in valid_comp_ids:
                errors.append(f"Analyzed comparison_id not in cutoff-valid ab_tests: {cid}")
            if not str(comp.get("finding", "")).strip():
                errors.append(f"Analyzed comparison {cid} missing finding")
        else:
            has_proposed = True
            if comp.get("comparison_id") is not None:
                errors.append("Proposed comparison must have comparison_id: null")
            if not str(comp.get("decision_rule", "")).strip():
                errors.append("Proposed comparison missing decision_rule")
            if test_feasibility:
                for k in ("estimated_cost_usd", "available_for_test_usd", "fits_budget"):
                    if k in test_feasibility and comp.get(k) != test_feasibility[k]:
                        errors.append(f"Proposed comparison {k}={comp.get(k)} != expected {test_feasibility[k]}")
                if test_feasibility.get("fits_deadline") is not None:
                    if comp.get("fits_deadline") != test_feasibility["fits_deadline"]:
                        errors.append(
                            f"Proposed comparison fits_deadline={comp.get('fits_deadline')} != {test_feasibility['fits_deadline']}"
                        )

    if test_feasibility and not has_proposed:
        errors.append("Test feasibility quote present, but proposed test missing")

    # 6. Rationale validation
    rat = record.rationale.strip()
    if not rat or len(rat) < 15:
        errors.append("rationale is missing or too short")
    if "{{" in rat or "}}" in rat:
        errors.append("rationale contains template braces")
    funded_ads = {a.ad_variant_id for a in record.allocations_json}
    for ad_id in funded_ads:
        if ad_id not in rat:
            errors.append(f"rationale fails to mention funded ad {ad_id}")
    if funded_ads:
        import re

        unfunded_ads = {c.ad_variant_id for c in cohorts} - funded_ads
        rl = rat.lower()
        for uad in unfunded_ads:
            if re.search(rf"\b(?:prioritize|fund|book|allocate(?:\s+the\s+full\s+\$\d+(?:\.\d+)?\s+budget)?\s+to)\s+{re.escape(uad.lower())}\b", rl):
                errors.append(f"rationale recommends unfunded ad {uad} instead of funded {sorted(funded_ads)}")

    return errors
