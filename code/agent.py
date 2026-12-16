"""Per-case agent orchestrator combining deterministic math with Ollama synthesis & verifier repair."""

from __future__ import annotations

import json
import math
from typing import Any

import config
from allocator import compute_allocations, compute_test_feasibility
from cutoff_resolver import resolve_case_evidence
from data_loader import DatasetRepository
from llm_client import chat_ollama
from media_preprocessor import inspect_image_with_optional_crop
from metrics_engine import compute_cohorts
from prompts import SYSTEM_SYNTHESIS_PROMPT
from question_parser import parse_question_spec
from schemas import (
    CaseEvidenceBundle,
    CaseOutputRecord,
    CaseTrace,
    CohortMetrics,
    CreativeRecommendationItem,
    DecisionMetricItem,
    EvidenceRefItem,
    MarketingRequest,
    QuestionSpec,
    ScopeRef,
)
from verifier import verify_case_output


def _load_media_index() -> dict[str, dict[str, Any]]:
    if config.MEDIA_INDEX_PATH.exists():
        return json.loads(config.MEDIA_INDEX_PATH.read_text(encoding="utf-8"))
    return {}


def _build_base_evidence_refs(
    bundle: CaseEvidenceBundle,
    cohorts: list[CohortMetrics],
    alloc_pairs: set[tuple[str, str]],
) -> list[EvidenceRefItem]:
    req = bundle.request
    refs: list[EvidenceRefItem] = []
    seen: set[str] = set()

    def add(sid: str, detail: str) -> None:
        if sid in bundle.valid_source_ids and sid not in seen:
            seen.add(sid)
            refs.append(EvidenceRefItem(source_id=sid, detail=detail))

    add(
        req.case_id,
        f"{req.objective} on {req.success_event}; budget ${req.budget_usd:g}, cutoff {req.as_of}, limit {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%.",
    )
    for sc in bundle.client_scopes:
        elig_str = "Eligible" if sc.eligible == 1 else "Ineligible"
        cap_str = f"Spend cap ${sc.max_spend_usd:g}." if sc.max_spend_usd is not None else "No scope cap."
        add(sc.scope_id, f"{elig_str} placement in {sc.region or sc.country} ({sc.channel}). {cap_str}")

    for c in cohorts:
        for or_id in c.outcome_report_ids:
            q_str = str(c.qualifying_outcomes) if c.qualifying_outcomes is not None else c.primary.status
            add(or_id, f"{c.scope_region or c.scope_id} {req.success_event} for {c.ad_variant_id}: {q_str}.")
        for sr_id in c.secondary_report_ids:
            if c.secondary.status == "confirmed" and c.secondary.numerator is not None:
                add(
                    sr_id,
                    f"{req.secondary_metric} was {c.secondary.numerator} of {c.secondary.denominator} ({c.secondary.value}%).",
                )
            else:
                pend = f" Expected {c.pending_settles_on}." if c.pending_settles_on else ""
                add(sr_id, f"{req.secondary_metric} is {c.secondary.status}.{pend}")
        if c.ad_limit_record is not None:
            al = c.ad_limit_record
            add(al.limit_id, f"Ad limit for ({al.scope_id}, {al.ad_id}): max_spend=${al.max_spend_usd}. {al.reason}")
        if (c.ad_variant_id, c.scope_id) in alloc_pairs:
            for did in c.delivery_ids:
                d = next((x for x in bundle.deliveries if x.delivery_id == did), None)
                if d:
                    add(did, f"{d.ad_id} ran in {c.scope_region or d.scope_id} on {d.delivery_date} and spent ${d.spend_usd:g}.")

    for ab in bundle.ab_comparisons:
        add(ab.comparison_id, f"Completed comparison with {len(ab.arms)} arms reported on {ab.reported_on}.")

    return refs


