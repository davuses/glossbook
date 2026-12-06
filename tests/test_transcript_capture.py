import json
from types import SimpleNamespace

import pytest

import capture
import database
import transcript_service
import utils

pytestmark = pytest.mark.anyio

TEST_API_TOKEN = "test-transcript-api-token-at-least-32-chars"


@pytest.fixture
def configured_api_token(admin_user):
    database.db_create_api_token(
        admin_user.id, "Test Mobile", database.hash_token(TEST_API_TOKEN)
    )
    return TEST_API_TOKEN


def test_parse_timestamp_input_valid_and_invalid():
    assert utils.parse_timestamp_input("0") == 0
    assert utils.parse_timestamp_input("0:00") == 0
    assert utils.parse_timestamp_input("135") == 135
    assert utils.parse_timestamp_input("135s") == 135
    assert utils.parse_timestamp_input("2m15s") == 135
    assert utils.parse_timestamp_input("1h2m3s") == 3723
    assert utils.parse_timestamp_input("12:34") == 754
    assert utils.parse_timestamp_input("1:02:15") == 3735

    assert utils.parse_timestamp_input("") is None
    assert utils.parse_timestamp_input("-5") is None
    assert utils.parse_timestamp_input("1:99") is None
    assert utils.parse_timestamp_input("1:60:00") is None
    assert utils.parse_timestamp_input("abc") is None
    assert utils.parse_timestamp_input("9999999") is None


def test_extract_timestamp_from_url_variants():
    assert utils.extract_timestamp_from_url("https://youtu.be/dQw4w9WgXcQ?t=90") == 90
    assert utils.extract_timestamp_from_url("https://youtu.be/dQw4w9WgXcQ?t=0") == 0
    assert (
        utils.extract_timestamp_from_url(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=2m15s&si=xyz"
        )
        == 135
    )
    assert (
        utils.extract_timestamp_from_url(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&start=45"
        )
        == 45
    )
    assert (
        utils.extract_timestamp_from_url(
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&time_continue=12"
        )
        == 12
    )
    assert utils.extract_timestamp_from_url("https://vimeo.com/123456#t=1m20s") == 80
    assert (
        utils.extract_timestamp_from_url("https://vimeo.com/123456#foo=bar&t=30s") == 30
    )
    assert utils.extract_timestamp_from_url("https://youtu.be/dQw4w9WgXcQ") is None


def test_normalize_page_url_only_strips_ts_on_video_hosts():
    # Video allowlist hosts strip valid timestamps so clips from the same video group together
    assert (
        utils.normalize_page_url("https://vimeo.com/123456?t=90")
        == "https://vimeo.com/123456"
    )
    assert (
        utils.normalize_page_url("https://www.bilibili.com/video/BV1xx?t=45")
        == "https://www.bilibili.com/video/BV1xx"
    )
    # Generic sites MUST preserve ?t= and ?start= (thread IDs, pagination)
    assert (
        utils.normalize_page_url("https://example.com/forum?t=123&start=20")
        == "https://example.com/forum?start=20&t=123"
    )


class _FakeResponse:
    def __init__(self, status_code: int, payload: object):
        self.status_code = status_code
        self._raw = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8")
        )
        self.closed = False

    def iter_content(self, chunk_size: int = 16384):
        yield self._raw

    def close(self):
        self.closed = True


def test_fetch_youtube_title_caches_only_non_empty(monkeypatch):
    calls = {"n": 0}

    def fake_get(url, **kwargs):
        calls["n"] += 1
        assert kwargs.get("allow_redirects") is False
        if calls["n"] == 1:
            return _FakeResponse(503, {"error": "busy"})
        return _FakeResponse(200, {"title": "How &amp; Why &#39;Podcast&#39;\nEp 1"})

    monkeypatch.setattr(transcript_service.requests, "get", fake_get)

    # First call fails transiently -> returns "" and must NOT be cached
    assert transcript_service.fetch_youtube_title("dQw4w9WgXcQ") == ""
    assert calls["n"] == 1

    # Second call succeeds -> unescaped & normalized, then cached
    assert transcript_service.fetch_youtube_title("dQw4w9WgXcQ") == "How & Why 'Podcast' Ep 1"
    assert calls["n"] == 2

    # Third call hits in-memory cache
    assert transcript_service.fetch_youtube_title("dQw4w9WgXcQ") == "How & Why 'Podcast' Ep 1"
    assert calls["n"] == 2

    # Invalid video ID never hits network
    assert transcript_service.fetch_youtube_title("bad id!!") == ""
    assert calls["n"] == 2


