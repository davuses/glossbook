import random
import re

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import database
import main
import utils


pytestmark = pytest.mark.anyio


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
            "next_path": "/",
            "csrf_token": csrf_token,
        },
    )
    assert response.status_code == 303


def test_quiz_weight_prioritizes_unseen_and_neglected_entries():
    now = 1_750_000_000
    day = 86400

    unseen_legacy = utils._quiz_weight(0, None, now)
    unseen_added_two_days_ago = utils._quiz_weight(0, now - 2 * day, now)
    just_added = utils._quiz_weight(0, now - 3600, now)
    just_reviewed = utils._quiz_weight(1, now - 3600, now)
    visited_once_week_ago = utils._quiz_weight(1, now - 7 * day, now)
    visited_once_half_year_ago = utils._quiz_weight(1, now - 180 * day, now)
    visited_five_half_year_ago = utils._quiz_weight(5, now - 180 * day, now)
    legacy_nonzero_null_ts = utils._quiz_weight(2, None, now)

    assert unseen_legacy == unseen_added_two_days_ago
    assert unseen_legacy > visited_once_half_year_ago
    assert visited_once_half_year_ago > visited_once_week_ago
    assert visited_once_half_year_ago > visited_five_half_year_ago
    assert visited_once_week_ago > just_added > just_reviewed > 0
    assert legacy_nonzero_null_ts > 0


def test_pick_weighted_candidate_prefers_neglected_and_respects_exclusions():
    now = 1_750_000_000
    day = 86400
    pool = [
        utils.QuizCandidate(1, "unseen", ["This is an unseen word in context."]),
        utils.QuizCandidate(2, "drilled", ["This is a drilled word in context."]),
        utils.QuizCandidate(3, "stale", ["This is a stale deleted word in context."]),
    ]
    visit_stats = {
        1: (0, None),
        2: (5, now - 3600),
        # entry 3 intentionally missing (deleted/hidden after cache warm)
    }

    rng = random.Random(42)
    picks = [
        utils._pick_weighted_candidate(pool, visit_stats, now=now, rng=rng).entry_id
        for _ in range(200)
    ]
    assert 3 not in picks
    assert picks.count(1) > 180

    # Excluding entry 1 forces entry 2; excluding both falls back to active pool (never stale 3)
    only_two = utils._pick_weighted_candidate(
        pool, visit_stats, exclude_entry_ids={1}, now=now, rng=random.Random(1)
    )
    assert only_two is not None and only_two.entry_id == 2

    fallback = utils._pick_weighted_candidate(
        pool, visit_stats, exclude_entry_ids={1, 2}, now=now, rng=random.Random(1)
    )
    assert fallback is not None and fallback.entry_id in {1, 2}


def test_example_sentences_and_blank_word():
    example = (
        "a brief gloss of the word\n\n"
        "*fit in with*\n\n"
        "SYN: blend in, harmonize\n\n"
        "> She tried to fit in with her new teammates right away.\n\n"
        "> They wanted to fit in with the crowd, hoping to fit in with ease."
    )
    sentences = utils._example_sentences(example)
    assert sentences == [
        "She tried to fit in with her new teammates right away.",
        "They wanted to fit in with the crowd, hoping to fit in with ease.",
    ]

    blanked, display = utils._blank_word(sentences[1], "Fit in with")
    assert display == "fit in with"
    assert blanked == "They wanted to _____ the crowd, hoping to _____ ease."


def test_db_record_entry_visit_handles_null_and_cooldown(admin_user):
    with Session(database.engine) as session:
        e1 = database.Entry(
            user_id=admin_user.id, text="ctx - alpha", visit_count=None, last_visit=None
        )
        e2 = database.Entry(
            user_id=admin_user.id, text="ctx - hidden", is_hidden=True, visit_count=0
        )
        session.add_all([e1, e2])
        session.commit()
        e1_id, e2_id = e1.id, e2.id

    t0 = 1_750_000_000
    assert database.db_record_entry_visit(admin_user.id, e1_id, now=t0) is True
    assert database.db_record_entry_visit(admin_user.id, e1_id, now=t0 + 3600) is False
    assert database.db_record_entry_visit(admin_user.id, e1_id, now=t0 + 3600 * 12) is True
    assert database.db_record_entry_visit(admin_user.id, e2_id, now=t0) is None
    assert database.db_record_entry_visit(admin_user.id, 999999, now=t0) is None

    stats = database.db_get_entry_visit_stats(admin_user.id)
    assert stats == {e1_id: (2, t0 + 3600 * 12)}