def _build_llm_context(
    bundle: CaseEvidenceBundle,
    spec: QuestionSpec,
    cohorts: list[CohortMetrics],
    alloc_items: list[Any],
    unalloc: float | int,
    test_feasibility: dict[str, Any],
    media_index: dict[str, dict[str, Any]],
    vision_findings: dict[str, Any],
    creative_blocked_ads: set[str] | None = None,
) -> dict[str, Any]:
    req = bundle.request
    scope_by_id = {s.scope_id: s for s in bundle.client_scopes}
    alloc_by_pair = {(a.ad_variant_id, a.scope.scope_id): a.allocation_usd for a in alloc_items}

    funded_placements: list[str] = []
    passing_not_funded: list[str] = []
    failed_secondary: list[str] = []
    pending_secondary: list[str] = []
    ineligible_or_blocked: list[str] = []

    for c in cohorts:
        sc = scope_by_id.get(c.scope_id)
        mkt = c.scope_region or (sc.country if sc else c.scope_id)
        ch = sc.channel if sc else ""
        p_str = (
            f"${c.primary.value} CPO"
            if req.objective == "cost_per_outcome" and c.primary.value is not None
            else (
                f"${c.primary.value} net value"
                if req.objective == "net_value" and c.primary.value is not None
                else f"{c.primary.value} outcomes"
            )
        )
        if c.secondary.status == "confirmed" and c.secondary.numerator is not None:
            s_str = f"{c.secondary.value}% ({c.secondary.numerator}/{c.secondary.denominator}) {'PASS' if c.secondary.meets_limit else 'FAIL'} {req.secondary_operator}{req.secondary_limit_pct}%"
        elif c.secondary.status == "pending":
            s_str = f"PENDING (settles {c.pending_settles_on or 'after cutoff'})"
        else:
            s_str = f"{c.secondary.status}"

        extra_bits = []
        if c.qualifying_outcomes is not None and c.spend_usd > 0:
            extra_bits.append(f"{round((c.qualifying_outcomes / c.spend_usd) * 100.0, 2)} per $100 spend")
        if c.secondary.numerator is not None and c.secondary.denominator and c.secondary.denominator > 0:
            n, d = c.secondary.numerator, c.secondary.denominator
            extra_bits.append(f"+1 failure={round(((n + 1) / d) * 100.0, 2)}%")
            extra_bits.append(f"complement_rate={round(((d - n) / d) * 100.0, 2)}%")
            if req.secondary_operator == "<=":
                extra_bits.append(f"max_tolerable_failures={math.floor((req.secondary_limit_pct / 100.0) * d)}")
        if c.effective_cap_usd is not None:
            extra_bits.append(f"cap=${c.effective_cap_usd:g}")
        if c.ad_limit_record is not None:
            extra_bits.append(f"limit_note='{c.ad_limit_record.reason[:120]}'")
        if c.funnel_events:
            extra_bits.append(f"funnel_only={c.funnel_events}")
        extra_txt = (" | " + ", ".join(extra_bits)) if extra_bits else ""

        line = (
            f"{c.ad_variant_id} in {mkt} ({c.scope_id}, {ch}): spend=${c.spend_usd:g}, "
            f"confirmed_outcomes={c.qualifying_outcomes}, {p_str}, secondary={s_str}{extra_txt}"
        )

        if (c.ad_variant_id, c.scope_id) in alloc_by_pair:
            funded_placements.append(f"FUNDED ${alloc_by_pair[(c.ad_variant_id, c.scope_id)]}: {line}")
        elif creative_blocked_ads and c.ad_variant_id in creative_blocked_ads:
            vf = vision_findings.get(c.ad_variant_id, {})
            ineligible_or_blocked.append(
                f"CREATIVE_BLOCKED_CANNOT_GO_LIVE: {line} | vision_check={vf}"
            )
        elif not c.scope_eligible:
            ineligible_or_blocked.append(f"INELIGIBLE_SCOPE: {line}")
        elif c.secondary.status == "pending":
            pending_secondary.append(line)
        elif c.secondary.meets_limit is False:
            failed_secondary.append(line)
        else:
            passing_not_funded.append(line)

    ads_info = []
    for ad_id, ad in bundle.ads_by_id.items():
        if ad.ad_source == "peer" and not spec.requires_peer_analysis:
            continue
        m_info = media_index.get(ad.media_path, {})
        compact_media = {
            k: m_info[k]
            for k in ("media_type", "opening_scene", "product_demo_timestamps", "scene_summary", "visible_text_ocr", "audio_transcript")
            if m_info.get(k)
        }
        if spec.requires_video_segment_analysis and m_info.get("storyboard"):
            compact_media["storyboard"] = m_info["storyboard"]
        ad_entry: dict[str, Any] = {
            "ad_id": ad_id,
            "source": ad.ad_source,
            "copy": ad.ad_copy,
            "cta": ad.cta,
        }
        if compact_media:
            ad_entry["media"] = compact_media
        if ad_id in vision_findings:
            ad_entry["vision_crop"] = vision_findings[ad_id]
        ads_info.append(ad_entry)

    alloc_tot = sum(float(a.allocation_usd) for a in alloc_items)
    decision_headline = (
        f"FUNDED ${alloc_tot:g} across {len(alloc_items)} placement(s); ${unalloc:g} unallocated."
        if alloc_items
        else f"NO PLACEMENTS CAN GO LIVE TODAY ($0 allocated; full ${unalloc:g} remains unallocated)."
    )
    out: dict[str, Any] = {
        "case_id": req.case_id,
        "question": req.question,
        "as_of": req.as_of,
        "deadline": req.decision_deadline,
        "budget_usd": req.budget_usd,
        "decision_headline": decision_headline,
        "allocated_total_usd": alloc_tot,
        "unallocated_budget_usd": unalloc,
        "objective": req.objective,
        "secondary_rule": f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%",
        "asks": {
            "creative_rec": spec.requires_creative_rec,
            "new_brief": spec.requires_new_creative_brief,
            "proposed_test": spec.requires_proposed_test,
            "analyzed_test": spec.requires_analyzed_test,
        },
        "funded_placements": funded_placements,
        "passing_not_funded": passing_not_funded,
        "failed_secondary_limit": failed_secondary,
        "pending_secondary": pending_secondary,
        "ineligible_or_blocked": ineligible_or_blocked,
        "ads": ads_info,
    }
    if spec.fixed_bundle_mode:
        alloc_desc = ", ".join(f"{a.ad_variant_id} in {a.scope.scope_id} (${a.allocation_usd})" for a in alloc_items)
        out["fixed_bundle_decision_note"] = (
            f"Chosen discrete booking: {alloc_desc}; unallocated=${unalloc}. "
            "Check each standalone option vs scope/ad caps and per-market/combined secondary limits; "
            "report exact planned outcome and uninstall counts from the question."
        )
    if bundle.ab_comparisons:
        out["ab_comparisons"] = [
            {
                "comparison_id": ab.comparison_id,
                "all_arms_pooled_valid": ab.all_arms_pooled_valid,
                "arms": [
                    {
                        "arm_id": a.arm_id,
                        "ad_id": a.ad_id,
                        "deliveries": a.delivery_ids,
                        "pooling_valid": a.pooling_valid,
                        "spend": a.spend_usd,
                        "outcomes": a.qualifying_outcomes,
                        "cpo": a.cost_per_outcome,
                        "sec_n": a.secondary_numerator,
                        "sec_d": a.secondary_denominator,
                        "sec_pct": a.secondary_rate_pct,
                        "meets_limit": a.secondary_meets_limit,
                        "changed": a.changed_element,
                        "fixed": a.held_fixed,
                    }
                    for a in ab.arms
                ],
            }
            for ab in bundle.ab_comparisons
        ]
    if spec.requires_video_segment_analysis and bundle.video_segments:
        sorted_vs = sorted(
            bundle.video_segments,
            key=lambda v: (v.cta_per_100_playbacks or -1.0),
            reverse=True,
        )
        out["video_segments_ranked_by_cta_per_100"] = [
            f"{vs.segment_report_id} ({vs.ad_id}, {vs.timestamp_label}): "
            f"{vs.cta_clicks} CTA clicks / {vs.playbacks_at_start} starts = {vs.cta_per_100_playbacks} per 100 "
            f"(ended={vs.playbacks_at_end})"
            for vs in sorted_vs
        ]
    if test_feasibility:
        out["test_feasibility"] = {k: v for k, v in test_feasibility.items() if k != "all_quotes"}
        if test_feasibility.get("all_quotes"):
            out["test_quotes"] = test_feasibility["all_quotes"]
    if spec.requires_peer_analysis and bundle.peer_deliveries:
        peer_scope_map = {s.scope_id: s for s in bundle.peer_scopes}
        out["peer_deliveries"] = [
            {
                "id": d.delivery_id,
                "ad_id": d.ad_id,
                "region": peer_scope_map[d.scope_id].region if d.scope_id in peer_scope_map else None,
                "audience": peer_scope_map[d.scope_id].audience if d.scope_id in peer_scope_map else None,
                "spend": d.spend_usd,
                "outcomes": {k: v.count for k, v in bundle.outcome_reports.get(d.delivery_id, {}).items()},
            }
            for d in bundle.peer_deliveries
        ]
    return out


