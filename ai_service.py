"""Gemini AI integration for Glossbook (Pronunciation Grading & Auto-Definitions).

Uses the official ``google-genai`` SDK (>= 3.2.0) and the GA Interactions API
with ``store=False`` (ephemeral audio/text, never retained server-side) and
structured JSON outputs via Pydantic schemas.

Configuration is server-level via ``config.toml`` ``[ai]`` or environment
variables (``DICTIONARY_GEMINI_API_KEY`` / ``GEMINI_API_KEY`` and
``DICTIONARY_GEMINI_MODEL``). All service functions also accept an explicit
``api_key`` parameter so per-user BYOK can be layered on later without changing
callers.
"""

from __future__ import annotations

import base64
import logging
import os
import threading
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from google import genai
from pydantic import BaseModel, Field, ValidationError

logger = logging.getLogger(__name__)

AI_CONFIG_PATH = Path(__file__).with_name("config.toml")
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
AI_REQUEST_TIMEOUT_SECONDS = 25.0
MAX_AUDIO_BYTES = 1_048_576  # 1 MiB cap for <= 6s clips

ALLOWED_AUDIO_MIMES = frozenset(
    {
        "audio/webm",
        "audio/ogg",
        "audio/m4a",
        "audio/wav",
        "audio/mp3",
        "audio/mpeg",
        "audio/aac",
        "audio/flac",
    }
)

_MIME_ALIASES = {
    "audio/mp4": "audio/m4a",
    "audio/x-m4a": "audio/m4a",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/opus": "audio/ogg",
}


class AIServiceError(Exception):
    """Base error for AI service failures."""


class AINotConfiguredError(AIServiceError):
    """Raised when no Gemini API key is configured."""


class AIValidationError(AIServiceError):
    """Raised on invalid input (unsupported audio MIME, empty payload, etc.)."""


class AIRateLimitError(AIServiceError):
    """Raised when the upstream Gemini API returns HTTP 429 rate limit."""


class AIUpstreamError(AIServiceError):
    """Raised when the upstream Gemini API fails or returns invalid output."""


@dataclass(frozen=True)
class AISettings:
    api_key: str
    model: str


class PronunciationGradeResult(BaseModel):
    verdict: Literal["great", "close", "retry"] = Field(
        description="Overall pronunciation verdict: 'great' (clear & natural), 'close' (intelligible with minor stress/sound issues), or 'retry' (mispronounced, wrong word, or silent/unclear)."
    )
    score: int = Field(
        ge=0,
        le=100,
        description="Holistic pronunciation accuracy score from 0 to 100.",
    )
    heard: str = Field(
        default="",
        max_length=160,
        description="What the speaker actually sounded like (word or phonetic approximation), or empty string if silent/noise.",
    )
    stress_ok: bool = Field(
        description="Whether lexical stress landed on the right syllable(s)."
    )
    tips: list[str] = Field(
        min_length=1,
        max_length=3,
        description="1 to 3 concise, concrete coaching points on sounds or syllable stress.",
    )


class _DraftDefinitionSchema(BaseModel):
    part_of_speech: str = Field(
        default="",
        max_length=40,
        description="Part of speech, e.g. 'noun', 'verb', 'adjective', 'phrasal verb', 'idiom'.",
    )
    definition_md: str = Field(
        min_length=1,
        max_length=1200,
        description="Concise learner-friendly plain-English definition tailored to any supplied context.",
    )
    nuance_note: str = Field(
        default="",
        max_length=300,
        description="Optional short usage, collocation, or register note (empty string if unnecessary).",
    )


class DraftDefinitionResult(BaseModel):
    part_of_speech: str = Field(
        default="",
        max_length=40,
        description="Part of speech, e.g. 'noun', 'verb', 'adjective', 'phrasal verb', 'idiom'.",
    )
    definition_md: str = Field(
        min_length=1,
        max_length=1200,
        description="Concise learner-friendly definition tailored to any supplied context.",
    )
    example_sentence: str = Field(
        default="",
        max_length=400,
        description="Deprecated wire-compatibility field; always empty so saved examples stay real reading quotes.",
    )
    nuance_note: str = Field(
        default="",
        max_length=300,
        description="Optional short usage, collocation, or register note (empty string if unnecessary).",
    )


class ContextStoryResult(BaseModel):
    title: str = Field(
        min_length=1,
        max_length=100,
        description="Short, natural plain-English title for the reading passage.",
    )
    paragraphs: list[str] = Field(
        min_length=1,
        max_length=2,
        description="1 or 2 short natural plain-English paragraphs weaving in all target words.",
    )


_client_cache_lock = threading.Lock()
_client_cache: dict[str, genai.Client] = {}


