"""Deterministic + regex-verified parser for extra rules and test constraints in question & ad_limits."""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta

from schemas import AdLimitRecord, MarketingRequest, QuestionSpec, SharedCapRule


def _parse_date_str(text: str, default_year: int) -> str | None:
    m_iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if m_iso:
        return m_iso.group(1)
    m_mon = re.search(
        r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
        r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2})\b",
        text,
        re.IGNORECASE,
    )
    if m_mon:
        mon_map = {
            "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
            "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
            "august": 8, "aug": 8, "september": 9, "sep": 9, "october": 10, "oct": 10,
            "november": 11, "nov": 11, "december": 12, "dec": 12,
        }
        mnum = mon_map[m_mon.group(1).lower()]
        day = int(m_mon.group(2))
        return f"{default_year:04d}-{mnum:02d}-{day:02d}"
    return None


def parse_question_spec(
    req: MarketingRequest,
    resolved_ad_limits: dict[tuple[str, str], AdLimitRecord],
) -> QuestionSpec:
    q = req.question
    ql = q.lower()
    as_of = req.as_of
    default_year = int(as_of[:4])

    # 1. Minimum confirmed outcomes
    min_outcomes: int | None = None
    m_min = re.search(r"require at least (\d+) confirmed outcomes", ql)
    if m_min:
        min_outcomes = int(m_min.group(1))

    # 2. Shared caps with effective/published dates
    shared_caps: list[SharedCapRule] = []
    m_ads = re.search(r"shared cap covers (ad_\d+) and (ad_\d+) together", ql)
    if m_ads:
        ad_pair = [m_ads.group(1), m_ads.group(2)]
        cap_matches = re.findall(
            r"shared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:was|is) \$(\d+(?:\.\d+)?)",
            ql,
        )
        valid_caps = [(d, float(val)) for d, val in cap_matches if d <= as_of]
        if valid_caps:
            eff_date, cap_val = max(valid_caps, key=lambda x: x[0])
            shared_caps.append(
                SharedCapRule(
                    ad_ids=ad_pair,
                    cap_usd=cap_val,
                    effective_on=eff_date,
                    published_on=eff_date,
                )
            )

    # 3. Per-ad unit contribution values (from question or ad_limits.reason)
    per_ad_unit_value: dict[str, float] = {}
    # Pattern: "effective on YYYY-MM-DD are $22 per qualifying unit for ad_09 and $25 for ad_11"
    for m_block in re.finditer(
        r"published and effective on (\d{4}-\d{2}-\d{2})\s+(?:are|is)\s+([^.]+)",
        ql,
    ):
        eff_d, body = m_block.group(1), m_block.group(2)
        if eff_d <= as_of:
            for m_pair in re.finditer(r"\$(\d+(?:\.\d+)?)(?:\s+per\s+qualifying\s+\w+)?\s+for\s+(ad_\d+)", body):
                per_ad_unit_value[m_pair.group(2)] = float(m_pair.group(1))

    # Also check resolved ad_limits.reason for "Contribution is $9.20 per qualifying order"
    for (_, ad_id), al in resolved_ad_limits.items():
        m_contrib = re.search(r"contribution is \$(\d+(?:\.\d+)?)\s+per\s+qualifying", al.reason.lower())
        if m_contrib and ad_id not in per_ad_unit_value:
            per_ad_unit_value[ad_id] = float(m_contrib.group(1))

    # 4. Mutually exclusive / reservation projection modes
    mutually_exclusive = bool(
        re.search(
            r"full-budget alternatives|use at most one|book at most one complete block|no partial placement",
            ql,
        )
    )
    projected_mode = bool(
        re.search(
            r"project whole qualifying outcomes|divide its quoted budget by the historical spend",
            ql,
        )
    )

    # 5. Test pricing & fees (from question and resolved ad_limits)
    per_arm_cost: float | None = None
    one_time_fee = 0.0
    m_arm = re.search(
        r"\$(\d+(?:\.\d+)?)(?:\s+of\s+media\s+(?:for each|per)\s+arm|[-\s]+per[-\s]+arm)",
        ql,
    )
    if m_arm:
        per_arm_cost = float(m_arm.group(1))
    m_fee = re.search(r"one-time\s+\$(\d+(?:\.\d+)?)\s+(?:setup|production|readout)?\s*fee", ql)
    if m_fee:
        one_time_fee = float(m_fee.group(1))

    # 6. Test deadline / timing mentions
    test_deadline: str | None = None
    m_td = re.search(
        r"(?:result|settle|settled result|reviews?)\s+(?:by|before)\s+([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2})",
        q,
        re.IGNORECASE,
    )
    if m_td:
        test_deadline = _parse_date_str(m_td.group(1), default_year)
    else:
        m_td2 = re.search(r"([A-Za-z]+\s+\d{1,2})\s+result deadline", q, re.IGNORECASE)
        if m_td2:
            test_deadline = _parse_date_str(m_td2.group(1), default_year)

    # 7. Image crop / production lock rules
    crop_top_pct: float | None = None
    m_crop = re.search(r"display only the top (\d+(?:\.\d+)?)% of the image", ql)
    if m_crop:
        crop_top_pct = float(m_crop.group(1))
    image_locked_full = "must run in full because production is locked" in ql
    req_loc: str | None = None
    if "address visible in the asset" in ql or "shows the correct location" in ql:
        m_loc = re.search(r"The\s+([A-Z][A-Za-z0-9,\s]+?)\s+Amul parlour", q)
        req_loc = m_loc.group(1).strip() if m_loc else "address"

    # 7b. Placement approval creative requirement
    placement_req: str | None = None
    m_pa = re.search(r"placement approval requires the shipped creative to use ([^.]+)\.", ql)
    if m_pa:
        placement_req = m_pa.group(1).strip()

    # 7c. Fixed discrete booking options / bundle mode (e.g., case_293, case_442)
    fixed_bundle_mode = "fixed booking options" in ql and "two-market bundle" in ql
    per_market_sec_limit: float | None = None
    m_pm = re.search(r"(\d+(?:\.\d+)?)%\s+uninstall cap in every funded market", ql)
    if m_pm:
        per_market_sec_limit = float(m_pm.group(1))

    # 8. Feature flags
    requires_creative_rec = any(
        k in ql
        for k in [
            "propose",
            "recommend a",
            "creative brief",
            "opening",
            "draft creative",
            "test",
            "follow-up",
            "which still",
            "new creative",
        ]
    )
    requires_new_creative_brief = "creative brief" in ql or "new creative" in ql
    requires_proposed_test = bool(
        re.search(
            r"\bpropose\b|design a|recommend a test|recommend an a/b test|follow-up|"
            r"how would you test|test the second variant|assess a separate test|"
            r"experiment|a/b design|draft a controlled test|sketch the two-arm|"
            r"future test|for a test|evaluate the result|what to test",
            ql,
        )
    )
    requires_analyzed_test = any(
        k in ql
        for k in [
            "completed",
            "finished test",
            "historical test",
            "two delivered cuts",
            "two delivery blocks",
            "what did the",
            "ab-test",
            "credits a single creative edit",
            "credits one creative",
        ]
    )
    requires_video_seg = any(
        k in ql for k in ["timestamp", "cta clicks per 100", "opening-shot", "opening edit", "pickup-time selector"]
    )
    requires_peer = any(k in ql for k in ["peer", "meesho", "benchmark", "past campaign"])

    return QuestionSpec(
        min_confirmed_outcomes=min_outcomes,
        per_ad_unit_value_usd=per_ad_unit_value,
        shared_caps=shared_caps,
        mutually_exclusive_full_budget=mutually_exclusive,
        projected_reservation_mode=projected_mode,
        per_arm_test_cost_usd=per_arm_cost,
        one_time_test_fee_usd=one_time_fee,
        test_deadline=test_deadline,
        requires_creative_rec=requires_creative_rec,
        requires_new_creative_brief=requires_new_creative_brief,
        requires_proposed_test=requires_proposed_test,
        requires_analyzed_test=requires_analyzed_test,
        requires_video_segment_analysis=requires_video_seg,
        requires_peer_analysis=requires_peer,
        image_crop_top_pct=crop_top_pct,
        image_locked_full=image_locked_full,
        required_location_check=req_loc,
        placement_approval_requirement=placement_req,
        fixed_bundle_mode=fixed_bundle_mode,
        per_market_secondary_limit_pct=per_market_sec_limit,
    )


