# Solution README — HackerRank Orchestrate · December 2026

> **Challenge:** *"Are the Campaigns Working?"*
> **Architecture Docs:** See [`docs/README.md`](./docs/README.md) for the full 7-part technical specification, data dictionary, math formulas, and module map.

---

## 1. Setup & Prerequisites

1. **Python 3.12+** with dependencies installed:
   ```bash
   pip install -r code/requirements.txt
   ```
2. **Local Ollama** running at `http://127.0.0.1:11434` with the following models pulled:
   - `qwen3.5:4b` (structured synthesis, question parsing, and evaluator semantic judge)
   - `gemma4:e4b` (multimodal image/video keyframe inspection and storefront crop verification)
3. **Local `faster-whisper`** (`base`, CPU `int8`) for video audio transcription (downloads model weights automatically on first run if not cached).

Optional environment overrides (e.g., in `.env`, which is excluded from `code.zip`):
- `OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`)
- `OLLAMA_TEXT_MODEL` (default `qwen3.5:4b`)
- `OLLAMA_VISION_MODEL` (default `gemma4:e4b`)
- `OLLAMA_JUDGE_MODEL` (default `qwen3.5:4b`)

---

## 2. Reproduction Commands

From the repository root:

1. **Regenerate `output.csv` (all 500 scored requests):**
   ```bash
   python code/main.py
   ```
   *(If `code/cache/media_index.json` is not yet present, `main.py` builds it automatically once over the 88 media files before running the 500 requests.)*

2. **Run the full-dataset evaluator and generate `evaluation/evaluation.md` and `evaluation/usage_report.md`:**
   ```bash
   python code/evaluation/main.py
   ```

3. **Run unit, 37-sample calibration, fault-injection, and output contract tests:**
   ```bash
   pytest code/tests -v
   ```

---

## 3. How the Solution Uses A/B Comparisons

- **Strict `as_of` Filtering:** `cutoff_resolver.py` loads `ab_tests.sqlite` rows with `reported_on <= as_of`, `delivery_report` with `delivery_date <= as_of`, and latest `outcome_reports` / `secondary_reports` snapshots with `reported_on <= as_of`.
- **Multi-Delivery Arm Pooling:** `ab_analyzer` / `cutoff_resolver.py` inspects `assignment_method` for multi-delivery arms. When subjects are preassigned on a disjoint roster with matched audit windows, deliveries are pooled across the arm; when an arm contains an audience-expanded or unlinked refill delivery, the refill is flagged as invalid to pool and analyzed separately from the clean panel.
- **Controlled Isolation & Proposed Tests:** `comparisons_json` distinguishes `analyzed` completed tests (reporting `comparison_id`, `arms`, `varied`, `held_fixed`, and arm metrics/limit checks) from `proposed` future tests (isolating a single creative change while holding audience, placement, offer, and CTA fixed). When a request or `ad_limits` quote specifies test pricing or deadlines, `allocator.py` deterministically computes `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, and `fits_deadline`.

---

## 4. How the Evaluator Reviews Decisions

`code/evaluation/main.py` runs a two-tier audit on every scored `case_id` using both `output.csv` and per-case traces (`code/traces/cases/<case_id>.json`):
1. **Deterministic Verifier (`evaluation/checks.py`):**
   - **Evidence:** Checks campaign brief presence, zero future-dated `source_id` leakage (`> as_of`), and 100% DB resolution of every cited `source_id`.
   - **Reasoning:** Independently recomputes primary and secondary metrics from SQLite at `as_of`, checks `status` (`confirmed`, `pending`, `unavailable`, `partial_window`, `projected`) and `meets_limit`, validates `ab_tests` IDs, and verifies test `estimated_cost_usd` and `fits_budget`.
   - **Decision:** Checks `budget_usd` reconciliation (`sum(allocations) + unallocated == budget_usd`), scope `eligible == 1`, secondary limit compliance, `scope.max_spend_usd`, `ad_limits`, shared caps, and request-level minimum outcome thresholds.
2. **Semantic Judge (`evaluation/judge.py`):**
   - Uses `qwen3.5:4b` to audit whether `rationale` answers every sub-question in `question`, whether `creative_recommendations_json` references match `ads.sqlite` / `media_index.json` / `video_segment_metrics`, and whether proposed A/B tests isolate one change.

---

## 5. Model Costs & Nondeterminism

- **Inference Cost:** All LLM/VLM calls run locally via Ollama (`qwen3.5:4b`, `gemma4:e4b`) and `faster-whisper` at **$0.00 API cost**. Exact call counts and input/output tokens (`prompt_eval_count`, `eval_count`) are logged per request to `code/traces/usage_ledger.jsonl` and summarized in `code/evaluation/usage_report.md`.
- **Determinism:** All numerical metrics, cutoff filtering, caps, and budget allocations are 100% deterministic in Python. Ollama calls use `temperature=0.0`, `seed=42`, `think=false`, `format="json"`, and prompt-hash caching. Minor phrasing variations in free-text `rationale` or `decision_rule` across different model builds or hardware backends do not affect deterministic allocation or metric outputs, and `verifier.py` enforces strict invariant checks with bounded retries.
