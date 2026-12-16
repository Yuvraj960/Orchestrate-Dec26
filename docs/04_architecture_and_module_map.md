# 04 · System Architecture & Module Map (`code/`)

## 1. Directory Layout (`code/`)

```text
code/
├── main.py                      # CLI entry point -> generates root output.csv
├── config.py                    # Paths, Ollama endpoints, model names, pricing, concurrency
├── schemas.py                   # Pydantic v2 contracts for inputs, intermediate state, outputs, traces
├── data_loader.py               # Read-only SQLite + CSV + campaign brief loaders
├── cutoff_resolver.py           # Strict as_of & effective_on snapshot filtering
├── metrics_engine.py            # Primary, secondary, video-segment, and partial-window math
├── ab_analyzer.py               # ab_tests.sqlite grouping, pooling validity check, arm math
├── question_parser.py           # Hybrid regex + qwen3.5:4b parser for QuestionSpec constraints
├── allocator.py                 # Constrained budget optimizer + shared-cap + test feasibility
├── media_preprocessor.py        # One-time cache builder (Pillow + faster-whisper + gemma4:e4b)
├── llm_client.py                # Local Ollama HTTP client + response cache + token/cost ledger
├── agent.py                     # Per-case orchestrator merging deterministic state + LLM synthesis
├── verifier.py                  # Deterministic invariant checker + bounded repair loop
├── csv_writer.py                # UTF-8 / LF compact-JSON CSV serializer & contract validator
├── prompts/                     # Versioned system & task prompts for Ollama models
├── cache/                       # Generated media_index.json & prompt cache (gitignored/excluded or shipped cleanly)
├── traces/                      # Per-case agent trace JSONs & usage_ledger.jsonl
├── evaluation/
│   ├── main.py                  # Full-run evaluator & usage report generator CLI
│   ├── checks.py                # Deterministic Evidence, Reasoning, and Decision checks
│   ├── judge.py                 # Ollama semantic judge (qwen3.5:4b) for qualitative grounding
│   ├── report_writer.py         # Writes evaluation.md (500 verdicts) & usage_report.md
│   ├── evaluation.md            # Deliverable: per-case evaluator verdicts
│   └── usage_report.md          # Deliverable: token & cost report for final 500-case run
├── tests/                       # Unit, calibration (37 samples), fault-injection, and output contract tests
├── requirements.txt             # Pinned Python dependencies
└── README.md                    # Setup, reproduction command, architecture & nondeterminism notes
```

---

## 2. Per-Case Execution Pipeline

```text
marketing_requests.csv row
  │
  ▼
[1] data_loader + cutoff_resolver
  │  Loads brief, ads, client & peer scopes, deliveries, latest <= as_of snapshots,
  │  resolved ad_limits, video_segment_metrics, and ab_tests.
  ▼
[2] metrics_engine + ab_analyzer
  │  Computes exact primary/secondary values, meets_limit, statuses,
  │  video segment CTRs, and pooled/non-pooled A/B arm results.
  ▼
[3] question_parser (Regex + qwen3.5:4b)
  │  Extracts shared caps, min outcomes, per-ad contribution/reservation rules,
  │  crop/address rules (triggering gemma4:e4b vision check if needed),
  │  test prices/deadlines, and analytical sub-questions.
  ▼
[4] allocator
  │  Produces deterministic allocations_json, unallocated_budget_usd,
  │  and test feasibility fields (estimated_cost_usd, available_for_test_usd,
  │  fits_budget, fits_deadline).
  ▼
[5] agent (qwen3.5:4b + cached media_index.json)
  │  Given ONLY precomputed facts & source_ids, synthesizes:
  │  - creative_recommendations_json (when relevant)
  │  - comparisons_json qualitative fields (varied, held_fixed, decision_rule, finding)
  │  - evidence_refs_json (grounded source_id citations)
  │  - rationale (concise answer to all client questions)
  ▼
[6] verifier (Deterministic Guard + <=2 Repair Retries)
  │  Enforces budget sum, caps, no future source_ids, valid source_ids,
  │  matching metric numbers, and JSON schema compliance.
  ▼
[7] csv_writer + trace logger
     Appends row to output.csv (UTF-8, LF) and writes traces/cases/<case_id>.json.
```

---

## 3. Local Model Routing (`Ollama` + `faster-whisper`)

| Task | Engine / Model | Why |
| --- | --- | --- |
| Media image OCR & visual scene tags (60 `.jpg`) | `ollama / gemma4:e4b` | Native multimodal vision; cached once in `media_index.json` |
| Video audio transcription (28 `.mp4`) | `faster-whisper` (local) | Fast, zero-token accurate speech transcript |
| Video keyframe visual storyboard (28 `.mp4`) | `av` + `ollama / gemma4:e4b` | Keyframes aligned to `video_segment_metrics` timestamps |
| Special crop/address verification (e.g. `case_638`) | `Pillow` + `ollama / gemma4:e4b` | Verifies full image vs cropped region on demand |
| Question constraint parsing & synthesis | `ollama / qwen3.5:4b` | Fast structured JSON generation (`format="json"`, `temperature=0`) |
| Evaluator semantic audit | `ollama / qwen3.5:4b` | Checks question completeness, creative grounding, A/B isolation |

> **Telemetry Note:** Ollama returns `prompt_eval_count` and `eval_count` in its JSON response. Every call logs exact counts into `traces/usage_ledger.jsonl` so `evaluation/usage_report.md` is exact.
