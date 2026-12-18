# 05 · Output Contract (`output.csv`) & Worked Examples

## 1. File-Level Requirements

- **Path:** `output.csv` at repository root (`./output.csv`).
- **Encoding & Line Endings:** UTF-8 (no BOM), LF (`\n`).
- **Row Count:** 1 header row + **500 data rows** (exact 1:1 match with `dataset/marketing_requests.csv` `case_id`s).
- **JSON Cells:** Compact, single-line JSON (`json.dumps(..., separators=(",", ":"), ensure_ascii=False)`) representing an **array of objects** (`[]` if empty).
- **Null vs Zero:** Use JSON `null` for `pending` / `unavailable` / undefined values; use numeric `0` for confirmed zero counts/allocations.

## 2. Exact Column Header

```text
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

---

## 3. Per-Column JSON Schemas

### `allocations_json`
```json
[
  {"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 55}
]
```
- Empty `[]` when no placement clears eligibility, secondary limit, and caps (e.g., `case_13`, `case_34`).

### `decision_metrics_json`
```json
[
  {
    "ad_variant_id": "ad_12",
    "scope": {"scope_id": "scope_110"},
    "spend_usd": 72.0,
    "qualifying_outcomes": 8,
    "primary": {"name": "cost_per_outcome", "value": 9.0, "unit": "USD", "status": "confirmed"},
    "secondary": {
      "name": "seven_day_uninstall_rate",
      "value": 4.0,
      "unit": "percent",
      "status": "confirmed",
      "operator": "<=",
      "limit": 10.0,
      "meets_limit": true
    }
  }
]
```
- Valid `status` values: `"confirmed"`, `"pending"`, `"unavailable"`, `"partial_window"`, `"projected"`.
- `meets_limit`: `true`, `false`, or `null`.
- Include `numerator` and `denominator` on `secondary` when helpful for auditability (as in `case_636`, `case_637`).

### `creative_recommendations_json`
```json
[
  {
    "ad_variant_id": "ad_13",
    "element": "video opening",
    "reference": "00:03–00:04",
    "proposed_change": "Open with the phone shot and the on-screen line “Order ahead in the app.”",
    "reason": "The phone shot gives viewers a clear next step. Test it up front and measure completed orders.",
    "source_id": "video-segment_02"
  }
]
```
- Use `"ad_variant_id": null` when proposing a brand-new creative rather than editing an existing ad.
- Include `"reference"` (timestamp `MM:SS–MM:SS`, image detail, or copy quote) and `"source_id"` whenever grounded in a specific record.

### `comparisons_json`
- **Analyzed completed test:**
```json
[
  {
    "status": "analyzed",
    "comparison_id": "ab-test_01",
    "arms": ["arm_01", "arm_02"],
    "varied": ["video attached versus text only"],
    "held_fixed": ["copy", "CTA", "offer", "audience", "placement", "spend"],
    "finding": "Video was cheaper at $6 per fulfilled order, but 12% uninstalls missed the 10% limit. Text passed at 4% and cost $9 per order."
  }
]
```
- **Proposed future test (with optional cost/deadline feasibility fields when requested):**
```json
[
  {
    "status": "proposed",
    "comparison_id": null,
    "arms": ["A: ad_139 current", "B: ad_139 with expected-output check"],
    "varied": ["Wording of verification instruction"],
    "held_fixed": ["Opening line", "Video", "CTA", "Audience", "Dates", "Media budget per arm"],
    "estimated_cost_usd": 50,
    "available_for_test_usd": 60,
    "fits_budget": true,
    "fits_deadline": true,
    "decision_rule": "Switch to B if verified workflows cost less and failures stay <= 6% after both arms settle."
  }
]
```
- Include `"fits_deadline"` **only** when the request specifies a deadline/timing constraint for the test result (`dataset/output_json.md`).

### `evidence_refs_json`
```json
[
  {"source_id": "case_01", "detail": "$180 remaining and 10% maximum uninstall rate"},
  {"source_id": "outcome-report_02", "detail": "Video produced 12 qualifying Boston orders"}
]
```
- Valid `source_id` formats: `case_XX`, `scope_XX`, `ad_XX`, `ad-limit_XX`, `delivery_XX`, `outcome-report_XX`, `secondary-report_XX`, `ab-test_XX`, `video-segment_XX`, or `campaign_XX`.

### `rationale`
- Concise plain-text summary answering the client's objective, secondary limit check, cutoff/pending status, cap constraints, and any creative/test/stress-test sub-questions.