def test_fetch_youtube_transcript_remote_sqlite_cache_and_neg_cache(monkeypatch):
    monkeypatch.setenv("DICTIONARY_TRANSCRIPT_ENDPOINT_URL", "https://ts.example.com/")
    monkeypatch.setenv("DICTIONARY_TRANSCRIPT_API_TOKEN", "secret-token")

    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        assert kwargs.get("allow_redirects") is False
        assert kwargs["headers"]["Authorization"] == "Bearer secret-token"
        if kwargs["params"]["video_id"] == "noCaptions1":
            return _FakeResponse(404, {"detail": "No transcript"})
        return _FakeResponse(
            200,
            {
                "video_id": "dQw4w9WgXcQ",
                "language": "en",
                "is_generated": True,
                "segments": [
                    {"start": 10.0, "duration": 3.5, "text": "It&#39;s an\nephemeral trend."},
                    {"start": 14.0, "duration": 3.0, "text": "People &amp; culture move on."},
                ],
            },
        )

    monkeypatch.setattr(transcript_service.requests, "get", fake_get)

    # 1. Remote fetch + SQLite cache write
    status, result = transcript_service.fetch_youtube_transcript("dQw4w9WgXcQ")
    assert status == "ok"
    assert result is not None
    assert len(result.segments) == 2
    assert result.segments[0].text == "It's an ephemeral trend."
    assert result.segments[1].text == "People & culture move on."
    assert len(calls) == 1

    # 2. Second fetch hits SQLite cache (zero network calls)
    status2, result2 = transcript_service.fetch_youtube_transcript("dQw4w9WgXcQ")
    assert status2 == "ok"
    assert result2 is not None
    assert result2.segments[0].text == "It's an ephemeral trend."
    assert len(calls) == 1

    # 3. 404 records negative cache so immediate retry does NOT re-hit remote
    s_miss, r_miss = transcript_service.fetch_youtube_transcript("noCaptions1")
    assert s_miss == "unavailable" and r_miss is None
    assert len(calls) == 2
    s_miss2, r_miss2 = transcript_service.fetch_youtube_transcript("noCaptions1")
    assert s_miss2 == "unavailable" and r_miss2 is None
    assert len(calls) == 2


