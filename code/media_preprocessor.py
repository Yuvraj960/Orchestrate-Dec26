"""Precompute multimodal creative index (60 images + 28 videos) using Pillow, av, faster-whisper, and gemma4:e4b."""

from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import av
from faster_whisper import WhisperModel
from PIL import Image

import config
from data_loader import DatasetRepository
from llm_client import append_usage_metric, chat_ollama
from schemas import LLMCallMetric
from datetime import datetime, timezone


def _encode_image_b64(img: Image.Image, max_side: int = 896) -> str:
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _analyze_image(path: Path, media_rel: str) -> dict[str, Any]:
    with Image.open(path) as img:
        w, h = img.size
        b64 = _encode_image_b64(img)

    prompt = (
        "Inspect this advertisement image carefully and return a JSON object with keys: "
        '"scene_summary" (concise visual description), '
        '"visible_text_ocr" (exact text/addresses/prices/labels visible in the image, or ""), '
        '"bottom_region_text" (any text/address/footer visible in the bottom 25% of the image, or ""), '
        '"product_focus" (main product or offer shown), '
        '"language" (language of on-image text or "none").'
    )
    _, parsed = chat_ollama(
        [{"role": "user", "content": prompt, "images": [b64]}],
        model=config.VISION_MODEL,
        expect_json=True,
        stage="media_image_cache",
        use_cache=True,
    )
    return {
        "media_path": media_rel,
        "media_type": "image",
        "width": w,
        "height": h,
        **(parsed or {}),
    }


def _extract_video_audio_and_frames(
    video_path: Path,
    timestamps_sec: list[float],
) -> tuple[str | None, list[tuple[float, str]], float]:
    """Return (wav_temp_path_or_None, [(sec, b64_jpeg), ...], duration_sec)."""
    container = av.open(str(video_path))
    duration_sec = 0.0
    if container.duration is not None:
        duration_sec = float(container.duration / av.time_base)

    frames_b64: list[tuple[float, str]] = []
    if container.streams.video:
        vstream = container.streams.video[0]
        if duration_sec <= 0 and vstream.duration and vstream.time_base:
            duration_sec = float(vstream.duration * vstream.time_base)
        targets = sorted({round(max(0.1, min(t, max(0.2, duration_sec - 0.1))), 2) for t in timestamps_sec})
        target_idx = 0
        for frame in container.decode(video=0):
            if target_idx >= len(targets):
                break
            t_sec = float(frame.pts * frame.time_base) if frame.pts is not None and frame.time_base else 0.0
            if t_sec >= targets[target_idx] - 0.05:
                pil_img = frame.to_image()
                frames_b64.append((round(t_sec, 2), _encode_image_b64(pil_img, max_side=640)))
                target_idx += 1

    container.close()

    # Audio extraction to temp wav if audio stream exists
    wav_path: str | None = None
    c2 = av.open(str(video_path))
    if c2.streams.audio:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        tmp.close()
        out_c = av.open(tmp.name, mode="w")
        out_s = out_c.add_stream("pcm_s16le", rate=16000, layout="mono")
        for frame in c2.decode(audio=0):
            for rf in resampler.resample(frame):
                for pkt in out_s.encode(rf):
                    out_c.mux(pkt)
        for pkt in out_s.encode(None):
            out_c.mux(pkt)
        out_c.close()
        wav_path = tmp.name
    c2.close()

    return wav_path, frames_b64, round(duration_sec, 2)


def _transcribe_wav(whisper_model: WhisperModel | None, wav_path: str | None) -> str:
    if not wav_path or whisper_model is None:
        return ""
    try:
        segments, _ = whisper_model.transcribe(wav_path, beam_size=1)
        parts = []
        for seg in segments:
            txt = seg.text.strip()
            if txt:
                parts.append(f"[{seg.start:.1f}s-{seg.end:.1f}s] {txt}")
        return " ".join(parts)
    finally:
        Path(wav_path).unlink(missing_ok=True)


