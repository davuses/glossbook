import asyncio
import logging
import time
import urllib.parse
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ai_service import (
    AINotConfiguredError,
    AIRateLimitError,
    AIUpstreamError,
    AIValidationError,
    MAX_AUDIO_BYTES,
    draft_definition,
    generate_context_story,
    grade_pronunciation,
    is_ai_configured,
)
from auth import SlidingWindowLimiter, require_api_user
from i18n import get_request_lang, normalize_lang
from database import (
    CaptureItemRecord,
    PageNoteRecord,
    UserRecord,
    db_add_capture_item,
    db_append_capture_usage,
    db_append_entry_usage,
    db_clear_promoted_items,
    db_count_pending_capture_items,
    db_delete_capture_item,
    db_delete_page_note,
    db_get_entries_by_ids,
    db_get_entries_has_example_by_ids,
    db_get_page_note_by_url,
    db_get_primary_definitions_by_entry_ids,
    db_get_review_progress,
    db_get_study_stats,
    db_promote_capture_items,
    db_update_capture_item,
    db_upsert_page_note,
)
from transcript_service import (
    extract_transcript_window,
    fetch_youtube_title,
    fetch_youtube_transcript,
)
from utils import (
    EXTENSION_VERSION,
    count_due_reviews,
    extract_timestamp_from_url,
    extract_youtube_video_id,
    get_all_words,
    get_dictionary_senses_plain,
    get_due_review_summary,
    get_IPA,
    get_IPA_batch,
    get_thesaurus_senses_plain,
    invalidate_quiz_pool_cache,
    invalidate_words_cache,
    normalize_page_url,
    normalize_pronoun_casing,
    parse_entry_text,
    pick_story_words,
    strip_markdown_to_plain,
    tokenize_story_paragraphs,
    validate_entry_fields,
)

logger = logging.getLogger(__name__)

api_router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(require_api_user)],
)


class UpsertPageNoteRequest(BaseModel):
    url: str
    title: str = ""
    notes_md: str = ""


class AddCaptureItemRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    title: str = ""
    word: str
    context: str = ""
    definition_text: str = ""
    timestamp_seconds: Optional[int] = Field(default=None, ge=0, le=86400 * 7)


class ResolveUrlRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    timestamp_seconds: Optional[int] = Field(default=None, ge=0, le=86400 * 7)


class UpdateCaptureItemRequest(BaseModel):
    word: Optional[str] = None
    context: Optional[str] = None
    definition_text: Optional[str] = None


class PromoteItemsRequest(BaseModel):
    item_ids: list[int] = Field(default_factory=list)


class AppendUsageRequest(BaseModel):
    entry_id: int = Field(..., ge=1)


class EntryAppendUsageRequest(BaseModel):
    sentence: str = Field(..., min_length=1, max_length=1000)


class ClearPromotedRequest(BaseModel):
    note_id: Optional[int] = None


def _canonical_url_or_400(raw_url: str) -> str:
    try:
        return normalize_page_url(raw_url)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


def _serialize_item(
    item: CaptureItemRecord,
    all_words: dict[str, list[int]],
    ipa_map: dict[str, str] | None = None,
) -> dict[str, object]:
    return {
        "id": item.id,
        "page_note_id": item.page_note_id,
        "word": item.word,
        "ipa": (ipa_map or {}).get(item.word, ""),
        "context": item.context,
        "definition_text": item.definition_text,
        "timestamp_seconds": item.timestamp_seconds,
        "promoted_entry_id": item.promoted_entry_id,
        "existing_entry_ids": list(all_words.get(item.word.strip().lower(), [])),
        "created_at": item.created_at,
    }


def _serialize_page_note(
    url: str,
    note: PageNoteRecord | None,
    all_words: dict[str, list[int]],
    fallback_title: str = "",
) -> dict[str, object]:
    if note is None:
        return {
            "id": None,
            "url": url,
            "title": fallback_title.strip(),
            "notes_md": "",
            "created_at": None,
            "updated_at": None,
            "items": [],
        }
    ipa_map = get_IPA_batch(item.word for item in note.items)
    return {
        "id": note.id,
        "url": note.url,
        "title": note.title,
        "notes_md": note.notes_md,
        "created_at": note.created_at,
        "updated_at": note.updated_at,
        "items": [_serialize_item(item, all_words, ipa_map) for item in note.items],
    }


