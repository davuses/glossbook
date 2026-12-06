"""YouTube metadata (oEmbed) & external transcript microservice client.

Connects to an optional user-hosted transcript FastAPI service configured via
``config.toml`` ``[transcript]`` (``endpoint_url``, ``api_token``) or
environment variables (``DICTIONARY_TRANSCRIPT_ENDPOINT_URL``,
``DICTIONARY_TRANSCRIPT_API_TOKEN``). Fetched transcripts are cached in SQLite
(``youtube_transcript_cache``) so capturing multiple words from the same video
only hits the remote service once.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import html
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
import tomllib

import requests

from database import db_get_cached_transcript, db_put_cached_transcript

logger = logging.getLogger(__name__)

TRANSCRIPT_CONFIG_PATH = Path(__file__).with_name("config.toml")
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_YOUTUBE_OEMBED_URL = "https://www.youtube.com/oembed"
_MAX_TITLE_CACHE_SIZE = 256
_MAX_NEG_CACHE_SIZE = 256
_NEG_CACHE_TTL_SECONDS = 300  # 5 minutes
_MAX_TRANSCRIPT_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB cap
_MAX_TRANSCRIPT_SEGMENTS = 10_000
_OEMBED_DEFAULT_TIMEOUT = (3.0, 5.0)
_TRANSCRIPT_TIMEOUT = (5.0, 15.0)

_cache_lock = threading.Lock()
_title_cache: OrderedDict[str, str] = OrderedDict()
_neg_transcript_cache: OrderedDict[str, float] = OrderedDict()


@dataclass(frozen=True)
class TranscriptSettings:
    endpoint_url: str
    api_token: str


@dataclass(frozen=True)
class TranscriptSegment:
    start: float
    duration: float
    text: str


@dataclass(frozen=True)
class TranscriptResult:
    video_id: str
    language: str
    is_generated: bool
    segments: list[TranscriptSegment]


def clear_transcript_runtime_caches() -> None:
    """Clear in-memory title and negative transcript caches (used in tests)."""
    with _cache_lock:
        _title_cache.clear()
        _neg_transcript_cache.clear()


def load_transcript_config(config_path: Path | None = None) -> dict[str, object]:
    """Load the optional [transcript] table from config.toml without failing when absent."""
    path = config_path or TRANSCRIPT_CONFIG_PATH
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as exc:
        logger.warning(
            "config.toml contains invalid TOML while reading [transcript]: %s", exc
        )
        return {}

    table = data.get("transcript", {})
    if not isinstance(table, dict):
        return {}
    return table


def get_transcript_settings() -> TranscriptSettings:
    """Resolve transcript endpoint URL & token from env first, then config.toml [transcript]."""
    cfg = load_transcript_config()
    cfg_url = cfg.get("endpoint_url", "")
    cfg_url_str = cfg_url.strip() if isinstance(cfg_url, str) else ""
    endpoint_url = (
        os.environ.get("TRANSCRIPT_API_BASE_URL")
        or os.environ.get("DICTIONARY_TRANSCRIPT_ENDPOINT_URL")
        or cfg_url_str
    ).strip().rstrip("/")

    cfg_token = cfg.get("api_token", "")
    cfg_token_str = cfg_token.strip() if isinstance(cfg_token, str) else ""
    api_token = (
        os.environ.get("TRANSCRIPT_API_TOKEN")
        or os.environ.get("DICTIONARY_TRANSCRIPT_API_TOKEN")
        or cfg_token_str
    ).strip()

    return TranscriptSettings(endpoint_url=endpoint_url, api_token=api_token)


def is_transcript_configured() -> bool:
    return bool(get_transcript_settings().endpoint_url)


def _clean_text(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    unescaped = html.unescape(raw)
    return " ".join(unescaped.split())


def _read_bounded_json(response: requests.Response, max_bytes: int) -> object:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=16_384):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("Response exceeded maximum allowed size")
        chunks.append(chunk)
    return json.loads(b"".join(chunks).decode("utf-8"))


def fetch_youtube_title(
    video_id: str,
    *,
    timeout: tuple[float, float] = _OEMBED_DEFAULT_TIMEOUT,
) -> str:
    """Best-effort fetch of a YouTube video title via YouTube's keyless oEmbed API.

    Caches only non-empty titles in a bounded LRU dict so transient failures
    are never pinned. Returns '' on any error.
    """
    clean_id = (video_id or "").strip()
    if not _VIDEO_ID_RE.match(clean_id):
        return ""

    with _cache_lock:
        cached = _title_cache.get(clean_id)
        if cached:
            _title_cache.move_to_end(clean_id)
            return cached

    try:
        resp = requests.get(
            _YOUTUBE_OEMBED_URL,
            params={
                "url": f"https://www.youtube.com/watch?v={clean_id}",
                "format": "json",
            },
            timeout=timeout,
            allow_redirects=False,
            stream=True,
        )
        try:
            if resp.status_code != 200:
                return ""
            payload = _read_bounded_json(resp, 64 * 1024)
        finally:
            resp.close()
    except Exception as exc:
        logger.debug("YouTube oEmbed lookup failed for %s: %s", clean_id, type(exc).__name__)
        return ""

    if not isinstance(payload, dict):
        return ""
    title = _clean_text(payload.get("title", ""))[:300]
    if title:
        with _cache_lock:
            _title_cache[clean_id] = title
            _title_cache.move_to_end(clean_id)
            while len(_title_cache) > _MAX_TITLE_CACHE_SIZE:
                _title_cache.popitem(last=False)
    return title


def _parse_segments_list(raw_segments: object) -> list[TranscriptSegment]:
    if not isinstance(raw_segments, list):
        return []
    parsed: list[TranscriptSegment] = []
    for item in raw_segments[:_MAX_TRANSCRIPT_SEGMENTS]:
        if not isinstance(item, dict):
            continue
        text = _clean_text(item.get("text", ""))
        if not text:
            continue
        try:
            start = max(0.0, float(item.get("start", 0.0)))
            duration = max(0.0, float(item.get("duration", 0.0)))
        except (TypeError, ValueError):
            continue
        parsed.append(TranscriptSegment(start=start, duration=duration, text=text))
    parsed.sort(key=lambda seg: seg.start)
    return parsed


def _is_negatively_cached(video_id: str) -> bool:
    now = time.monotonic()
    with _cache_lock:
        expires_at = _neg_transcript_cache.get(video_id)
        if expires_at is None:
            return False
        if expires_at <= now:
            _neg_transcript_cache.pop(video_id, None)
            return False
        return True


def _record_negative_cache(video_id: str) -> None:
    expires_at = time.monotonic() + _NEG_CACHE_TTL_SECONDS
    with _cache_lock:
        _neg_transcript_cache[video_id] = expires_at
        _neg_transcript_cache.move_to_end(video_id)
        while len(_neg_transcript_cache) > _MAX_NEG_CACHE_SIZE:
            _neg_transcript_cache.popitem(last=False)


def fetch_youtube_transcript(
    video_id: str,
    *,
    langs: str = "en,en-US,en-GB",
) -> tuple[str, TranscriptResult | None]:
    """Fetch a YouTube transcript from SQLite cache or the configured remote service.

    Returns ``(status, result)`` where ``status`` is one of:
    ``"ok"``, ``"not_configured"``, or ``"unavailable"``.
    """
    clean_id = (video_id or "").strip()
    if not _VIDEO_ID_RE.match(clean_id):
        return "unavailable", None

    # 1. Check SQLite cache first (works even if remote is temporarily unreachable)
    cached = db_get_cached_transcript(clean_id)
    if cached is not None:
        try:
            raw_list = json.loads(cached.segments_json)
        except json.JSONDecodeError:
            raw_list = []
        segments = _parse_segments_list(raw_list)
        if segments:
            return (
                "ok",
                TranscriptResult(
                    video_id=clean_id,
                    language=cached.language,
                    is_generated=cached.is_generated,
                    segments=segments,
                ),
            )

    settings = get_transcript_settings()
    if not settings.endpoint_url:
        return "not_configured", None

    if _is_negatively_cached(clean_id):
        return "unavailable", None

    headers: dict[str, str] = {"Accept": "application/json"}
    if settings.api_token:
        headers["Authorization"] = f"Bearer {settings.api_token}"

    url = f"{settings.endpoint_url}/v1/transcript"
    try:
        resp = requests.get(
            url,
            params={"video_id": clean_id, "langs": langs},
            headers=headers,
            timeout=_TRANSCRIPT_TIMEOUT,
            allow_redirects=False,
            stream=True,
        )
        try:
            if resp.status_code != 200:
                logger.info(
                    "Transcript service returned HTTP %s for %s",
                    resp.status_code,
                    clean_id,
                )
                # Only negatively cache definite video-level misses (404/400);
                # transient upstream 429/502/503/504 should remain retryable.
                if resp.status_code in (400, 404):
                    _record_negative_cache(clean_id)
                return "unavailable", None
            payload = _read_bounded_json(resp, _MAX_TRANSCRIPT_RESPONSE_BYTES)
        finally:
            resp.close()
    except Exception as exc:
        logger.warning(
            "Transcript service request failed for %s: %s",
            clean_id,
            type(exc).__name__,
        )
        _record_negative_cache(clean_id)
        return "unavailable", None

    if not isinstance(payload, dict):
        _record_negative_cache(clean_id)
        return "unavailable", None

    segments = _parse_segments_list(payload.get("segments"))
    if not segments:
        _record_negative_cache(clean_id)
        return "unavailable", None

    language = _clean_text(payload.get("language", "en"))[:24] or "en"
    is_generated = bool(payload.get("is_generated", False))

    serialized = json.dumps(
        [
            {"start": round(s.start, 2), "duration": round(s.duration, 2), "text": s.text}
            for s in segments
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    try:
        db_put_cached_transcript(
            video_id=clean_id,
            language=language,
            is_generated=is_generated,
            segments_json=serialized,
        )
    except Exception as exc:
        logger.warning("Failed to cache transcript for %s: %s", clean_id, exc)

    return (
        "ok",
        TranscriptResult(
            video_id=clean_id,
            language=language,
            is_generated=is_generated,
            segments=segments,
        ),
    )


def extract_transcript_window(
    segments: list[TranscriptSegment],
    timestamp_seconds: int,
    *,
    window_before: int = 12,
    window_after: int = 18,
) -> dict[str, object]:
    """Slice transcript segments overlapping [t - window_before, t + window_after]."""
    t = max(0, int(timestamp_seconds))
    win_start = max(0, t - max(0, int(window_before)))
    win_end = t + max(1, int(window_after))

    matched: list[dict[str, object]] = []
    texts: list[str] = []
    for seg in segments:
        seg_end = seg.start + seg.duration
        if seg_end >= win_start and seg.start <= win_end:
            matched.append(
                {
                    "start": round(seg.start, 2),
                    "duration": round(seg.duration, 2),
                    "text": seg.text,
                }
            )
            texts.append(seg.text)

    # If the timestamp sits in a quiet gap right after/before speech, grab the
    # single closest segment within 30s so the user still gets useful context.
    if not matched and segments:
        closest = min(segments, key=lambda s: abs(s.start - t))
        if abs(closest.start - t) <= 30:
            matched.append(
                {
                    "start": round(closest.start, 2),
                    "duration": round(closest.duration, 2),
                    "text": closest.text,
                }
            )
            texts.append(closest.text)

    return {
        "window_start": win_start,
        "window_end": win_end,
        "snippet_text": " ".join(texts).strip(),
        "snippet_segments": matched,
    }
