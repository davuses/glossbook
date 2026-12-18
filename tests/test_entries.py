import re

import pytest
from sqlalchemy import create_engine

import database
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
            "next_path": "/add_entry",
            "csrf_token": csrf_token,
        },
    )
    assert response.status_code == 303


def test_parse_and_format_entry_text():
    assert utils.parse_entry_text("She spoke - softly - terse") == (
        "She spoke - softly",
        "terse",
    )
    assert utils.parse_entry_text("  ubiquitous  ") == ("", "ubiquitous")
    assert utils.format_entry_text("terse", "She spoke - softly") == (
        "She spoke - softly - terse"
    )
    assert utils.format_entry_text("  ubiquitous ", "   ") == "ubiquitous"


def test_bare_word_with_example_is_quizzable_without_blanking_whole_sentence(
    admin_user,
):
    e1 = database.db_add_entry(
        admin_user.id,
        "ephemeral",
        example_text="> Fame in the digital age is often ephemeral and fleeting.",
    )
    # Multi-word phrase whose example is almost just the phrase itself must be skipped
    database.db_add_entry(
        admin_user.id,
        "take for granted",
        example_text="> We take for granted.",
    )

    pool = utils.get_quiz_pool(admin_user.id)
    assert [c.entry_id for c in pool] == [e1]
    assert pool[0].word == "ephemeral"


async def test_one_step_add_entry_creates_entry_definition_and_example(
    client, admin_user
):
    await _login(client)
    add_page = await client.get("/add_entry")
    assert add_page.status_code == 200
    assert "md-editor.min.js" not in add_page.text
    csrf_token = _csrf_from_html(add_page.text)

    response = await client.post(
        "/add_entry",
        data={
            "word": "candor",
            "context": "Her candor disarmed the whole room.",
            "definition_text": "Open, honest, and frank expression.",
            "example_text": "> I appreciate your candor on this matter.",
            "csrf_token": csrf_token,
        },
    )
    assert response.status_code == 303
    entry_id = int(response.headers["location"].rsplit("/", 1)[-1])

    saved = database.db_get_entry_by_id(admin_user.id, entry_id)
    assert saved is not None
    assert saved.text == "Her candor disarmed the whole room. - candor"
    assert len(saved.definitions) == 1
    assert saved.definitions[0].text == "Open, honest, and frank expression."
    assert saved.example == "> I appreciate your candor on this matter."


async def test_add_entry_skips_blank_definition_and_example(client, admin_user):
    await _login(client)
    csrf_token = _csrf_from_html((await client.get("/add_entry")).text)

    response = await client.post(
        "/add_entry",
        data={
            "word": "laconic",
            "context": "",
            "definition_text": "   ",
            "example_text": "  \n ",
            "csrf_token": csrf_token,
        },
    )
    assert response.status_code == 303
    entry_id = int(response.headers["location"].rsplit("/", 1)[-1])
    saved = database.db_get_entry_by_id(admin_user.id, entry_id)
    assert saved is not None
    assert saved.text == "laconic"
    assert saved.definitions == []
    assert saved.example is None


async def test_add_entry_inline_400_and_409_preserve_draft(client, admin_user):
    await _login(client)
    csrf_token = _csrf_from_html((await client.get("/add_entry")).text)

    empty_resp = await client.post(
        "/add_entry",
        data={
            "word": "   ",
            "context": "Draft context",
            "definition_text": "Draft def",
            "example_text": "Draft ex",
            "csrf_token": csrf_token,
        },
    )
    assert empty_resp.status_code == 400
    assert "Word cannot be empty." in empty_resp.text
    assert "Draft context" in empty_resp.text
    assert "Draft def" in empty_resp.text
    assert "Draft ex" in empty_resp.text

    sep_resp = await client.post(
        "/add_entry",
        data={
            "word": "foo - bar",
            "context": "Some context",
            "csrf_token": csrf_token,
        },
    )
    assert sep_resp.status_code == 400
    assert "reserved as the context separator" in sep_resp.text
    assert "foo - bar" in sep_resp.text

    existing_id = database.db_add_entry(admin_user.id, "Some context - vivid")
    dup_resp = await client.post(
        "/add_entry",
        data={
            "word": "vivid",
            "context": "Some context",
            "definition_text": "Keep my typed draft",
            "csrf_token": csrf_token,
        },
    )
    assert dup_resp.status_code == 409
    assert "already exists" in dup_resp.text
    assert f'href="/entry/{existing_id}"' in dup_resp.text
    assert "Keep my typed draft" in dup_resp.text


