# 01 · Data Dictionary, Join Graph & Cutoff Semantics

## 1. Input Inventory (`dataset/`)

| File | Records | Primary / Lookup Key | Notes |
| --- | --- | --- | --- |
| `marketing_requests.csv` | 500 | `case_id` | Scored requests (`cost_per_outcome`: 418, `net_value`: 52, `max_confirmed_outcomes`: 30) |
| `sample_marketing_requests.csv` | 37 | `case_id` | Calibration cases (`case_01`–`case_35`, `case_636`, `case_637`); 0 overlap with scored |
| `sample_output.csv` | 37 | `case_id` | Worked ground-truth reference outputs |
| `campaign_briefs/*.md` | 30 | `campaign_id` (inside file) | Goals, target audience, qualifying outcome, total budget, testing allowance, deadline |
| `case_scopes.sqlite` | 1,239 | `scope_id` | Client scopes (`case_id` non-null; `eligible` in `{0, 1}`; `max_spend_usd`) & peer scopes (`case_id IS NULL`) |
| `ads.sqlite` | 221 | `ad_id` | `campaign_id`, `ad_copy`, `cta`, `media_path`, `ad_source` (`campaign` \| `peer`), `brand` |
| `ad_limits.sqlite` | 792 | `limit_id` | `(scope_id, ad_id)` limits (`max_spend_usd`, `remaining_capacity`, `effective_on`, `reported_on`, `reason`) |
| `delivery_report.sqlite` | 2,155 | `delivery_id` | `scope_id`, `ad_id`, `delivery_date`, `impressions`, `clicks`, `interactions`, `video_starts`, `spend_usd` |
| `outcome_reports.sqlite` | 4,571 | `report_id` | `delivery_id`, `event`, `stage` (`funnel` \| `outcome`), `count`, `reported_on`, `settles_on`, `measurement_definition` |
| `secondary_reports.sqlite` | 2,193 | `report_id` | `delivery_id`, `metric`, `numerator`, `denominator`, `window_days`, `reported_on`, `settles_on` |
| `ab_tests.sqlite` | 210 (98 comps) | `(comparison_id, arm_id, delivery_id)` | `assignment_method`, `changed_element`, `held_fixed`, `reported_on` |
| `video_segment_metrics.sqlite` | 594 | `segment_report_id` | `delivery_id`, `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks`, `reported_on` |
| `media/` | 88 files | `media_path` (from `ads.sqlite`) | 60 `.jpg` images, 28 `.mp4` videos |

---

## 2. Join Graph

```text
marketing_requests (case_id, campaign_id)
  ├── campaign_briefs/*.md   via campaign_id
  ├── ads                    via campaign_id  (ad_source = 'campaign' | 'peer')
  └── case_scopes            via case_id      (plus peer scopes where case_id IS NULL)
        ├── ad_limits        via scope_id (+ ad_id)
        └── delivery_report  via scope_id (+ ad_id)
              ├── outcome_reports        via delivery_id
              ├── secondary_reports      via delivery_id
              ├── ab_tests               via delivery_id
              └── video_segment_metrics  via delivery_id
```

### Peer Ad Discovery
Peer ads (`ads.ad_source = 'peer'`) have deliveries tied to `case_scopes` rows where `case_id IS NULL`. To retrieve peer deliveries for a request's `campaign_id`, join `ads` (filtered by `campaign_id = req.campaign_id AND ad_source = 'peer'`) -> `delivery_report` -> `case_scopes` (where `case_id IS NULL`), plus `outcome_reports` and `secondary_reports` at `reported_on <= as_of`.

---

## 3. Critical Cutoff & Snapshot Rules (Verified from Data Audit)

1. **Strict `as_of` Leakage Prevention:**
   - Audited counts of future-dated records in scored cases (`> as_of`): `outcome_reports = 54`, `secondary_reports = 11`, `ad_limits = 184`.
   - Every query MUST enforce `reported_on <= req.as_of` (ISO `YYYY-MM-DD` string comparison is exact for ISO-8601 dates).
   - `delivery_report` MUST also satisfy `delivery_date <= req.as_of`.
   - `ad_limits` MUST satisfy **both** `reported_on <= req.as_of` AND `effective_on <= req.as_of`.

2. **Snapshot Resolution (`outcome_reports` & `secondary_reports`):**
   - Multiple `reported_on` rows exist for the same `(delivery_id, event)` (167 pairs) and `(delivery_id, metric)` (76 pairs).
   - **Rule:** After filtering `reported_on <= as_of`, select the **single latest row** ordered by `reported_on DESC, report_id DESC`.
   - Why: Later signed reviews explicitly replace earlier cumulative snapshots (e.g., `outcome-report_2059`: *"Signed review replacing the cumulative snapshot..."*), or settle previously `pending` (`count IS NULL`) reports into confirmed integers (`0` or `> 0`).
   - **Confirmed zero vs Pending:**
     - `count == 0` / `numerator == 0` with `settles_on IS NULL` -> `status = "confirmed"`, value `0`.
     - `count IS NULL` / `numerator IS NULL` (typically `settles_on` populated) -> `status = "pending"`, value `null`, `meets_limit = null`.
     - Missing report or `denominator == 0` -> `status = "unavailable"`, value `null`, `meets_limit = null`.

3. **`ad_limits` Resolution (194 Multi-Row Pairs):**
   - A `(scope_id, ad_id)` pair can have a sequence: provisional limit -> updated operations approval (possibly `$0` / `remaining_capacity = 0`) -> future next release (`effective_on > as_of`).
   - **Rule:** Filter `reported_on <= as_of AND effective_on <= as_of`, then take the latest row by `effective_on DESC, reported_on DESC, limit_id DESC`.
   - When `max_spend_usd == 0.0` or `remaining_capacity == 0`, that placement cannot receive new spend (`effective_cap = 0`).

4. **Funnel vs Outcome Events:**
   - `outcome_reports.stage` is either `'funnel'` (clicks, installs, form submits, scheduled orders) or `'outcome'` (matching `req.success_event`).
   - Primary metric calculations MUST use only `stage = 'outcome'` and `event = req.success_event`. Funnel events serve as diagnostic context (or explain why click/install leaders fail on confirmed outcomes).

5. **Partial Reporting Windows (`measurement_definition`):**
   - Some `outcome_reports` carry partial-day or truncated reporting windows in `measurement_definition` (e.g., *"covers one complete day and only the first six hours of the following day"* or *"Reporting window 2026-03-04 through 2026-03-10"*).
   - If a metric relies on such a report, flag `status = "partial_window"` and never treat a partial-window funnel or unaligned window as equivalent to a settled full-window benchmark.

6. **Multi-Delivery `(scope_id, ad_id)` & `ab_tests` Pooling:**
   - 10 scored `(scope_id, ad_id)` pairs have multiple `delivery_report` rows; 14 `ab_tests` arms span multiple deliveries.
   - Check `ab_tests.assignment_method` before pooling:
     - **Valid to pool:** mutually exclusive / disjoint subjects on the same roster and matched audit window (`ab-test_412`).
     - **Invalid to pool:** refill/expansion deliveries using unlinked rosters, audience expansion, or legacy CRM overlaps (`ab-test_219`, `ab-test_52`, `ab-test_541`, `ab-test_596`). Report the contaminated refill block separately and do not credit the combined lift cleanly.
