import re
from types import SimpleNamespace

import pytest

import ai_service
import capture
import database


def _csrf_from_html(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


async def _login_and_csrf(client) -> str:
    login_page = await client.get("/login")
    login_csrf = _csrf_from_html(login_page.text)
    resp = await client.post(
        "/login",
        data={
            "username": "test-admin",
            "password": "correct horse battery staple",
            "next_path": "/",
            "csrf_token": login_csrf,
        },
    )
    assert resp.status_code == 303
    root = await client.get("/")
    return _csrf_from_html(root.text)


def _make_fake_client(output_text: str, captured_calls: list[dict]):
    class _FakeInteractions:
        def create(self, **kwargs):
            captured_calls.append(kwargs)
            return SimpleNamespace(output_text=output_text)

    return SimpleNamespace(interactions=_FakeInteractions())


def test_ai_mime_normalization_and_validation():
    assert ai_service.normalize_audio_mime("audio/webm;codecs=opus") == "audio/webm"
    assert ai_service.normalize_audio_mime("audio/ogg; codecs=opus") == "audio/ogg"
    assert ai_service.normalize_audio_mime("audio/mp4") == "audio/m4a"
    assert ai_service.normalize_audio_mime("AUDIO/X-WAV") == "audio/wav"

    with pytest.raises(ai_service.AIValidationError):
        ai_service.normalize_audio_mime("application/pdf")
    with pytest.raises(ai_service.AIValidationError):
        ai_service.normalize_audio_mime("")


@pytest.mark.anyio
async def test_ai_hidden_and_returns_503_when_unconfigured(
    client, admin_user, monkeypatch
):
    csrf = await _login_and_csrf(client)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("DICTIONARY_GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(ai_service, "load_ai_config", lambda config_path=None: {})

    eid = database.db_add_entry(
        admin_user.id,
        "ephemeral",
        definition_text="",
        example_text="The ephemeral mist faded.",
    )
    entry_resp = await client.get(f"/entry/{eid}")
    assert entry_resp.status_code == 200
    assert "data-pron-grade" not in entry_resp.text
    assert "ai-draft-add-def-btn" not in entry_resp.text

    add_resp = await client.get("/add_entry")
    assert add_resp.status_code == 200
    assert "add-entry-ai-draft" not in add_resp.text

    grade_resp = await client.post(
        "/api/v1/pronunciation/grade",
        data={"word": "ephemeral"},
        files={"audio": ("clip.webm", b"fake-audio-bytes", "audio/webm")},
        headers={"X-CSRF-Token": csrf},
    )
    assert grade_resp.status_code == 503

    define_resp = await client.post(
        "/api/v1/ai/define",
        json={"word": "ephemeral"},
        headers={"X-CSRF-Token": csrf},
    )
    assert define_resp.status_code == 503


@pytest.mark.anyio
async def test_ai_pronunciation_grade_endpoint_and_ui(
    client, admin_user, monkeypatch
):
    csrf = await _login_and_csrf(client)
    capture._ai_rate_limiter.clear()
    monkeypatch.setenv("DICTIONARY_GEMINI_API_KEY", "test-gemini-key")

    calls: list[dict] = []
    fake_json = (
        '{"verdict":"close","score":82,"heard":"eh-FEM-er-ul",'
        '"stress_ok":true,"tips":["Soften the final vowel into a schwa /ə/."]}'
    )
    monkeypatch.setattr(
        ai_service, "_get_client", lambda key: _make_fake_client(fake_json, calls)
    )

    eid = database.db_add_entry(
        admin_user.id,
        "ephemeral",
        definition_text="",
        example_text="The ephemeral mist faded.",
    )
    entry_resp = await client.get(f"/entry/{eid}")
    assert entry_resp.status_code == 200
    assert "data-pron-grade" in entry_resp.text
    assert "entry-pron-feedback" in entry_resp.text
    assert "ai-draft-add-def-btn" in entry_resp.text

    resp = await client.post(
        "/api/v1/pronunciation/grade",
        data={"word": "ephemeral", "ipa": "ɪˈfɛməɹəl"},
        files={"audio": ("clip.webm", b"RIFF-audio-bytes", "audio/webm;codecs=opus")},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    body = resp.json()
    assert body["verdict"] == "close"
    assert body["score"] == 82
    assert body["stress_ok"] is True
    assert len(body["tips"]) == 1

    # Verify Interactions API contract: store=False, stripped audio/webm mime, JSON schema
    assert len(calls) == 1
    assert calls[0]["store"] is False
    assert calls[0]["response_format"]["mime_type"] == "application/json"
    audio_part = calls[0]["input"][1]
    assert audio_part["type"] == "audio"
    assert audio_part["mime_type"] == "audio/webm"

    # Empty upload -> 400
    empty_resp = await client.post(
        "/api/v1/pronunciation/grade",
        data={"word": "ephemeral"},
        files={"audio": ("clip.webm", b"", "audio/webm")},
        headers={"X-CSRF-Token": csrf},
    )
    assert empty_resp.status_code == 400

    # Oversized upload (> 1 MiB) -> 413
    too_big = b"x" * (ai_service.MAX_AUDIO_BYTES + 16)
    big_resp = await client.post(
        "/api/v1/pronunciation/grade",
        data={"word": "ephemeral"},
        files={"audio": ("clip.webm", too_big, "audio/webm")},
        headers={"X-CSRF-Token": csrf},
    )
    assert big_resp.status_code == 413


@pytest.mark.anyio
async def test_ai_define_endpoint_and_rate_limit(
    client, admin_user, monkeypatch
):
    csrf = await _login_and_csrf(client)
    capture._ai_rate_limiter.clear()
    monkeypatch.setenv("DICTIONARY_GEMINI_API_KEY", "test-gemini-key")

    calls: list[dict] = []
    fake_json = (
        '{"part_of_speech":"adjective","definition_md":"Lasting for a very short time.",'
        '"nuance_note":"Often used in formal or literary prose."}'
    )
    monkeypatch.setattr(
        ai_service, "_get_client", lambda key: _make_fake_client(fake_json, calls)
    )

    add_resp = await client.get("/add_entry")
    assert add_resp.status_code == 200
    assert "add-entry-ai-draft" in add_resp.text

    resp = await client.post(
        "/api/v1/ai/define",
        json={
            "word": "ephemeral",
            "context": "Fame on social media is ephemeral.",
            "compact": True,
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    data = resp.json()
    assert data["part_of_speech"] == "adjective"
    assert data["example_sentence"] == ""
    assert "example_sentence" not in calls[0]["response_format"]["schema"]["properties"]
    assert calls[0]["store"] is False

    # Rate limit triggers 429 cleanly
    monkeypatch.setattr(capture, "_AI_PER_USER_LIMIT", 1)
    limited_resp = await client.post(
        "/api/v1/ai/define",
        json={"word": "ephemeral"},
        headers={"X-CSRF-Token": csrf},
    )
    assert limited_resp.status_code == 429
    assert limited_resp.headers.get("retry-after") == "60"

    # Upstream Gemini 429 maps cleanly to HTTP 429
    capture._ai_rate_limiter.clear()
    monkeypatch.setattr(capture, "_AI_PER_USER_LIMIT", 20)

    class RateLimitError(Exception):
        status_code = 429

    class _RateLimitedInteractions:
        def create(self, **kwargs):
            raise RateLimitError("quota exceeded")

    monkeypatch.setattr(
        ai_service,
        "_get_client",
        lambda key: SimpleNamespace(interactions=_RateLimitedInteractions()),
    )
    upstream_429 = await client.post(
        "/api/v1/ai/define",
        json={"word": "ephemeral"},
        headers={"X-CSRF-Token": csrf},
    )
    assert upstream_429.status_code == 429


@pytest.mark.anyio
async def test_ai_story_page_tokenization_and_ephemeral_contract(
    client, admin_user, monkeypatch
):
    import utils

    csrf = await _login_and_csrf(client)
    capture._ai_rate_limiter.clear()
    monkeypatch.delenv("DICTIONARY_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(ai_service, "load_ai_config", lambda *a, **k: {})

    # Disabled AI: /story shows calm disabled message, POST returns 503
    disabled_page = await client.get("/story")
    assert disabled_page.status_code == 200
    assert "not configured" in disabled_page.text.lower()
    disabled_api = await client.post(
        "/api/v1/ai/story",
        json={"count": 5},
        headers={"X-CSRF-Token": csrf},
    )
    assert disabled_api.status_code == 503

    # Configure AI, but < 2 entries -> 400
    monkeypatch.setenv("DICTIONARY_GEMINI_API_KEY", "test-gemini-key")
    e1 = database.db_add_entry(
        admin_user.id,
        "take",
        definition_text="To carry or move something.",
    )
    too_few = await client.post(
        "/api/v1/ai/story",
        json={"count": 5},
        headers={"X-CSRF-Token": csrf},
    )
    assert too_few.status_code == 400

    # Add overlapping phrase + duplicate headword to verify deduplication & longest-match tokenization
    e2 = database.db_add_entry(
        admin_user.id,
        "take off",
        definition_text="To suddenly become successful or leave the ground.",
    )
    database.db_add_entry(
        admin_user.id,
        "second sense - take",
        definition_text="Duplicate headword sense.",
    )
    e3 = database.db_add_entry(
        admin_user.id,
        "ephemeral",
        definition_text="Lasting for only a very short time.",
    )
    # Mark e3 as due so it gets prioritized
    database.db_grade_review_card(admin_user.id, e3, "meaning", "again")
    with database.Session(database.engine) as session:
        rs = session.get(database.ReviewState, (e3, "meaning"))
        assert rs is not None
        rs.due_at = int(database.time.time()) - 60
        session.commit()

    picked = utils.pick_story_words(admin_user.id, count=5)
    picked_words_lower = [w.word.lower() for w in picked]
    assert len(picked_words_lower) == len(set(picked_words_lower))
    assert picked[0].entry_id == e3
    assert picked[0].reason == "due"

    # Overlapping match test: "took off" must match "take off" (e2), not "take" (e1)
    tokens, used_ids = utils.tokenize_story_paragraphs(
        ["The little cafe took off quickly, though the early fame felt ephemeral."],
        picked,
    )
    word_tokens = [tok for tok in tokens[0] if tok["type"] == "word"]
    assert word_tokens[0]["text"] == "took off"
    assert word_tokens[0]["entry_id"] == e2
    assert word_tokens[1]["text"] == "ephemeral"
    assert word_tokens[1]["entry_id"] == e3
    assert e2 in used_ids and e3 in used_ids and e1 not in used_ids

    # Full POST /api/v1/ai/story with mocked Gemini
    calls: list[dict] = []
    fake_story_json = (
        '{"title":"A Busy Autumn Morning",'
        '"paragraphs":["The little cafe took off overnight, though its early buzz felt ephemeral."]}'
    )
    monkeypatch.setattr(
        ai_service, "_get_client", lambda key: _make_fake_client(fake_story_json, calls)
    )

    story_page = await client.get("/story")
    assert story_page.status_code == 200
    assert "story-generate-btn" in story_page.text
    assert "never added to your saved examples" in story_page.text.lower()

    resp = await client.post(
        "/api/v1/ai/story",
        json={"count": 5, "exclude_ids": []},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    data = resp.json()
    assert data["title"] == "A Busy Autumn Morning"
    assert len(data["paragraphs"]) == 1
    assert any(
        tok.get("type") == "word" and tok.get("entry_id") == e2
        for tok in data["paragraphs"][0]
    )
    assert calls[0]["store"] is False

    # Ephemeral invariant: Entry.example must remain completely untouched
    assert database.db_get_entry_by_id(admin_user.id, e1).example is None
    assert database.db_get_entry_by_id(admin_user.id, e2).example is None
    assert database.db_get_entry_by_id(admin_user.id, e3).example is None