async def test_edit_entry_splits_fields_handles_duplicates_and_404s(
    client, admin_user
):
    await _login(client)
    e1 = database.db_add_entry(admin_user.id, "First - part - alpha")
    e2 = database.db_add_entry(admin_user.id, "Second context - beta")

    edit_page = await client.get(f"/edit_entry/{e1}")
    assert edit_page.status_code == 200
    assert "md-editor.min.js" not in edit_page.text
    assert 'value="alpha"' in edit_page.text
    assert 'value="First - part"' in edit_page.text
    csrf_token = _csrf_from_html(edit_page.text)

    dup = await client.post(
        f"/edit_entry/{e1}",
        data={"word": "beta", "context": "Second context", "csrf_token": csrf_token},
    )
    assert dup.status_code == 409
    assert f'href="/entry/{e2}"' in dup.text

    updated = await client.post(
        f"/edit_entry/{e1}",
        data={"word": "gamma", "context": "Updated context", "csrf_token": csrf_token},
    )
    assert updated.status_code == 303
    assert updated.headers["location"] == f"/entry/{e1}"
    assert database.db_get_entry_by_id(admin_user.id, e1).text == "Updated context - gamma"

    missing_entry = await client.post(
        "/edit_entry/999999",
        data={"word": "ghost", "context": "", "csrf_token": csrf_token},
    )
    assert missing_entry.status_code == 404

    missing_def = await client.post(
        "/edit_definition/999999",
        data={"definition_text": "x", "csrf_token": csrf_token},
    )
    assert missing_def.status_code == 404

    missing_ex = await client.post(
        "/edit_example/999999",
        data={"example_text": "x", "csrf_token": csrf_token},
    )
    assert missing_ex.status_code == 404