def _merge_comparisons(
    bundle: CaseEvidenceBundle,
    spec: QuestionSpec,
    llm_out: dict[str, Any],
    test_feasibility: dict[str, Any],
) -> list[dict[str, Any]]:
    comps: list[dict[str, Any]] = []
    llm_analyzed = {
        c.get("comparison_id"): c
        for c in (llm_out.get("analyzed_comparisons") or [])
        if isinstance(c, dict) and c.get("comparison_id")
    }

    for ab in bundle.ab_comparisons:
        la = llm_analyzed.get(ab.comparison_id, {})
        varied = [str(x) for x in (la.get("varied") or []) if str(x).strip()]
        if not varied:
            varied = [ab.arms[-1].changed_element[:160]] if ab.arms else ["creative variant"]
        held_fixed = [str(x) for x in (la.get("held_fixed") or []) if str(x).strip()]
        if not held_fixed:
            held_fixed = [ab.arms[0].held_fixed[:160]] if ab.arms else ["audience", "placement"]
        finding = str(la.get("finding") or "").strip()
        if not finding:
            arm_strs = []
            for a in ab.arms:
                arm_strs.append(
                    f"{a.arm_id} ({a.ad_id}): spend ${a.spend_usd:g}, outcomes={a.qualifying_outcomes}, "
                    f"CPO=${a.cost_per_outcome}, sec={a.secondary_rate_pct}% (meets_limit={a.secondary_meets_limit})"
                )
            finding = "; ".join(arm_strs)
        comps.append(
            {
                "status": "analyzed",
                "comparison_id": ab.comparison_id,
                "arms": [a.arm_id for a in ab.arms],
                "varied": varied,
                "held_fixed": held_fixed,
                "finding": finding,
            }
        )

    pt = llm_out.get("proposed_test")
    if isinstance(pt, dict) or bool(test_feasibility):
        pt = pt if isinstance(pt, dict) else {}
        arms = [str(x) for x in (pt.get("arms") or []) if str(x).strip()]
        if len(arms) < 2:
            arms = ["Control: current winning variant", "Treatment: proposed single edit"]
        varied = [str(x) for x in (pt.get("varied") or []) if str(x).strip()] or ["single creative change"]
        held_fixed = [str(x) for x in (pt.get("held_fixed") or []) if str(x).strip()] or [
            "audience",
            "placement",
            "offer",
            "CTA",
            "spend per arm",
        ]
        dec_rule = str(pt.get("decision_rule") or "").strip() or (
            f"Switch to treatment if {bundle.request.objective} improves and "
            f"{bundle.request.secondary_metric} stays {bundle.request.secondary_operator} "
            f"{bundle.request.secondary_limit_pct}% after both arms settle."
        )
        prop_obj: dict[str, Any] = {
            "status": "proposed",
            "comparison_id": None,
            "arms": arms,
            "varied": varied,
            "held_fixed": held_fixed,
        }
        if test_feasibility:
            for k in ("estimated_cost_usd", "available_for_test_usd", "fits_budget"):
                if k in test_feasibility:
                    prop_obj[k] = test_feasibility[k]
            if test_feasibility.get("fits_deadline") is not None:
                prop_obj["fits_deadline"] = test_feasibility["fits_deadline"]
        prop_obj["decision_rule"] = dec_rule
        comps.append(prop_obj)

    return comps


