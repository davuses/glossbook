import re

import pytest
from sqlalchemy import create_engine

import auth
import capture
import database
import thesaurus
import utils


pytestmark = pytest.mark.anyio

TEST_API_TOKEN = "test-extension-api-token-at-least-32-chars"


def _csrf_from_html(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


async def _login(client):
    login_page = await client.get("/login")
    csrf_token = _csrf_from_html(login_page.text)
    response = await client.post(
        "/login",
        data={
            "username": "test-admin",
            "password": "correct horse battery staple",
            "next_path": "/inbox",
            "csrf_token": csrf_token,
        },
    )
    assert response.status_code == 303


@pytest.fixture
def configured_api_token(admin_user):
    database.db_create_api_token(
        admin_user.id, "Test Chrome", database.hash_token(TEST_API_TOKEN)
    )
    return TEST_API_TOKEN


def test_normalize_page_url_variants():
    expected_yt = "https://www.youtube.com/watch?v=VeHFu956WKE"
    assert utils.normalize_page_url("https://youtu.be/VeHFu956WKE?t=2460") == expected_yt
    assert (
        utils.normalize_page_url(
            "https://www.youtube.com/watch?v=VeHFu956WKE&t=2460s&si=abc123"
        )
        == expected_yt
    )
    assert (
        utils.normalize_page_url("https://m.youtube.com/watch?v=VeHFu956WKE#frag")
        == expected_yt
    )
    assert (
        utils.normalize_page_url("https://music.youtube.com/watch?v=VeHFu956WKE")
        == expected_yt
    )
    assert (
        utils.normalize_page_url("https://www.youtube.com/shorts/VeHFu956WKE?feature=share")
        == expected_yt
    )
    assert (
        utils.normalize_page_url("https://www.youtube.com/live/VeHFu956WKE")
        == expected_yt
    )
    assert (
        utils.normalize_page_url("https://www.youtube.com/embed/VeHFu956WKE")
        == expected_yt
    )

    # Non-video YouTube pages stay intact
    assert (
        utils.normalize_page_url("https://www.youtube.com/@somechannel/")
        == "https://www.youtube.com/@somechannel"
    )

    # Tracking params & fragments stripped, query params sorted
    assert (
        utils.normalize_page_url(
            "HTTPS://Example.COM/article/?b=2&utm_source=x&fbclid=1&a=1#section"
        )
        == "https://example.com/article?a=1&b=2"
    )
    assert (
        utils.normalize_page_url("http://localhost:8001/entries/")
        == "http://localhost:8001/entries"
    )

    with pytest.raises(ValueError):
        utils.normalize_page_url("chrome://extensions")
    with pytest.raises(ValueError):
        utils.normalize_page_url("javascript:alert(1)")


async def test_api_auth_bearer_fail_closed_and_session_csrf(
    client, admin_user
):
    # No DB token yet -> bearer rejected fail-closed
    r_unconf = await client.get(
        "/api/v1/page-note?url=https://example.com/a",
        headers={"Authorization": f"Bearer {TEST_API_TOKEN}"},
    )
    assert r_unconf.status_code == 401
    assert r_unconf.headers.get("www-authenticate") == "Bearer"

    # Provision a per-user DB token
    database.db_create_api_token(
        admin_user.id, "Test Chrome", database.hash_token(TEST_API_TOKEN)
    )

    # Unauthenticated without header -> 401 JSON
    r_none = await client.get("/api/v1/page-note?url=https://example.com/a")
    assert r_none.status_code == 401
    assert r_none.json()["detail"] == "Authentication required"

    # Valid bearer works
    r_ok = await client.get(
        "/api/v1/page-note?url=https://example.com/a",
        headers={"Authorization": f"Bearer {TEST_API_TOKEN}"},
    )
    assert r_ok.status_code == 200

    # Logged-in session still fails closed if a bad Authorization header is sent
    await _login(client)
    r_bad_bearer = await client.get(
        "/api/v1/page-note?url=https://example.com/a",
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r_bad_bearer.status_code == 401
    assert r_bad_bearer.headers.get("www-authenticate") == "Bearer"

    # Session without Authorization works on GET, requires CSRF header on PUT
    assert (
        await client.get("/api/v1/page-note?url=https://example.com/a")
    ).status_code == 200
    assert (
        await client.put(
            "/api/v1/page-note",
            json={"url": "https://example.com/a", "notes_md": "hi"},
        )
    ).status_code == 403

    inbox_html = (await client.get("/inbox")).text
    csrf = _csrf_from_html(inbox_html)
    r_put = await client.put(
        "/api/v1/page-note",
        json={"url": "https://example.com/a", "notes_md": "hi"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_put.status_code == 200

    # Unmatched /api/* route returns JSON 404 (not HTML)
    r_404 = await client.get("/api/v1/nonexistent")
    assert r_404.status_code == 404
    assert "detail" in r_404.json()


async def test_page_note_and_capture_item_lifecycle(
    client, admin_user, configured_api_token
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}
    yt_short = "https://youtu.be/VeHFu956WKE?t=2460"
    yt_canonical = "https://www.youtube.com/watch?v=VeHFu956WKE"

    # GET on unseen URL is read-only (does not create DB rows)
    r_empty = await client.get(
        f"/api/v1/page-note?url={yt_short}", headers=headers
    )
    assert r_empty.status_code == 200
    assert r_empty.json()["url"] == yt_canonical
    assert r_empty.json()["items"] == []
    assert database.db_list_page_notes(admin_user.id) == []

    # Rejects chrome:// URLs
    r_bad = await client.get(
        "/api/v1/page-note?url=chrome://extensions", headers=headers
    )
    assert r_bad.status_code == 400

    # Add captured item with timestamp
    r_add = await client.post(
        "/api/v1/page-note/items",
        json={
            "url": yt_short,
            "title": "Podcast Episode",
            "word": "finances",
            "context": "impact they must have had on their finances",
            "timestamp_seconds": 2460,
        },
        headers=headers,
    )
    assert r_add.status_code == 201
    item_id = r_add.json()["item"]["id"]
    assert r_add.json()["url"] == yt_canonical

    # Save freeform Markdown scratchpad on the same YouTube video via watch URL
    r_put = await client.put(
        "/api/v1/page-note",
        json={
            "url": yt_canonical,
            "title": "Podcast Episode",
            "notes_md": "- plural *finances* = personal money",
        },
        headers=headers,
    )
    assert r_put.status_code == 200
    assert len(r_put.json()["items"]) == 1
    assert r_put.json()["notes_md"] == "- plural *finances* = personal money"

    # Patch item inline
    r_patch = await client.patch(
        f"/api/v1/page-note/items/{item_id}",
        json={"definition_text": "The money a person or organization has."},
        headers=headers,
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["item"]["definition_text"] == (
        "The money a person or organization has."
    )

    # Delete item while notes_md exists -> note stays
    r_del = await client.delete(
        f"/api/v1/page-note/items/{item_id}", headers=headers
    )
    assert r_del.status_code == 200
    assert len(database.db_list_page_notes(admin_user.id)) == 1

    # Clearing notes_md with 0 items cleans up the empty PageNote row
    r_clear = await client.put(
        "/api/v1/page-note",
        json={"url": yt_canonical, "title": "Podcast Episode", "notes_md": "   "},
        headers=headers,
    )
    assert r_clear.status_code == 200
    assert r_clear.json()["id"] is None
    assert database.db_list_page_notes(admin_user.id) == []


async def test_batch_promote_handles_new_duplicate_invalid_and_idempotent(
    client, admin_user, configured_api_token
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}
    existing_id = database.db_add_entry(admin_user.id, "already here - existing")

    def add_item(word, context="", definition=""):
        return client.post(
            "/api/v1/page-note/items",
            json={
                "url": "https://example.com/post",
                "title": "Post",
                "word": word,
                "context": context,
                "definition_text": definition,
            },
            headers=headers,
        )

    i_new = (await add_item("finances", "impact on\ntheir finances", "Money one has.")).json()["item"]["id"]
    i_dup = (await add_item("existing", "already here")).json()["item"]["id"]
    i_bad = (await add_item("bad - word", "ctx")).json()["item"]["id"]

    r_promote = await client.post(
        "/api/v1/page-note/promote",
        json={"item_ids": [i_new, i_dup, i_bad, 999999]},
        headers=headers,
    )
    assert r_promote.status_code == 200
    results = {r["item_id"]: r for r in r_promote.json()["results"]}

    assert results[i_new]["status"] == "created"
    created_entry = database.db_get_entry_by_id(admin_user.id, results[i_new]["entry_id"])
    assert created_entry is not None
    assert created_entry.text == "impact on their finances - finances"
    assert len(created_entry.definitions) == 1
    assert created_entry.definitions[0].text == "Money one has."

    assert results[i_dup]["status"] == "duplicate"
    assert results[i_dup]["entry_id"] == existing_id

    assert results[i_bad]["status"] == "error"
    assert results[999999]["status"] == "not_found"

    # Calling promote again on i_new is idempotent
    r_again = await client.post(
        "/api/v1/page-note/promote",
        json={"item_ids": [i_new]},
        headers=headers,
    )
    assert r_again.json()["results"] == [
        {
            "item_id": i_new,
            "status": "already_promoted",
            "entry_id": created_entry.id,
        }
    ]


async def test_lookup_returns_plain_text_and_degrades_gracefully(
    client, admin_user, configured_api_token, monkeypatch
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}
    eid = database.db_add_entry(admin_user.id, "impact on their finances - finances")
    monkeypatch.setattr(capture, "get_IPA", lambda w: "fəˈnænsɪz")
    monkeypatch.setattr(
        capture,
        "get_thesaurus_senses_plain",
        lambda w: (
            {
                "part_of_speech": "noun",
                "meaning": "the money a person has",
                "synonyms": ["funds", "resources"],
            },
        ),
    )

    r_ok = await client.get("/api/v1/lookup?word=finances", headers=headers)
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["ipa"] == "fəˈnænsɪz"
    assert body["existing_entries"] == [
        {
            "id": eid,
            "word": "finances",
            "context": "impact on their finances",
            "visit_count": 0,
        }
    ]
    assert body["senses"][0]["meaning"] == "the money a person has"
    assert body["thesaurus_error"] is None

    # External thesaurus failure still returns existing_entries and IPA
    def fail_thesaurus(w):
        raise RuntimeError("network down")

    monkeypatch.setattr(capture, "get_thesaurus_senses_plain", fail_thesaurus)
    r_degraded = await client.get("/api/v1/lookup?word=finances", headers=headers)
    assert r_degraded.status_code == 200
    assert r_degraded.json()["existing_entries"][0]["id"] == eid
    assert r_degraded.json()["senses"] == []
    assert r_degraded.json()["thesaurus_error"] is not None


async def test_inbox_page_renders_captured_notes(
    client, admin_user, configured_api_token
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}
    existing_id = database.db_add_entry(admin_user.id, "ctx - finances")
    add_fin = await client.post(
        "/api/v1/page-note/items",
        json={
            "url": "https://youtu.be/VeHFu956WKE?t=2460",
            "title": "Podcast Episode",
            "word": "finances",
            "context": "impact on their finances",
            "timestamp_seconds": 2460,
        },
        headers=headers,
    )
    add_new = await client.post(
        "/api/v1/page-note/items",
        json={
            "url": "https://youtu.be/VeHFu956WKE?t=2460",
            "title": "Podcast Episode",
            "word": "ephemeral",
            "context": "an ephemeral trend",
        },
        headers=headers,
    )
    await client.post(
        "/api/v1/page-note/promote",
        json={"item_ids": [add_new.json()["item"]["id"]]},
        headers=headers,
    )

    await _login(client)
    resp = await client.get("/inbox")
    assert resp.status_code == 200
    assert "Podcast Episode" in resp.text
    assert "finances" in resp.text
    assert "41:00" in resp.text
    assert "https://www.google.com/search?q=define%20finances" in resp.text
    assert "https://www.oxfordlearnersdictionaries.com/search/english/?q=finances" in resp.text
    assert "https://www.ldoceonline.com/search/english/direct/?q=finances" in resp.text
    assert "https://www.merriam-webster.com/dictionary/finances" in resp.text
    # Existing dictionary word gets "In dictionary" link, promoted word enables Clear promoted
    assert f'href="/entry/{existing_id}">In dictionary</a>' in resp.text
    assert "Clear promoted (1)" in resp.text
    assert "Delete page" in resp.text
    assert "inbox-edit-form" in resp.text
    assert "inbox-scratchpad-input" in resp.text
    assert 'class="audio-btn audio-btn--sm inbox-audio-btn"' in resp.text
    assert 'data-word="finances"' in resp.text
    assert "ipa" in add_fin.json()["item"]
    assert add_fin.status_code == 201


async def test_delete_page_note_and_clear_promoted_items(
    client, admin_user, configured_api_token
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}

    # Note 1: only promoted item, no notes_md -> should be deleted by clear-promoted
    n1_item = (
        await client.post(
            "/api/v1/page-note/items",
            json={"url": "https://example.com/one", "title": "One", "word": "alpha"},
            headers=headers,
        )
    ).json()["item"]["id"]

    # Note 2: one promoted + one unpromoted -> note stays with only unpromoted item
    n2_prom = (
        await client.post(
            "/api/v1/page-note/items",
            json={"url": "https://example.com/two", "title": "Two", "word": "beta"},
            headers=headers,
        )
    ).json()["item"]["id"]
    n2_keep = (
        await client.post(
            "/api/v1/page-note/items",
            json={"url": "https://example.com/two", "title": "Two", "word": "gamma"},
            headers=headers,
        )
    ).json()["item"]["id"]

    # Note 3: only promoted item, HAS notes_md -> note stays with 0 items
    await client.put(
        "/api/v1/page-note",
        json={"url": "https://example.com/three", "title": "Three", "notes_md": "keep me"},
        headers=headers,
    )
    n3_prom = (
        await client.post(
            "/api/v1/page-note/items",
            json={"url": "https://example.com/three", "title": "Three", "word": "delta"},
            headers=headers,
        )
    ).json()["item"]["id"]

    await client.post(
        "/api/v1/page-note/promote",
        json={"item_ids": [n1_item, n2_prom, n3_prom]},
        headers=headers,
    )

    r_clear = await client.post(
        "/api/v1/page-note/clear-promoted", json={}, headers=headers
    )
    assert r_clear.status_code == 200
    assert r_clear.json() == {"deleted": 3}

    remaining = {n.url: n for n in database.db_list_page_notes(admin_user.id)}
    assert "https://example.com/one" not in remaining
    assert [i.id for i in remaining["https://example.com/two"].items] == [n2_keep]
    assert remaining["https://example.com/three"].items == []
    assert remaining["https://example.com/three"].notes_md == "keep me"

    # Deleting a page note removes it and its items; deleting again returns 404
    two_id = remaining["https://example.com/two"].id
    r_del = await client.delete(f"/api/v1/page-note/{two_id}", headers=headers)
    assert r_del.status_code == 200
    assert r_del.json() == {"message": "deleted"}
    r_del_again = await client.delete(f"/api/v1/page-note/{two_id}", headers=headers)
    assert r_del_again.status_code == 404
    assert "https://example.com/two" not in {
        n.url for n in database.db_list_page_notes(admin_user.id)
    }


async def test_extension_v11_summary_and_quick_search_preview(
    client, admin_user, configured_api_token, monkeypatch
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}

    e_id = database.db_add_entry(
        admin_user.id,
        "Morning mist fades fast. - ephemeral",
        definition_text="**adjective** Lasting for a very short time.",
        example_text="Morning mist is ephemeral.",
    )
    # Schedule a due listen card + 1 pending inbox capture item
    assert database.db_grade_review_card(admin_user.id, e_id, "listen", "again")
    with database.Session(database.engine) as session:
        rs = session.get(database.ReviewState, (e_id, "listen"))
        assert rs is not None
        rs.due_at = int(database.time.time()) - 60
        session.commit()

    await client.post(
        "/api/v1/page-note/items",
        json={"url": "https://example.com/article", "title": "Read", "word": "laconic"},
        headers=headers,
    )

    monkeypatch.setenv("DICTIONARY_GEMINI_API_KEY", "test-key")
    summary_resp = await client.get(
        "/api/v1/summary?tz=Asia/Shanghai", headers=headers
    )
    assert summary_resp.status_code == 200
    assert summary_resp.headers.get("cache-control") == "no-store"
    s = summary_resp.json()
    assert s["due_count"] == 1
    assert s["due_review_url"] == "/review?mode=listen"
    assert s["reviewed_today"] == 1
    assert s["streak_days"] >= 1
    assert s["pending_inbox_count"] == 1
    assert s["ai_enabled"] is True
    assert s["latest_extension_version"] == utils.EXTENSION_VERSION

    # page-note includes ai_enabled + latest_extension_version
    pn_resp = await client.get(
        "/api/v1/page-note?url=https://example.com/article", headers=headers
    )
    assert pn_resp.status_code == 200
    assert pn_resp.json()["ai_enabled"] is True
    assert pn_resp.json()["latest_extension_version"] == utils.EXTENSION_VERSION

    # quick-search without include_preview omits definition_preview/ipa
    qs_plain = await client.get("/api/v1/quick-search?q=ephem", headers=headers)
    assert qs_plain.status_code == 200
    assert len(qs_plain.json()["items"]) == 1
    assert "definition_preview" not in qs_plain.json()["items"][0]

    # quick-search with include_preview=true includes ipa + plain definition_preview
    qs_prev = await client.get(
        "/api/v1/quick-search?q=ephem&include_preview=true", headers=headers
    )
    assert qs_prev.status_code == 200
    item = qs_prev.json()["items"][0]
    assert item["word"] == "ephemeral"
    assert "ipa" in item
    assert "Lasting for a very short time." in item["definition_preview"]
    assert "**" not in item["definition_preview"]


async def test_append_capture_usage_cloze_safe_dedup_and_isolation(
    client, admin_user, configured_api_token
):
    import utils

    headers = {"Authorization": f"Bearer {configured_api_token}"}

    # 1. Empty example -> appends as "> quote" and becomes Cloze-quizzable
    e_empty = database.db_add_entry(admin_user.id, "hunker down")
    item_1 = (
        await client.post(
            "/api/v1/page-note/items",
            json={
                "url": "https://example.com/storm",
                "title": "Storm",
                "word": "hunker down",
                "context": "We hunkered down in the cabin until the blizzard cleared.",
            },
            headers=headers,
        )
    ).json()["item"]

    # Inbox shows "+ Add usage" for existing word with context
    await _login(client)
    inbox_resp = await client.get("/inbox")
    assert inbox_resp.status_code == 200
    assert "inbox-append-usage" in inbox_resp.text
    assert f'data-entry-id="{e_empty}"' in inbox_resp.text

    r1 = await client.post(
        f"/api/v1/page-note/items/{item_1['id']}/append-usage",
        json={"entry_id": e_empty},
        headers=headers,
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "appended"
    saved_1 = database.db_get_entry_by_id(admin_user.id, e_empty)
    assert saved_1.example == "> We hunkered down in the cabin until the blizzard cleared."
    assert len(utils._example_sentences(saved_1.example)) == 1
    assert any(c.entry_id == e_empty for c in utils.get_quiz_pool(admin_user.id))

    # 2. Existing "> quote" entry -> appends "\n\n> quote" so BOTH sentences stay in Cloze
    item_2 = (
        await client.post(
            "/api/v1/page-note/items",
            json={
                "url": "https://example.com/camp",
                "title": "Camp",
                "word": "hunker down",
                "context": "> The hikers hunkered down beneath the ridge overnight.",
            },
            headers=headers,
        )
    ).json()["item"]
    r2 = await client.post(
        f"/api/v1/page-note/items/{item_2['id']}/append-usage",
        json={"entry_id": e_empty},
        headers=headers,
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "appended"
    saved_2 = database.db_get_entry_by_id(admin_user.id, e_empty)
    assert "> >" not in saved_2.example
    assert len(utils._example_sentences(saved_2.example)) == 2

    # 3. Existing plain-paragraph entry -> appends plain paragraph so BOTH stay in Cloze
    e_plain = database.db_add_entry(
        admin_user.id,
        "candor",
        example_text="Her candor surprised the entire committee during the hearing.",
    )
    item_plain = (
        await client.post(
            "/api/v1/page-note/items",
            json={
                "url": "https://example.com/talk",
                "title": "Talk",
                "word": "candor",
                "context": "Everyone appreciated his candor about the budget shortfall.",
            },
            headers=headers,
        )
    ).json()["item"]
    r_plain = await client.post(
        f"/api/v1/page-note/items/{item_plain['id']}/append-usage",
        json={"entry_id": e_plain},
        headers=headers,
    )
    assert r_plain.status_code == 200
    saved_plain = database.db_get_entry_by_id(admin_user.id, e_plain)
    assert ">" not in saved_plain.example
    assert len(utils._example_sentences(saved_plain.example)) == 2

    # 4. Dedup against Entry.text context clause -> already_present, no duplicate text
    e_ctx = database.db_add_entry(
        admin_user.id,
        "Morning mist is ephemeral once the sun rises. - ephemeral",
    )
    item_dup = (
        await client.post(
            "/api/v1/page-note/items",
            json={
                "url": "https://example.com/mist",
                "title": "Mist",
                "word": "ephemeral",
                "context": "Morning mist is ephemeral once the sun rises.",
            },
            headers=headers,
        )
    ).json()["item"]
    r_dup = await client.post(
        f"/api/v1/page-note/items/{item_dup['id']}/append-usage",
        json={"entry_id": e_ctx},
        headers=headers,
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "already_present"
    assert database.db_get_entry_by_id(admin_user.id, e_ctx).example is None

    # 5. Re-calling on same promoted entry -> already_promoted; different entry -> 409
    r_idem = await client.post(
        f"/api/v1/page-note/items/{item_dup['id']}/append-usage",
        json={"entry_id": e_ctx},
        headers=headers,
    )
    assert r_idem.status_code == 200
    assert r_idem.json()["status"] == "already_promoted"

    r_conflict = await client.post(
        f"/api/v1/page-note/items/{item_dup['id']}/append-usage",
        json={"entry_id": e_plain},
        headers=headers,
    )
    assert r_conflict.status_code == 409

    # 6. Empty context -> 400; cross-user entry -> 404
    item_no_ctx = (
        await client.post(
            "/api/v1/page-note/items",
            json={"url": "https://example.com/bare", "title": "Bare", "word": "candor"},
            headers=headers,
        )
    ).json()["item"]
    r_empty = await client.post(
        f"/api/v1/page-note/items/{item_no_ctx['id']}/append-usage",
        json={"entry_id": e_plain},
        headers=headers,
    )
    assert r_empty.status_code == 400

    other = database.db_create_user("other-usage-user", "hash")
    other_entry = database.db_add_entry(other.id, "candor")
    r_idor = await client.post(
        f"/api/v1/page-note/items/{item_no_ctx['id']}/append-usage",
        json={"entry_id": other_entry},
        headers=headers,
    )
    assert r_idor.status_code == 404


def test_mw_collegiate_dictionary_parser_handles_dros_stems_and_markup(monkeypatch):
    import dictionary_api

    class FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code

        def json(self):
            return self._payload

    # 1. Idiom inside parent entry's `dros` with MW markup
    lost_payload = [
        {
            "meta": {"id": "lost:1", "stems": ["lost", "lost on"]},
            "hwi": {"hw": "lost"},
            "fl": "adjective",
            "shortdef": ["not made use of"],
            "dros": [
                {
                    "drp": "lost on",
                    "def": [
                        {
                            "sseq": [
                                [
                                    [
                                        "sense",
                                        {
                                            "dt": [
                                                [
                                                    "text",
                                                    "{bc}failing to be {a_link|appreciated:1} or understood by {dx}see also {dxt|miss||}{/dx}",
                                                ]
                                            ]
                                        },
                                    ]
                                ]
                            ]
                        }
                    ],
                }
            ],
        }
    ]
    monkeypatch.setattr(
        dictionary_api.requests, "get", lambda *a, **kw: FakeResp(lost_payload)
    )
    senses = dictionary_api.lookup_dictionary("lost on", "fake-key")
    assert len(senses) == 1
    assert senses[0].part_of_speech == "idiom"
    assert senses[0].meaning == "failing to be appreciated or understood by"
    assert senses[0].headword == "lost on"

    # 2. Exact headword + stem match
    skimp_payload = [
        {
            "meta": {"id": "skimp", "stems": ["skimp", "skimped", "skimping"]},
            "hwi": {"hw": "skimp"},
            "fl": "verb",
            "shortdef": ["to give insufficient or barely sufficient attention or effort"],
        }
    ]
    monkeypatch.setattr(
        dictionary_api.requests, "get", lambda *a, **kw: FakeResp(skimp_payload)
    )
    stem_senses = dictionary_api.lookup_dictionary("skimped", "fake-key")
    assert len(stem_senses) == 1
    assert stem_senses[0].part_of_speech == "verb"
    assert stem_senses[0].headword == "skimp"

    # 3. Spelling suggestions list -> empty tuple
    monkeypatch.setattr(
        dictionary_api.requests,
        "get",
        lambda *a, **kw: FakeResp(["skimp", "skims"]),
    )
    assert dictionary_api.lookup_dictionary("skimpzzz", "fake-key") == ()

    # 4. Non-200 raises DictionaryError
    monkeypatch.setattr(
        dictionary_api.requests, "get", lambda *a, **kw: FakeResp({}, status_code=503)
    )
    with pytest.raises(dictionary_api.DictionaryError):
        dictionary_api.lookup_dictionary("brokenword", "fake-key")


def test_learners_primary_with_collegiate_fallback(isolated_db, monkeypatch):
    import dictionary_api

    class FakeResp:
        def __init__(self, payload, status_code=200):
            self._payload = payload
            self.status_code = status_code

        def json(self):
            return self._payload

    calls: list[str] = []

    def fake_get(url, **kw):
        calls.append(url)
        if "/learners/" in url:
            if "warranted" in url:
                return FakeResp(
                    [
                        {
                            "meta": {"id": "warrant:2", "stems": ["warrant", "warranted"]},
                            "hwi": {"hw": "warrant"},
                            "fl": "verb",
                            "shortdef": ["to require or deserve (something)"],
                        }
                    ]
                )
            if "rareterm" in url:
                return FakeResp(["rare"])
            if "errword" in url:
                return FakeResp({}, status_code=503)
        if "/collegiate/" in url:
            if "rareterm" in url or "errword" in url:
                return FakeResp(
                    [
                        {
                            "meta": {"id": "rareterm", "stems": ["rareterm", "errword"]},
                            "hwi": {"hw": "rareterm"},
                            "fl": "noun",
                            "shortdef": ["collegiate fallback definition"],
                        }
                    ]
                )
        return FakeResp([])

    monkeypatch.setattr(dictionary_api.requests, "get", fake_get)
    monkeypatch.setattr(utils, "get_mw_learners_api_key", lambda: "learners-key")
    monkeypatch.setattr(utils, "get_mw_dictionary_api_key", lambda: "collegiate-key")

    # 1. Learner's hit: returns Learner's without calling Collegiate
    senses = utils.get_dictionary_senses_plain("warranted")
    assert len(senses) == 1
    assert senses[0]["meaning"] == "to require or deserve (something)"
    assert len(calls) == 1 and "/learners/" in calls[0]

    # 2. Learner's miss -> falls back to Collegiate
    calls.clear()
    rare_senses = utils.get_dictionary_senses_plain("rareterm")
    assert len(rare_senses) == 1
    assert rare_senses[0]["meaning"] == "collegiate fallback definition"
    assert len(calls) == 2
    assert "/learners/" in calls[0] and "/collegiate/" in calls[1]

    # 3. Learner's error -> falls back to Collegiate when Collegiate key exists
    calls.clear()
    err_senses = utils.get_dictionary_senses_plain("errword")
    assert len(err_senses) == 1
    assert err_senses[0]["meaning"] == "collegiate fallback definition"
    assert len(calls) == 2

    # 4. Learner's error without Collegiate key -> re-raises DictionaryError
    dictionary_api.fetch_dictionary_senses.cache_clear()
    monkeypatch.setattr(utils, "get_mw_dictionary_api_key", lambda: "")
    with pytest.raises(dictionary_api.DictionaryError):
        utils.get_dictionary_senses_plain("errword")


async def test_lookup_dictionary_senses_preview_and_degradation(
    client, admin_user, configured_api_token, monkeypatch
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}
    eid = database.db_add_entry(admin_user.id, "never skimp on safety - skimp")
    database.db_add_definition(admin_user.id, eid, "**To spend or use too little** of something.")
    utils.invalidate_words_cache(admin_user.id)

    monkeypatch.setattr(capture, "get_IPA", lambda w: "skɪmp")
    monkeypatch.setattr(
        capture,
        "get_dictionary_senses_plain",
        lambda w: (
            {
                "part_of_speech": "verb",
                "meaning": "to give insufficient attention or effort",
                "headword": "skimp",
            },
        ),
    )
    monkeypatch.setattr(
        capture,
        "get_thesaurus_senses_plain",
        lambda w: (
            {
                "part_of_speech": "verb",
                "meaning": "to be stingy",
                "synonyms": ["scrimp", "stint"],
            },
        ),
    )

    resp = await client.get(
        "/api/v1/lookup?word=skimp&include_preview=true", headers=headers
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["dictionary_senses"] == [
        {
            "part_of_speech": "verb",
            "meaning": "to give insufficient attention or effort",
            "headword": "skimp",
        }
    ]
    assert body["dictionary_error"] is None
    assert body["existing_entries"][0]["definition_preview"] == "To spend or use too little of something."
    assert body["existing_entries"][0]["has_example"] is False

    # Dictionary upstream error degrades cleanly while IPA + thesaurus still return
    def fail_dict(w):
        raise RuntimeError("mw down")

    monkeypatch.setattr(capture, "get_dictionary_senses_plain", fail_dict)
    r_deg = await client.get("/api/v1/lookup?word=skimp", headers=headers)
    assert r_deg.status_code == 200
    deg = r_deg.json()
    assert deg["dictionary_senses"] == []
    assert deg["dictionary_error"] is not None
    assert deg["ipa"] == "skɪmp"
    assert len(deg["senses"]) == 1


async def test_direct_entry_append_usage(
    client, admin_user, configured_api_token
):
    headers = {"Authorization": f"Bearer {configured_api_token}"}

    e_noex = database.db_add_entry(admin_user.id, "skimp")
    database.db_add_definition(admin_user.id, e_noex, "Spend too little.")

    other = database.db_create_user("append-other-user", "hash")
    other_eid = database.db_add_entry(other.id, "secretword")

    # Direct POST /api/v1/entries/{entry_id}/append-usage
    r_add = await client.post(
        f"/api/v1/entries/{e_noex}/append-usage",
        json={"sentence": "Never skimp on sleep before an exam."},
        headers=headers,
    )
    assert r_add.status_code == 200
    assert r_add.json() == {"status": "appended", "entry_id": e_noex}
    entry_after = database.db_get_entry_by_id(admin_user.id, e_noex)
    assert entry_after.example == "> Never skimp on sleep before an exam."

    # Dedup returns already_present
    r_dup = await client.post(
        f"/api/v1/entries/{e_noex}/append-usage",
        json={"sentence": "Never skimp on sleep before an exam."},
        headers=headers,
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["status"] == "already_present"

    # Whitespace-only sentence -> 400; other user's entry -> 404
    r_ws = await client.post(
        f"/api/v1/entries/{e_noex}/append-usage",
        json={"sentence": "   >>>  "},
        headers=headers,
    )
    assert r_ws.status_code == 400

    r_other = await client.post(
        f"/api/v1/entries/{other_eid}/append-usage",
        json={"sentence": "Sneaky usage."},
        headers=headers,
    )
    assert r_other.status_code == 404