async def test_dashboard_and_quiz_next_do_not_mutate_visits(client, monkeypatch):
    await _login(client)
    question = main.QuizQuestion(42, "serendipity", "It was pure _____ to meet there.")
    monkeypatch.setattr(main, "pick_random_question", lambda *_a, **_kw: question)
    monkeypatch.setattr(main, "db_count_entries", lambda _uid: 10)
    monkeypatch.setattr(main, "db_count_entries_visited_since", lambda _uid, _ts: 2)
    monkeypatch.setattr(main, "get_review_bookmark", lambda _uid: None)
    recorded_calls = []
    monkeypatch.setattr(
        main,
        "db_record_entry_visit",
        lambda _uid, entry_id: recorded_calls.append(entry_id) or True,
    )

    root = await client.get("/")
    assert root.status_code == 200
    assert 'data-entry-id="42"' in root.text

    nxt = await client.get("/quiz/next?exclude=1,2")
    assert nxt.status_code == 200
    assert nxt.json()["entry_id"] == 42
    assert recorded_calls == []


async def test_quiz_seen_endpoint_enforces_auth_csrf_and_records_visit(
    client, monkeypatch
):
    assert (await client.post("/quiz/42/seen")).status_code == 401

    await _login(client)
    root = await client.get("/")
    csrf_token = _csrf_from_html(root.text)

    assert (await client.post("/quiz/42/seen")).status_code == 403

    calls = []
    monkeypatch.setattr(
        main,
        "db_record_entry_visit",
        lambda _uid, entry_id: calls.append(entry_id) or (True if entry_id == 42 else None),
    )

    ok = await client.post("/quiz/42/seen", headers={"X-CSRF-Token": csrf_token})
    assert ok.status_code == 200
    assert ok.json() == {"recorded": True}
    assert calls == [42]

    missing = await client.post("/quiz/999999/seen", headers={"X-CSRF-Token": csrf_token})
    assert missing.status_code == 404


def test_pick_weighted_candidates_without_replacement_and_extreme_cooldown():
    now = 1_750_000_000
    pool = [
        utils.QuizCandidate(1, "alpha", ["Alpha appears in a full context sentence."]),
        utils.QuizCandidate(2, "beta", ["Beta appears in a full context sentence."]),
        utils.QuizCandidate(3, "gamma", ["Gamma appears in a full context sentence."]),
        utils.QuizCandidate(4, "ghost", ["Deleted entry missing from visit stats."]),
    ]
    # Entry 2 & 3 have tiny cooldown weights where naive u**(1/w) would underflow float to 0.0
    visit_stats = {
        1: (0, None),
        2: (250, now - 60),
        3: (300, now - 30),
    }

    picked, active_count = utils._pick_weighted_candidates(
        pool, visit_stats, limit=10, now=now, rng=random.Random(7)
    )
    assert active_count == 3
    assert len(picked) == 3
    assert len({c.entry_id for c in picked}) == 3
    assert 4 not in {c.entry_id for c in picked}

    # Prefers non-excluded candidates first, then tops up from excluded without duplicates
    topped_up, _ = utils._pick_weighted_candidates(
        pool,
        visit_stats,
        limit=2,
        exclude_entry_ids={1, 2},
        now=now,
        rng=random.Random(7),
    )
    assert len(topped_up) == 2
    assert topped_up[0].entry_id == 3
    assert topped_up[1].entry_id in {1, 2}