@api_router.get("/page-note", response_class=JSONResponse)
def get_page_note(
    url: str = Query(...),
    title: str = Query(""),
    current_user: UserRecord = Depends(require_api_user),
):
    canonical_url = _canonical_url_or_400(url)
    note = db_get_page_note_by_url(current_user.id, canonical_url)
    all_words = get_all_words(current_user.id)
    payload = _serialize_page_note(canonical_url, note, all_words, fallback_title=title)
    payload["latest_extension_version"] = EXTENSION_VERSION
    payload["ai_enabled"] = is_ai_configured()
    return JSONResponse(
        payload,
        headers={"Cache-Control": "no-store"},
    )


@api_router.get("/summary", response_class=JSONResponse)
def get_user_summary(
    tz: str = Query("", max_length=64),
    current_user: UserRecord = Depends(require_api_user),
):
    due_count, due_review_url = get_due_review_summary(current_user.id)
    progress = db_get_review_progress(current_user.id, tz_name=tz or None)
    pending_inbox_count = db_count_pending_capture_items(current_user.id)
    return JSONResponse(
        {
            "due_count": due_count,
            "due_review_url": due_review_url,
            "reviewed_today": progress.reviewed_today,
            "streak_days": progress.streak_days,
            "pending_inbox_count": pending_inbox_count,
            "ai_enabled": is_ai_configured(),
            "latest_extension_version": EXTENSION_VERSION,
        },
        headers={"Cache-Control": "no-store"},
    )


@api_router.get("/study-stats", response_class=JSONResponse)
def get_study_stats(
    request: Request,
    tz: str = Query("", max_length=64),
    weeks: int = Query(12, ge=1, le=26),
    current_user: UserRecord = Depends(require_api_user),
):
    resolved_tz = tz.strip() or urllib.parse.unquote(
        request.cookies.get("glossbook_tz", "")
    )
    now_ts = int(time.time())
    stats = db_get_study_stats(
        current_user.id, tz_name=resolved_tz or None, weeks=weeks, now=now_ts
    )
    modes = stats["modes"]
    if isinstance(modes, dict):
        for mode_name in ("cloze", "meaning", "listen"):
            mode_info = modes.get(mode_name)
            if isinstance(mode_info, dict):
                mode_info["due"] = count_due_reviews(
                    current_user.id, mode=mode_name, now=now_ts
                )
    progress = db_get_review_progress(
        current_user.id, tz_name=resolved_tz or None, now=now_ts
    )
    stats["summary"] = {
        "reviewed_today": progress.reviewed_today,
        "streak_days": progress.streak_days,
        "studied_cards": progress.studied_cards,
        "learning_cards": progress.learning_cards,
        "mastered_cards": progress.mastered_cards,
    }
    return JSONResponse(stats, headers={"Cache-Control": "no-store"})