def _filter_ads_by_placement_approval(
    bundle: CaseEvidenceBundle,
    requirement: str,
    media_index: dict[str, dict[str, Any]],
) -> set[str]:
    """Return set of ad_ids that DO NOT satisfy a placement approval creative requirement."""
    candidate_ids = sorted({d.ad_id for d in bundle.deliveries if d.ad_id in bundle.ads_by_id})
    if not candidate_ids:
        return set()

    cand_payload = []
    for aid in candidate_ids:
        ad = bundle.ads_by_id[aid]
        m = media_index.get(ad.media_path, {})
        cand_payload.append(
            {
                "ad_id": aid,
                "media_path": ad.media_path,
                "ad_copy": ad.ad_copy,
                "cta": ad.cta,
                "media_summary": {
                    k: m[k]
                    for k in ("media_type", "scene_summary", "visible_text_ocr", "product_focus", "opening_scene")
                    if m.get(k)
                },
            }
        )

    prompt = (
        f"Placement approval requires the shipped creative to use: '{requirement}'.\n"
        f"Evaluate each candidate ad below and return ONLY JSON: "
        f'{{"approved_ad_ids": ["ad_XX", ...], "reason": "brief explanation"}}.\n'
        f"Approve ONLY ads whose copy, media_path, or visual media_summary clearly satisfies '{requirement}'.\n"
        f"Candidates:\n{json.dumps(cand_payload, ensure_ascii=False)}"
    )
    _, parsed = chat_ollama(
        [{"role": "user", "content": prompt}],
        model=config.TEXT_MODEL,
        expect_json=True,
        case_id=bundle.request.case_id,
        stage="placement_approval_filter",
        use_cache=True,
    )
    approved = {str(x) for x in ((parsed or {}).get("approved_ad_ids") or []) if str(x) in candidate_ids}
    if not approved:
        return set()  # fail-safe: don't block all if classifier returned empty unexpectedly
    return set(candidate_ids) - approved