async def test_review_session_route_sanitization_isolation_and_readonly(
    client, admin_user
):
    import json

    unauth = await client.get("/review")
    assert unauth.status_code == 303
    assert "/login?next=%2Freview" in unauth.headers["location"]

    await _login(client)

    empty_resp = await client.get("/review")
    assert empty_resp.status_code == 200
    assert "No quizzable entries yet" in empty_resp.text

    e1 = database.db_add_entry(
        admin_user.id,
        "We got a lot of mileage out of that simple model. - mileage",
        definition_text="Usefulness /mˈaɪlɪdʒ/ <script>alert(1)</script> and literal </script> tag.",
    )
    database.db_add_definition(admin_user.id, e1, "Second definition should not override first.")
    e2 = database.db_add_entry(
        admin_user.id,
        "The joke was completely lost on Chris at dinner. - lost on",
    )
    e3 = database.db_add_entry(
        admin_user.id,
        "Don't skimp on winter tires before driving north. - skimp",
        definition_text="Spend less than needed.",
    )

    other_user = database.db_create_user("other-member", "hash")
    other_entry = database.db_add_entry(
        other_user.id,
        "Their private word stays completely isolated here. - arcane",
        definition_text="Secret.",
    )
    utils.invalidate_quiz_pool_cache()

    root = await client.get("/")
    assert 'href="/review"' in root.text

    before_stats = database.db_get_entry_visit_stats(admin_user.id)
    resp = await client.get(f"/review?size=2&exclude={e3}")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "private, no-cache"
    assert "style.css" in resp.text
    assert database.db_get_entry_visit_stats(admin_user.id) == before_stats

    deck_match = re.search(
        r'<script type="application/json" id="review-deck-data">(.*?)</script>',
        resp.text,
        re.DOTALL,
    )
    assert deck_match
    deck = json.loads(deck_match.group(1))
    assert len(deck) == 2
    returned_ids = {card["entry_id"] for card in deck}
    assert returned_ids == {e1, e2}
    assert other_entry not in returned_ids

    by_id = {card["entry_id"]: card for card in deck}
    mileage_card = by_id[e1]
    assert mileage_card["headword"] == "mileage"
    assert mileage_card["blanked_sentence"] == "We got a lot of _____ out of that simple model."
    assert mileage_card["sentence_matches"] == ["mileage"]
    assert "<script>" not in mileage_card["definition_html"]
    assert '<span class="ipa">/mˈaɪlɪdʒ/</span>' in mileage_card["definition_html"]
    assert "Second definition" not in mileage_card["definition_html"]

    assert by_id[e2]["definition_html"] == ""
    assert mileage_card["letter_hint"] == "m______"
    assert by_id[e2]["letter_hint"] == "l___ o_"
    assert by_id[e2]["meaning_hint"] == ""

    assert "size=2" in resp.text
    assert f"exclude={e3}" in resp.text


def test_progressive_review_hints_mask_word_and_inflections():
    assert utils.build_letter_hint("milk") == "m___"
    assert utils.build_letter_hint("pipe dream") == "p___ d____"
    assert utils.build_letter_hint("well-known") == "w___-k____"
    assert utils.build_letter_hint("a") == "_"

    # Echoed headword + inflections + example lines must not leak the answer
    raw_def = (
        "**Milk** *(verb)*: to exploit someone or something for personal gain, "
        "often by milking subsidies unfairly. e.g., They milked the system.\n\n"
        "> They milked the government of subsidies."
    )
    hint = utils.build_meaning_hint(raw_def, "milk", ["milked"])
    assert "exploit someone or something" in hint
    assert "milk" not in hint.lower()
    assert "e.g." not in hint.lower()

    # Inflected headword ("milked") also masks base form ("milk")
    hint_from_inflected = utils.build_meaning_hint(
        "To milk someone for money or personal advantage.", "milked", ["milked"]
    )
    assert "milk" not in hint_from_inflected.lower()
    assert "personal advantage" in hint_from_inflected

    # Mostly masked/useless definitions return empty string
    assert utils.build_meaning_hint("**Milk** (v.): milk", "milk") == ""