def parse_ad_limit_test_quotes(
    bundle_limits: list[AdLimitRecord],
    as_of: str,
    test_deadline: str | None,
) -> list[dict]:
    """Parse structured test-slot quotes embedded inside resolved ad_limits.reason."""
    quotes: list[dict] = []
    default_year = int(as_of[:4])

    for al in bundle_limits:
        if al.effective_on > as_of or al.reported_on > as_of:
            continue
        txt = al.reason
        tl = txt.lower()
        if "not a per-arm test fee" in tl:
            continue

        # Multi-slot pattern (e.g., case_433: "Standard costs $28 total... Accelerated costs $22 total...")
        if "standard costs" in tl or "accelerated costs" in tl:
            start_d = None
            m_start = re.search(r"Start ([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2})", txt)
            if m_start:
                start_d = _parse_date_str(m_start.group(1), default_year)
            m_rev = re.search(r"allow (\w+) more days after delivery", tl)
            rev_days = _word_to_int(m_rev.group(1)) if m_rev else 2

            for slot_name in ("Standard", "Accelerated"):
                m_slot = re.search(
                    rf"{slot_name}\s+costs\s+\$(\d+(?:\.\d+)?)\s+total[^.]*",
                    txt,
                    re.IGNORECASE,
                )
                if m_slot:
                    frag = m_slot.group(0)
                    cost_total = float(m_slot.group(1))
                    m_need = re.search(r"(?:needs|takes)\s+(\d+)(?:\s+(?:assigned\s+users|unique[^,]*?))?\s+per\s+arm", frag, re.I)
                    m_avail = re.search(r"has\s+(\d+)\s+(?:approved\s+unique\s+users|available)\s+per\s+arm", frag, re.I)
                    m_rate = re.search(r"delivers?\s+(\d+)\s+per\s+arm\s+per\s+day", frag, re.I)
                    needed = int(m_need.group(1)) if m_need else None
                    avail = int(m_avail.group(1)) if m_avail else None
                    rate = int(m_rate.group(1)) if m_rate else None
                    capacity_ok = (avail >= needed) if (avail is not None and needed is not None) else True
                    result_date = None
                    if start_d and needed and rate:
                        deliv_days = math.ceil(needed / rate)
                        dt = datetime.strptime(start_d, "%Y-%m-%d") + timedelta(days=deliv_days + rev_days)
                        result_date = dt.strftime("%Y-%m-%d")
                    fits_dl = (result_date <= test_deadline) if (result_date and test_deadline) else None
                    quotes.append(
                        {
                            "slot_name": slot_name,
                            "source_id": al.limit_id,
                            "estimated_cost_usd": cost_total,
                            "capacity_ok": capacity_ok,
                            "result_date": result_date,
                            "fits_deadline": fits_dl,
                            "needed_per_arm": needed,
                            "available_per_arm": avail,
                            "per_day_per_arm": rate,
                        }
                    )
            continue

        # Single-slot quote inside ad_limits.reason (case_88, case_138)
        m_media = re.search(r"(?:media(?:\s+floor)?\s+is\s+)\$(\d+(?:\.\d+)?)\s+(?:for each|per)\s+arm", tl)
        if m_media:
            per_arm = float(m_media.group(1))
            setup = 0.0
            m_setup = re.search(r"(?:setup|readout)\s+(?:is|charge)\s+\$(\d+(?:\.\d+)?)", tl)
            if m_setup:
                setup = float(m_setup.group(1))
            total_cost = 2.0 * per_arm + setup

            start_d = None
            m_slot_d = re.search(r"test slot is ([A-Za-z]+\s+\d{1,2}|\d{4}-\d{2}-\d{2})", txt, re.I)
            m_begins = re.search(r"begins\s+(\d{4}-\d{2}-\d{2})", txt, re.I)
            if m_slot_d:
                start_d = _parse_date_str(m_slot_d.group(1), default_year)
            elif m_begins:
                start_d = m_begins.group(1)

            m_need = re.search(r"(?:book|takes)\s+(\d+)\s+(?:distinct|unique)", tl)
            m_avail = re.search(r"(\d+)\s+available\s+per\s+arm", tl)
            m_rate = re.search(r"(?:(\d+)\s+(?:assigned|assign)\s+per\s+arm\s+(?:per|each)\s+day|(?:assign|assigned)\s+(\d+)\s+per\s+arm\s+(?:per|each)\s+day)", tl)
            m_rev = re.search(r"allow\s+(\w+)\s+days\s+after\s+delivery", tl)

            needed = int(m_need.group(1)) if m_need else None
            avail = int(m_avail.group(1)) if m_avail else None
            rate = int(m_rate.group(1) or m_rate.group(2)) if m_rate else None
            rev_days = _word_to_int(m_rev.group(1)) if m_rev else 2
            capacity_ok = (avail >= needed) if (avail is not None and needed is not None) else True

            result_date = None
            if start_d and needed and rate:
                deliv_days = math.ceil(needed / rate)
                dt = datetime.strptime(start_d, "%Y-%m-%d") + timedelta(days=deliv_days + rev_days)
                result_date = dt.strftime("%Y-%m-%d")
            fits_dl = (result_date <= test_deadline) if (result_date and test_deadline) else None
            quotes.append(
                {
                    "slot_name": "default",
                    "source_id": al.limit_id,
                    "estimated_cost_usd": total_cost,
                    "capacity_ok": capacity_ok,
                    "result_date": result_date,
                    "fits_deadline": fits_dl,
                    "needed_per_arm": needed,
                    "available_per_arm": avail,
                    "per_day_per_arm": rate,
                }
            )
    return quotes


def _word_to_int(token: str) -> int:
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
    t = token.strip().lower()
    if t.isdigit():
        return int(t)
    return words.get(t, 2)