def load_ai_config(config_path: Path | None = None) -> dict[str, object]:
    """Load the optional [ai] table from config.toml without failing when absent."""
    path = config_path or AI_CONFIG_PATH
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as exc:
        logger.warning("config.toml contains invalid TOML while reading [ai]: %s", exc)
        return {}

    ai_table = data.get("ai", {})
    if not isinstance(ai_table, dict):
        return {}
    return ai_table


def get_ai_settings() -> AISettings:
    """Resolve Gemini API key & model from environment first, then config.toml [ai]."""
    ai_cfg = load_ai_config()

    cfg_key = ai_cfg.get("gemini_api_key", "")
    cfg_key_str = cfg_key.strip() if isinstance(cfg_key, str) else ""
    api_key = (
        os.environ.get("DICTIONARY_GEMINI_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or cfg_key_str
    ).strip()

    cfg_model = ai_cfg.get("model", "")
    cfg_model_str = cfg_model.strip() if isinstance(cfg_model, str) else ""
    model = (
        os.environ.get("DICTIONARY_GEMINI_MODEL")
        or cfg_model_str
        or DEFAULT_GEMINI_MODEL
    ).strip() or DEFAULT_GEMINI_MODEL

    return AISettings(api_key=api_key, model=model)


def is_ai_configured() -> bool:
    return bool(get_ai_settings().api_key)


def normalize_audio_mime(raw_mime: str | None) -> str:
    """Strip codec parameters (e.g. ';codecs=opus'), map aliases, and validate."""
    if not raw_mime or not isinstance(raw_mime, str):
        raise AIValidationError("Missing audio MIME type.")
    base = raw_mime.split(";", 1)[0].strip().lower()
    base = _MIME_ALIASES.get(base, base)
    if base not in ALLOWED_AUDIO_MIMES:
        raise AIValidationError(f"Unsupported audio format: {base or 'unknown'}")
    return base


def _get_client(api_key: str) -> genai.Client:
    with _client_cache_lock:
        client = _client_cache.get(api_key)
        if client is None:
            # Fail fast on upstream 429/5xx instead of hanging interactive UI requests
            # across multi-minute SDK backoff loops.
            client = genai.Client(
                api_key=api_key,
                http_options={"retry_options": {"attempts": 1}},
            )
            if len(_client_cache) >= 8:
                _client_cache.clear()
            _client_cache[api_key] = client
        return client


def _is_upstream_rate_limit(exc: Exception) -> bool:
    if getattr(exc, "status_code", None) == 429 or getattr(exc, "code", None) == 429:
        return True
    return type(exc).__name__ == "RateLimitError"


def _resolve_credentials(
    api_key: str | None = None, model: str | None = None
) -> tuple[str, str]:
    settings = get_ai_settings()
    resolved_key = (api_key if api_key is not None else settings.api_key).strip()
    if not resolved_key:
        raise AINotConfiguredError(
            "AI features are not configured on this server."
        )
    resolved_model = (model or settings.model or DEFAULT_GEMINI_MODEL).strip()
    return resolved_key, resolved_model


def grade_pronunciation(
    *,
    audio_bytes: bytes,
    mime_type: str,
    word: str,
    ipa: str = "",
    feedback_lang: str = "en",
    api_key: str | None = None,
    model: str | None = None,
) -> PronunciationGradeResult:
    """Grade an English learner's spoken pronunciation clip using Gemini."""
    clean_word = " ".join((word or "").split())
    if not clean_word or len(clean_word) > 120:
        raise AIValidationError("Target word must be 1–120 characters.")
    if not audio_bytes:
        raise AIValidationError("Audio recording is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise AIValidationError("Audio recording exceeds 1 MB limit.")

    clean_mime = normalize_audio_mime(mime_type)
    clean_ipa = " ".join((ipa or "").split())[:120]
    use_zh = feedback_lang == "zh-CN"

    resolved_key, resolved_model = _resolve_credentials(api_key=api_key, model=model)
    client = _get_client(resolved_key)

    lang_rule = (
        "Write every item in 'tips' in concise, natural Simplified Chinese (keep IPA symbols and English example sounds in English)."
        if use_zh
        else "Write every item in 'tips' in concise, encouraging, actionable English."
    )
    system_instruction = (
        "You are an expert English pronunciation coach evaluating a learner's short spoken recording "
        "of a single target English word or phrase.\n"
        "Strict rules:\n"
        "1. Listen carefully to the actual audio. NEVER assume or hallucinate the target word.\n"
        "2. If the audio is silent, background noise only, unintelligible, cut off, or clearly a different word, "
        "set heard to '' (or the different word actually spoken), verdict to 'retry', score <= 30, and stress_ok to false.\n"
        "3. Judge lexical stress, vowel quality, and consonant clarity realistically for American/British English.\n"
        "4. Return 'great' (score 85–100) when clear and natural, 'close' (score 60–84) when understandable with fixable stress/sound issues, "
        "or 'retry' (score 0–59) when unclear or wrong.\n"
        f"5. Provide 1 to 3 short, specific tips (max ~18 words each). {lang_rule}"
    )

    prompt_lines = [f"Target English word/phrase: {clean_word}"]
    if clean_ipa:
        prompt_lines.append(f"Reference IPA: /{clean_ipa}/")
    prompt_lines.append("Evaluate the learner's pronunciation in the attached audio clip.")

    b64_audio = base64.b64encode(audio_bytes).decode("ascii")

    try:
        interaction = client.interactions.create(
            model=resolved_model,
            system_instruction=system_instruction,
            input=[
                {"type": "text", "text": "\n".join(prompt_lines)},
                {"type": "audio", "data": b64_audio, "mime_type": clean_mime},
            ],
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": PronunciationGradeResult.model_json_schema(),
            },
            store=False,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.warning("Gemini pronunciation grading failed: %s", type(exc).__name__)
        if _is_upstream_rate_limit(exc):
            raise AIRateLimitError(
                "Gemini API rate limit reached — please try again later."
            ) from exc
        raise AIUpstreamError("Pronunciation grading temporarily unavailable.") from exc

    raw_text = getattr(interaction, "output_text", None)
    if not raw_text:
        raise AIUpstreamError("AI returned an empty pronunciation response.")

    try:
        return PronunciationGradeResult.model_validate_json(raw_text)
    except ValidationError as exc:
        logger.warning("Invalid JSON from Gemini pronunciation grading: %s", exc)
        raise AIUpstreamError("AI returned an unreadable pronunciation response.") from exc


def draft_definition(
    *,
    word: str,
    context: str = "",
    feedback_lang: str = "en",
    compact: bool = False,
    api_key: str | None = None,
    model: str | None = None,
) -> DraftDefinitionResult:
    """Draft a Longman/Oxford Learner-style plain-English definition (no synthetic examples)."""
    clean_word = " ".join((word or "").split())
    if not clean_word or len(clean_word) > 120:
        raise AIValidationError("Word must be 1–120 characters.")
    clean_context = " ".join((context or "").split())[:1000]
    _ = feedback_lang  # Definitions stay pure learner-English (LDOCE/OALD style)

    resolved_key, resolved_model = _resolve_credentials(api_key=api_key, model=model)
    client = _get_client(resolved_key)

    format_rule = (
        "Format definition_md as 1 short plain-text sentence or clause (no Markdown, no headings, no part-of-speech prefix)."
        if compact
        else "Format definition_md cleanly in Markdown starting with **part of speech** followed by 1 plain, clear explanation (add a second short bullet only if a second core meaning is essential and no context was given; no headings)."
    )
    system_instruction = (
        "You write English-to-English learner dictionary definitions in the exact style of the "
        "Longman Dictionary of Contemporary English (LDOCE) and Oxford Learner's Dictionary.\n"
        "Strict rules:\n"
        "1. SIMPLE DEFINING VOCABULARY ONLY: Explain the word using only everyday, common English words "
        "(around the top 2,000–3,000 words an intermediate learner already knows). NEVER define a word with "
        "hard, rare, or academic synonyms (for example, never define 'ephemeral' using 'transient' or 'fleeting', "
        "never define 'laconic' using 'curt' or 'terse', and never use stiff dictionary language like "
        "'characterized by', 'pertaining to', 'denoting', or 'phenomena').\n"
        "2. CLEAR REAL-LIFE PHRASING: Explain what the word actually means in everyday life using natural "
        "patterns like 'to ...', 'someone who ...', 'something that ...', or 'if you ..., you ...'. "
        "Never reuse the target word or its root inside the definition.\n"
        "3. PURE ENGLISH ONLY: Write definition_md and nuance_note in simple English only "
        "(no translations or non-English glosses).\n"
        "4. CONTEXT FOCUS: If a source context sentence is given, explain ONLY the sense used in that context.\n"
        f"5. {format_rule}\n"
        "6. NUANCE NOTE: Optional 1 short plain-English note on common pattern or tone (e.g. 'Informal; often used as "
        "\"hunker down for sth\"'), or empty string if nothing extra is needed.\n\n"
        "Style examples (compact plain text):\n"
        "- ephemeral -> definition_md: \"lasting for only a very short time\" | "
        "nuance_note: \"Formal; often used about fame, beauty, or trends.\"\n"
        "- laconic -> definition_md: \"using very few words when you speak or write, often seeming slightly unfriendly or dry\" | "
        "nuance_note: \"Formal; usually describes a person, answer, or writing style.\"\n"
        "- hunker down -> definition_md: \"to stay in a safe, sheltered place until a difficult or dangerous time is over\" | "
        "nuance_note: \"Informal; often used as 'hunker down for/in sth'.\""
    )

    prompt_lines = [f"Target English word/phrase: {clean_word}"]
    if clean_context:
        prompt_lines.append(f"Source context: {clean_context}")
    prompt_lines.append("Draft a plain-English learner definition.")

    try:
        interaction = client.interactions.create(
            model=resolved_model,
            system_instruction=system_instruction,
            input="\n".join(prompt_lines),
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": _DraftDefinitionSchema.model_json_schema(),
            },
            store=False,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.warning("Gemini draft definition failed: %s", type(exc).__name__)
        if _is_upstream_rate_limit(exc):
            raise AIRateLimitError(
                "Gemini API rate limit reached — please try again later."
            ) from exc
        raise AIUpstreamError("AI definition draft temporarily unavailable.") from exc

    raw_text = getattr(interaction, "output_text", None)
    if not raw_text:
        raise AIUpstreamError("AI returned an empty definition response.")

    try:
        parsed = _DraftDefinitionSchema.model_validate_json(raw_text)
    except ValidationError as exc:
        logger.warning("Invalid JSON from Gemini draft definition: %s", exc)
        raise AIUpstreamError("AI returned an unreadable definition response.") from exc

    return DraftDefinitionResult(
        part_of_speech=parsed.part_of_speech,
        definition_md=parsed.definition_md,
        example_sentence="",
        nuance_note=parsed.nuance_note,
    )


def generate_context_story(
    *,
    words: list[dict[str, str]],
    api_key: str | None = None,
    model: str | None = None,
) -> ContextStoryResult:
    """Generate an ephemeral 1-2 paragraph plain-English reading passage
    weaving together the supplied vocabulary words (store=False, never saved)."""
    cleaned_words: list[tuple[str, str]] = []
    for item in words:
        w = " ".join((item.get("word") or "").split())[:80]
        d = " ".join((item.get("definition") or "").split())[:220]
        if w:
            cleaned_words.append((w, d))
    if len(cleaned_words) < 2:
        raise AIValidationError("At least 2 words are required for a context story.")

    resolved_key, resolved_model = _resolve_credentials(api_key=api_key, model=model)
    client = _get_client(resolved_key)

    system_instruction = (
        "You write short, engaging, natural English reading passages for intermediate-to-advanced "
        "English learners to practice recognizing their own vocabulary in context.\n"
        "Strict rules:\n"
        "1. PLAIN SURROUNDING ENGLISH: Write all surrounding prose using clear, everyday English "
        "(Longman/Oxford defining vocabulary level) so the learner can focus on the target words.\n"
        "2. NATURAL STORY: Write 1 or 2 cohesive, realistic paragraphs (100–170 words total) about an "
        "everyday situation, conversation, or short anecdote. Never sound like a textbook drill or forced list.\n"
        "3. USE EVERY TARGET WORD ACCURATELY: Use every target word or phrase naturally in the exact sense "
        "described by its gloss (if provided). Use either the exact base form or a simple plural / past / -ing "
        "inflection so it is easy to spot — do NOT turn a target word into a distant derived form (e.g., use "
        "'ephemeral', not 'ephemerally').\n"
        "4. PLAIN TEXT ONLY: Never use Markdown formatting, asterisks, quotes, or brackets to highlight the target words.\n"
        "5. TITLE: Write a short, natural headline (3–7 words) without reusing the target words."
    )

    word_lines = []
    for w, d in cleaned_words:
        if d:
            word_lines.append(f"- {w}: {d}")
        else:
            word_lines.append(f"- {w}")
    prompt = (
        "Target vocabulary words to weave naturally into the passage:\n"
        + "\n".join(word_lines)
        + "\n\nWrite the short reading passage."
    )

    try:
        interaction = client.interactions.create(
            model=resolved_model,
            system_instruction=system_instruction,
            input=prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": ContextStoryResult.model_json_schema(),
            },
            store=False,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.warning("Gemini context story failed: %s", type(exc).__name__)
        if _is_upstream_rate_limit(exc):
            raise AIRateLimitError(
                "Gemini API rate limit reached — please try again later."
            ) from exc
        raise AIUpstreamError("Reading passage generation temporarily unavailable.") from exc

    raw_text = getattr(interaction, "output_text", None)
    if not raw_text:
        raise AIUpstreamError("AI returned an empty reading passage.")

    try:
        return ContextStoryResult.model_validate_json(raw_text)
    except ValidationError as exc:
        logger.warning("Invalid JSON from Gemini context story: %s", exc)
        raise AIUpstreamError("AI returned an unreadable reading passage.") from exc