def _analyze_video(
    video_path: Path,
    media_rel: str,
    segment_midpoints_sec: list[float],
    whisper_model: WhisperModel | None,
) -> dict[str, Any]:
    sample_ts = sorted(set([0.5, 2.0, 3.5, 5.5, 8.0, 12.0] + segment_midpoints_sec))[:6]
    wav_path, frames, duration_sec = _extract_video_audio_and_frames(video_path, sample_ts)
    transcript = _transcribe_wav(whisper_model, wav_path)
    if transcript:
        append_usage_metric(
            LLMCallMetric(
                timestamp=datetime.now(timezone.utc).isoformat(),
                run_id="media_cache",
                case_id=None,
                stage="media_audio_transcribe",
                provider="local",
                model=f"faster-whisper-{config.WHISPER_MODEL_SIZE}",
                input_tokens=0,
                output_tokens=0,
                cached=False,
                latency_ms=0,
                estimated_cost_usd=0.0,
            )
        )

    ts_list_str = ", ".join(f"{t:.1f}s" for t, _ in frames)
    prompt = (
        f"These {len(frames)} keyframes are from an ad video (duration {duration_sec}s) sampled at timestamps [{ts_list_str}]. "
        f"Audio transcript: {transcript or '(none)'}.\n"
        "Return a JSON object with keys: "
        '"opening_scene" (what appears in the first 0-3s), '
        '"storyboard" (list of {"timestamp": "MM:SS-MM:SS", "visual": "...", "on_screen_text": "..."}), '
        '"product_demo_timestamps" (when the main product/app demo appears), '
        '"cta_or_overlay_text" (key text overlays visible).'
    )
    _, parsed = chat_ollama(
        [{"role": "user", "content": prompt, "images": [b64 for _, b64 in frames]}],
        model=config.VISION_MODEL,
        expect_json=True,
        stage="media_video_cache",
        use_cache=True,
    )
    return {
        "media_path": media_rel,
        "media_type": "video",
        "duration_sec": duration_sec,
        "audio_transcript": transcript,
        **(parsed or {}),
    }


def inspect_image_with_optional_crop(
    media_rel: str,
    crop_top_pct: float | None,
    location_hint: str,
    case_id: str,
) -> dict[str, Any]:
    """On-demand zoomed vision inspection for full image vs top-X% crop (e.g., Amul address rule)."""
    full_path = config.DATASET_DIR / media_rel
    if not full_path.exists():
        return {"error": f"missing {media_rel}"}

    with Image.open(full_path) as img:
        w, h = img.size
        bot_strip = img.crop((0, int(h * 0.68), w, h))
        top_pct = crop_top_pct if (crop_top_pct is not None and 0 < crop_top_pct < 100) else 76.0
        top_crop = img.crop((0, 0, w, max(1, int(round(h * (top_pct / 100.0))))))

        full_b64 = _encode_image_b64(img, max_side=1024)
        bot_b64 = _encode_image_b64(bot_strip, max_side=1200)
        top_b64 = _encode_image_b64(top_crop, max_side=1200)

    # Step 1: Read zoomed bottom footer text + full image addresses
    _, bot_res = chat_ollama(
        [
            {
                "role": "user",
                "content": (
                    "Transcribe EVERY word, plot number, street, city, and address visible in this zoomed lower portion of an ad image. "
                    'Return JSON {"footer_text": "...", "detected_address_or_city": "..."}.'
                ),
                "images": [bot_b64],
            }
        ],
        model=config.VISION_MODEL,
        expect_json=True,
        case_id=case_id,
        stage="vision_footer_ocr",
        use_cache=True,
    )

    # Step 2: Check whether the cropped top-X% image contains any store address
    _, top_res = chat_ollama(
        [
            {
                "role": "user",
                "content": (
                    f"Look closely at this cropped ad image (top {top_pct:.0f}%). "
                    "Are any street addresses, plot numbers, or conflicting city names visible anywhere in it? "
                    'Return JSON {"addresses": [...], "has_any_store_address": true/false}.'
                ),
                "images": [top_b64],
            }
        ],
        model=config.VISION_MODEL,
        expect_json=True,
        case_id=case_id,
        stage="vision_top_crop_check",
        use_cache=True,
    )

    # Step 3: Deterministic location match evaluation
    footer_txt = str((bot_res or {}).get("footer_text") or "")
    addr_city = str((bot_res or {}).get("detected_address_or_city") or "")
    combined_full = f"{footer_txt} {addr_city}".lower()
    loc_tokens = [t.strip().lower() for t in location_hint.replace(",", " ").split() if len(t.strip()) >= 3]

    # If a store address/city is detected in the full image, require at least one target location token to match
    has_address_in_footer = any(
        k in combined_full for k in ["plot", "nagar", "road", "maharashtra", "pin", "431", "street", "lane", "marg"]
    ) or bool(addr_city.strip())
    if has_address_in_footer:
        full_matches = any(tok in combined_full for tok in loc_tokens)
    else:
        # Check full image quickly if footer had no address
        _, full_res = chat_ollama(
            [
                {
                    "role": "user",
                    "content": f"Does this ad image display any store address conflicting with {location_hint}? Return JSON {{\"addresses\": [...], \"matches_or_neutral\": true/false}}.",
                    "images": [full_b64],
                }
            ],
            model=config.VISION_MODEL,
            expect_json=True,
            case_id=case_id,
            stage="vision_full_check",
            use_cache=True,
        )
        full_matches = bool((full_res or {}).get("matches_or_neutral", False))

    top_has_addr = bool((top_res or {}).get("has_any_store_address", False))
    top_addrs = [str(x) for x in ((top_res or {}).get("addresses") or [])]
    top_combined = " ".join(top_addrs).lower()
    crop_matches = (not top_has_addr) or any(tok in top_combined for tok in loc_tokens)

    return {
        "footer_text": footer_txt,
        "detected_address_or_city": addr_city,
        "full_image_addresses": [addr_city] if addr_city else [],
        "full_image_matches_location": full_matches,
        "cropped_image_addresses": top_addrs,
        "cropped_image_matches_location": crop_matches if crop_top_pct is not None else None,
    }


