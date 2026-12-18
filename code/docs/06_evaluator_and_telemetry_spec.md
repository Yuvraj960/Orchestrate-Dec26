# 06 · Evaluator & Telemetry Specification

## 1. Evaluator Design (`code/evaluation/main.py`)

Reviews every case in `output.csv` together with its saved agent trace (`code/traces/cases/<case_id>.json`) across the three required pillars from `problem_statement.md`:

### Pillar A: Evidence (`checks.py`)
1. **Brief & Scope Coverage:** Campaign brief loaded; all eligible scopes (`eligible = 1`) and ineligible/peer scopes identified.
2. **Cutoff Compliance (Zero Future Leakage):** Every `source_id` in `evidence_refs_json` and in the agent trace has `reported_on <= req.as_of` (and `effective_on <= req.as_of` for `ad_limits`).
3. **Reference Integrity:** Every `source_id` in `evidence_refs_json` resolves to an actual record in `dataset/` belonging to the case/campaign (or peer benchmark).

### Pillar B: Reasoning (`checks.py` + `judge.py`)
1. **Metric Arithmetic Verification:** Recompute every `(ad_variant_id, scope_id)` primary and secondary metric independently from the DBs at `as_of` and assert `decision_metrics_json` matches within `0.02` rounding tolerance, with exact `status` (`confirmed`, `pending`, `unavailable`, `partial_window`, `projected`) and exact `meets_limit`.
2. **Comparison Validity:**
   - Analyzed `ab_tests` match `ab_tests.sqlite` at `reported_on <= as_of`; multi-delivery arms are pooled only when `assignment_method` supports pooling.
   - Proposed tests include `arms`, `varied`, `held_fixed`, `decision_rule`, plus accurate `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, and `fits_deadline` (when timing requested).
3. **Creative Grounding (`judge.py`):** Semantic check via `ollama / qwen3.5:4b` verifying that `creative_recommendations_json` references match `ads.sqlite` copy, `media_index.json`, or `video_segment_metrics.sqlite`, and that `rationale` addresses every sub-question asked in `req.question`.

### Pillar C: Decision (`checks.py`)
1. **Eligibility & Secondary Limit:** Every funded placement in `allocations_json` has `scope.eligible == 1`, `meets_limit is True`, and satisfies request-level constraints (e.g., min outcomes, crop/address approval).
2. **Budget & Cap Reconciliation:**
   - `sum(allocations) + unallocated_budget_usd == budget_usd`
   - Per-scope sum `<= scope.max_spend_usd`
   - Per-`(scope, ad)` allocation `<= resolved_ad_limit.max_spend_usd`
   - Shared-cap groups `<= resolved_shared_cap_usd`
3. **Objective Optimality:** Chosen placements optimize `cost_per_outcome`, `max_confirmed_outcomes`, or `net_value` given available caps.

### Verdict Rules (`code/evaluation/evaluation.md`)
- `PASS`: All deterministic checks pass AND semantic judge flags no unsupported claims or unanswered questions.
- `WARN`: All deterministic hard checks pass, minor non-critical omission or phrasing note from semantic judge.
- `FAIL`: Any deterministic Evidence, Reasoning, or Decision violation, or major semantic contradiction.

---

## 2. Synthetic Fault-Injection Tests (`tests/test_evaluator_fault_injection.py`)

Before trusting the evaluator on the 500 scored cases, inject known bugs into valid `sample_output.csv` rows and assert the evaluator flags `FAIL`:
1. Future-dated `source_id` (`reported_on > as_of`) -> Evidence `FAIL`
2. Allocation to `eligible == 0` scope -> Decision `FAIL`
3. Allocation exceeding `ad_limits` or `scope.max_spend_usd` -> Decision `FAIL`
4. Budget mismatch (`sum(allocations) + unallocated != budget_usd`) -> Decision `FAIL`
5. Wrong `meets_limit` flag or tampered primary metric -> Reasoning `FAIL`
6. Fabricated `source_id` -> Evidence `FAIL`

---

## 3. Token Usage & Cost Report (`code/evaluation/usage_report.md`)

Generated deterministically from `code/traces/usage_ledger.jsonl` for the exact final run that produced root `output.csv`:
- **Per-Model Breakdown:** Provider (`ollama` / `local`), model name (`qwen3.5:4b`, `gemma4:e4b`, `faster-whisper`), call count, input tokens (`prompt_eval_count`), output tokens (`eval_count`), total tokens, and estimated cost (`$0.00` for local Ollama/faster-whisper).
- **Overall Totals & Per-Request Averages:** Divided by `500` (the number of requests in the final run) as required by `problem_statement.md`.
