# GEMINI.md — Project Context & Working Rules

> **Challenge:** HackerRank Orchestrate · December 2026 — *"Are the Campaigns Working?"*
> **Goal:** Build an AI agent + full-run evaluator in `code/` to produce 500 budget allocation & creative/testing plans at `output.csv` (repo root).

---

## 1. Non-Negotiable Rules & Contracts

1. **Read-only inputs:** Keep everything under `dataset/` completely intact.
2. **Code location:** All implementation lives under `code/` (`code/main.py`, `code/evaluation/main.py`, plus supporting modules/prompts/configs/README).
3. **No manual patching:** `output.csv` at the repository root must be generated end-to-end by running `code/main.py` (e.g., `python code/main.py` / `python3 code/main.py`). Never hand-edit or post-process `output.csv`.
4. **Strict `as_of` cutoff:** Every request has an `as_of` date. Only use evidence with `reported_on <= as_of` (and check `effective_on <= as_of` on `ad_limits`). Never leak future reports.
5. **UTF-8 & LF line endings:** `output.csv` and `log.txt` must use UTF-8 and LF (`\n`) line endings. Every `_json` cell in `output.csv` must be compact, single-line JSON representing an array of objects (`[]` if empty; `null` for pending/undefined values; `0` for confirmed zero).
6. **Transcript & trace compliance:** Append every turn to `log.txt` beside `AGENTS.md` using the exact format in `AGENTS.md`. Keep API keys, credentials, and `.env` files out of `code.zip`, `log.txt`, and `agent-trace.zip`.
7. **Evaluation & telemetry:** `code.zip` must include `evaluation/evaluation.md` (one verdict per scored `case_id`), scored agent traces, and `evaluation/usage_report.md` (exact model calls, input/output tokens, averages per request, and cost breakdown for the final 500-case run).

---

## 2. Repository & Starter Layout

| Path | Purpose | Current State |
| --- | --- | --- |
| `problem_statement.md` | Full task specification & scoring criteria | Provided |
| `README.md` | Quick start, CLI expectations, packaging | Provided |
| `AGENTS.md` | Rules, checks, `log.txt` format | Provided |
| `SUBMISSION.md` | Packaging rules for `code.zip`, `output.csv`, `chat_transcript.zip` | Provided |
| `agent_trace_instructions.md` | How to export coding-agent traces | Provided |
| `dataset/` | 500 scored requests, 37 samples, 30 briefs, 8 SQLite DBs, 88 media files | Provided (immutable) |
| `code/main.py` | Main entry point to generate root `output.csv` | Empty starter (0 bytes) |
| `code/evaluation/main.py` | Evaluator entry point | Empty starter (0 bytes) |
| `code/evaluation/evaluation.md` | Per-case evaluator verdicts (500 scored cases) | Empty starter (0 bytes) |
| `code/evaluation/usage_report.md` | Full-run token & cost report | Empty starter (0 bytes) |
| `GEMINI.md` | Project context & rules (this file) | Starter setup |
| `MINDMAP.md` | Data schema, join graph, and agent/evaluator architecture map | Starter setup |
| `DECISIONS.md` | Architectural Decision Records (ADRs) & open questions | Starter setup |
| `PLAN.md` | Phased implementation & verification roadmap | Starter setup |

---

## 3. Dataset Quick Reference

- **`dataset/marketing_requests.csv`**: 500 scored requests (`case_id`, `campaign_id`, `question`, `as_of`, `decision_deadline`, `budget_usd`, `objective`, `success_event`, `outcome_value_usd`, `incentive_cost_usd`, `secondary_metric`, `secondary_operator`, `secondary_limit_pct`).
  - Objectives: `cost_per_outcome` (418), `net_value` (52), `max_confirmed_outcomes` (30).
  - Secondary operators: `<=` and `>=`.
- **`dataset/sample_marketing_requests.csv` & `dataset/sample_output.csv`**: 37 worked sample cases (`case_01`–`case_35`, `case_636`, `case_637`) — zero overlap with the 500 scored IDs. Use these as calibration & regression ground truth.
- **`dataset/campaign_briefs/*.md`**: 30 markdown briefs (`campaign_01`–`campaign_30`).
- **8 SQLite Databases** in `dataset/`:
  1. `case_scopes.sqlite` (`case_scopes`, 1,239 rows): `scope_id`, `case_id` (`NULL` = peer scope, 45 rows), `eligible` (`0` = 468, `1` = 726), `max_spend_usd`, market/audience/platform/channel/device/os/language/age_band.
  2. `ads.sqlite` (`ads`, 221 rows): `ad_id`, `campaign_id`, `ad_copy`, `cta`, `media_path`, `ad_source` (`campaign` | `peer`), `brand`.
  3. `ad_limits.sqlite` (`ad_limits`, 792 rows): `limit_id`, `scope_id`, `ad_id`, `max_spend_usd`, `remaining_capacity`, `effective_on`, `reported_on`, `reason`.
  4. `delivery_report.sqlite` (`delivery_report`, 2,155 rows): `delivery_id`, `scope_id`, `delivery_date`, `impressions`, `clicks`, `interactions`, `video_starts`, `spend_usd`, `ad_id`.
  5. `outcome_reports.sqlite` (`outcome_reports`, 4,571 rows): `report_id`, `delivery_id`, `event`, `stage` (`funnel` | `outcome`), `count` (`NULL` if pending), `reported_on`, `settles_on`, `measurement_definition`. Multiple snapshots exist per `(delivery_id, event)`.
  6. `secondary_reports.sqlite` (`secondary_reports`, 2,193 rows): `report_id`, `delivery_id`, `metric`, `numerator` (`NULL` if pending), `denominator`, `window_days`, `reported_on`, `settles_on`. Multiple snapshots exist per `(delivery_id, metric)`.
  7. `ab_tests.sqlite` (`ab_tests`, 210 rows, 98 comparisons): `comparison_id`, `arm_id`, `delivery_id`, `assignment_method`, `changed_element`, `held_fixed`, `reported_on`. Arms can span multiple deliveries (14 multi-delivery arms).
  8. `video_segment_metrics.sqlite` (`video_segment_metrics`, 594 rows): `segment_report_id`, `delivery_id`, `segment_start_ms`, `segment_end_ms`, `playbacks_at_start`, `playbacks_at_end`, `cta_clicks`, `reported_on`.
- **`dataset/media/`**: 88 creative assets (60 `.jpg` images, 28 `.mp4` videos).

---

## 4. Output Contract (`output.csv`)

Exact column header (8 columns):
```text
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```
See `dataset/output_json.md` and `dataset/sample_output.csv` for field schemas (`status`: `confirmed` | `pending` | `unavailable` | `partial_window` | `projected`; `meets_limit`: `true` | `false` | `null`; `comparisons_json`: `analyzed` vs `proposed` + optional `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, `fits_deadline`).

---

## 5. Development Environment Notes

- **OS / Shell:** Windows, PowerShell 5.1 (`;` instead of `&&`).
- **Python:** `3.12.10` with `pandas`, `pydantic`, `openai`/`anthropic`/`google-generativeai`, `av`, `faster-whisper`, `pillow`, `pytest`, `ruff`, `tenacity`, `tiktoken`, `rich`, `tqdm` already available in the local Python environment (pin exact dependencies in `code/requirements.txt` or `code/pyproject.toml` before packaging).
- **Important:** Always verify actual schema values and sample outputs directly from files; never assume column semantics without checking SQLite constraints.