def test_smart_cloze_matcher_inflections_phrasal_and_variants():
    # Regular inflections & doubled consonants
    s1 = "The novel depicts the rites of passage into adulthood."
    assert utils._is_quizzable_sentence("rite", s1)
    assert utils._split_cloze_sentence(s1, "rite")[1] == ["rites"]

    s2 = "The statistician is compelled to point out that gap."
    assert utils._is_quizzable_sentence("compel", s2)
    assert utils._split_cloze_sentence(s2, "compel")[1] == ["compelled"]

    s3 = "Charlotte's long illness was gradually sapping her strength."
    assert utils._is_quizzable_sentence("sap", s3)
    assert utils._split_cloze_sentence(s3, "sap")[1] == ["sapping"]

    # Irregular verbs & phrasal verbs
    s4 = "And then the TV show blew up across the country."
    assert utils._is_quizzable_sentence("blow up", s4)
    parts, matches, blanked = utils._split_cloze_sentence(s4, "blow up")
    assert matches == ["blew up"]
    assert len(parts) == len(matches) + 1
    assert blanked == "And then the TV show _____ across the country."
    assert utils.build_letter_hint(matches[0]) == "b___ u_"

    s5 = "His father held up a jewelry store with a shotgun."
    assert utils._is_quizzable_sentence("hold up", s5)
    assert utils._split_cloze_sentence(s5, "hold up")[1] == ["held up"]

    s6 = "I love this song because it speaks to me deeply."
    assert utils._is_quizzable_sentence("speak to", s6)
    assert utils._split_cloze_sentence(s6, "speak to")[1] == ["speaks to"]

    # Slash-separated variants match longest first and use matched token count
    s7 = "It can be challenging to fit in with a new crowd."
    assert utils._is_quizzable_sentence("fit in / fit in with", s7)
    assert utils._split_cloze_sentence(s7, "fit in / fit in with")[1] == ["fit in with"]

    s8 = "I am so down for a quick trip to the mall."
    assert utils._is_quizzable_sentence("up for / down for", s8)
    assert utils._split_cloze_sentence(s8, "up for / down for")[1] == ["down for"]

    # Hyphen/space equivalence
    s9 = "Just let so and so handle the paperwork tomorrow."
    assert utils._is_quizzable_sentence("so-and-so", s9)
    assert utils._split_cloze_sentence(s9, "so-and-so")[1] == ["so and so"]

    # Must NOT false-positive on substrings or homograph reverse-lookup
    assert not utils._word_in_text("cat", "That falls into another category.")
    assert not utils._word_in_text("sap", "She wore a blue sapphire ring.")
    assert not utils._word_in_text("found", "We need to find the missing keys.")

    # Meaning hint also masks irregular verb forms
    awake_hint = utils.build_meaning_hint("When she awoke early, she felt completely alert.", "awake")
    assert "awoke" not in awake_hint.lower()


async def test_fsrs_grading_due_priority_meaning_mode_and_backup_roundtrip(
    client, admin_user
):
    import json

    await _login(client)
    csrf = _csrf_from_html((await client.get("/")).text)

    e_cloze = database.db_add_entry(
        admin_user.id,
        "Her candor disarmed everyone in the room. - candor",
        definition_text="Openness and honesty in expression.",
    )
    e_other = database.db_add_entry(
        admin_user.id,
        "We got plenty of mileage from that approach. - mileage",
        definition_text="Practical usefulness or advantage.",
    )
    e_def_only = database.db_add_entry(
        admin_user.id,
        "serendipity",
        definition_text="Finding something valuable by chance.",
    )
    utils.invalidate_quiz_pool_cache()

    t0 = 1_750_000_000
    # 1. 'again' enters Relearning, increments lapses once, does not increment visit_count
    r_again1 = database.db_grade_review_card(
        admin_user.id, e_cloze, "cloze", "again", now=t0
    )
    assert r_again1 is not None
    assert r_again1.lapses == 1
    assert r_again1.reps == 0
    assert r_again1.due_at == t0 + 600
    assert database.db_get_entry_by_id(admin_user.id, e_cloze).visit_count == 0

    # 2. Second 'again' while already in Relearning must NOT double-penalize lapses/stability
    r_again2 = database.db_grade_review_card(
        admin_user.id, e_cloze, "cloze", "again", now=t0 + 30
    )
    assert r_again2 is not None
    assert r_again2.lapses == 1
    assert r_again2.stability == r_again1.stability

    # 3. Due card takes priority in pick_review_session even if listed in exclude_entry_ids
    cards, _, due_count = utils.pick_review_session(
        admin_user.id,
        limit=1,
        exclude_entry_ids={e_cloze},
        mode="cloze",
        now=t0 + 900,
    )
    assert due_count == 1
    assert len(cards) == 1
    assert cards[0].entry_id == e_cloze
    assert cards[0].is_due is True

    # 4. Separate per-mode schedules: 'meaning' has no due cards yet, and includes def-only entries
    assert utils.count_due_reviews(admin_user.id, mode="meaning", now=t0 + 900) == 0
    meaning_resp = await client.get("/review?mode=meaning&size=10")
    assert meaning_resp.status_code == 200
    assert 'data-review-mode="meaning"' in meaning_resp.text
    m_match = re.search(
        r'<script type="application/json" id="review-deck-data">(.*?)</script>',
        meaning_resp.text,
        re.DOTALL,
    )
    assert m_match
    m_deck = json.loads(m_match.group(1))
    m_ids = {c["entry_id"] for c in m_deck}
    assert e_def_only in m_ids
    def_only_card = next(c for c in m_deck if c["entry_id"] == e_def_only)
    assert def_only_card["sentence_parts"] == []

    # 5. HTTP POST /review/{id}/grade ('good') advances due_at into the future and records reps
    grade_resp = await client.post(
        f"/review/{e_cloze}/grade",
        json={"grade": "good", "mode": "cloze"},
        headers={"X-CSRF-Token": csrf, "Accept": "application/json"},
    )
    assert grade_resp.status_code == 200
    grade_data = grade_resp.json()
    assert grade_data["ok"] is True
    assert grade_data["reps"] == 1
    assert grade_data["due_at"] > t0 + 3600

    # Grading 'good' after the 12h visit cooldown increments visit_count in the same transaction
    future_t = int(database.time.time()) + database.VISIT_COOLDOWN_SECONDS + 60
    r_future = database.db_grade_review_card(
        admin_user.id, e_other, "cloze", "good", now=future_t
    )
    assert r_future is not None and r_future.reps == 1
    assert database.db_get_entry_by_id(admin_user.id, e_other).visit_count == 1

    # 6. Export -> Import preserves FSRS review_states for another user
    export_resp = await client.get("/account/export.json")
    assert export_resp.status_code == 200
    export_payload = json.loads(export_resp.text)
    assert export_payload["schema_version"] == 1
    exported_candor = next(
        e for e in export_payload["entries"] if e["word"] == "candor"
    )
    assert len(exported_candor["review_states"]) == 1
    assert exported_candor["review_states"][0]["mode"] == "cloze"

    other_user = database.db_create_user("srs-import-user", "hash")
    parsed = utils.parse_user_import_json(export_resp.content)
    database.db_import_user_data(other_user.id, parsed)
    imported_states = database.db_get_review_states_for_mode(other_user.id, "cloze")
    assert len(imported_states) == 2
    lapsed_states = [rs for rs in imported_states.values() if rs.lapses == 1]
    assert len(lapsed_states) == 1
    assert lapsed_states[0].reps == 1


