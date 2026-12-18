# 02 · Question Archetypes & Request Constraints

Every row in `marketing_requests.csv` pairs structured CSV columns with a free-text `question` containing extra business rules, analytical sub-questions, or creative checks. `question_parser.py` extracts these into a typed `QuestionSpec` verified by deterministic regex guards.

---

## 1. Objective Modes

| Objective | Count (500) | Formula & Ranking | Variants Observed |
| --- | --- | --- | --- |
| `cost_per_outcome` | 418 | `spend_usd / qualifying_outcomes` (minimize) | Standard settled CPO; `outcomes == 0` -> undefined/unavailable |
| `max_confirmed_outcomes` | 30 | `qualifying_outcomes` (maximize within cap & limit) | May require tie-breaking or explaining volume vs limit failures |
| `net_value` | 52 | `(unit_value - incentive) * outcomes - spend` (maximize) | 1. CSV `outcome_value_usd` (36 cases)<br>2. Per-ad contribution in `question` (`case_36`, `case_44`)<br>3. Full-budget reservation projection with `ad_limits.reason` contribution terms & `incentive_cost_usd` (`case_59`) |

---

## 2. Constraint & Analytical Modifiers in `question`

1. **Shared Spend Caps Across Ads (`case_82`, etc.):**
   - Example: *"The shared cap covers ad_135 and ad_136 together. The shared cap published and effective on 2026-09-29 was $133. The shared cap published and effective on 2026-10-05 is $110."*
   - **Rule:** Parse all `(ad_ids, cap_usd, effective_on, published_on)` clauses; filter `published_on <= as_of AND effective_on <= as_of`; take the latest effective cap and enforce `sum(alloc for ad in ad_ids) <= shared_cap_usd`.

2. **Minimum Outcome / Sample Threshold (`case_43`, etc.):**
   - Example: *"Require at least 9 confirmed outcomes before funding an unproven option."*
   - **Rule:** Exclude any `(ad, scope)` whose confirmed `qualifying_outcomes < min_outcomes` from `allocations_json` (while still reporting it in `decision_metrics_json`).

3. **Full-Budget Mutually Exclusive Reservations & Projections (`case_59`):**
   - Example: *"The reservations are full-budget alternatives. Use at most one and leave the budget unallocated if neither offers positive net value. For each, project whole qualifying outcomes by multiplying its reservation price by historical outcomes per historical ad dollar and rounding down."*
   - **Rule:** Parse per-ad contribution from `ad_limits.reason` (respecting `effective_on <= as_of`), compute `projected_outcomes = floor(reservation_price * hist_outcomes / hist_spend)`, `projected_net_value = projected_outcomes * (contribution_per_order - incentive_cost_usd) - reservation_price`, report `status = "projected"`, choose at most one option with `net_value > 0` (and `meets_limit == true`), else leave `allocations_json = []`.

4. **Visual Asset / Storefront Address / Crop Production Rules (`case_638`, `case_639`, `case_122`, `case_446`):**
   - Example (`case_638`): Check address visible in storefront image; only top 76% crop is approved; if top 76% removes the wrong address -> eligible; if full image is locked (`case_639`) and shows wrong address -> ineligible (`allocations_json = []`).
   - **Rule:** When `question` mentions asset address/crop/production lock, invoke `gemma4:e4b` vision check on both the original image and the specified crop (`Pillow` crop in memory) and gate eligibility deterministically on the verified finding.

5. **Proposed A/B Test Cost & Deadline Feasibility (`case_122`, `case_636`, `case_637`):**
   - Example: *"A useful comparison requires at least $27 of media per arm... whether the budget and any stated review date support it."*
   - **Rule:** Compute `estimated_cost_usd = 2 * per_arm_usd + one_time_fee_usd`, `available_for_test_usd = unallocated_budget_usd`, `fits_budget = (available_for_test_usd >= estimated_cost_usd)`, and if a test review date/duration is given, `fits_deadline = (test_ready_date <= stated_deadline)`.

6. **Analytical Sub-Questions (Answered in `rationale`, `comparisons_json`, `creative_recommendations_json`):**
   - **Stress tests:** *"count one additional return in the same cohort"* (`(num + 1) / denom` or `(num + 1) / (denom + 1)` as specified), *"if one credited order were reversed"*, *"largest number of late orders tolerated under limit"* (`floor(limit_pct / 100 * denom)`).
   - **Rate translations:** *"claims per $100 of observed ad spend"*, *"no-show counts into attendance rates"*, *"share of observed order starts reaching delivery"*, *"percentage-point cushion / gap"*.
   - **Pending counterfactuals:** *"check whether tomorrow's pending variant would beat it if it cleared the limit"* (check arrival date vs `decision_deadline` and compare primary metric).
   - **Creative & Video Segments:** *"compare CTA clicks per 100 playbacks"*, *"propose opening edit with timestamp"*, *"read the actual peer creative... explain why peer performance cannot set a fair benchmark"*, *"give the client a creative brief"*.
   - **Ineligible / Archive Trap (`case_02`, `case_15`, `case_29`):** Explain why a strong-looking historical delivery in an `eligible = 0` or peer scope cannot receive budget.