def build_media_index(force: bool = False) -> dict[str, dict[str, Any]]:
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    index: dict[str, dict[str, Any]] = {}
    if config.MEDIA_INDEX_PATH.exists() and not force:
        index = json.loads(config.MEDIA_INDEX_PATH.read_text(encoding="utf-8"))

    repo = DatasetRepository(config.DATASET_DIR)
    # Map media_path -> video segment midpoints from video_segment_metrics
    seg_mids_by_media: dict[str, list[float]] = {}
    for vs in repo.video_segments:
        dr = repo.delivery_by_id.get(vs.delivery_id)
        if dr and dr.ad_id in repo.ad_by_id:
            mp = repo.ad_by_id[dr.ad_id].media_path
            if mp:
                mid = ((vs.segment_start_ms + vs.segment_end_ms) / 2.0) / 1000.0
                seg_mids_by_media.setdefault(mp, []).append(mid)

    unique_media = sorted({a.media_path for a in repo.ads if a.media_path})
    pending_media = [mp for mp in unique_media if mp not in index]
    if not pending_media:
        return index

    has_videos = any(mp.lower().endswith(".mp4") for mp in pending_media)
    whisper_model = WhisperModel(config.WHISPER_MODEL_SIZE, device="cpu", compute_type="int8") if has_videos else None

    for i, mp in enumerate(pending_media, 1):
        full_path = config.DATASET_DIR / mp
        if not full_path.exists():
            continue
        print(f"[{i}/{len(pending_media)}] Analyzing {mp}...", flush=True)
        if mp.lower().endswith((".jpg", ".jpeg", ".png")):
            index[mp] = _analyze_image(full_path, mp)
        elif mp.lower().endswith(".mp4"):
            index[mp] = _analyze_video(
                full_path,
                mp,
                seg_mids_by_media.get(mp, []),
                whisper_model,
            )
        # Checkpoint incrementally
        config.MEDIA_INDEX_PATH.write_text(
            json.dumps(index, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    return index


if __name__ == "__main__":
    force_flag = "--force" in sys.argv
    idx = build_media_index(force=force_flag)
    print(f"Built media index for {len(idx)} assets -> {config.MEDIA_INDEX_PATH}")
