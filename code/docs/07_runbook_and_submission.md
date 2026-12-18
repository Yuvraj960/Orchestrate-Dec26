# 07 · Runbook, Calibration & Submission Packaging

## 1. Prerequisites
- Python `3.12+` with dependencies installed:
  ```powershell
  pip install -r code/requirements.txt
  ```
- Local **Ollama** running (`http://127.0.0.1:11434`) with models pulled:
  - `qwen3.5:4b`
  - `gemma4:e4b`

---

## 2. Step-by-Step Execution & Verification Commands

### Step A — Unit Tests (Deterministic Core)
```powershell
pytest code/tests/test_cutoff_and_snapshots.py code/tests/test_metrics_and_allocator.py -v
```

### Step B — Build Precomputed Multimodal Media Cache (88 Assets)
```powershell
python code/media_preprocessor.py
```
- Produces `code/cache/media_index.json` (60 `.jpg` descriptions + 28 `.mp4` `faster-whisper` transcripts & keyframe logs) and logs Ollama token usage.

### Step C — 37-Sample Calibration & Evaluator Fault-Injection
```powershell
python code/main.py --input dataset/sample_marketing_requests.csv --output code/cache/sample_pred.csv
pytest code/tests/test_sample_calibration.py code/tests/test_evaluator_fault_injection.py -v
```
- Must pass **37/37** on allocations, budget reconciliation, and decision metrics before running the full 500 cases.

### Step D — Full 500-Case Production Run & Evaluation
```powershell
python code/main.py
python code/evaluation/main.py
pytest code/tests/test_output_contract.py -v
ruff check code/
```
- Outputs:
  - `./output.csv` (500 scored rows, UTF-8, LF)
  - `code/evaluation/evaluation.md` (500 verdicts)
  - `code/evaluation/usage_report.md` (full-run token & cost report)

---

## 3. Packaging Checklist (`SUBMISSION.md`)

1. **`output.csv`:** Verify 500 data rows + 1 header row, UTF-8, LF, no manual edits.
2. **`code.zip`:** Stage `code/` (excluding `__pycache__/`, `.venv/`, `.env`, `dataset/`, `tmp/`) into `submission-stage/` and archive so `evaluation/evaluation.md`, `evaluation/usage_report.md`, `README.md`, `requirements.txt`, `traces/`, and `docs/` (summary/copy) sit cleanly inside `code.zip`.
   ```powershell
   python -m zipfile -t code.zip
   ```
3. **`chat_transcript.zip`:**
   - Verify `log.txt` beside `AGENTS.md` has every turn (`User Prompt`, `Agent Response Summary`, `Actions`, `Context`), UTF-8 + LF, and zero secrets.
   - Stage Antigravity session trace `.system_generated/logs/transcript.jsonl` into `agent-trace/antigravity/<conversation-id>/` per `agent_trace_instructions.md`.
   - Build `agent-trace.zip` and `chat_transcript.zip`:
     ```powershell
     py -m zipfile -c agent-trace.zip agent-trace/
     py -m zipfile -c chat_transcript.zip log.txt agent-trace.zip
     py -m zipfile -l chat_transcript.zip
     ```