@api_router.put("/page-note", response_class=JSONResponse)
def put_page_note(
    payload: UpsertPageNoteRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    canonical_url = _canonical_url_or_400(payload.url)
    note = db_upsert_page_note(
        current_user.id, canonical_url, payload.title, payload.notes_md
    )
    all_words = get_all_words(current_user.id)
    return JSONResponse(
        _serialize_page_note(
            canonical_url, note, all_words, fallback_title=payload.title
        ),
        headers={"Cache-Control": "no-store"},
    )


@api_router.post("/page-note/clear-promoted", response_class=JSONResponse)
def clear_promoted_items(
    payload: Optional[ClearPromotedRequest] = None,
    current_user: UserRecord = Depends(require_api_user),
):
    note_id = payload.note_id if payload is not None else None
    deleted = db_clear_promoted_items(current_user.id, note_id)
    return JSONResponse({"deleted": deleted}, headers={"Cache-Control": "no-store"})


@api_router.delete("/page-note/{note_id}", response_class=JSONResponse)
def delete_page_note(
    note_id: int,
    current_user: UserRecord = Depends(require_api_user),
):
    if not db_delete_page_note(current_user.id, note_id):
        raise HTTPException(status_code=404, detail="Page note not found")
    return JSONResponse({"message": "deleted"}, headers={"Cache-Control": "no-store"})


_resolve_url_rate_limiter = SlidingWindowLimiter(window_seconds=60, max_keys=1024)
_RESOLVE_URL_PER_USER_LIMIT = 30


def _enforce_resolve_url_rate_limit(user_id: int) -> None:
    key = f"resolve_url:{user_id}"
    if _resolve_url_rate_limiter.is_limited(key, _RESOLVE_URL_PER_USER_LIMIT):
        raise HTTPException(
            status_code=429,
            detail="Too many link lookups — please wait a moment and try again.",
            headers={"Retry-After": "60"},
        )
    _resolve_url_rate_limiter.record(key)


@api_router.post("/page-note/resolve-url", response_class=JSONResponse)
async def resolve_capture_url(
    payload: ResolveUrlRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    _enforce_resolve_url_rate_limit(current_user.id)
    canonical_url = _canonical_url_or_400(payload.url)
    video_id = extract_youtube_video_id(payload.url)
    resolved_ts = (
        payload.timestamp_seconds
        if payload.timestamp_seconds is not None
        else extract_timestamp_from_url(payload.url)
    )

    existing_note = await run_in_threadpool(
        db_get_page_note_by_url, current_user.id, canonical_url
    )
    existing_title = existing_note.title.strip() if existing_note else ""

    title = existing_title
    transcript_status = "not_youtube"
    snippet_text = ""
    snippet_segments: list[dict[str, object]] = []

    if video_id:
        tasks: dict[str, asyncio.Future] = {}
        if not title:
            tasks["title"] = run_in_threadpool(fetch_youtube_title, video_id)
        if resolved_ts is not None:
            tasks["transcript"] = run_in_threadpool(fetch_youtube_transcript, video_id)
        else:
            transcript_status = "no_timestamp"

        if tasks:
            keys = list(tasks.keys())
            results = await asyncio.gather(*tasks.values(), return_exceptions=True)
            res_map = dict(zip(keys, results))
            if "title" in res_map and isinstance(res_map["title"], str):
                title = res_map["title"]
            if "transcript" in res_map:
                t_res = res_map["transcript"]
                if isinstance(t_res, tuple) and len(t_res) == 2:
                    transcript_status, transcript_obj = t_res
                    if (
                        transcript_status == "ok"
                        and transcript_obj is not None
                        and resolved_ts is not None
                    ):
                        window = extract_transcript_window(
                            transcript_obj.segments, resolved_ts
                        )
                        snippet_text = str(window["snippet_text"])
                        snippet_segments = list(window["snippet_segments"])  # type: ignore[arg-type]
                else:
                    transcript_status = "unavailable"

    return JSONResponse(
        {
            "canonical_url": canonical_url,
            "title": title,
            "video_id": video_id or "",
            "timestamp_seconds": resolved_ts,
            "existing_note_id": existing_note.id if existing_note else None,
            "existing_item_count": len(existing_note.items) if existing_note else 0,
            "transcript_status": transcript_status,
            "snippet_text": snippet_text,
            "snippet_segments": snippet_segments,
        },
        headers={"Cache-Control": "no-store"},
    )


@api_router.post("/page-note/items", response_class=JSONResponse, status_code=201)
async def add_capture_item(
    payload: AddCaptureItemRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    canonical_url = _canonical_url_or_400(payload.url)
    clean_word = " ".join(payload.word.split())
    if not clean_word:
        raise HTTPException(status_code=400, detail="Word cannot be empty.")

    resolved_ts = (
        payload.timestamp_seconds
        if payload.timestamp_seconds is not None
        else extract_timestamp_from_url(payload.url)
    )
    resolved_title = payload.title.strip()
    if not resolved_title:
        video_id = extract_youtube_video_id(payload.url)
        if video_id:
            existing = await run_in_threadpool(
                db_get_page_note_by_url, current_user.id, canonical_url
            )
            if not existing or not existing.title.strip():
                try:
                    resolved_title = await run_in_threadpool(
                        fetch_youtube_title, video_id, timeout=(1.5, 2.0)
                    )
                except Exception:
                    resolved_title = ""

    note, item = await run_in_threadpool(
        db_add_capture_item,
        current_user.id,
        normalized_url=canonical_url,
        title=resolved_title,
        word=clean_word,
        context=" ".join(payload.context.split()),
        definition_text=payload.definition_text,
        timestamp_seconds=resolved_ts,
    )
    all_words = await run_in_threadpool(get_all_words, current_user.id)
    ipa_map = await run_in_threadpool(get_IPA_batch, [item.word])
    return JSONResponse(
        {
            "url": note.url,
            "note": {
                "id": note.id,
                "url": note.url,
                "title": note.title,
            },
            "item": _serialize_item(item, all_words, ipa_map),
        },
        status_code=201,
        headers={"Cache-Control": "no-store"},
    )


@api_router.patch("/page-note/items/{item_id}", response_class=JSONResponse)
def patch_capture_item(
    item_id: int,
    payload: UpdateCaptureItemRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    word = None
    if payload.word is not None:
        word = " ".join(payload.word.split())
        if not word:
            raise HTTPException(status_code=400, detail="Word cannot be empty.")
    context = (
        " ".join(payload.context.split()) if payload.context is not None else None
    )
    updated = db_update_capture_item(
        current_user.id,
        item_id,
        word=word,
        context=context,
        definition_text=payload.definition_text,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Capture item not found")
    all_words = get_all_words(current_user.id)
    ipa_map = get_IPA_batch([updated.word])
    return JSONResponse(
        {"item": _serialize_item(updated, all_words, ipa_map)},
        headers={"Cache-Control": "no-store"},
    )


@api_router.delete("/page-note/items/{item_id}", response_class=JSONResponse)
def delete_capture_item(
    item_id: int,
    current_user: UserRecord = Depends(require_api_user),
):
    from database import db_delete_capture_item_with_status

    deleted, note_deleted = db_delete_capture_item_with_status(current_user.id, item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Capture item not found")
    return JSONResponse(
        {"message": "deleted", "note_deleted": note_deleted},
        headers={"Cache-Control": "no-store"},
    )


@api_router.post("/page-note/promote", response_class=JSONResponse)
def promote_capture_items(
    payload: PromoteItemsRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    if not payload.item_ids:
        raise HTTPException(status_code=400, detail="No item_ids provided")
    results = db_promote_capture_items(
        current_user.id, payload.item_ids, validate_entry_fields
    )
    if any(r.get("status") == "created" for r in results):
        invalidate_words_cache(current_user.id)
        invalidate_quiz_pool_cache(current_user.id)
    return JSONResponse({"results": results}, headers={"Cache-Control": "no-store"})


@api_router.post(
    "/page-note/items/{item_id}/append-usage", response_class=JSONResponse
)
def append_capture_usage(
    item_id: int,
    payload: AppendUsageRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    result = db_append_capture_usage(
        current_user.id, item_id, payload.entry_id, parse_entry_text
    )
    status = result.get("status")
    if status == "not_found":
        raise HTTPException(status_code=404, detail="Capture item not found")
    if status == "entry_not_found":
        raise HTTPException(status_code=404, detail="Entry not found")
    if status == "empty_context":
        raise HTTPException(
            status_code=400,
            detail="Capture item has no context sentence to append.",
        )
    if status == "conflict":
        raise HTTPException(
            status_code=409,
            detail="Capture item was already added to a different entry.",
        )
    if status == "appended":
        invalidate_quiz_pool_cache(current_user.id)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@api_router.post(
    "/entries/{entry_id}/append-usage", response_class=JSONResponse
)
def append_entry_usage(
    entry_id: int,
    payload: EntryAppendUsageRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    result = db_append_entry_usage(
        current_user.id, entry_id, payload.sentence, parse_entry_text
    )
    status = result.get("status")
    if status == "entry_not_found":
        raise HTTPException(status_code=404, detail="Entry not found")
    if status == "empty_context":
        raise HTTPException(
            status_code=400,
            detail="Sentence cannot be empty.",
        )
    if status == "appended":
        invalidate_quiz_pool_cache(current_user.id)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@api_router.get("/lookup", response_class=JSONResponse)
async def lookup_word(
    word: str = Query(...),
    include_synonym_links: bool = Query(False),
    include_preview: bool = Query(False),
    include_thesaurus: bool = Query(True),
    current_user: UserRecord = Depends(require_api_user),
):
    clean_word = " ".join(word.split())
    if not clean_word:
        raise HTTPException(status_code=400, detail="Word cannot be empty.")

    all_words = get_all_words(current_user.id)
    existing_ids = list(all_words.get(clean_word.lower(), []))
    existing_summaries = db_get_entries_by_ids(current_user.id, existing_ids)

    defs_by_id: dict[int, str] = {}
    has_example_by_id: dict[int, bool] = {}
    if include_preview and existing_summaries:
        found_ids = [s.id for s in existing_summaries]
        defs_by_id = db_get_primary_definitions_by_entry_ids(current_user.id, found_ids)
        has_example_by_id = db_get_entries_has_example_by_ids(current_user.id, found_ids)

    existing_entries = []
    for summary in existing_summaries:
        ctx, parsed_word = parse_entry_text(summary.text)
        entry_obj: dict[str, object] = {
            "id": summary.id,
            "word": parsed_word,
            "context": ctx,
            "visit_count": summary.visit_count,
        }
        if include_preview:
            raw_def = defs_by_id.get(summary.id, "")
            if raw_def:
                plain = " ".join(
                    normalize_pronoun_casing(strip_markdown_to_plain(raw_def)).split()
                )
                if len(plain) > 180:
                    plain = plain[:177].rstrip() + "…"
                entry_obj["definition_preview"] = plain
            else:
                entry_obj["definition_preview"] = ""
            entry_obj["has_example"] = bool(has_example_by_id.get(summary.id, False))
        existing_entries.append(entry_obj)

    tasks: list[object] = [
        run_in_threadpool(get_IPA, clean_word),
        run_in_threadpool(get_dictionary_senses_plain, clean_word),
    ]
    if include_thesaurus:
        tasks.append(run_in_threadpool(get_thesaurus_senses_plain, clean_word))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    ipa = ""
    ipa_result = results[0]
    if isinstance(ipa_result, Exception):
        logger.warning(
            "IPA lookup failed for %r: %s", clean_word, type(ipa_result).__name__
        )
    elif isinstance(ipa_result, str):
        ipa = ipa_result

    dictionary_senses: list[dict[str, object]] = []
    dictionary_error: str | None = None
    dict_result = results[1]
    if isinstance(dict_result, Exception):
        logger.warning(
            "Dictionary lookup failed for %r: %s", clean_word, type(dict_result).__name__
        )
        dictionary_error = "Dictionary lookup temporarily unavailable"
    elif dict_result:
        dictionary_senses = [dict(sense) for sense in dict_result]

    senses: list[dict[str, object]] = []
    thesaurus_error: str | None = None
    if include_thesaurus and len(results) > 2:
        thes_result = results[2]
        if isinstance(thes_result, Exception):
            logger.warning(
                "Thesaurus lookup failed for %r: %s",
                clean_word,
                type(thes_result).__name__,
            )
            thesaurus_error = "Thesaurus lookup temporarily unavailable"
        elif thes_result:
            senses = [dict(sense) for sense in thes_result]

    payload: dict[str, object] = {
        "word": clean_word,
        "ipa": ipa,
        "existing_entries": existing_entries,
        "dictionary_senses": dictionary_senses,
        "dictionary_error": dictionary_error,
        "senses": senses,
        "thesaurus_error": thesaurus_error,
        "ai_enabled": is_ai_configured(),
    }
    if include_synonym_links:
        syn_links: dict[str, int] = {}
        for sense in senses:
            for syn in sense.get("synonyms", []):
                if isinstance(syn, str):
                    key = syn.strip().lower()
                    if key and key not in syn_links and key in all_words:
                        syn_links[key] = all_words[key][0]
        payload["synonym_links"] = syn_links

    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@api_router.get("/quick-search", response_class=JSONResponse)
def quick_search_entries(
    q: str = Query(""),
    limit: int = Query(12, ge=1, le=25),
    include_preview: bool = Query(False),
    current_user: UserRecord = Depends(require_api_user),
):
    from database import db_quick_search

    rows = db_quick_search(current_user.id, q, limit=limit)
    ql = q.strip().lower()
    parsed: list[tuple[int, int, str, str]] = []
    for eid, text in rows:
        context, word = parse_entry_text(text)
        if ql:
            wl = word.lower()
            if wl.startswith(ql):
                rank = 0
            elif ql in wl:
                rank = 1
            else:
                rank = 2
        else:
            rank = 0
        parsed.append((rank, -eid, word, context))
    if ql:
        parsed.sort(key=lambda item: (item[0], item[1]))
    top = parsed[:limit]

    ipa_map: dict[str, str] = {}
    defs_by_id: dict[int, str] = {}
    if include_preview and top:
        try:
            ipa_map = get_IPA_batch(word for _, _, word, _ in top)
        except Exception:
            ipa_map = {}
        defs_by_id = db_get_primary_definitions_by_entry_ids(
            current_user.id, [-neg_id for _, neg_id, _, _ in top]
        )

    items = []
    for _, neg_id, word, context in top:
        eid = -neg_id
        entry_obj: dict[str, object] = {"id": eid, "word": word, "context": context}
        if include_preview:
            entry_obj["ipa"] = ipa_map.get(word, "")
            raw_def = defs_by_id.get(eid, "")
            if raw_def:
                plain = " ".join(
                    normalize_pronoun_casing(strip_markdown_to_plain(raw_def)).split()
                )
                if len(plain) > 180:
                    plain = plain[:177].rstrip() + "…"
                entry_obj["definition_preview"] = plain
            else:
                entry_obj["definition_preview"] = ""
        items.append(entry_obj)

    return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Gemini AI endpoints (Pronunciation Grading & Auto-Definitions)
# ---------------------------------------------------------------------------

_ai_rate_limiter = SlidingWindowLimiter(window_seconds=60, max_keys=1024)
_AI_PER_USER_LIMIT = 20
_AUDIO_READ_CHUNK_SIZE = 65_536


def _enforce_ai_rate_limit(user_id: int) -> None:
    key = f"ai:{user_id}"
    if _ai_rate_limiter.is_limited(key, _AI_PER_USER_LIMIT):
        raise HTTPException(
            status_code=429,
            detail="Too many AI requests — please wait a moment and try again.",
            headers={"Retry-After": "60"},
        )
    _ai_rate_limiter.record(key)


def _resolve_ai_lang(request: Request, explicit_lang: str) -> str:
    norm = normalize_lang(explicit_lang)
    if norm:
        return norm
    return get_request_lang(request)


class AiDefineRequest(BaseModel):
    word: str = Field(..., min_length=1, max_length=120)
    context: str = Field(default="", max_length=1000)
    compact: bool = False
    lang: str = ""


@api_router.post("/pronunciation/grade", response_class=JSONResponse)
async def grade_pronunciation_endpoint(
    request: Request,
    audio: UploadFile = File(...),
    word: str = Form(...),
    ipa: str = Form(""),
    lang: str = Form(""),
    current_user: UserRecord = Depends(require_api_user),
):
    if not is_ai_configured():
        raise HTTPException(
            status_code=503,
            detail="AI pronunciation grading is not configured on this server.",
        )

    clean_word = " ".join(word.split())
    if not clean_word or len(clean_word) > 120:
        raise HTTPException(status_code=400, detail="Word must be 1–120 characters.")

    _enforce_ai_rate_limit(current_user.id)

    chunks: list[bytes] = []
    total_size = 0
    try:
        while True:
            chunk = await audio.read(_AUDIO_READ_CHUNK_SIZE)
            if not chunk:
                break
            total_size += len(chunk)
            if total_size > MAX_AUDIO_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Audio recording exceeds 1 MB limit.",
                )
            chunks.append(chunk)
    finally:
        await audio.close()

    audio_bytes = b"".join(chunks)
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio recording is empty.")

    clean_ipa = " ".join(ipa.split())[:120]
    if not clean_ipa:
        try:
            clean_ipa = await run_in_threadpool(get_IPA, clean_word)
        except Exception:
            clean_ipa = ""

    feedback_lang = _resolve_ai_lang(request, lang.strip())
    mime_type = audio.content_type or "audio/webm"

    try:
        result = await run_in_threadpool(
            grade_pronunciation,
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            word=clean_word,
            ipa=clean_ipa,
            feedback_lang=feedback_lang,
        )
    except AINotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AIRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except AIUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return JSONResponse(
        {
            "verdict": result.verdict,
            "score": result.score,
            "heard": result.heard,
            "stress_ok": result.stress_ok,
            "tips": result.tips,
        },
        headers={"Cache-Control": "no-store"},
    )


@api_router.post("/ai/define", response_class=JSONResponse)
async def ai_define_endpoint(
    request: Request,
    payload: AiDefineRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    if not is_ai_configured():
        raise HTTPException(
            status_code=503,
            detail="AI draft definitions are not configured on this server.",
        )

    clean_word = " ".join(payload.word.split())
    if not clean_word:
        raise HTTPException(status_code=400, detail="Word cannot be empty.")

    _enforce_ai_rate_limit(current_user.id)
    feedback_lang = _resolve_ai_lang(request, payload.lang.strip())

    try:
        result = await run_in_threadpool(
            draft_definition,
            word=clean_word,
            context=payload.context,
            feedback_lang=feedback_lang,
            compact=payload.compact,
        )
    except AINotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AIRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except AIUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return JSONResponse(
        {
            "part_of_speech": result.part_of_speech,
            "definition_md": result.definition_md,
            "example_sentence": result.example_sentence,
            "nuance_note": result.nuance_note,
        },
        headers={"Cache-Control": "no-store"},
    )


class AiStoryRequest(BaseModel):
    exclude_ids: list[int] = Field(default_factory=list, max_length=30)
    count: int = Field(default=5, ge=2, le=6)


@api_router.post("/ai/story", response_class=JSONResponse)
async def ai_story_endpoint(
    payload: AiStoryRequest,
    current_user: UserRecord = Depends(require_api_user),
):
    if not is_ai_configured():
        raise HTTPException(
            status_code=503,
            detail="AI reading passages are not configured on this server.",
        )

    exclude_set = {eid for eid in payload.exclude_ids if isinstance(eid, int) and eid > 0}
    story_words = await run_in_threadpool(
        pick_story_words,
        current_user.id,
        payload.count,
        exclude_set,
    )
    if len(story_words) < 2:
        raise HTTPException(
            status_code=400,
            detail="Add at least 2 entries to your dictionary before generating a reading passage.",
        )

    _enforce_ai_rate_limit(current_user.id)

    ai_words = [
        {"word": sw.word, "definition": sw.definition_preview}
        for sw in story_words
    ]
    try:
        story = await run_in_threadpool(generate_context_story, words=ai_words)
    except AINotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except AIValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AIRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except AIUpstreamError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    tokenized_paragraphs, used_ids = tokenize_story_paragraphs(
        story.paragraphs, story_words
    )
    words_payload = [
        {
            "entry_id": sw.entry_id,
            "word": sw.word,
            "ipa": sw.ipa,
            "definition_preview": sw.definition_preview,
            "reason": sw.reason,
            "used_in_story": sw.entry_id in used_ids,
        }
        for sw in story_words
    ]
    return JSONResponse(
        {
            "title": story.title.strip(),
            "paragraphs": tokenized_paragraphs,
            "words": words_payload,
        },
        headers={"Cache-Control": "no-store"},
    )
