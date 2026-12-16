"""Deterministic primary, secondary, and cohort metric engine."""

from __future__ import annotations

import math

from schemas import (
    CaseEvidenceBundle,
    CohortMetrics,
    DeliveryRecord,
    PrimaryMetric,
    QuestionSpec,
    ScopeRecord,
    SecondaryMetric,
)


def _is_partial_window_def(mdef: str | None) -> bool:
    if not mdef:
        return False
    ml = mdef.lower()
    return (
        "first six hours" in ml
        or "partial" in ml
        or "provisional browser-session" in ml
    )


def _resolve_primary_unit(objective: str) -> str:
    if objective in ("cost_per_outcome", "net_value"):
        return "USD"
    return "count"


def compute_cohorts(bundle: CaseEvidenceBundle, spec: QuestionSpec) -> list[CohortMetrics]:
    req = bundle.request
    scope_by_id: dict[str, ScopeRecord] = {s.scope_id: s for s in bundle.client_scopes}

    # Check if any delivery is marked as an invalid refill in ab_tests
    invalid_refill_deliveries: set[str] = set()
    for comp in bundle.ab_comparisons:
        for arm in comp.arms:
            if not arm.pooling_valid and len(arm.delivery_ids) > 1:
                # Keep first delivery (main panel), flag subsequent refill deliveries
                for did in arm.delivery_ids[1:]:
                    invalid_refill_deliveries.add(did)

    # Group client deliveries by (ad_id, scope_id) preserving first-seen order
    grouped: dict[tuple[str, str], list[DeliveryRecord]] = {}
    for d in bundle.deliveries:
        if d.scope_id not in scope_by_id:
            continue
        grouped.setdefault((d.ad_id, d.scope_id), []).append(d)

    cohorts: list[CohortMetrics] = []
    for (ad_id, scope_id), dlist in grouped.items():
        sc = scope_by_id[scope_id]
        # Exclude invalid refill deliveries from the clean cohort calculation if main panel exists
        clean_dlist = [d for d in dlist if d.delivery_id not in invalid_refill_deliveries]
        if not clean_dlist:
            clean_dlist = dlist

        total_spend = round(sum(d.spend_usd for d in clean_dlist), 2)
        d_ids = [d.delivery_id for d in clean_dlist]

        # Outcome reports for success_event
        out_recs = []
        funnel_events: dict[str, int | None] = {}
        outcome_report_ids: list[str] = []
        partial_notes: list[str] = []
        pending_settles: list[str] = []

        for d in clean_dlist:
            ev_map = bundle.outcome_reports.get(d.delivery_id, {})
            for ev_name, orec in ev_map.items():
                if orec.stage == "funnel":
                    prev_f = funnel_events.get(ev_name, 0)
                    if orec.count is None or prev_f is None:
                        funnel_events[ev_name] = None
                    else:
                        funnel_events[ev_name] = prev_f + orec.count
            target_orec = ev_map.get(req.success_event)
            if target_orec is not None:
                out_recs.append(target_orec)
                outcome_report_ids.append(target_orec.report_id)
                if _is_partial_window_def(target_orec.measurement_definition):
                    partial_notes.append(target_orec.measurement_definition or "")
                if target_orec.count is None and target_orec.settles_on:
                    pending_settles.append(target_orec.settles_on)

        if len(out_recs) == len(clean_dlist) and out_recs and all(o.count is not None for o in out_recs):
            qualifying_outcomes: int | None = sum(o.count for o in out_recs if o.count is not None)
            outcome_status = "partial_window" if partial_notes else "confirmed"
        elif any(o.count is None for o in out_recs):
            qualifying_outcomes = None
            outcome_status = "pending"
        else:
            qualifying_outcomes = None
            outcome_status = "unavailable"

        # Secondary reports
        sec_recs = []
        sec_report_ids: list[str] = []
        for d in clean_dlist:
            s_map = bundle.secondary_reports.get(d.delivery_id, {})
            srec = s_map.get(req.secondary_metric)
            if srec is not None:
                sec_recs.append(srec)
                sec_report_ids.append(srec.report_id)
                if srec.numerator is None and srec.settles_on:
                    pending_settles.append(srec.settles_on)

        if (
            len(sec_recs) == len(clean_dlist)
            and sec_recs
            and all(s.numerator is not None and s.denominator is not None for s in sec_recs)
        ):
            tot_n = sum(s.numerator for s in sec_recs if s.numerator is not None)
            tot_d = sum(s.denominator for s in sec_recs if s.denominator is not None)
            if tot_d > 0:
                sec_val = round((tot_n / tot_d) * 100.0, 2)
                exact_rate = (tot_n / tot_d) * 100.0
                meets = (
                    exact_rate <= req.secondary_limit_pct
                    if req.secondary_operator == "<="
                    else exact_rate >= req.secondary_limit_pct
                )
                sec_status = "confirmed"
            else:
                sec_val, meets, sec_status = None, None, "unavailable"
        elif any(s.numerator is None for s in sec_recs):
            tot_n, tot_d = None, sec_recs[0].denominator if len(sec_recs) == 1 else None
            sec_val, meets, sec_status = None, None, "pending"
        else:
            tot_n, tot_d = None, None
            sec_val, meets, sec_status = None, None, "unavailable"

        secondary = SecondaryMetric(
            name=req.secondary_metric,
            value=sec_val,
            unit="percent",
            status=sec_status,  # type: ignore[arg-type]
            operator=req.secondary_operator,
            limit=req.secondary_limit_pct,
            meets_limit=meets,
            numerator=tot_n,
            denominator=tot_d,
        )

        # Resolve ad_limits & unit value
        al = bundle.ad_limits.get((scope_id, ad_id))
        effective_ad_cap: float | None = None
        if al is not None:
            if al.remaining_capacity == 0:
                effective_ad_cap = 0.0
            elif al.max_spend_usd is not None:
                effective_ad_cap = al.max_spend_usd

        scope_cap = sc.max_spend_usd
        if scope_cap is not None and effective_ad_cap is not None:
            effective_cap: float | None = min(scope_cap, effective_ad_cap)
        elif scope_cap is not None:
            effective_cap = scope_cap
        else:
            effective_cap = effective_ad_cap

        # Resolve unit value & incentive cost for net_value
        unit_val = spec.per_ad_unit_value_usd.get(ad_id, req.outcome_value_usd)
        inc_cost = req.incentive_cost_usd or 0.0

        # Primary metric calculation
        p_unit = _resolve_primary_unit(req.objective)
        if spec.projected_reservation_mode and qualifying_outcomes is not None and total_spend > 0:
            # Determine reservation price (effective_cap or budget)
            res_price = effective_cap if (effective_cap is not None and effective_cap > 0) else req.budget_usd
            proj_q = math.floor(res_price * (qualifying_outcomes / total_spend))
            if req.objective == "net_value" and unit_val is not None:
                p_val: float | int | None = round(proj_q * (unit_val - inc_cost) - res_price, 2)
                p_status = "projected"
            elif req.objective == "max_confirmed_outcomes":
                p_val = proj_q
                p_status = "projected"
            else:
                p_val = round(res_price / proj_q, 2) if proj_q > 0 else None
                p_status = "projected" if proj_q > 0 else "unavailable"
        elif outcome_status in ("pending", "unavailable") or qualifying_outcomes is None:
            p_val = None
            p_status = outcome_status
        else:
            if req.objective == "cost_per_outcome":
                if qualifying_outcomes > 0:
                    p_val = round(total_spend / qualifying_outcomes, 2)
                    p_status = outcome_status
                else:
                    p_val = None
                    p_status = "unavailable"
            elif req.objective == "max_confirmed_outcomes":
                p_val = int(qualifying_outcomes)
                p_status = outcome_status
            else:  # net_value
                if unit_val is not None:
                    p_val = round(qualifying_outcomes * (unit_val - inc_cost) - total_spend, 2)
                    p_status = outcome_status
                else:
                    p_val = None
                    p_status = "unavailable"

        primary = PrimaryMetric(
            name=req.objective,
            value=p_val,
            unit=p_unit,
            status=p_status,  # type: ignore[arg-type]
        )

        cohorts.append(
            CohortMetrics(
                ad_variant_id=ad_id,
                scope_id=scope_id,
                scope_eligible=(sc.eligible == 1),
                scope_region=sc.region,
                scope_max_spend_usd=scope_cap,
                effective_ad_cap_usd=effective_ad_cap,
                effective_cap_usd=effective_cap,
                ad_limit_record=al,
                delivery_ids=d_ids,
                spend_usd=total_spend,
                qualifying_outcomes=qualifying_outcomes,
                primary=primary,
                secondary=secondary,
                funnel_events=funnel_events,
                outcome_report_ids=outcome_report_ids,
                secondary_report_ids=sec_report_ids,
                partial_window_notes=partial_notes,
                pending_settles_on=min(pending_settles) if pending_settles else None,
                unit_value_usd=unit_val,
                incentive_cost_usd=inc_cost,
            )
        )

    return cohorts
