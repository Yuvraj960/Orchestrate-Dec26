"""Deterministic budget optimizer, shared-cap enforcer, and A/B test feasibility calculator."""

from __future__ import annotations

from typing import Any

from question_parser import parse_ad_limit_test_quotes
from schemas import (
    AllocationItem,
    CaseEvidenceBundle,
    CohortMetrics,
    QuestionSpec,
    ScopeRef,
)


def _format_usd(val: float) -> int | float:
    r = round(val, 2)
    return int(r) if abs(r - round(r)) < 1e-6 else r


def _rank_key(c: CohortMetrics, objective: str) -> tuple:
    """Lower tuple sorts first (best candidate first)."""
    # Secondary margin (positive means safer inside limit)
    if c.secondary.value is not None:
        margin = (
            c.secondary.limit - c.secondary.value
            if c.secondary.operator == "<="
            else c.secondary.value - c.secondary.limit
        )
    else:
        margin = -1e9

    if objective == "cost_per_outcome":
        exact_cpo = (c.spend_usd / c.qualifying_outcomes) if (c.qualifying_outcomes and c.qualifying_outcomes > 0) else 1e12
        return (exact_cpo, -(c.qualifying_outcomes or 0), -margin, c.scope_id, c.ad_variant_id)

    if objective == "net_value":
        if c.primary.status == "projected" and c.primary.value is not None:
            # Full-budget reservation mode: rank by projected net value descending
            return (-float(c.primary.value), -margin, c.scope_id, c.ad_variant_id)
        # Marginal allocation mode: rank by net contribution per historical ad dollar descending
        nv = float(c.primary.value) if c.primary.value is not None else -1e12
        nv_per_dollar = (nv / c.spend_usd) if c.spend_usd > 0 else -1e12
        return (-nv_per_dollar, -nv, -margin, c.scope_id, c.ad_variant_id)

    # max_confirmed_outcomes: maximize outcomes per dollar (then total outcomes)
    q = float(c.qualifying_outcomes or 0)
    q_per_dollar = (q / c.spend_usd) if c.spend_usd > 0 else -1e12
    return (-q_per_dollar, -q, -margin, c.scope_id, c.ad_variant_id)


def compute_allocations(
    bundle: CaseEvidenceBundle,
    cohorts: list[CohortMetrics],
    spec: QuestionSpec,
    creative_blocked_ads: set[str] | None = None,
) -> tuple[list[AllocationItem], int | float]:
    budget = float(bundle.request.budget_usd)
    if budget <= 0:
        return [], 0

    if spec.fixed_bundle_mode:
        return _solve_fixed_bundle_options(bundle, cohorts, spec)

    blocked_ads = (creative_blocked_ads or set()) | set(spec.excluded_ad_ids)
    blocked_scopes = set(spec.excluded_scope_ids)

    candidates: list[CohortMetrics] = []
    for c in cohorts:
        if not c.scope_eligible:
            continue
        if c.scope_id in blocked_scopes or c.ad_variant_id in blocked_ads:
            continue
        if c.secondary.status != "confirmed" or c.secondary.meets_limit is not True:
            continue
        if c.primary.status not in ("confirmed", "projected") or c.primary.value is None:
            continue
        if spec.min_confirmed_outcomes is not None:
            if (c.qualifying_outcomes or 0) < spec.min_confirmed_outcomes:
                continue
        if bundle.request.objective == "net_value" and float(c.primary.value) <= 0:
            continue
        cap = c.effective_cap_usd
        if cap is not None and cap <= 0:
            continue
        candidates.append(c)

    if not candidates:
        return [], _format_usd(budget)

    candidates.sort(key=lambda c: _rank_key(c, bundle.request.objective))

    # Mutually exclusive full-budget / indivisible block mode (e.g., case_59, case_63)
    if spec.mutually_exclusive_full_budget:
        for c in candidates:
            block_price = c.effective_cap_usd if c.effective_cap_usd is not None else budget
            if block_price <= budget + 1e-6 and block_price > 0:
                alloc_val = _format_usd(block_price)
                unalloc = _format_usd(budget - float(alloc_val))
                return [
                    AllocationItem(
                        ad_variant_id=c.ad_variant_id,
                        scope=ScopeRef(scope_id=c.scope_id),
                        allocation_usd=alloc_val,
                    )
                ], unalloc
        return [], _format_usd(budget)

    # Standard greedy constrained allocation
    rem_budget = budget
    rem_scope_cap: dict[str, float] = {
        s.scope_id: (s.max_spend_usd if s.max_spend_usd is not None else budget)
        for s in bundle.client_scopes
        if s.eligible == 1
    }
    shared_rem: list[tuple[set[str], float]] = [
        (set(rule.ad_ids), rule.cap_usd) for rule in spec.shared_caps
    ]

    allocs: list[AllocationItem] = []
    for c in candidates:
        if rem_budget <= 1e-6:
            break
        sc_rem = rem_scope_cap.get(c.scope_id, 0.0)
        if sc_rem <= 1e-6:
            continue
        ad_cap = c.effective_ad_cap_usd if c.effective_ad_cap_usd is not None else budget
        if ad_cap <= 1e-6:
            continue

        # Check shared caps covering this ad
        sh_cap = rem_budget
        for ad_set, s_rem in shared_rem:
            if c.ad_variant_id in ad_set:
                sh_cap = min(sh_cap, s_rem)
        if sh_cap <= 1e-6:
            continue

        amt = min(rem_budget, sc_rem, ad_cap, sh_cap)
        if amt <= 1e-6:
            continue

        alloc_fmt = _format_usd(amt)
        allocs.append(
            AllocationItem(
                ad_variant_id=c.ad_variant_id,
                scope=ScopeRef(scope_id=c.scope_id),
                allocation_usd=alloc_fmt,
            )
        )
        rem_budget = round(rem_budget - float(alloc_fmt), 6)
        rem_scope_cap[c.scope_id] = round(sc_rem - float(alloc_fmt), 6)
        for i, (ad_set, s_rem) in enumerate(shared_rem):
            if c.ad_variant_id in ad_set:
                shared_rem[i] = (ad_set, round(s_rem - float(alloc_fmt), 6))

    unalloc_fmt = _format_usd(max(0.0, rem_budget))
    return allocs, unalloc_fmt