@pytest.mark.anyio
async def test_review_progress_habit_streak_and_mastery(client, admin_user):
    """Track A: ReviewLog deduplicates same-day retries, survives entry deletion,
    respects IANA timezones + yesterday streak anchoring, and separates Learning
    vs Mastered cards cleanly on Today Desk."""
    await _login(client)

    e1 = database.db_add_entry(
        admin_user.id,
        "lucid",
        definition_text="clear and easy to understand",
        example_text="She gave a lucid explanation of the plan.",
    )
    e2 = database.db_add_entry(
        admin_user.id,
        "terse",
        definition_text="brief and to the point",
        example_text="His terse reply surprised the room.",
    )
    e3 = database.db_add_entry(
        admin_user.id,
        "transient",
        definition_text="lasting only a short time",
        example_text="The transient fog lifted before noon.",
    )

    # Anchor timestamps around 2026-12-02 00:30 Asia/Shanghai (2026-12-01 16:30 UTC)
    # to verify IANA timezone day boundaries differ from UTC.
    day_now = 1796142600  # 2026-12-01T16:30:00Z == 2026-12-02T00:30:00+08:00
    day_minus_1 = day_now - 86400  # 2026-12-01 00:30 +08:00
    day_minus_2 = day_now - 2 * 86400  # 2026-11-30 00:30 +08:00
    day_minus_4 = day_now - 4 * 86400  # gap at day_minus_3!

    # Historical streak logs: day-4 (before gap), day-2, day-1
    assert database.db_grade_review_card(admin_user.id, e1, "cloze", "good", now=day_minus_4)
    assert database.db_grade_review_card(admin_user.id, e1, "cloze", "good", now=day_minus_2)
    assert database.db_grade_review_card(admin_user.id, e2, "cloze", "good", now=day_minus_1)

    # Before today's first review: streak should anchor at yesterday (= 2 days: day-1 & day-2)
    prog_before = database.db_get_review_progress(
        admin_user.id, tz_name="Asia/Shanghai", now=day_now
    )
    assert prog_before.reviewed_today == 0
    assert prog_before.streak_days == 2
    assert prog_before.studied_cards == 2
    assert prog_before.learning_cards == 2
    assert prog_before.mastered_cards == 0

    # Same-day retry (Again -> Good on e1 cloze) counts as 1 distinct card today, not 2
    assert database.db_grade_review_card(admin_user.id, e1, "cloze", "again", now=day_now - 600)
    assert database.db_grade_review_card(admin_user.id, e1, "cloze", "good", now=day_now - 300)
    # Different mode on same entry counts separately; e3 graded then deleted keeps its log
    assert database.db_grade_review_card(admin_user.id, e1, "meaning", "good", now=day_now - 200)
    assert database.db_grade_review_card(admin_user.id, e3, "cloze", "good", now=day_now - 100)
    assert database.db_delete_entry(admin_user.id, e3) is True

    # Promote e2's cloze card to mastered (Review state + stability >= 21 days)
    with database.Session(database.engine) as session:
        rs = session.get(database.ReviewState, (e2, "cloze"))
        assert rs is not None
        rs.state = int(database.FsrsState.Review.value)
        rs.stability = 30.0
        session.commit()

    prog_after = database.db_get_review_progress(
        admin_user.id, tz_name="Asia/Shanghai", now=day_now
    )
    assert prog_after.reviewed_today == 3  # (e1,cloze), (e1,meaning), deleted e3
    assert prog_after.streak_days == 3  # today + day-1 + day-2 (stops before gap at day-3)
    assert prog_after.studied_cards == 3  # active cards: (e1,cloze), (e1,meaning), (e2,cloze)
    assert prog_after.mastered_cards == 1
    assert prog_after.learning_cards == 2

    # Today Desk renders the progress strip cleanly
    root_resp = await client.get("/")
    assert root_resp.status_code == 200
    assert "today-progress" in root_resp.text
    assert "mastery-bar" in root_resp.text


