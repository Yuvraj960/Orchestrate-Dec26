"""Ollama semantic judge auditing question completeness, creative grounding, and A/B isolation."""

from __future__ import annotations

import json
from typing import Any

import config
from cutoff_resolver import resolve_case_evidence
from data_loader import DatasetRepository
from llm_client import chat_ollama
from prompts import SYSTEM_JUDGE_PROMPT
from schemas import CaseOutputRecord, MarketingRequest


def run_semantic_judge(
    repo: DatasetRepository,
    req: MarketingRequest,
    output: CaseOutputRecord,
    media_index: dict[str, dict[str, Any]],
) -> tuple[str, list[str]]:
    bundle = resolve_case_evidence(repo, req)
    ads_ctx = []
    for a in bundle.ads_by_id.values():
        m = media_index.get(a.media_path, {})
        compact_m = {
            k: m[k]
            for k in ("media_type", "opening_scene", "product_demo_timestamps", "scene_summary", "visible_text_ocr")
            if m.get(k)
        }
        ads_ctx.append(
            {
                "ad_id": a.ad_id,
                "ad_source": a.ad_source,
                "ad_copy": a.ad_copy,
                "cta": a.cta,
                "media_summary": compact_m,
            }
        )
    payload = {
        "case_id": req.case_id,
        "as_of": req.as_of,
        "question": req.question,
        "ads": ads_ctx,
        "video_segments": [
            {
                "id": vs.segment_report_id,
                "ad_id": vs.ad_id,
                "timestamp": vs.timestamp_label,
                "starts": vs.playbacks_at_start,
                "ends": vs.playbacks_at_end,
                "cta_clicks": vs.cta_clicks,
                "cta_per_100": vs.cta_per_100_playbacks,
            }
            for vs in bundle.video_segments
        ],
        "ab_comparisons": [
            {
                "comparison_id": ab.comparison_id,
                "all_arms_pooled_valid": ab.all_arms_pooled_valid,
                "arms": [
                    {
                        "arm_id": a.arm_id,
                        "ad_id": a.ad_id,
                        "spend_usd": a.spend_usd,
                        "outcomes": a.qualifying_outcomes,
                        "cpo": a.cost_per_outcome,
                        "sec_rate": a.secondary_rate_pct,
                        "meets_limit": a.secondary_meets_limit,
                        "changed_element": a.changed_element,
                    }
                    for a in ab.arms
                ],
            }
            for ab in bundle.ab_comparisons
        ],
        "agent_output": {
            "allocations": [a.model_dump() for a in output.allocations_json],
            "unallocated_budget_usd": output.unallocated_budget_usd,
            "decision_metrics": [
                {
                    "ad": d.ad_variant_id,
                    "scope": d.scope.scope_id,
                    "spend": d.spend_usd,
                    "outcomes": d.qualifying_outcomes,
                    "primary": d.primary.value,
                    "sec": d.secondary.value,
                    "meets_limit": d.secondary.meets_limit,
                }
                for d in output.decision_metrics_json
            ],
            "creative_recommendations": [c.model_dump() for c in output.creative_recommendations_json],
            "comparisons": output.comparisons_json,
            "rationale": output.rationale,
        },
    }
    _, parsed = chat_ollama(
        [
            {"role": "system", "content": SYSTEM_JUDGE_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        model=config.JUDGE_MODEL,
        expect_json=True,
        case_id=req.case_id,
        stage="eval_judge",
        use_cache=True,
        num_ctx=16384,
    )
    if not parsed:
        return "WARN", ["Semantic judge returned empty response."]
    verdict = str(parsed.get("verdict", "PASS")).upper()
    if verdict not in ("PASS", "WARN", "FAIL"):
        verdict = "WARN"
    issues = [str(x) for x in (parsed.get("issues") or []) if str(x).strip()]
    return verdict, issues
