# PLAN.md — Phased Implementation Roadmap (Pre-Development)

> **Note:** Starter roadmap only. No code implementation has started. Check off and refine each phase as decisions in `DECISIONS.md` are finalized.

---

## Phase 1: Deep Data & Sample Audit (No Production Code Yet)
- [ ] Inspect all 37 `sample_marketing_requests.csv` + `sample_output.csv` pairs to reverse-engineer exact edge cases:
  - Multiple `reported_on` snapshots (`outcome_reports`, `secondary_reports`, `ad_limits`)
  - `funnel` vs `outcome` rows and `measurement_definition` differences
  - `net_value` formula (with `outcome_value_usd`, `incentive_cost_usd`, and per-ad values in `question`)
  - `max_confirmed_outcomes` tie-breaking and allocation behavior
  - `ad_limits.remaining_capacity` vs `max_spend_usd`
  - Multi-delivery pooling in `ab_tests.sqlite`
  - `partial_window`, `unavailable`, `pending`, `projected` status usage in `decision_metrics_json`
  - Proposed test cost & deadline feasibility (`estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, `fits_deadline`)
- [ ] Catalog all prompt/question archetypes across the 500 rows in `dataset/marketing_requests.csv`.
- [ ] Finalize open ADRs in `DECISIONS.md` (especially model provider choice and media caching).

## Phase 2: Deterministic Data & Metric Core (`code/`)
- [ ] Build typed SQLite & brief loader with strict `as_of` filtering (`reported_on <= as_of`, `effective_on <= as_of`).
- [ ] Build deterministic metric engine for `cost_per_outcome`, `max_confirmed_outcomes`, `net_value`, and secondary metric rates (`<=` / `>=`).
- [ ] Build deterministic `ab_tests` and `video_segment_metrics` aggregators.
- [ ] Build deterministic budget allocator & cap checker.
- [ ] Unit-test deterministic engine against all 37 `sample_output.csv` ground-truth numbers.

## Phase 3: Multimodal Creative Pipeline (`code/`)
- [ ] Inspect how `ads.sqlite` + `dataset/media/` (60 images, 28 videos) map to sample creative recommendations.
- [ ] Implement media analysis & caching (visual description, OCR, audio transcript, timestamped video shots aligned with `video_segment_metrics`).
- [ ] Ensure media cache generation tracks token usage if an LLM/VLM is used.

## Phase 4: Agent Orchestration & Output Synthesis (`code/main.py`)
- [ ] Implement question constraint parser (extracting question-specific rules, test pricing, deadlines, and analytical questions).
- [ ] Implement structured LLM synthesis for `creative_recommendations_json`, `comparisons_json`, `evidence_refs_json`, and `rationale`.
- [ ] Add deterministic post-generation verifier (re-checking budget sum, JSON validity, `source_id` existence, cutoff compliance, and metric consistency) with bounded retry on failure.
- [ ] Run on all 37 samples and compare output against `dataset/sample_output.csv`.

## Phase 5: Evaluator & Usage Telemetry (`code/evaluation/main.py`)
- [ ] Implement deterministic + semantic evaluator covering Evidence, Reasoning, and Decision per `case_id`.
- [ ] Verify evaluator scores 37/37 on `sample_output.csv` and catches synthetic failure injections (e.g., future leakage, cap violation, wrong math, unsupported creative claims).
- [ ] Implement telemetry aggregator generating `code/evaluation/usage_report.md`.

## Phase 6: Full 500-Case Run & Packaging
- [ ] Run `python3 code/main.py` to generate root `output.csv` (500 rows, UTF-8, LF).
- [ ] Run `code/evaluation/main.py` on the full run's traces + `output.csv` to generate `code/evaluation/evaluation.md` and `code/evaluation/usage_report.md`.
- [ ] Write `code/README.md` (setup, single reproduction command, comparison & evaluator design, nondeterminism & cost notes) and dependency manifest (`code/requirements.txt`).
- [ ] Verify `log.txt`, export `agent-trace.zip`, package `chat_transcript.zip` and `code.zip` cleanly per `SUBMISSION.md`.