@pytest.mark.anyio
async def test_listen_mode_review_session_and_grading(client, admin_user):
    """Track C: Listen mode uses headword letter_hint (not inflected sentence match),
    hides the sentence server-side to avoid spoilers, schedules independent FSRS
    reviews, and round-trips through JSON export/import."""
    import json

    await _login(client)
    csrf = _csrf_from_html((await client.get("/")).text)

    e_verb = database.db_add_entry(
        admin_user.id,
        "compel",
        definition_text="to force someone to do something",
        example_text="New evidence compelled the board to reconsider.",
    )
    e_def_only = database.db_add_entry(
        admin_user.id,
        "ephemeral",
        definition_text="lasting for a very short time",
        example_text="",
    )
    utils.invalidate_quiz_pool_cache(admin_user.id)

    resp = await client.get("/review?mode=listen&size=10")
    assert resp.status_code == 200
    assert 'data-review-mode="listen"' in resp.text
    assert 'id="review-listen-prompt"' in resp.text
    # Sentence must be hidden server-side on Listen mode to avoid first-frame spoiler
    assert 'id="review-sentence" hidden' in resp.text
    assert 'href="/review?mode=listen&amp;size=20"' in resp.text
    assert 'id="review-type-toggle"' not in resp.text

    match = re.search(
        r'<script type="application/json" id="review-deck-data">(.*?)</script>',
        resp.text,
        re.DOTALL,
    )
    assert match
    deck = json.loads(match.group(1))
    by_id = {c["entry_id"]: c for c in deck}
    assert e_verb in by_id and e_def_only in by_id
    # letter_hint must reflect spoken headword "compel" (6 chars), not inflected "compelled" (9 chars)
    assert by_id[e_verb]["letter_hint"] == utils.build_letter_hint("compel")
    assert by_id[e_verb]["letter_hint"] != utils.build_letter_hint("compelled")

    # Grade in listen mode via HTTP endpoint
    grade_resp = await client.post(
        f"/review/{e_verb}/grade",
        json={"grade": "again", "mode": "listen"},
        headers={"X-CSRF-Token": csrf, "Accept": "application/json"},
    )
    assert grade_resp.status_code == 200
    assert grade_resp.json()["mode"] == "listen"

    # Due count in listen mode uses fast SQL helper and routes Today Desk pill to mode=listen
    future_now = int(database.time.time()) + 900
    assert utils.count_due_reviews(admin_user.id, mode="listen", now=future_now) == 1
    assert utils.count_due_reviews(admin_user.id, mode="cloze", now=future_now) == 0

    with database.Session(database.engine) as session:
        rs = session.get(database.ReviewState, (e_verb, "listen"))
        assert rs is not None
        rs.due_at = int(database.time.time()) - 60
        session.commit()

    root_resp = await client.get("/")
    assert root_resp.status_code == 200
    assert 'href="/review?mode=listen"' in root_resp.text

    # Export -> import preserves listen mode state
    export_resp = await client.get("/account/export.json")
    assert export_resp.status_code == 200
    other_user = database.db_create_user("listen-import-user", "hash")
    parsed = utils.parse_user_import_json(export_resp.content)
    database.db_import_user_data(other_user.id, parsed)
    imported_listen = database.db_get_review_states_for_mode(other_user.id, "listen")
    assert len(imported_listen) == 1