def test_transcript_env_vars_and_transient_errors_not_negatively_cached(monkeypatch):
    monkeypatch.delenv("DICTIONARY_TRANSCRIPT_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("DICTIONARY_TRANSCRIPT_API_TOKEN", raising=False)
    monkeypatch.setenv("TRANSCRIPT_API_BASE_URL", "https://yt.example.com/")
    monkeypatch.setenv("TRANSCRIPT_API_TOKEN", "spartan-token")

    settings = transcript_service.get_transcript_settings()
    assert settings.endpoint_url == "https://yt.example.com"
    assert settings.api_token == "spartan-token"

    calls = {"n": 0}

    def fake_get(url, **kwargs):
        calls["n"] += 1
        assert kwargs["timeout"] == (5.0, 15.0)
        if calls["n"] == 1:
            return _FakeResponse(504, {"detail": "Upstream timeout"})
        return _FakeResponse(
            200,
            {
                "video_id": "8jPQjjsBbIc",
                "language": "en",
                "is_generated": False,
                "segments": [{"start": 13.24, "duration": 2.56, "text": "Retry succeeded."}],
            },
        )

    monkeypatch.setattr(transcript_service.requests, "get", fake_get)

    s1, r1 = transcript_service.fetch_youtube_transcript("8jPQjjsBbIc")
    assert s1 == "unavailable" and r1 is None
    # 504 is transient so next attempt retries and succeeds
    s2, r2 = transcript_service.fetch_youtube_transcript("8jPQjjsBbIc")
    assert s2 == "ok" and r2 is not None
    assert r2.segments[0].text == "Retry succeeded."
    assert calls["n"] == 2


def test_extract_transcript_window_and_zero_ts():
    segs = [
        transcript_service.TranscriptSegment(0.0, 4.0, "Welcome to the show."),
        transcript_service.TranscriptSegment(5.0, 4.0, "Today we discuss ephemeral art."),
        transcript_service.TranscriptSegment(60.0, 4.0, "Much later in the episode."),
    ]
    win0 = transcript_service.extract_transcript_window(segs, 0)
    assert "Welcome to the show." in win0["snippet_text"]
    assert "Much later" not in win0["snippet_text"]

    # Gap fallback: timestamp 45s is 15s away from segment at 60s
    win_gap = transcript_service.extract_transcript_window(segs, 45, window_before=5, window_after=5)
    assert win_gap["snippet_text"] == "Much later in the episode."


async def test_resolve_url_and_auto_grouping_capture_items(
    client, configured_api_token, monkeypatch
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}

    segs = [
        transcript_service.TranscriptSegment(85.0, 5.0, "That idea proved surprisingly ephemeral."),
        transcript_service.TranscriptSegment(91.0, 4.0, "Within a week nobody remembered it."),
    ]
    monkeypatch.setattr(capture, "fetch_youtube_title", lambda vid, **kw: "Lex Podcast #400")
    monkeypatch.setattr(
        capture,
        "fetch_youtube_transcript",
        lambda vid, **kw: (
            "ok",
            transcript_service.TranscriptResult(
                video_id=vid, language="en", is_generated=False, segments=segs
            ),
        ),
    )

    # 1. Resolve timestamped mobile share link
    resp = await client.post(
        "/api/v1/page-note/resolve-url",
        headers=headers,
        json={"url": "https://youtu.be/dQw4w9WgXcQ?t=1m30s&si=abc"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["canonical_url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert data["title"] == "Lex Podcast #400"
    assert data["timestamp_seconds"] == 90
    assert data["transcript_status"] == "ok"
    assert "ephemeral" in data["snippet_text"]
    assert data["existing_item_count"] == 0

    # 2. Save first word without passing timestamp_seconds -> auto-extracted from URL
    save1 = await client.post(
        "/api/v1/page-note/items",
        headers=headers,
        json={
            "url": "https://youtu.be/dQw4w9WgXcQ?t=1m30s",
            "word": "ephemeral",
            "context": "That idea proved surprisingly ephemeral.",
        },
    )
    assert save1.status_code == 201
    s1 = save1.json()
    assert s1["note"]["title"] == "Lex Podcast #400"
    assert s1["item"]["timestamp_seconds"] == 90
    note_id_1 = s1["note"]["id"]

    # 3. Save second word from a DIFFERENT timestamp on the SAME video -> grouped under same PageNote
    save2 = await client.post(
        "/api/v1/page-note/items",
        headers=headers,
        json={
            "url": "https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=240",
            "word": "ubiquitous",
            "context": "Smartphones became ubiquitous.",
        },
    )
    assert save2.status_code == 201
    s2 = save2.json()
    assert s2["note"]["id"] == note_id_1
    assert s2["item"]["timestamp_seconds"] == 240

    # 4. Re-resolving shows existing_item_count == 2
    resp2 = await client.post(
        "/api/v1/page-note/resolve-url",
        headers=headers,
        json={"url": "https://youtu.be/dQw4w9WgXcQ"},
    )
    assert resp2.status_code == 200
    d2 = resp2.json()
    assert d2["existing_note_id"] == note_id_1
    assert d2["existing_item_count"] == 2
    assert d2["transcript_status"] == "no_timestamp"

    # 5. Non-YouTube link returns not_youtube cleanly
    resp3 = await client.post(
        "/api/v1/page-note/resolve-url",
        headers=headers,
        json={"url": "https://example.com/article?utm_source=x"},
    )
    assert resp3.status_code == 200
    assert resp3.json()["transcript_status"] == "not_youtube"
    assert resp3.json()["canonical_url"] == "https://example.com/article"