async def test_needs_definition_filter_tab_search_and_index(client, admin_user):
    with database.engine.connect() as conn:
        index_names = {
            row[1] for row in conn.exec_driver_sql("PRAGMA index_list('answer')").fetchall()
        }
    assert "ix_answer_question_id" in index_names

    defined_id = database.db_add_entry(
        admin_user.id,
        "Her candor disarmed the room. - candor",
        definition_text="Open, honest expression.",
    )
    undef_a = database.db_add_entry(
        admin_user.id,
        "We got a lot of mileage out of that model. - mileage",
    )
    undef_b = database.db_add_entry(
        admin_user.id,
        "Don't skimp on safety gear. - skimp",
    )

    await _login(client)

    all_page = await client.get("/entries")
    assert all_page.status_code == 200
    assert "candor" in all_page.text
    assert "mileage" in all_page.text
    assert "skimp" in all_page.text
    assert 'id="undefined-count-badge" data-count="2"> (2)</span>' in all_page.text

    undef_page = await client.get("/entries?needs_definition=true")
    assert undef_page.status_code == 200
    assert "<title>Needs Definition</title>" in undef_page.text
    assert "Entries Needing Definitions" in undef_page.text
    assert "mileage" in undef_page.text
    assert "skimp" in undef_page.text
    assert "candor" not in undef_page.text

    # Conflicting view flags normalize cleanly to Needs Definition only
    conflict = await client.get(
        "/entries?needs_definition=true&entries_only=true&show_example=true"
    )
    assert conflict.status_code == 200
    assert conflict.text.count("view-tab active") == 1
    assert "<title>Needs Definition</title>" in conflict.text

    # Search inside Needs Definition hides backlog badge and filters undefined rows
    searched = await client.get("/entries?needs_definition=true&q=skimp")
    assert searched.status_code == 200
    assert "<mark>skimp</mark>" in searched.text
    assert "mileage" not in searched.text
    assert 'id="undefined-count-badge" data-count="2" hidden>' in searched.text

    xhr = await client.get(
        "/entries?needs_definition=true&q=mileage",
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert xhr.status_code == 200
    payload = xhr.json()
    assert payload["count"] == 1
    assert payload["matching"] is True
    assert "<mark>mileage</mark>" in payload["results_html"]
    assert "skimp" not in payload["results_html"]

    # Defining remaining entries yields the dedicated empty-queue message
    database.db_add_definition(admin_user.id, undef_a, "Benefit or usefulness.")
    database.db_add_definition(admin_user.id, undef_b, "Spend too little.")
    assert defined_id > 0

    empty_queue = await client.get("/entries?needs_definition=true")
    assert empty_queue.status_code == 200
    assert "All entries have definitions." in empty_queue.text
    assert 'id="undefined-count-badge"' not in empty_queue.text

    empty_search = await client.get("/entries?needs_definition=true&q=nonexistent")
    assert empty_search.status_code == 200
    assert "No matching entries for" in empty_search.text


async def test_entries_srs_filters_mastery_badges_and_example_empty_cue(
    client, admin_user
):
    from fsrs import State as FsrsState

    now = int(database.time.time())
    e_unstudied = database.db_add_entry(admin_user.id, "unstudied_word")
    e_due_lapse_high = database.db_add_entry(
        admin_user.id, "struggle_high", definition_text="Often missed."
    )
    e_due_lapse_low = database.db_add_entry(
        admin_user.id, "struggle_low", definition_text="Missed once."
    )
    e_partial_mastered = database.db_add_entry(
        admin_user.id, "partial_mastered", definition_text="Mastered in one mode only."
    )
    e_fully_mastered = database.db_add_entry(
        admin_user.id,
        "fully_mastered",
        definition_text="Mastered across all studied modes.",
        example_text="> A real quote containing fully_mastered.",
    )

    with database.Session(database.engine) as session:
        session.add_all(
            [
                database.ReviewState(
                    entry_id=e_due_lapse_high,
                    mode="cloze",
                    user_id=admin_user.id,
                    state=int(FsrsState.Relearning.value),
                    stability=1.5,
                    difficulty=7.0,
                    reps=2,
                    lapses=5,
                    due_at=now - 120,
                    last_review_at=now - 3600,
                ),
                database.ReviewState(
                    entry_id=e_due_lapse_low,
                    mode="meaning",
                    user_id=admin_user.id,
                    state=int(FsrsState.Review.value),
                    stability=5.0,
                    difficulty=5.0,
                    reps=3,
                    lapses=1,
                    due_at=now + 86400,
                    last_review_at=now - 3600,
                ),
                # Partial mastered: mastered in meaning, still learning in cloze
                database.ReviewState(
                    entry_id=e_partial_mastered,
                    mode="meaning",
                    user_id=admin_user.id,
                    state=int(FsrsState.Review.value),
                    stability=35.0,
                    difficulty=4.0,
                    reps=6,
                    lapses=0,
                    due_at=now + 86400 * 20,
                    last_review_at=now - 3600,
                ),
                database.ReviewState(
                    entry_id=e_partial_mastered,
                    mode="cloze",
                    user_id=admin_user.id,
                    state=int(FsrsState.Review.value),
                    stability=4.0,
                    difficulty=5.0,
                    reps=1,
                    lapses=0,
                    due_at=now + 86400 * 3,
                    last_review_at=now - 3600,
                ),
                # Fully mastered across both studied modes
                database.ReviewState(
                    entry_id=e_fully_mastered,
                    mode="meaning",
                    user_id=admin_user.id,
                    state=int(FsrsState.Review.value),
                    stability=40.0,
                    difficulty=3.5,
                    reps=8,
                    lapses=0,
                    due_at=now + 86400 * 30,
                    last_review_at=now - 3600,
                ),
                database.ReviewState(
                    entry_id=e_fully_mastered,
                    mode="listen",
                    user_id=admin_user.id,
                    state=int(FsrsState.Review.value),
                    stability=25.0,
                    difficulty=4.0,
                    reps=5,
                    lapses=0,
                    due_at=now + 86400 * 15,
                    last_review_at=now - 3600,
                ),
            ]
        )
        session.commit()

    badges = database.db_get_entry_mastery_badges(
        admin_user.id,
        [e_unstudied, e_due_lapse_high, e_due_lapse_low, e_partial_mastered, e_fully_mastered],
        now=now,
    )
    assert e_unstudied not in badges
    assert badges[e_due_lapse_high] == "due"
    assert badges[e_due_lapse_low] == "learning"
    assert badges[e_partial_mastered] == "learning"
    assert badges[e_fully_mastered] == "mastered"

    await _login(client)

    # srs=due
    due_resp = await client.get("/entries?srs=due")
    assert due_resp.status_code == 200
    assert "struggle_high" in due_resp.text
    assert "fully_mastered" not in due_resp.text
    assert "mastery-dot--due" in due_resp.text

    # srs=struggling orders highest lapses first
    strug_resp = await client.get("/entries?srs=struggling")
    assert strug_resp.status_code == 200
    assert "struggle_high" in strug_resp.text
    assert "struggle_low" in strug_resp.text
    assert "fully_mastered" not in strug_resp.text
    assert strug_resp.text.index("struggle_high") < strug_resp.text.index("struggle_low")

    # srs=mastered includes ONLY fully mastered (excludes partial_mastered)
    mast_resp = await client.get("/entries?srs=mastered")
    assert mast_resp.status_code == 200
    assert "fully_mastered" in mast_resp.text
    assert "partial_mastered" not in mast_resp.text
    assert "mastery-dot--mastered" in mast_resp.text

    # needs_definition=true&srs=due must NOT corrupt undefined_count badge (e_unstudied is undefined)
    combo_resp = await client.get("/entries?needs_definition=true&srs=due")
    assert combo_resp.status_code == 200
    assert 'id="undefined-count-badge" data-count="1"> (1)</span>' in combo_resp.text
    assert "No entries are currently due for review." in combo_resp.text

    # Empty example sheet shows calm archival cue; populated example sheet does not
    empty_sheet = await client.get(f"/entry/{e_unstudied}")
    assert empty_sheet.status_code == 200
    assert "example-empty-cue" in empty_sheet.text
    full_sheet = await client.get(f"/entry/{e_fully_mastered}")
    assert full_sheet.status_code == 200
    assert "example-empty-cue" not in full_sheet.text


async def test_entries_mobile_row_click_with_populated_recent_history(client, admin_user):
    """Regression test: populated recent-history localStorage must not trigger a
    TDZ/init crash that breaks mobile full-row tapping on /entries."""
    import json
    import re
    import shutil
    import subprocess
    from pathlib import Path

    # 1. CSS stretched-link fallback must exist inside the mobile media query.
    css_text = Path("static/style.css").read_text(encoding="utf-8")
    mobile_idx = css_text.index("@media (max-width: 680px)")
    mobile_css = css_text[mobile_idx : mobile_idx + 1800]
    assert "position: relative;" in mobile_css
    assert ".entries-table .entry-cell-head a::after" in mobile_css
    assert ".entries-table .audio-btn" in mobile_css

    # 2. Execute the actual rendered /entries inline script in Node with populated
    #    recent entries (the exact state that previously triggered a TDZ crash).
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not available for inline script regression check")

    eid = database.db_add_entry(
        admin_user.id, "Whatever helps us prepare is warranted. - warrant"
    )
    await _login(client)
    resp = await client.get("/entries")
    assert resp.status_code == 200

    scripts = re.findall(r"<script>([\s\S]*?)</script>", resp.text)
    entries_scripts = [s for s in scripts if "lexicon-workbench" in s]
    assert len(entries_scripts) == 1
    inline_js = entries_scripts[0]

    harness = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const payload = JSON.parse(fs.readFileSync(0, "utf8"));

function makeEl(id, extra = {}) {
    const listeners = {};
    const classes = new Set(extra.classes || []);
    return Object.assign({
        id,
        hidden: false,
        textContent: "",
        dataset: extra.dataset || {},
        children: [],
        classList: {
            add: (c) => classes.add(c),
            remove: (c) => classes.delete(c),
            toggle: (c, force) => {
                if (force === undefined) {
                    if (classes.has(c)) { classes.delete(c); return false; }
                    classes.add(c); return true;
                }
                if (force) classes.add(c); else classes.delete(c);
                return Boolean(force);
            },
            contains: (c) => classes.has(c),
        },
        addEventListener(type, fn) {
            (listeners[type] ||= []).push(fn);
        },
        dispatch(type, ev) {
            for (const fn of listeners[type] || []) fn(ev);
        },
        appendChild(child) { this.children.push(child); return child; },
        querySelector: () => null,
        querySelectorAll: () => [],
        setAttribute() {},
        contains: () => false,
    }, extra);
}

const entryLink = { href: `/entry/${payload.eid}`, textContent: "warrant" };
const rowEl = makeEl(String(payload.eid), {
    querySelector: (sel) => (sel === ".entry-col a[href]" ? entryLink : null),
});
const resultsEl = makeEl("results", {
    querySelectorAll: () => [],
    querySelector: () => null,
});
const workbenchEl = makeEl("lexicon-workbench", {
    classes: ["is-split"],
    dataset: { canSplit: "true" },
});
const detailPaneEl = makeEl("lexicon-detail-pane");
const recentStripEl = makeEl("recent-history-strip", { hidden: true });
const recentChipsEl = makeEl("recent-history-chips");
const recentClearEl = makeEl("recent-history-clear");

const elements = {
    results: resultsEl,
    "lexicon-workbench": workbenchEl,
    "lexicon-detail-pane": detailPaneEl,
    "recent-history-strip": recentStripEl,
    "recent-history-chips": recentChipsEl,
    "recent-history-clear": recentClearEl,
};

const docListeners = {};
const playedWords = [];
const sandbox = {
    console,
    setTimeout,
    clearTimeout,
    URL,
    AbortController,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    history: { replaceState() {} },
    fetch: () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) }),
    fetchJson: () => Promise.resolve({ entry_id: null }),
    uiText: (_k, _p, fallback) => fallback || "",
    csrfHeaders: () => ({}),
    handleProtectedResponse: (r) => r,
    shouldIgnoreShortcut: () => false,
    stopWordPronunciation: () => {},
    playWordPronunciation: (w) => playedWords.push(w),
    getRecentEntries: () => [{ id: payload.eid, word: "warrant", context: "whatever is warranted" }],
    clearRecentEntries: () => {},
    document: {
        hidden: false,
        visibilityState: "visible",
        addEventListener(type, fn) { (docListeners[type] ||= []).push(fn); },
        getElementById: (id) => elements[id] || null,
        querySelector: () => null,
        querySelectorAll: () => [],
        createElement: (tag) => makeEl(tag),
    },
    window: {
        location: { href: "http://localhost/entries", hash: "" },
        addEventListener() {},
        getComputedStyle: (el) => ({ display: el === detailPaneEl ? "none" : "block" }),
        getSelection: () => ({ toString: () => "" }),
        matchMedia: () => ({ matches: false }),
        open: () => {},
    },
};
sandbox.globalThis = sandbox;

