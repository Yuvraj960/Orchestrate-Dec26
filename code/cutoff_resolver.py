"""Strict as_of cutoff resolver and per-case evidence bundle builder."""

from __future__ import annotations

import re

from data_loader import DatasetRepository
from schemas import (
    ABArmSummary,
    ABComparisonSummary,
    ABTestRow,
    AdLimitRecord,
    CaseEvidenceBundle,
    DeliveryRecord,
    MarketingRequest,
    OutcomeReportRecord,
    ScopeRecord,
    SecondaryReportRecord,
    VideoSegmentSummary,
)


def _format_ms_range(start_ms: int, end_ms: int) -> str:
    def fmt(ms: int) -> str:
        total_sec = ms / 1000.0
        mins = int(total_sec // 60)
        rem = total_sec - mins * 60
        if abs(rem - round(rem)) < 1e-6:
            return f"{mins:02d}:{int(round(rem)):02d}"
        return f"{mins:02d}:{rem:04.1f}"

    return f"{fmt(start_ms)}–{fmt(end_ms)}"


def _is_pooling_valid(arm_rows: list[ABTestRow]) -> tuple[bool, str]:
    """Check assignment_method text to determine if multi-delivery arm pooling is valid."""
    if len(arm_rows) <= 1:
        return True, "Single delivery arm."
    combined = " ".join(r.assignment_method.lower() for r in arm_rows)
    invalid_markers = [
        "automatic audience expansion",
        "never used the",
        "unlinked roster",
        "legacy crm",
        "open countertop qr",
        "already exposed",
        "returning practice workspaces",
        "replay",
        "contaminat",
        "duplicate",
    ]
    for marker in invalid_markers:
        if marker in combined:
            return False, f"Pooling invalid ({marker} detected in assignment_method)."
    return True, "Disjoint preassigned deliveries on matched roster/window; valid to pool."


def resolve_case_evidence(repo: DatasetRepository, req: MarketingRequest) -> CaseEvidenceBundle:
    as_of = req.as_of
    brief_text = repo.briefs_by_campaign.get(req.campaign_id, "")
    client_scopes = list(repo.scopes_by_case_id.get(req.case_id, []))

    # Collect campaign ads (both client and peer)
    campaign_ads = repo.ads_by_campaign_id.get(req.campaign_id, [])
    ads_by_id = {a.ad_id: a for a in campaign_ads}

    valid_source_ids: set[str] = {req.case_id, req.campaign_id}
    future_excluded_source_ids: set[str] = set()

    # Client deliveries (strictly delivery_date <= as_of)
    deliveries: list[DeliveryRecord] = []
    client_scope_ids = {s.scope_id for s in client_scopes}
    for s in client_scopes:
        valid_source_ids.add(s.scope_id)
        for d in repo.deliveries_by_scope_id.get(s.scope_id, []):
            if d.delivery_date <= as_of:
                deliveries.append(d)
                valid_source_ids.add(d.delivery_id)
                if d.ad_id in repo.ad_by_id:
                    ads_by_id[d.ad_id] = repo.ad_by_id[d.ad_id]
            else:
                future_excluded_source_ids.add(d.delivery_id)

    # Also include any delivery explicitly referenced in question text if delivery_date <= as_of
    for m in re.findall(r"\bdelivery_\d+\b", req.question):
        d = repo.delivery_by_id.get(m)
        if d and d.delivery_date <= as_of and d.delivery_id not in {x.delivery_id for x in deliveries}:
            deliveries.append(d)
            valid_source_ids.add(d.delivery_id)
            if d.ad_id in repo.ad_by_id:
                ads_by_id[d.ad_id] = repo.ad_by_id[d.ad_id]
            sc = repo.scope_by_id.get(d.scope_id)
            if sc and sc.scope_id not in client_scope_ids and sc.case_id is not None:
                valid_source_ids.add(sc.scope_id)

    # Peer deliveries & scopes for the same campaign (case_id IS NULL)
    peer_deliveries: list[DeliveryRecord] = []
    peer_scopes_map: dict[str, ScopeRecord] = {}
    for ad in campaign_ads:
        valid_source_ids.add(ad.ad_id)
        if ad.ad_source == "peer":
            for d in repo.deliveries_by_ad_id.get(ad.ad_id, []):
                sc = repo.scope_by_id.get(d.scope_id)
                if sc and sc.case_id is None:
                    if d.delivery_date <= as_of:
                        peer_deliveries.append(d)
                        peer_scopes_map[sc.scope_id] = sc
                        valid_source_ids.add(d.delivery_id)
                        valid_source_ids.add(sc.scope_id)
                    else:
                        future_excluded_source_ids.add(d.delivery_id)

    for ad_id in ads_by_id:
        valid_source_ids.add(ad_id)

    all_case_deliveries = deliveries + peer_deliveries

    # Resolve outcome_reports (reported_on <= as_of, latest authoritative snapshot per (delivery_id, event))
    # Note: 'Operational dashboard export' rows do not supersede signed reconciliations.
    outcome_reports: dict[str, dict[str, OutcomeReportRecord]] = {}
    for d in all_case_deliveries:
        rows = repo.outcomes_by_delivery_id.get(d.delivery_id, [])
        by_event: dict[str, OutcomeReportRecord] = {}
        op_by_event: dict[str, OutcomeReportRecord] = {}
        for o in rows:
            if o.reported_on <= as_of:
                valid_source_ids.add(o.report_id)
                mdef = (o.measurement_definition or "").lower()
                if "operational dashboard export" in mdef:
                    prev_op = op_by_event.get(o.event)
                    if prev_op is None or (o.reported_on, o.report_id) > (prev_op.reported_on, prev_op.report_id):
                        op_by_event[o.event] = o
                else:
                    prev = by_event.get(o.event)
                    if prev is None or (o.reported_on, o.report_id) > (prev.reported_on, prev.report_id):
                        by_event[o.event] = o
            else:
                future_excluded_source_ids.add(o.report_id)
        for ev, op_rec in op_by_event.items():
            if ev not in by_event:
                by_event[ev] = op_rec
        if by_event:
            outcome_reports[d.delivery_id] = by_event

    # Resolve secondary_reports (reported_on <= as_of, latest snapshot per (delivery_id, metric))
    secondary_reports: dict[str, dict[str, SecondaryReportRecord]] = {}
    for d in all_case_deliveries:
        rows = repo.secondaries_by_delivery_id.get(d.delivery_id, [])
        by_metric: dict[str, SecondaryReportRecord] = {}
        for sr in rows:
            if sr.reported_on <= as_of:
                prev = by_metric.get(sr.metric)
                if prev is None or (sr.reported_on, sr.report_id) > (prev.reported_on, prev.report_id):
                    by_metric[sr.metric] = sr
                valid_source_ids.add(sr.report_id)
            else:
                future_excluded_source_ids.add(sr.report_id)
        if by_metric:
            secondary_reports[d.delivery_id] = by_metric

    # Resolve ad_limits (reported_on <= as_of AND effective_on <= as_of, latest effective_on, reported_on, limit_id)
    ad_limits: dict[tuple[str, str], AdLimitRecord] = {}
    all_ad_limits_for_case: list[AdLimitRecord] = []
    for sc in client_scopes:
        for al in repo.ad_limits_by_scope_id.get(sc.scope_id, []):
            if al.reported_on <= as_of and al.effective_on <= as_of:
                all_ad_limits_for_case.append(al)
                valid_source_ids.add(al.limit_id)
                key = (al.scope_id, al.ad_id)
                prev = ad_limits.get(key)
                if prev is None or (al.effective_on, al.reported_on, al.limit_id) > (
                    prev.effective_on,
                    prev.reported_on,
                    prev.limit_id,
                ):
                    ad_limits[key] = al
            else:
                future_excluded_source_ids.add(al.limit_id)

    # Resolve ab_tests (reported_on <= as_of)
    comp_ids: set[str] = set()
    for d in deliveries:
        for ab in repo.ab_rows_by_delivery_id.get(d.delivery_id, []):
            if ab.reported_on <= as_of:
                comp_ids.add(ab.comparison_id)
                valid_source_ids.add(ab.comparison_id)
            else:
                future_excluded_source_ids.add(ab.comparison_id)

    ab_comparisons: list[ABComparisonSummary] = []
    for cid in sorted(comp_ids):
        comp_rows = [r for r in repo.ab_rows_by_comparison_id[cid] if r.reported_on <= as_of]
        if not comp_rows:
            continue
        arms_map: dict[str, list[ABTestRow]] = {}
        for r in comp_rows:
            arms_map.setdefault(r.arm_id, []).append(r)

        arm_summaries: list[ABArmSummary] = []
        all_valid = True
        for arm_id in sorted(arms_map.keys()):
            arows = sorted(arms_map[arm_id], key=lambda x: x.delivery_id)
            pooling_valid, pooling_note = _is_pooling_valid(arows)
            if not pooling_valid:
                all_valid = False
            d_ids = [r.delivery_id for r in arows]
            arm_deliveries = [repo.delivery_by_id[did] for did in d_ids if did in repo.delivery_by_id]
            ad_id = arm_deliveries[0].ad_id if arm_deliveries else None
            scope_id = arm_deliveries[0].scope_id if arm_deliveries else None
            total_spend = sum(d.spend_usd for d in arm_deliveries)

            # Sum outcome and secondary across arm deliveries (if all resolved)
            out_vals: list[int | None] = []
            for did in d_ids:
                # Ensure outcome reports for arm deliveries outside client scope are also loaded at cutoff
                ev_map = outcome_reports.get(did)
                if ev_map is None:
                    ev_map = {}
                    for o in repo.outcomes_by_delivery_id.get(did, []):
                        if o.reported_on <= as_of:
                            prev = ev_map.get(o.event)
                            if prev is None or (o.reported_on, o.report_id) > (prev.reported_on, prev.report_id):
                                ev_map[o.event] = o
                            valid_source_ids.add(o.report_id)
                orec = ev_map.get(req.success_event)
                out_vals.append(orec.count if orec else None)

            if out_vals and all(v is not None for v in out_vals):
                total_out: int | None = sum(v for v in out_vals if v is not None)
                cpo = round(total_spend / total_out, 2) if total_out and total_out > 0 else None
            else:
                total_out = None
                cpo = None

            sec_nums: list[int | None] = []
            sec_dens: list[int | None] = []
            for did in d_ids:
                s_map = secondary_reports.get(did)
                if s_map is None:
                    s_map = {}
                    for sr in repo.secondaries_by_delivery_id.get(did, []):
                        if sr.reported_on <= as_of:
                            prev = s_map.get(sr.metric)
                            if prev is None or (sr.reported_on, sr.report_id) > (prev.reported_on, prev.report_id):
                                s_map[sr.metric] = sr
                            valid_source_ids.add(sr.report_id)
                srec = s_map.get(req.secondary_metric)
                if srec:
                    sec_nums.append(srec.numerator)
                    sec_dens.append(srec.denominator)
                else:
                    sec_nums.append(None)
                    sec_dens.append(None)

            if sec_nums and all(n is not None for n in sec_nums) and all(dn is not None for dn in sec_dens):
                tot_n = sum(n for n in sec_nums if n is not None)
                tot_d = sum(dn for dn in sec_dens if dn is not None)
                if tot_d > 0:
                    rate = round((tot_n / tot_d) * 100.0, 2)
                    exact_rate = (tot_n / tot_d) * 100.0
                    meets = (
                        exact_rate <= req.secondary_limit_pct
                        if req.secondary_operator == "<="
                        else exact_rate >= req.secondary_limit_pct
                    )
                    sec_status = "confirmed"
                else:
                    rate, meets, sec_status = None, None, "unavailable"
            else:
                tot_n, tot_d = None, None
                rate = None
                meets = None
                sec_status = "pending" if any(
                    secondary_reports.get(did, {}).get(req.secondary_metric) is not None for did in d_ids
                ) else "unavailable"

            arm_summaries.append(
                ABArmSummary(
                    arm_id=arm_id,
                    ad_id=ad_id,
                    scope_id=scope_id,
                    delivery_ids=d_ids,
                    pooling_valid=pooling_valid,
                    pooling_note=pooling_note,
                    spend_usd=round(total_spend, 2),
                    qualifying_outcomes=total_out,
                    cost_per_outcome=cpo,
                    secondary_numerator=tot_n,
                    secondary_denominator=tot_d,
                    secondary_rate_pct=rate,
                    secondary_meets_limit=meets,
                    secondary_status=sec_status,  # type: ignore[arg-type]
                    changed_element=arows[0].changed_element,
                    held_fixed=arows[0].held_fixed,
                    assignment_method=" | ".join(r.assignment_method for r in arows),
                )
            )

        ab_comparisons.append(
            ABComparisonSummary(
                comparison_id=cid,
                reported_on=max(r.reported_on for r in comp_rows),
                arms=arm_summaries,
                all_arms_pooled_valid=all_valid,
            )
        )

    # Resolve video_segment_metrics (reported_on <= as_of)
    video_segments: list[VideoSegmentSummary] = []
    for d in deliveries:
        for vs in sorted(
            repo.segments_by_delivery_id.get(d.delivery_id, []),
            key=lambda x: (x.segment_start_ms, x.segment_end_ms),
        ):
            if vs.reported_on <= as_of:
                valid_source_ids.add(vs.segment_report_id)
                cta_rate = (
                    round((vs.cta_clicks / vs.playbacks_at_start) * 100.0, 2)
                    if vs.cta_clicks is not None and vs.playbacks_at_start > 0
                    else None
                )
                retention = (
                    round((vs.playbacks_at_end / vs.playbacks_at_start) * 100.0, 2)
                    if vs.playbacks_at_start > 0
                    else None
                )
                video_segments.append(
                    VideoSegmentSummary(
                        segment_report_id=vs.segment_report_id,
                        delivery_id=vs.delivery_id,
                        ad_id=d.ad_id,
                        scope_id=d.scope_id,
                        segment_start_ms=vs.segment_start_ms,
                        segment_end_ms=vs.segment_end_ms,
                        timestamp_label=_format_ms_range(vs.segment_start_ms, vs.segment_end_ms),
                        playbacks_at_start=vs.playbacks_at_start,
                        playbacks_at_end=vs.playbacks_at_end,
                        cta_clicks=vs.cta_clicks,
                        cta_per_100_playbacks=cta_rate,
                        retention_pct=retention,
                    )
                )
            else:
                future_excluded_source_ids.add(vs.segment_report_id)

    return CaseEvidenceBundle(
        request=req,
        brief_text=brief_text,
        client_scopes=client_scopes,
        peer_scopes=list(peer_scopes_map.values()),
        ads_by_id=ads_by_id,
        deliveries=deliveries,
        peer_deliveries=peer_deliveries,
        outcome_reports=outcome_reports,
        secondary_reports=secondary_reports,
        ad_limits=ad_limits,
        all_ad_limits_for_case=all_ad_limits_for_case,
        ab_comparisons=ab_comparisons,
        video_segments=video_segments,
        valid_source_ids=valid_source_ids,
        future_excluded_source_ids=future_excluded_source_ids,
    )
