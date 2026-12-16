"""Central configuration for paths, Ollama models, concurrency, and telemetry."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = CODE_DIR.parent

load_dotenv(REPO_ROOT / ".env", override=False)

DATASET_DIR = Path(os.environ.get("DATASET_DIR", str(REPO_ROOT / "dataset")))
DEFAULT_INPUT_CSV = DATASET_DIR / "marketing_requests.csv"
SAMPLE_INPUT_CSV = DATASET_DIR / "sample_marketing_requests.csv"
SAMPLE_OUTPUT_CSV = DATASET_DIR / "sample_output.csv"
DEFAULT_OUTPUT_CSV = REPO_ROOT / "output.csv"

CACHE_DIR = CODE_DIR / "cache"
MEDIA_INDEX_PATH = CACHE_DIR / "media_index.json"
LLM_CACHE_DIR = CACHE_DIR / "llm_cache"

TRACES_DIR = CODE_DIR / "traces"
CASES_TRACE_DIR = TRACES_DIR / "cases"
USAGE_LEDGER_PATH = TRACES_DIR / "usage_ledger.jsonl"

EVALUATION_DIR = CODE_DIR / "evaluation"
EVALUATION_MD_PATH = EVALUATION_DIR / "evaluation.md"
USAGE_REPORT_MD_PATH = EVALUATION_DIR / "usage_report.md"

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
TEXT_MODEL = os.environ.get("OLLAMA_TEXT_MODEL", "qwen3.5:4b")
VISION_MODEL = os.environ.get("OLLAMA_VISION_MODEL", "gemma4:e4b")
JUDGE_MODEL = os.environ.get("OLLAMA_JUDGE_MODEL", "qwen3.5:4b")
WHISPER_MODEL_SIZE = os.environ.get("WHISPER_MODEL_SIZE", "base")

REQUEST_TIMEOUT_SEC = int(os.environ.get("OLLAMA_TIMEOUT_SEC", "120"))
MAX_REPAIR_ATTEMPTS = 2
DEFAULT_WORKERS = int(os.environ.get("AGENT_WORKERS", "1"))

# Local Ollama + faster-whisper inference cost is $0.00 per 1M tokens.
MODEL_PRICING_PER_1M_USD: dict[str, tuple[float, float]] = {
    TEXT_MODEL: (0.0, 0.0),
    VISION_MODEL: (0.0, 0.0),
    JUDGE_MODEL: (0.0, 0.0),
    f"faster-whisper-{WHISPER_MODEL_SIZE}": (0.0, 0.0),
}
