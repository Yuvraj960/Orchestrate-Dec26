# Documentation Index — HackerRank Orchestrate · December 2026

> **Purpose:** Complete technical reference for navigating, maintaining, testing, and running the solution in `code/`. Reading `docs/` gives full visibility into data joins, edge cases, mathematical rules, module responsibilities, LLM/VLM integration, evaluation checks, and submission packaging.

---

## Quick Navigation Map

| Document | Covers | Corresponding `code/` Modules |
| --- | --- | --- |
| [`01_data_dictionary_and_joins.md`](./01_data_dictionary_and_joins.md) | Schemas of all 8 SQLite DBs, CSVs, 30 briefs, 88 media files; join graph; `as_of` cutoff & snapshot edge cases | `data_loader.py`, `cutoff_resolver.py` |
| [`02_question_archetypes_and_rules.md`](./02_question_archetypes_and_rules.md) | Catalog of every `question` constraint & modifier across 37 samples + 500 scored requests | `question_parser.py` |
| [`03_metric_and_allocation_spec.md`](./03_metric_and_allocation_spec.md) | Primary & secondary math formulas, status rules, pooling rules, multi-cap & shared-cap optimizer, test feasibility | `metrics_engine.py`, `ab_analyzer.py`, `allocator.py` |
| [`04_architecture_and_module_map.md`](./04_architecture_and_module_map.md) | End-to-end architecture, module APIs, Ollama + `faster-whisper` pipeline, verifier & retry loop | `config.py`, `schemas.py`, `llm_client.py`, `media_preprocessor.py`, `agent.py`, `verifier.py`, `csv_writer.py`, `main.py` |
| [`05_output_contract_and_examples.md`](./05_output_contract_and_examples.md) | Exact 8-column `output.csv` contract, JSON schemas, `null` vs `0` vs `[]`, LF/UTF-8 rules | `schemas.py`, `csv_writer.py`, `verifier.py` |
| [`06_evaluator_and_telemetry_spec.md`](./06_evaluator_and_telemetry_spec.md) | Deterministic checks (Evidence/Reasoning/Decision), Ollama semantic judge, fault-injection tests, `usage_report.md` | `evaluation/main.py`, `evaluation/checks.py`, `evaluation/judge.py`, `evaluation/report_writer.py` |
| [`07_runbook_and_submission.md`](./07_runbook_and_submission.md) | Commands for unit tests, 37-sample calibration, media cache, 500-case run, evaluator, `log.txt`, and ZIP packaging | `tests/*`, `code/README.md` |

---

## Core Design Principles

1. **Zero-LLM Arithmetic:** All SQLite joins, `as_of` date filtering, snapshot selection, rate calculations, limit checks, cap enforcement, and budget reconciliation run **deterministically in Python**.
2. **Local Multimodal & LLM Execution:** Uses local **Ollama** (`qwen3.5:4b` for structured parsing/synthesis/eval judging; `gemma4:e4b` for vision inspection of images/keyframes) and local **`faster-whisper`** for video speech transcription.
3. **Immutable Inputs:** All SQLite connections use read-only URI mode (`mode=ro`). `dataset/` is never modified.
4. **Traceable & Verified:** Every case produces a structured trace JSON, passes a deterministic invariant verifier before emission, and logs exact token counts from Ollama into an append-only ledger for `evaluation/usage_report.md`.