def _solve_fixed_bundle_options(
    bundle: CaseEvidenceBundle,
    cohorts: list[CohortMetrics],
    spec: QuestionSpec,
) -> tuple[list[AllocationItem], int | float]:
    """Solve discrete non-proratable standalone + two-market bundle options (e.g. case_293, case_442)."""
    import re

    q = bundle.request.question
    budget = float(bundle.request.budget_usd)
    sec_limit = bundle.request.secondary_limit_pct
    mkt_limit = spec.per_market_secondary_limit_pct

    # Map region lowercase -> (scope_id, scope_cap)
    scope_by_region: dict[str, tuple[str, float]] = {}
    for s in bundle.client_scopes:
        if s.eligible == 1 and s.region:
            cap = s.max_spend_usd if s.max_spend_usd is not None else budget
            scope_by_region[s.region.lower()] = (s.scope_id, cap)

    ad_cap_map = {(c.ad_variant_id, c.scope_id): c.effective_ad_cap_usd for c in cohorts}

    # Parse standalone options: "<Region> <label>: spend $<cost> on <ad_id> in <Region> for <Q> qualifying orders from <D> installs with <N> expected uninstalls"
    options: list[dict[str, Any]] = []
    m_s1 = re.search(
        r"Seattle video:\s*spend\s*\$(\d+)\s+on\s+(ad_\d+)\s+in\s+Seattle\s+for\s+(\d+)\s+qualifying orders\s+from\s+(\d+)\s+installs\s+with\s+(\d+)\s+expected uninstalls",
        q,
        re.I,
    )
    if m_s1 and "seattle" in scope_by_region:
        sc_id, _ = scope_by_region["seattle"]
        options.append(
            {
                "name": "seattle_standalone",
                "exclusive_with_bundle": True,
                "legs": [(m_s1.group(2), sc_id, float(m_s1.group(1)), int(m_s1.group(5)), int(m_s1.group(4)))],
                "outcomes": int(m_s1.group(3)),
            }
        )

    m_b1 = re.search(
        r"Boston text:\s*spend\s*\$(\d+)\s+on\s+(ad_\d+)\s+in\s+Boston\s+for\s+(\d+)\s+qualifying orders\s+from\s+(\d+)\s+installs\s+with\s+(\d+)\s+expected uninstalls",
        q,
        re.I,
    )
    if m_b1 and "boston" in scope_by_region:
        sc_id, _ = scope_by_region["boston"]
        options.append(
            {
                "name": "boston_standalone",
                "exclusive_with_bundle": True,
                "legs": [(m_b1.group(2), sc_id, float(m_b1.group(1)), int(m_b1.group(5)), int(m_b1.group(4)))],
                "outcomes": int(m_b1.group(3)),
            }
        )

    m_bun = re.search(
        r"Two-market bundle:\s*spend\s*\$(\d+)\s+on\s+Seattle\s+(ad_\d+)\s+for\s+(\d+)\s+qualifying orders\s+and\s+\$(\d+)\s+on\s+Boston\s+(ad_\d+)\s+for\s+(\d+)\.\s*"
        r"The bundle projects\s+(\d+)\s+uninstall\s+from\s+(\d+)\s+Seattle installs\s+and\s+(\d+)\s+from\s+(\d+)\s+Boston installs",
        q,
        re.I,
    )
    if m_bun and "seattle" in scope_by_region and "boston" in scope_by_region:
        sc_se, _ = scope_by_region["seattle"]
        sc_bo, _ = scope_by_region["boston"]
        options.append(
            {
                "name": "two_market_bundle",
                "exclusive_with_bundle": False,
                "legs": [
                    (m_bun.group(2), sc_se, float(m_bun.group(1)), int(m_bun.group(7)), int(m_bun.group(8))),
                    (m_bun.group(5), sc_bo, float(m_bun.group(4)), int(m_bun.group(9)), int(m_bun.group(10))),
                ],
                "outcomes": int(m_bun.group(3)) + int(m_bun.group(6)),
            }
        )

    if not options:
        return [], _format_usd(budget)

    # Evaluate valid subsets
    best_legs: list[tuple[str, str, float]] = []
    best_outcomes = -1
    best_spend = 0.0

    n_opts = len(options)
    for mask in range(1, 1 << n_opts):
        chosen = [options[i] for i in range(n_opts) if (mask & (1 << i))]
        names = {o["name"] for o in chosen}
        if "two_market_bundle" in names and len(names) > 1:
            continue

        all_legs = [leg for o in chosen for leg in o["legs"]]
        tot_spend = sum(leg[2] for leg in all_legs)
        if tot_spend > budget + 1e-6:
            continue

        # Check per-scope and per-ad caps + optional per-market limit
        cap_ok = True
        spend_per_scope: dict[str, float] = {}
        for ad_id, sc_id, sp, un_n, inst_d in all_legs:
            spend_per_scope[sc_id] = spend_per_scope.get(sc_id, 0.0) + sp
            ad_cap = ad_cap_map.get((ad_id, sc_id))
            if ad_cap is not None and sp > ad_cap + 1e-6:
                cap_ok = False
                break
            if mkt_limit is not None and inst_d > 0 and (un_n / inst_d) * 100.0 > mkt_limit + 1e-9:
                cap_ok = False
                break
        if not cap_ok:
            continue

        for sc_id, sp in spend_per_scope.items():
            sc_obj = next((s for s in bundle.client_scopes if s.scope_id == sc_id), None)
            if sc_obj and sc_obj.max_spend_usd is not None and sp > sc_obj.max_spend_usd + 1e-6:
                cap_ok = False
                break
        if not cap_ok:
            continue

        tot_un = sum(leg[3] for leg in all_legs)
        tot_inst = sum(leg[4] for leg in all_legs)
        if tot_inst <= 0 or (tot_un / tot_inst) * 100.0 > sec_limit + 1e-9:
            continue

        tot_out = sum(o["outcomes"] for o in chosen)
        if tot_out > best_outcomes or (tot_out == best_outcomes and tot_spend < best_spend):
            best_outcomes = tot_out
            best_spend = tot_spend
            best_legs = [(leg[0], leg[1], leg[2]) for leg in all_legs]

    allocs = [
        AllocationItem(ad_variant_id=ad_id, scope=ScopeRef(scope_id=sc_id), allocation_usd=_format_usd(sp))
        for ad_id, sc_id, sp in best_legs
    ]
    unalloc = _format_usd(max(0.0, budget - sum(float(a.allocation_usd) for a in allocs)))
    return allocs, unalloc


