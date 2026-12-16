# 03 · Metric Math, Status State Machine & Budget Allocation Spec

## 1. Primary Metric Formulas

Let $S = \sum \text{spend\_usd}$ and $Q = \sum \text{qualifying\_outcomes}$ for a resolved `(ad_id, scope_id)` cohort at `reported_on <= as_of`.

1. **`cost_per_outcome`:**
   - If $Q > 0$ and outcome report is confirmed:
     $$\text{CPO} = \text{round}\left(\frac{S}{Q}, 2\right)$$
     `unit = "USD"`, `status = "confirmed"`.
   - If $Q == 0$ (confirmed zero): `value = null`, `status = "unavailable"` (division by zero; record `spend_usd` and `qualifying_outcomes = 0`).
   - If outcome report `count IS NULL`: `value = null`, `status = "pending"`.

2. **`max_confirmed_outcomes`:**
   - Value = $Q$ (integer/float), `unit = "count"`, `status = "confirmed"` (or `"pending"` / `"unavailable"` if outcome report is null/missing).

3. **`net_value`:**
   - **Historical mode:** Let $v$ be unit value (`req.outcome_value_usd` or per-ad contribution from `question`/`ad_limits`), and $c$ be `req.incentive_cost_usd` (default `0.0`).
     $$\text{Net Value} = \text{round}\big(Q \cdot (v - c) - S,\; 2\big)$$
     `unit = "USD"`, `status = "confirmed"`.
   - **Projected reservation mode (e.g. `case_59`):** Given reservation price $R$:
     $$Q_{\text{proj}} = \left\lfloor R \cdot \frac{Q}{S} \right\rfloor, \quad \text{Net Value}_{\text{proj}} = \text{round}\big(Q_{\text{proj}} \cdot (v - c) - R,\; 2\big)$$
     `unit = "USD"`, `status = "projected"`.

---

## 2. Secondary Metric Formulas & Limit Check

Let $N$ = `numerator`, $D$ = `denominator` from the latest `secondary_reports` row (`reported_on <= as_of`).

- **Confirmed:** When $N$ is not `NULL` and $D > 0$:
  $$\text{rate\_pct} = \text{round}\left(\frac{N}{D} \cdot 100,\; 2\right)$$
  - If `operator == "<="`: `meets_limit = (rate_pct <= limit_pct)` (checked on exact ratio `(N / D) * 100 <= limit_pct` to avoid rounding boundary bugs!).
  - If `operator == ">="`: `meets_limit = ((N / D) * 100 >= limit_pct)`.
  - `status = "confirmed"`.
- **Pending:** When $N$ is `NULL` -> `value = null`, `status = "pending"`, `meets_limit = null`.
- **Unavailable:** When no report exists at `<= as_of` or $D == 0$ -> `value = null`, `status = "unavailable"`, `meets_limit = null`.

---

## 3. Video Segment Metrics

For `video_segment_metrics` rows (`reported_on <= as_of`):
- Retention rate: `(playbacks_at_end / playbacks_at_start) * 100`
- CTA clicks per 100 playbacks: `round((cta_clicks / playbacks_at_start) * 100, 2)`
- Format timestamps in `creative_recommendations_json.reference` from milliseconds as `MM:SS–MM:SS` (or `MM:SS–MM:SS.s` if non-integer seconds like `3000`–`4000` -> `00:03–00:04`, `4000`–`7800` -> `00:04–00:07.8`).

---

## 4. Budget Allocation & Cap Resolution Algorithm

1. **Candidate Filtering:**
   - Scope must satisfy `case_id == req.case_id` AND `eligible == 1`.
   - Secondary metric must satisfy `status == "confirmed"` AND `meets_limit is True`.
   - Primary metric must be usable (`confirmed` or valid `projected`).
   - Apply any `QuestionSpec` gates: `qualifying_outcomes >= min_outcomes`, `creative_approved == True` (e.g., crop/address rules), and positive `net_value > 0` for `net_value` reservations.

2. **Per-Placement Cap Calculation:**
   - `scope_cap = scope.max_spend_usd` (if `None`, unbounded up to `budget_usd`).
   - `ad_cap = resolved_ad_limit.max_spend_usd` (if no `ad_limits` row exists at `<= as_of`, unbounded).
   - If `resolved_ad_limit.remaining_capacity == 0`, `ad_cap = 0.0`.
   - Effective `(ad, scope)` upper bound: `min(scope_cap, ad_cap)`. If `<= 0`, skip.

3. **Ranking by Objective:**
   - `cost_per_outcome`: ascending exact `S / Q` (tie-break: higher `Q`, lower secondary risk margin).
   - `net_value` (marginal / efficiency order, e.g. `case_12` / `case_27`): descending net contribution per dollar `(Net Value / S)` so higher-ROI scope fills first when budget is constrained! (Mutually exclusive full-budget mode selects single highest positive `Net Value`).
   - `max_confirmed_outcomes`: descending `Q / S` (outcomes per dollar) or `Q`, maximizing expected confirmed outcomes within budget and caps.

4. **Greedy Constrained Fill + Shared-Cap Enforcement:**
   - Iterate ranked eligible candidates `(ad_id, scope_id)`.
   - Track remaining global `budget_usd`, remaining `scope_cap[scope_id]`, and any `shared_cap[group_key]`.
   - Allocate `alloc = min(rem_budget, rem_scope_cap[scope_id], ad_cap, rem_shared_cap)`.
   - Note: In `sample_output.csv`, if one market already has a single winning ad, one allocation per eligible winning scope is produced; `unallocated_budget_usd = round(budget_usd - sum(allocs), 2)`.
   - **Invariant:** `sum(allocations_json[*].allocation_usd) + unallocated_budget_usd == budget_usd`. Proposed A/B test costs are **never** subtracted from `unallocated_budget_usd`.

---

## 5. Proposed A/B Test Feasibility

When `QuestionSpec` specifies test arm costs or deadlines:
- `estimated_cost_usd = 2 * per_arm_cost_usd + one_time_fees_usd`
- `available_for_test_usd = unallocated_budget_usd`
- `fits_budget = (available_for_test_usd >= estimated_cost_usd)`
- `fits_deadline`: computed from earliest launch date + delivery duration + secondary observation/outcome settlement window vs stated test deadline (`<=` -> `true`, `>` -> `false`).