vm.runInNewContext(payload.js, sandbox);
assert.ok((docListeners.DOMContentLoaded || []).length > 0, "DOMContentLoaded handler missing");
for (const fn of docListeners.DOMContentLoaded) {
    fn();
}

assert.strictEqual(recentStripEl.hidden, false, "recent history strip should render");
assert.strictEqual(recentChipsEl.children.length, 1, "recent history chip should be added");

// Simulate tapping the non-link .context-col area inside a row on mobile (non-split)
resultsEl.dispatch("click", {
    button: 0,
    metaKey: false,
    ctrlKey: false,
    shiftKey: false,
    altKey: false,
    preventDefault() {},
    stopPropagation() {},
    target: {
        closest(sel) {
            if (sel === "tr[id]") return rowEl;
            return null;
        },
    },
});
assert.strictEqual(
    sandbox.window.location.href,
    `/entry/${payload.eid}`,
    "Tapping anywhere on mobile entry row must navigate to /entry/{id}"
);

// Simulate tapping .audio-btn inside a row: must play audio and NOT navigate
sandbox.window.location.href = "http://localhost/entries";
const audioBtn = { dataset: { word: "warrant" } };
resultsEl.dispatch("click", {
    button: 0,
    preventDefault() {},
    stopPropagation() {},
    target: {
        closest(sel) {
            if (sel === ".audio-btn") return audioBtn;
            if (sel === "tr[id]") return rowEl;
            return null;
        },
    },
});
assert.deepStrictEqual(playedWords, ["warrant"]);
assert.strictEqual(sandbox.window.location.href, "http://localhost/entries");
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        input=json.dumps({"eid": eid, "js": inline_js}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"Node regression check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