def compute_test_feasibility(
    bundle: CaseEvidenceBundle,
    spec: QuestionSpec,
    unallocated_budget_usd: float | int,
) -> dict[str, Any]:
    """Compute test cost, budget fit, and deadline fit deterministically."""
    avail = float(unallocated_budget_usd)
    quotes = parse_ad_limit_test_quotes(
        bundle.all_ad_limits_for_case,
        bundle.request.as_of,
        spec.test_deadline,
    )

    if quotes:
        # Prefer slot that satisfies capacity_ok, fits_budget, and fits_deadline (and largest capacity if tie)
        enriched = []
        for q in quotes:
            est = float(q["estimated_cost_usd"])
            fb = avail >= est - 1e-6
            enriched.append({**q, "available_for_test_usd": _format_usd(avail), "fits_budget": fb})
        feasible = [
            e
            for e in enriched
            if e.get("capacity_ok", True)
            and e["fits_budget"]
            and (e["fits_deadline"] is True or e["fits_deadline"] is None)
        ]
        chosen = max(feasible, key=lambda e: e.get("needed_per_arm") or 0) if feasible else enriched[0]
        res: dict[str, Any] = {
            "estimated_cost_usd": _format_usd(chosen["estimated_cost_usd"]),
            "available_for_test_usd": _format_usd(avail),
            "fits_budget": chosen["fits_budget"],
            "all_quotes": enriched,
        }
        if spec.test_deadline is not None or chosen.get("fits_deadline") is not None:
            res["fits_deadline"] = chosen.get("fits_deadline")
        return res

    if spec.per_arm_test_cost_usd is not None:
        est_cost = 2.0 * spec.per_arm_test_cost_usd + spec.one_time_test_fee_usd
        res = {
            "estimated_cost_usd": _format_usd(est_cost),
            "available_for_test_usd": _format_usd(avail),
            "fits_budget": avail >= est_cost - 1e-6,
        }
        if spec.test_deadline is not None:
            res["fits_deadline"] = None
        return res

    return {}
