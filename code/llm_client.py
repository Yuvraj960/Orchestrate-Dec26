"""Local Ollama HTTP client with response caching, retries, and exact token telemetry."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import requests
from tenacity import retry, stop_after_attempt, wait_exponential

import config
from schemas import LLMCallMetric

_LEDGER_LOCK = threading.Lock()
_RUN_ID = uuid.uuid4().hex[:12]


def set_run_id(run_id: str) -> None:
    global _RUN_ID
    _RUN_ID = run_id


def get_run_id() -> str:
    return _RUN_ID


def _estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = config.MODEL_PRICING_PER_1M_USD.get(model, (0.0, 0.0))
    return round((input_tokens / 1_000_000.0) * in_rate + (output_tokens / 1_000_000.0) * out_rate, 6)


def append_usage_metric(metric: LLMCallMetric) -> None:
    config.TRACES_DIR.mkdir(parents=True, exist_ok=True)
    line = metric.model_dump_json() + "\n"
    with _LEDGER_LOCK:
        with config.USAGE_LEDGER_PATH.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line)


def _cache_key(model: str, messages: list[dict[str, Any]], expect_json: bool) -> str:
    payload = json.dumps(
        {"model": model, "messages": messages, "expect_json": expect_json},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8), reraise=True)
def _post_ollama_chat(payload: dict[str, Any]) -> dict[str, Any]:
    resp = requests.post(
        f"{config.OLLAMA_BASE_URL}/api/chat",
        json=payload,
        timeout=config.REQUEST_TIMEOUT_SEC,
    )
    if resp.status_code >= 400:
        raise requests.HTTPError(f"{resp.status_code} {resp.reason}: {resp.text[:400]}", response=resp)
    return resp.json()


def chat_ollama(
    messages: list[dict[str, Any]],
    *,
    model: str = config.TEXT_MODEL,
    expect_json: bool = True,
    case_id: str | None = None,
    stage: str = "synthesis",
    use_cache: bool = True,
    num_ctx: int = 16384,
) -> tuple[str, dict[str, Any] | None]:
    """Send a chat request to Ollama, logging token counts and returning (raw_text, parsed_json)."""
    config.LLM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = _cache_key(model, messages, expect_json)
    cache_file = config.LLM_CACHE_DIR / f"{key}.json"

    if use_cache and cache_file.exists():
        cached_obj = json.loads(cache_file.read_text(encoding="utf-8"))
        append_usage_metric(
            LLMCallMetric(
                timestamp=datetime.now(timezone.utc).isoformat(),
                run_id=_RUN_ID,
                case_id=case_id,
                stage=stage,
                provider="ollama",
                model=model,
                input_tokens=int(cached_obj.get("input_tokens", 0)),
                output_tokens=int(cached_obj.get("output_tokens", 0)),
                cached=True,
                latency_ms=0,
                estimated_cost_usd=0.0,
            )
        )
        raw = cached_obj["raw_text"]
        parsed = json.loads(raw) if expect_json else None
        return raw, parsed

    parsed_json: dict[str, Any] | None = None
    in_tok_total = 0
    out_tok_total = 0
    t0 = time.perf_counter()

    max_attempts = 3 if expect_json else 1
    current_messages = list(messages)
    for attempt in range(max_attempts):
        payload: dict[str, Any] = {
            "model": model,
            "messages": current_messages,
            "stream": False,
            "think": False,
            "keep_alive": "15m",
            "options": {
                "temperature": 0.0 if attempt == 0 else 0.1,
                "seed": 42 + attempt,
                "num_ctx": num_ctx,
                "num_predict": 1536,
            },
        }
        if expect_json:
            payload["format"] = "json"

        data = _post_ollama_chat(payload)
        raw_text = data.get("message", {}).get("content", "").strip()
        in_tok_total += int(data.get("prompt_eval_count") or 0)
        out_tok_total += int(data.get("eval_count") or 0)

        if not expect_json:
            break
        try:
            parsed_json = _extract_json(raw_text)
            raw_text = json.dumps(parsed_json, ensure_ascii=False)
            break
        except Exception as exc:
            if attempt == max_attempts - 1:
                # Graceful fallback so a single malformed JSON never crashes a 500-case batch
                parsed_json = {}
                raw_text = "{}"
            else:
                current_messages = list(messages) + [
                    {
                        "role": "user",
                        "content": f"Your previous response was invalid JSON ({exc}). Output strictly valid, compact JSON with properly escaped quotes.",
                    }
                ]

    latency_ms = int((time.perf_counter() - t0) * 1000)
    in_tok = in_tok_total
    out_tok = out_tok_total

    if use_cache:
        cache_file.write_text(
            json.dumps(
                {
                    "model": model,
                    "raw_text": raw_text,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    append_usage_metric(
        LLMCallMetric(
            timestamp=datetime.now(timezone.utc).isoformat(),
            run_id=_RUN_ID,
            case_id=case_id,
            stage=stage,
            provider="ollama",
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached=False,
            latency_ms=latency_ms,
            estimated_cost_usd=_estimate_cost_usd(model, in_tok, out_tok),
        )
    )
    return raw_text, parsed_json


def _extract_json(text: str) -> dict[str, Any]:
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
        return {"items": obj}
    except json.JSONDecodeError:
        start = s.find("{")
        end = s.rfind("}")
        if start != -1 and end > start:
            obj = json.loads(s[start : end + 1])
            if isinstance(obj, dict):
                return obj
        raise