def run_case(
    repo: DatasetRepository,
    req: MarketingRequest,
    media_index: dict[str, dict[str, Any]] | None = None,
) -> tuple[CaseOutputRecord, CaseTrace]:
    if media_index is None:
        media_index = _load_media_index()

    bundle = resolve_case_evidence(repo, req)
    spec = parse_question_spec(req, bundle.ad_limits)

    # Optional on-demand VLM check for storefront address / crop rules (e.g., case_638, case_639)
    vision_findings: dict[str, Any] = {}
    creative_blocked_ads: set[str] = set()
    if spec.required_location_check:
        candidate_ad_ids = {d.ad_id for d in bundle.deliveries}
        for ad_id in sorted(candidate_ad_ids):
            ad = bundle.ads_by_id.get(ad_id)
            if ad and ad.media_path.lower().endswith((".jpg", ".jpeg", ".png")):
                v_res = inspect_image_with_optional_crop(
                    ad.media_path,
                    spec.image_crop_top_pct,
                    spec.required_location_check,
                    req.case_id,
                )
                vision_findings[ad_id] = v_res
                full_ok = bool(v_res.get("full_image_matches_location", False))
                crop_ok = v_res.get("cropped_image_matches_location")
                if spec.image_locked_full and not full_ok:
                    creative_blocked_ads.add(ad_id)
                elif spec.image_crop_top_pct is not None and not full_ok and crop_ok is False:
                    creative_blocked_ads.add(ad_id)

    if spec.placement_approval_requirement:
        pa_blocked = _filter_ads_by_placement_approval(bundle, spec.placement_approval_requirement, media_index)
        creative_blocked_ads |= pa_blocked
        for bid in pa_blocked:
            vision_findings.setdefault(
                bid,
                {"placement_approval_rejected": True, "required": spec.placement_approval_requirement},
            )

    cohorts = compute_cohorts(bundle, spec)
    alloc_items, unalloc = compute_allocations(
        bundle, cohorts, spec, creative_blocked_ads=creative_blocked_ads
    )
    test_feasibility = compute_test_feasibility(bundle, spec, unalloc)

    dm_cohorts = [c for c in cohorts if c.scope_eligible] or cohorts
    decision_metrics = [
        DecisionMetricItem(
            ad_variant_id=c.ad_variant_id,
            scope=ScopeRef(scope_id=c.scope_id),
            spend_usd=c.spend_usd,
            qualifying_outcomes=c.qualifying_outcomes,
            primary=c.primary,
            secondary=c.secondary,
        )
        for c in dm_cohorts
    ]

    alloc_pairs = {(a.ad_variant_id, a.scope.scope_id) for a in alloc_items}
    base_refs = _build_base_evidence_refs(bundle, cohorts, alloc_pairs)
    ctx = _build_llm_context(
        bundle,
        spec,
        cohorts,
        alloc_items,
        unalloc,
        test_feasibility,
        media_index,
        vision_findings,
        creative_blocked_ads=creative_blocked_ads,
    )

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_SYNTHESIS_PROMPT},
        {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)},
    ]

    expected_alloc_tuples = [
        (a.ad_variant_id, a.scope.scope_id, float(a.allocation_usd)) for a in alloc_items
    ]

    repair_attempts = 0
    verifier_errors: list[str] = []
    record: CaseOutputRecord | None = None

    for attempt in range(config.MAX_REPAIR_ATTEMPTS + 1):
        _, llm_out = chat_ollama(
            messages,
            model=config.TEXT_MODEL,
            expect_json=True,
            case_id=req.case_id,
            stage="synthesis" if attempt == 0 else f"repair_{attempt}",
            use_cache=True,
        )
        llm_out = llm_out or {}

        # Build creative recommendations safely
        crec_items: list[CreativeRecommendationItem] = []
        for raw_cr in llm_out.get("creative_recommendations") or []:
            if not isinstance(raw_cr, dict):
                continue
            elem = str(raw_cr.get("element") or "").strip()
            prop = str(raw_cr.get("proposed_change") or "").strip()
            if not elem or not prop:
                continue
            ad_vid = raw_cr.get("ad_variant_id")
            if ad_vid is not None and ad_vid not in bundle.ads_by_id:
                ad_vid = None
            sid = raw_cr.get("source_id")
            if sid not in bundle.valid_source_ids or sid in bundle.future_excluded_source_ids:
                sid = None
            crec_items.append(
                CreativeRecommendationItem(
                    ad_variant_id=ad_vid,
                    element=elem,
                    reference=str(raw_cr["reference"]).strip() if raw_cr.get("reference") else None,
                    proposed_change=prop,
                    reason=str(raw_cr["reason"]).strip() if raw_cr.get("reason") else None,
                    source_id=sid,
                )
            )

        comparisons = _merge_comparisons(bundle, spec, llm_out, test_feasibility)

        # Merge base deterministic evidence_refs + grounded LLM extras
        merged_refs = list(base_refs)
        seen_sids = {r.source_id for r in merged_refs}
        for er in llm_out.get("extra_evidence_refs") or []:
            if not isinstance(er, dict):
                continue
            sid = str(er.get("source_id") or "").strip()
            det = str(er.get("detail") or "").strip()
            if (
                sid in bundle.valid_source_ids
                and sid not in bundle.future_excluded_source_ids
                and sid not in seen_sids
                and det
            ):
                seen_sids.add(sid)
                merged_refs.append(EvidenceRefItem(source_id=sid, detail=det))

        rationale = str(llm_out.get("rationale") or "").strip()
        if not rationale:
            if alloc_items:
                parts = [f"{a.ad_variant_id} in {a.scope.scope_id} (${a.allocation_usd})" for a in alloc_items]
                rationale = f"Allocate {', '.join(parts)}; leave ${unalloc} unallocated based on cutoff {req.as_of}."
            else:
                rationale = f"Leave the ${unalloc} budget unallocated because no eligible placement meets all requirements as of {req.as_of}."

        record = CaseOutputRecord(
            case_id=req.case_id,
            allocations_json=alloc_items,
            unallocated_budget_usd=unalloc,
            decision_metrics_json=decision_metrics,
            creative_recommendations_json=crec_items,
            comparisons_json=comparisons,
            evidence_refs_json=merged_refs,
            rationale=rationale,
        )

        verifier_errors = verify_case_output(
            record,
            bundle,
            cohorts,
            spec,
            expected_alloc_tuples,
            float(unalloc),
            test_feasibility,
        )
        if not verifier_errors:
            break
        repair_attempts += 1
        messages.append({"role": "assistant", "content": json.dumps(llm_out, ensure_ascii=False)})
        messages.append(
            {
                "role": "user",
                "content": (
                    "Fix the following validation errors and return corrected JSON only:\n- "
                    + "\n- ".join(verifier_errors)
                ),
            }
        )

    assert record is not None
    trace = CaseTrace(
        case_id=req.case_id,
        as_of=req.as_of,
        question_spec=spec,
        cohorts=cohorts,
        allocations=alloc_items,
        unallocated_budget_usd=unalloc,
        test_feasibility=test_feasibility,
        verifier_errors=verifier_errors,
        repair_attempts=repair_attempts,
        valid_source_ids_count=len(bundle.valid_source_ids),
        future_excluded_count=len(bundle.future_excluded_source_ids),
        output=record,
    )
    config.CASES_TRACE_DIR.mkdir(parents=True, exist_ok=True)
    (config.CASES_TRACE_DIR / f"{req.case_id}.json").write_text(
        trace.model_dump_json(indent=2),
        encoding="utf-8",
    )
    return record, trace