@pytest.mark.anyio
async def test_today_desk_quiz_card_includes_progressive_hints(client, admin_user):
    await _login(client)
    database.db_add_entry(
        admin_user.id,
        "lucid",
        definition_text="Clear and easy to understand.",
        example_text="She gave a lucid explanation of the plan.",
    )
    utils.invalidate_quiz_pool_cache(admin_user.id)

    root_resp = await client.get("/")
    assert root_resp.status_code == 200
    assert "quiz-hint-btn" in root_resp.text
    assert 'data-letter-hint="l____"' in root_resp.text
    assert 'data-meaning-hint="Clear and easy to understand."' in root_resp.text

    next_resp = await client.get("/quiz/next")
    assert next_resp.status_code == 200
    payload = next_resp.json()
    assert payload["letter_hint"] == "l____"
    assert payload["meaning_hint"] == "Clear and easy to understand."


@pytest.mark.anyio
async def test_study_stats_heatmap_per_mode_and_encoded_tz_cookie(client, admin_user):
    await _login(client)
    e1 = database.db_add_entry(
        admin_user.id,
        "Morning mist is ephemeral. - ephemeral",
        definition_text="Lasting for only a very short time.",
        example_text="> Morning mist is ephemeral once the sun rises.",
    )
    e2 = database.db_add_entry(
        admin_user.id,
        "laconic",
        definition_text="Using very few words.",
    )
    utils.invalidate_quiz_pool_cache(admin_user.id)

    now = int(database.time.time())
    # Grade cloze (again then good on same day -> 1 distinct card, 50% accuracy)
    database.db_grade_review_card(admin_user.id, e1, "cloze", "again", now=now - 120)
    database.db_grade_review_card(admin_user.id, e1, "cloze", "good", now=now - 60)
    # Grade listen (again -> due in 10 min, force overdue)
    database.db_grade_review_card(admin_user.id, e2, "listen", "again", now=now - 1000)

    # URL-encoded glossbook_tz cookie must decode cleanly (never silently fall back to UTC)
    client.cookies.set("glossbook_tz", "America%2FLos_Angeles")
    resp = await client.get("/api/v1/study-stats")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    data = resp.json()

    assert data["weeks"] == 12
    assert len(data["days"]) >= 78 and len(data["days"]) <= 84
    assert data["days"][0]["weekday"] == 0  # Monday-aligned
    assert data["active_days"] >= 1
    assert data["total_cards"] == 2  # (e1, cloze) + (e2, listen) distinct cards

    cloze = data["modes"]["cloze"]
    assert cloze["studied"] == 1
    assert cloze["reviews"] == 2
    assert cloze["good"] == 1
    assert cloze["again"] == 1
    assert cloze["accuracy_pct"] == 50
    assert cloze["due"] == utils.count_due_reviews(admin_user.id, mode="cloze")

    listen = data["modes"]["listen"]
    assert listen["studied"] == 1
    assert listen["due"] == 1
    assert listen["due"] == utils.count_due_reviews(admin_user.id, mode="listen")
    assert listen["accuracy_pct"] == 0

    meaning = data["modes"]["meaning"]
    assert meaning["studied"] == 0
    assert meaning["accuracy_pct"] is None

    # Today Desk renders the study stats trigger button and dialog
    root_resp = await client.get("/")
    assert root_resp.status_code == 200
    assert 'id="open-study-stats"' in root_resp.text
    assert 'id="study-stats-dialog"' in root_resp.text





