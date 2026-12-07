let _i18nCache = null;

function _getI18nMap() {
  if (_i18nCache !== null) return _i18nCache;
  const el = document.getElementById("i18n-data");
  if (!el) {
    _i18nCache = {};
    return _i18nCache;
  }
  try {
    _i18nCache = JSON.parse(el.textContent || "{}") || {};
  } catch (_) {
    _i18nCache = {};
  }
  return _i18nCache;
}

function uiText(key, vars = {}, fallback = "") {
  const map = _getI18nMap();
  let template = Object.prototype.hasOwnProperty.call(map, key)
    ? map[key]
    : fallback || key;
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      template = template.replaceAll("{" + k + "}", String(v));
    }
  }
  return template;
}

function getThemePreference() {
  try {
    const saved = localStorage.getItem("glossbook_theme");
    return saved === "light" || saved === "dark" ? saved : "auto";
  } catch (_) {
    return "auto";
  }
}

function applyThemePreference(pref) {
  const normalized = pref === "light" || pref === "dark" ? pref : "auto";
  try {
    if (normalized === "auto") {
      localStorage.removeItem("glossbook_theme");
    } else {
      localStorage.setItem("glossbook_theme", normalized);
    }
  } catch (_) {}

  if (normalized === "auto") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.setAttribute("data-theme", normalized);
  }

  const isDark =
    normalized === "dark" ||
    (normalized === "auto" &&
      window.matchMedia &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
  const meta = document.getElementById("theme-color-meta");
  if (meta) meta.setAttribute("content", isDark ? "#0A0D0C" : "#F6F6F4");

  const labelKey =
    normalized === "dark"
      ? "theme_dark"
      : normalized === "light"
      ? "theme_light"
      : "theme_auto";
  const fallback =
    normalized === "dark"
      ? "Theme: Dark"
      : normalized === "light"
      ? "Theme: Light"
      : "Theme: Auto";
  const label = uiText(labelKey, null, fallback);
  document.querySelectorAll(".theme-toggle-btn").forEach((btn) => {
    btn.textContent = label;
  });
  document.querySelectorAll(".theme-seg-btn").forEach((btn) => {
    const active = btn.dataset.themeValue === normalized;
    btn.setAttribute("aria-checked", String(active));
    btn.classList.toggle("is-active", active);
  });
}

function setRailCollapsed(collapsed) {
  if (collapsed) {
    document.documentElement.setAttribute("data-rail", "collapsed");
    try {
      localStorage.setItem("glossbook_rail", "collapsed");
    } catch (_) {}
  } else {
    document.documentElement.removeAttribute("data-rail");
    try {
      localStorage.removeItem("glossbook_rail");
    } catch (_) {}
  }
}

function initRailAndDrawer() {
  const rail = document.getElementById("app-rail");
  if (!rail) return;
  const collapseBtn = document.getElementById("rail-collapse-btn");
  const expandBtn = document.getElementById("rail-expand-btn");
  const moreBtn = document.getElementById("mobile-more-btn");
  const backdrop = document.getElementById("app-rail-backdrop");

  function isMobileViewport() {
    return window.matchMedia && window.matchMedia("(max-width: 959px)").matches;
  }

  function setDrawerOpen(open) {
    rail.classList.toggle("is-drawer-open", open);
    if (backdrop) backdrop.hidden = !open;
    if (moreBtn) moreBtn.setAttribute("aria-expanded", String(open));
    document.body.classList.toggle("drawer-open", open);
    if (!open && moreBtn && rail.contains(document.activeElement)) {
      moreBtn.focus();
    }
  }

  if (collapseBtn) {
    collapseBtn.addEventListener("click", () => {
      if (isMobileViewport()) {
        setDrawerOpen(false);
      } else {
        setRailCollapsed(true);
      }
    });
  }
  if (expandBtn) {
    expandBtn.addEventListener("click", () => {
      if (isMobileViewport()) {
        setDrawerOpen(true);
      } else {
        setRailCollapsed(false);
      }
    });
  }
  if (moreBtn) {
    moreBtn.addEventListener("click", () => {
      setDrawerOpen(!rail.classList.contains("is-drawer-open"));
    });
  }
  if (backdrop) {
    backdrop.addEventListener("click", () => setDrawerOpen(false));
  }

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && rail.classList.contains("is-drawer-open")) {
      setDrawerOpen(false);
      return;
    }
    if (event.key === "[" && !shouldIgnoreShortcut(event) && !isMobileViewport()) {
      event.preventDefault();
      const collapsed = document.documentElement.getAttribute("data-rail") === "collapsed";
      setRailCollapsed(!collapsed);
    }
  });
}

function showToast(message, { type = "info", duration = 2600 } = {}) {
  const region = document.getElementById("toast-region");
  if (!region || !message) return;
  const el = document.createElement("div");
  el.className = "toast" + (type === "error" ? " toast--error" : "");
  el.textContent = message;
  region.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, duration);
}

function confirmDialog(message, { danger = false, title, okText, cancelText } = {}) {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog || typeof dialog.showModal !== "function") {
    return Promise.resolve(window.confirm(message));
  }
  const titleEl = document.getElementById("confirm-dialog-title");
  const msgEl = document.getElementById("confirm-dialog-message");
  const okBtn = document.getElementById("confirm-dialog-ok");
  const cancelBtn = document.getElementById("confirm-dialog-cancel");

  titleEl.textContent = title || uiText("confirm_title", null, "Please confirm");
  msgEl.textContent = message;
  okBtn.textContent = okText || uiText("confirm_ok", null, "Confirm");
  cancelBtn.textContent = cancelText || uiText("confirm_cancel", null, "Cancel");
  okBtn.classList.toggle("button-danger", Boolean(danger));
  okBtn.classList.toggle("button-primary", !danger);

  return new Promise((resolve) => {
    let settled = false;
    function finish(result) {
      if (settled) return;
      settled = true;
      okBtn.removeEventListener("click", onOk);
      cancelBtn.removeEventListener("click", onCancel);
      dialog.removeEventListener("cancel", onCancel);
      if (dialog.open) dialog.close();
      resolve(result);
    }
    function onOk() {
      finish(true);
    }
    function onCancel() {
      finish(false);
    }
    okBtn.addEventListener("click", onOk);
    cancelBtn.addEventListener("click", onCancel);
    dialog.addEventListener("cancel", onCancel);
    dialog.showModal();
  });
}

function shouldIgnoreShortcut(event, { allowAlt = false } = {}) {
  if (event.defaultPrevented || event.isComposing) return true;
  if (document.querySelector("dialog[open]")) return true;
  if (event.ctrlKey || event.metaKey || (!allowAlt && event.altKey)) {
    return true;
  }
  const target = event.target;
  if (target instanceof Element) {
    if (
      target.matches("input, textarea, select") ||
      target.isContentEditable ||
      target.closest(".CodeMirror, .cm-editor")
    ) {
      return true;
    }
  }
  return false;
}

function csrfHeaders() {
  const token = document.querySelector('meta[name="csrf-token"]');
  return token ? { "X-CSRF-Token": token.content } : {};
}

function handleProtectedResponse(response) {
  if (response.status === 401) {
    const next = window.location.pathname + window.location.search;
    window.location.href = "/login?next=" + encodeURIComponent(next);
    return new Promise(() => {});
  }
  return response;
}

function fetchJson(url, options = {}) {
  const headers = Object.assign(
    { Accept: "application/json" },
    options.headers || {}
  );
  return fetch(url, Object.assign({ cache: "no-store" }, options, { headers }))
    .then(handleProtectedResponse)
    .then((response) => {
      if (!response.ok) {
        throw new Error("Request failed with status " + response.status);
      }
      return response.json();
    });
}

function deleteEntry(entryId) {
  confirmDialog(
    uiText("confirm_delete_entry", {}, "Are you sure you want to delete this entry?"),
    { danger: true }
  ).then((confirmed) => {
    if (!confirmed) return;
    fetch("/delete_entry/" + entryId, {
      method: "DELETE",
      headers: csrfHeaders(),
    })
      .then(handleProtectedResponse)
      .then((Response) => {
        if (Response.ok) {
          window.location.href = "/entries";
        }
      });
  });
}

function renderClozeSentence(el, parts, matches, filled, blankedFallback, blankText) {
  if (!el) return;
  if (!Array.isArray(parts) || parts.length === 0) {
    el.textContent = blankedFallback || "";
    return;
  }
  el.textContent = "";
  const matchList = Array.isArray(matches) ? matches : [];
  const gapCount = Math.max(parts.length - 1, matchList.length);
  const customBlank = typeof blankText === "string" && blankText.length > 0 ? blankText : "";
  parts.forEach((part, idx) => {
    el.appendChild(document.createTextNode(part));
    if (idx < gapCount) {
      if (filled && idx < matchList.length) {
        const mark = document.createElement("mark");
        mark.className = "cloze-fill";
        mark.textContent = matchList[idx];
        el.appendChild(mark);
      } else if (!filled && idx < parts.length - 1) {
        const blank = document.createElement("span");
        blank.className = customBlank ? "cloze-blank cloze-blank--hint" : "cloze-blank";
        blank.textContent = customBlank || "_____";
        el.appendChild(blank);
      }
    }
  });
}

function resetQuizHint(card) {
  if (!card) return;
  card.dataset.hintLevel = "0";
  const hintBox = card.querySelector(".quiz-hint-box");
  if (hintBox) {
    hintBox.textContent = "";
    hintBox.hidden = true;
  }
  const hintBtn = card.querySelector(".quiz-hint-btn");
  if (hintBtn) {
    const hasAny = Boolean(card.dataset.letterHint || card.dataset.meaningHint);
    hintBtn.hidden = !hasAny;
    hintBtn.textContent = uiText("review_hint", {}, "Hint");
  }
}

function showQuizHint(button) {
  const card = button && button.closest(".quiz-card");
  if (!card) return;
  const answer = card.querySelector(".quiz-answer");
  if (answer && !answer.hidden) return;

  const level = Number(card.dataset.hintLevel || "0");
  const letterHint = card.dataset.letterHint || "";
  const meaningHint = card.dataset.meaningHint || "";
  const sentenceEl = card.querySelector(".quiz-sentence");
  const hintBox = card.querySelector(".quiz-hint-box");

  if (level === 0 && letterHint) {
    card.dataset.hintLevel = "1";
    let parts = [];
    let matches = [];
    try {
      parts = JSON.parse(card.dataset.parts || "[]");
      matches = JSON.parse(card.dataset.matches || "[]");
    } catch (_) {}
    renderClozeSentence(sentenceEl, parts, matches, false, card.dataset.blanked || "", letterHint);
    if (meaningHint) {
      button.textContent = uiText("review_hint_meaning", {}, "Meaning hint");
    } else {
      button.hidden = true;
    }
    return;
  }

  if (level < 2 && meaningHint && hintBox) {
    card.dataset.hintLevel = "2";
    hintBox.textContent = meaningHint;
    hintBox.hidden = false;
    button.hidden = true;
  }
}

function toggleQuizAnswer(button) {
  const card = button.closest(".quiz-card");
  if (!card) return;
  const answer = card.querySelector(".quiz-answer");
  if (!answer) return;
  const isHidden = answer.hidden;
  answer.hidden = !isHidden;
  button.textContent = isHidden
    ? uiText("hide_answer", {}, "Hide answer")
    : uiText("show_answer", {}, "Show answer");

  const sentenceEl = card.querySelector(".quiz-sentence");
  let parts = [];
  let matches = [];
  try {
    parts = JSON.parse(card.dataset.parts || "[]");
    matches = JSON.parse(card.dataset.matches || "[]");
  } catch (_) {}
  renderClozeSentence(sentenceEl, parts, matches, isHidden, card.dataset.blanked || "");

  if (isHidden) {
    const hintBox = card.querySelector(".quiz-hint-box");
    if (hintBox) hintBox.hidden = true;
    const hintBtn = card.querySelector(".quiz-hint-btn");
    if (hintBtn) hintBtn.hidden = true;
  } else {
    resetQuizHint(card);
  }

  if (isHidden && card.dataset.entryId && card.dataset.seen !== "true") {
    card.dataset.seen = "true";
    fetch("/quiz/" + encodeURIComponent(card.dataset.entryId) + "/seen", {
      method: "POST",
      headers: Object.assign({ Accept: "application/json" }, csrfHeaders()),
    })
      .then(handleProtectedResponse)
      .catch((err) => {
        console.error(err);
      });
  }
}

// The quiz card's "Try another" button: fetch a fresh question in place
// instead of a full page reload, keeping data-exclude synced with the
// server's recent history list.
document.addEventListener("DOMContentLoaded", function () {
  const nextBtn = document.getElementById("quiz-next-btn");
  if (!nextBtn) return;

  nextBtn.addEventListener("click", function (event) {
    event.preventDefault();
    const card = nextBtn.closest(".quiz-card");
    if (!card) return;

    const exclude = nextBtn.dataset.exclude || "";
    stopWordPronunciation();

    fetchJson("/quiz/next?exclude=" + encodeURIComponent(exclude))
      .then((data) => {
        if (!data.entry_id) {
          delete card.dataset.entryId;
          delete card.dataset.seen;
          card.querySelector(".quiz-sentence").textContent = uiText(
            "quiz_empty",
            {},
            "No quizzable entries yet — add some examples first."
          );
          nextBtn.hidden = true;
          return;
        }

        card.dataset.entryId = String(data.entry_id);
        card.dataset.headword = data.headword || data.word || "";
        card.dataset.blanked = data.blanked_sentence || "";
        card.dataset.parts = JSON.stringify(data.sentence_parts || []);
        card.dataset.matches = JSON.stringify(data.sentence_matches || []);
        card.dataset.letterHint = data.letter_hint || "";
        card.dataset.meaningHint = data.meaning_hint || "";
        delete card.dataset.seen;
        resetQuizHint(card);
        renderClozeSentence(
          card.querySelector(".quiz-sentence"),
          data.sentence_parts || [],
          data.sentence_matches || [],
          false,
          data.blanked_sentence
        );

        const answerEl = card.querySelector(".quiz-answer");
        answerEl.hidden = true;
        const wordEl = answerEl.querySelector(".quiz-answer-word") || answerEl.querySelector("strong");
        if (wordEl) wordEl.textContent = data.word;
        const ipaEl = answerEl.querySelector(".quiz-answer-ipa");
        if (ipaEl) {
          ipaEl.textContent = data.ipa || "";
          ipaEl.hidden = !data.ipa;
        }
        const linkEl = answerEl.querySelector(".quiz-answer-link") || answerEl.querySelector("a");
        if (linkEl) linkEl.href = "/entry/" + data.entry_id;
        const defEl = answerEl.querySelector(".quiz-answer-def");
        if (defEl) {
          defEl.textContent = data.definition_preview || "";
          defEl.hidden = !data.definition_preview;
        }

        const revealBtn = card.querySelector(".quiz-reveal-btn");
        revealBtn.textContent = uiText("show_answer", {}, "Show answer");

        nextBtn.dataset.exclude = data.next_exclude || "";
      })
      .catch((err) => {
        console.error(err);
      });
  });
});

const RECENT_ENTRIES_MAX = 10;

function getRecentHistoryKey() {
  const key = (document.body && document.body.dataset && document.body.dataset.accountKey) || "u0";
  return "glossbook_recent_entries:" + key;
}

function getRecentEntries() {
  try {
    const raw = localStorage.getItem(getRecentHistoryKey());
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const out = [];
    const seen = new Set();
    for (const item of parsed) {
      if (!item || typeof item !== "object") continue;
      const id = Number(item.id);
      const word = typeof item.word === "string" ? item.word.trim() : "";
      if (!id || !word || seen.has(id)) continue;
      seen.add(id);
      out.push({
        id,
        word,
        context: typeof item.context === "string" ? item.context.trim() : "",
      });
      if (out.length >= RECENT_ENTRIES_MAX) break;
    }
    return out;
  } catch {
    return [];
  }
}

function saveRecentEntries(items) {
  try {
    localStorage.setItem(
      getRecentHistoryKey(),
      JSON.stringify(items.slice(0, RECENT_ENTRIES_MAX))
    );
  } catch {
    // Ignore storage quota or private-mode failures
  }
  window.dispatchEvent(new CustomEvent("glossbook:recent-changed"));
}

function recordRecentEntry({ id, word, context = "" } = {}) {
  const numId = Number(id);
  const cleanWord = String(word || "").trim();
  if (!numId || !cleanWord) return;
  const cleanCtx = String(context || "").trim();
  const next = [{ id: numId, word: cleanWord, context: cleanCtx }].concat(
    getRecentEntries().filter((it) => it.id !== numId)
  );
  saveRecentEntries(next);
}

function removeRecentEntry(id) {
  const numId = Number(id);
  if (!numId) return;
  const prev = getRecentEntries();
  const next = prev.filter((it) => it.id !== numId);
  if (next.length !== prev.length) {
    saveRecentEntries(next);
  }
}

function updateRecentEntry(id, { word, context } = {}) {
  const numId = Number(id);
  if (!numId) return;
  const prev = getRecentEntries();
  let changed = false;
  const next = prev.map((it) => {
    if (it.id !== numId) return it;
    changed = true;
    return {
      id: it.id,
      word: typeof word === "string" && word.trim() ? word.trim() : it.word,
      context: typeof context === "string" ? context.trim() : it.context,
    };
  });
  if (changed) saveRecentEntries(next);
}

function clearRecentEntries() {
  try {
    localStorage.removeItem(getRecentHistoryKey());
  } catch {
    // Ignore
  }
  window.dispatchEvent(new CustomEvent("glossbook:recent-changed"));
}

function initQuickSearch() {
  const dialog = document.getElementById("quick-search-dialog");
  const input = document.getElementById("quick-search-input");
  const list = document.getElementById("quick-search-list");
  const openBtn = document.getElementById("open-quick-search");
  if (!dialog || !input || !list || typeof dialog.showModal !== "function") return;

  let activeIndex = -1;
  let debounceTimer = null;
  let abortController = null;
  let ignoreNextSlash = false;

  function setActive(index) {
    const items = list.querySelectorAll(".quick-search-item");
    if (!items.length) {
      activeIndex = -1;
      return;
    }
    activeIndex = ((index % items.length) + items.length) % items.length;
    items.forEach((li, i) => {
      li.classList.toggle("is-active", i === activeIndex);
      if (i === activeIndex) {
        li.scrollIntoView({ block: "nearest" });
      }
    });
  }

  function renderItems(items, query, { isRecent = false } = {}) {
    list.textContent = "";
    activeIndex = -1;
    if (isRecent && items.length) {
      const headerLi = document.createElement("li");
      headerLi.className = "quick-search-section";
      headerLi.setAttribute("role", "presentation");
      const label = document.createElement("span");
      label.textContent = uiText("quick_search_recent", null, "Recently viewed");
      const clearBtn = document.createElement("button");
      clearBtn.type = "button";
      clearBtn.className = "quick-search-clear-btn";
      clearBtn.textContent = uiText("quick_search_clear_recent", null, "Clear");
      clearBtn.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        clearRecentEntries();
        runQuery();
      });
      headerLi.appendChild(label);
      headerLi.appendChild(clearBtn);
      list.appendChild(headerLi);
    }
    if (!items.length && !query) {
      const empty = document.createElement("li");
      empty.className = "quick-search-empty";
      empty.textContent = uiText("quick_search_hint", null, "Type to filter your words, ↑↓ to navigate, Enter to open");
      list.appendChild(empty);
      return;
    }
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "quick-search-empty";
      empty.textContent = uiText("quick_search_empty", null, "No matching words.");
      list.appendChild(empty);
    } else {
      items.forEach((item) => {
        const li = document.createElement("li");
        li.className = "quick-search-item";
        li.setAttribute("role", "option");
        const a = document.createElement("a");
        a.href = "/entry/" + encodeURIComponent(item.id);
        const wordSpan = document.createElement("span");
        wordSpan.className = "quick-search-word";
        wordSpan.textContent = item.word || "";
        a.appendChild(wordSpan);
        if (item.context) {
          const ctxSpan = document.createElement("span");
          ctxSpan.className = "quick-search-ctx";
          ctxSpan.textContent = item.context;
          a.appendChild(ctxSpan);
        }
        li.appendChild(a);
        list.appendChild(li);
      });
    }
    if (query) {
      const allLi = document.createElement("li");
      allLi.className = "quick-search-item";
      allLi.setAttribute("role", "option");
      const a = document.createElement("a");
      a.href = "/entries?q=" + encodeURIComponent(query);
      const span = document.createElement("span");
      span.className = "quick-search-ctx";
      span.textContent = uiText("quick_search_see_all", { q: query }, 'Search all entries for "' + query + '" →');
      a.appendChild(span);
      allLi.appendChild(a);
      list.appendChild(allLi);
    }
    if (list.querySelector(".quick-search-item")) {
      setActive(0);
    }
  }

  function runQuery() {
    if (abortController) abortController.abort();
    const q = input.value.trim();
    if (!q) {
      const recent = getRecentEntries();
      if (recent.length) {
        renderItems(recent, "", { isRecent: true });
        return;
      }
    }
    abortController = new AbortController();
    fetchJson("/api/v1/quick-search?q=" + encodeURIComponent(q) + "&limit=12", {
      signal: abortController.signal,
    })
      .then((data) => renderItems(Array.isArray(data.items) ? data.items : [], q))
      .catch((err) => {
        if (err.name !== "AbortError") console.error(err);
      });
  }

  function openQuickSearch({ fromSlash = false } = {}) {
    if (dialog.open) return;
    ignoreNextSlash = Boolean(fromSlash);
    input.value = "";
    dialog.showModal();
    input.focus();
    runQuery();
    if (ignoreNextSlash) {
      setTimeout(() => {
        ignoreNextSlash = false;
      }, 250);
    }
  }

  if (openBtn) {
    openBtn.addEventListener("click", () => openQuickSearch());
  }
  document.querySelectorAll("[data-open-quick-search]").forEach((btn) => {
    btn.addEventListener("click", () => openQuickSearch());
  });

  dialog.addEventListener("click", function (event) {
    if (event.target === dialog) {
      dialog.close();
    }
  });

  input.addEventListener("input", function () {
    if (ignoreNextSlash && input.value.startsWith("/")) {
      input.value = input.value.slice(1);
      ignoreNextSlash = false;
    }
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(runQuery, 150);
  });

  input.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      event.preventDefault();
      dialog.close();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive(activeIndex + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive(activeIndex - 1);
    } else if (event.key === "Enter") {
      const active = list.querySelector(".quick-search-item.is-active a");
      if (active) {
        event.preventDefault();
        window.location.href = active.href;
      }
    }
  });

  document.addEventListener("keydown", function (event) {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (dialog.open) {
        dialog.close();
      } else {
        openQuickSearch();
      }
      return;
    }
    if (event.key === "/" && !shouldIgnoreShortcut(event)) {
      event.preventDefault();
      openQuickSearch({ fromSlash: true });
    }
  });
}

let activeAudio = null;
let activeAudioButton = null;
let activeAudioToken = 0;
let activeAudioCleanup = null;

function registerAudioCleanup(fn) {
  activeAudioCleanup = typeof fn === "function" ? fn : null;
}

function stopWordPronunciation() {
  activeAudioToken += 1;
  const cleanup = activeAudioCleanup;
  activeAudioCleanup = null;
  if (cleanup) {
    try {
      cleanup();
    } catch (_) {}
  }
  if (activeAudio) {
    activeAudio.onended = null;
    activeAudio.onerror = null;
    activeAudio.pause();
    activeAudio = null;
  }
  if (activeAudioButton) {
    activeAudioButton.classList.remove("is-playing");
    activeAudioButton = null;
  }
  if ("speechSynthesis" in window) {
    try {
      window.speechSynthesis.cancel();
    } catch (_) {}
  }
}

function cleanAudioWord(word) {
  const raw = (word || "").trim();
  if (!raw) return "";
  const primary = raw.split(/\s*\/\s*/)[0];
  return (primary || raw).trim();
}

function buildPronunciationUrls(word) {
  const clean = cleanAudioWord(word);
  if (!clean) return [];
  const urls = [];
  if (!/\s/.test(clean)) {
    const slug = encodeURIComponent(clean.toLowerCase());
    urls.push("https://ssl.gstatic.com/dictionary/static/sounds/oxford/" + slug + "--_us_1.mp3");
    urls.push("https://ssl.gstatic.com/dictionary/static/sounds/oxford/x" + slug + "--_us_1.mp3");
  }
  urls.push(
    "https://www.google.com/speech-api/v1/synthesize?text=" +
      encodeURIComponent(clean) +
      "&enc=mpeg&lang=en-us&speed=0.45&client=lr-language-tts&use_google_only_voices=1"
  );
  return urls;
}

function playWordPronunciation(word, button, { toggle = true, onEnded = null, rate = 1 } = {}) {
  const clean = cleanAudioWord(word);
  if (!clean || !button) {
    if (typeof onEnded === "function") onEnded(false);
    return;
  }
  const safeRate = typeof rate === "number" && rate >= 0.5 && rate <= 1.5 ? rate : 1;
  if (toggle && activeAudioButton === button) {
    stopWordPronunciation();
    return;
  }
  stopWordPronunciation();

  const token = activeAudioToken;
  const urls = buildPronunciationUrls(clean);
  activeAudioButton = button;
  button.classList.add("is-playing");

  function finishIfCurrent(succeeded) {
    if (token !== activeAudioToken) return;
    if (activeAudio) {
      activeAudio.onended = null;
      activeAudio.onerror = null;
      activeAudio = null;
    }
    if (activeAudioButton === button) {
      button.classList.remove("is-playing");
      activeAudioButton = null;
    }
    if (typeof onEnded === "function") {
      onEnded(Boolean(succeeded));
    }
  }

  function speakFallback() {
    if (token !== activeAudioToken) return;
    if (!("speechSynthesis" in window)) {
      finishIfCurrent(false);
      return;
    }
    try {
      const utter = new SpeechSynthesisUtterance(clean);
      utter.lang = "en-US";
      utter.rate = safeRate;
      utter.onend = () => finishIfCurrent(true);
      utter.onerror = () => finishIfCurrent(false);
      window.speechSynthesis.speak(utter);
    } catch (_) {
      finishIfCurrent(false);
    }
  }

  function tryUrl(index) {
    if (token !== activeAudioToken) return;
    if (index >= urls.length) {
      speakFallback();
      return;
    }
    const audio = new Audio();
    audio.referrerPolicy = "no-referrer";
    audio.preload = "auto";
    audio.defaultPlaybackRate = safeRate;
    audio.playbackRate = safeRate;
    audio.src = urls[index];
    activeAudio = audio;

    let failed = false;
    function onFailure() {
      if (failed || token !== activeAudioToken) return;
      failed = true;
      audio.onended = null;
      audio.onerror = null;
      if (activeAudio === audio) activeAudio = null;
      tryUrl(index + 1);
    }

    audio.onended = () => finishIfCurrent(true);
    audio.onerror = onFailure;
    const playPromise = audio.play();
    if (playPromise && typeof playPromise.catch === "function") {
      playPromise.catch((err) => {
        if (err && err.name === "NotAllowedError") {
          finishIfCurrent(false);
          return;
        }
        onFailure();
      });
    }
  }

  tryUrl(0);
}

function pickRecorderMimeType() {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return "";
  }
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
  ];
  for (const type of candidates) {
    try {
      if (MediaRecorder.isTypeSupported(type)) return type;
    } catch (_) {}
  }
  return "";
}

function requestAiDraft({ word, context = "", compact = false } = {}) {
  return fetch("/api/v1/ai/define", {
    method: "POST",
    headers: Object.assign(
      { "Content-Type": "application/json", Accept: "application/json" },
      csrfHeaders()
    ),
    body: JSON.stringify({
      word: (word || "").trim(),
      context: (context || "").trim(),
      compact: Boolean(compact),
    }),
  })
    .then(handleProtectedResponse)
    .then((resp) =>
      resp
        .json()
        .catch(() => ({}))
        .then((data) => {
          if (!resp.ok) {
            throw new Error(
              (data && data.detail) ||
                uiText("ai_draft_failed", null, "Could not generate AI draft.")
            );
          }
          return data;
        })
    );
}

function createPronunciationPractice(rootEl, { getWord, getIpa, getRefButton, feedbackEl, signal } = {}) {
  if (!rootEl) return null;

  const micBtn = rootEl.querySelector("[data-pron-mic]");
  const statusEl = rootEl.querySelector("[data-pron-status]");
  const timerEl = rootEl.querySelector("[data-pron-timer]");
  const playbackEl = rootEl.querySelector("[data-pron-playback]");
  const compareBtn = rootEl.querySelector("[data-pron-compare]");
  const mineBtn = rootEl.querySelector("[data-pron-mine]");
  const gradeBtn = rootEl.querySelector("[data-pron-grade]");
  const clearBtn = rootEl.querySelector("[data-pron-clear]");

  if (!micBtn || !statusEl || !timerEl || !playbackEl || !compareBtn || !mineBtn || !clearBtn) {
    return null;
  }

  const MAX_RECORD_MS = 6000;
  const MIN_RECORD_MS = 250;
  const COMPARE_GAP_MS = 250;
  const listenerOpts = signal ? { signal } : undefined;

  let state = "idle"; // idle | requesting | recording | ready
  let generation = 0;
  let recorder = null;
  let mediaStream = null;
  let chunks = [];
  let recordStartMs = 0;
  let timerInterval = null;
  let autoStopTimer = null;
  let compareGapTimer = null;
  let currentRecording = null; // { blob, mimeType, url }
  let activePlayMode = null; // null | "mine" | "compare"
  let gradeController = null;
  let isGrading = false;
  const mineAudio = new Audio();
  mineAudio.preload = "auto";

  function abortGradeRequest() {
    if (gradeController) {
      try {
        gradeController.abort();
      } catch (_) {}
      gradeController = null;
    }
    isGrading = false;
    if (gradeBtn) {
      gradeBtn.disabled = false;
      gradeBtn.classList.remove("is-loading");
      gradeBtn.textContent = uiText("pron_grade", null, "Grade");
    }
  }

  function clearGradeFeedback() {
    abortGradeRequest();
    if (feedbackEl) {
      feedbackEl.textContent = "";
      feedbackEl.hidden = true;
    }
  }

  function renderGradeFeedback(data) {
    if (!feedbackEl || !data) return;
    feedbackEl.textContent = "";

    const header = document.createElement("div");
    header.className = "pron-feedback-header";

    const verdict = data.verdict === "great" || data.verdict === "close" ? data.verdict : "retry";
    const verdictBadge = document.createElement("span");
    verdictBadge.className = "pron-verdict pron-verdict--" + verdict;
    const verdictLabel =
      verdict === "great"
        ? uiText("pron_verdict_great", null, "Great")
        : verdict === "close"
          ? uiText("pron_verdict_close", null, "Close")
          : uiText("pron_verdict_retry", null, "Try again");
    verdictBadge.textContent = verdictLabel;
    header.appendChild(verdictBadge);

    if (typeof data.score === "number" && Number.isFinite(data.score)) {
      const scoreEl = document.createElement("span");
      scoreEl.className = "pron-feedback-score";
      scoreEl.textContent = Math.round(data.score) + "/100";
      header.appendChild(scoreEl);
    }

    if (data.heard && String(data.heard).trim()) {
      const heardEl = document.createElement("span");
      heardEl.className = "pron-feedback-heard";
      heardEl.textContent = uiText(
        "pron_heard",
        { heard: String(data.heard).trim() },
        "Heard: “" + String(data.heard).trim() + "”"
      );
      header.appendChild(heardEl);
    }

    if (data.stress_ok === false) {
      const stressEl = document.createElement("span");
      stressEl.className = "pron-feedback-stress";
      stressEl.textContent = uiText("pron_stress_check", null, "Check stress");
      header.appendChild(stressEl);
    }

    feedbackEl.appendChild(header);

    const tips = Array.isArray(data.tips) ? data.tips.filter((t) => t && String(t).trim()) : [];
    if (tips.length) {
      const ul = document.createElement("ul");
      ul.className = "pron-feedback-tips";
      tips.forEach((tip) => {
        const li = document.createElement("li");
        li.textContent = String(tip).trim();
        ul.appendChild(li);
      });
      feedbackEl.appendChild(ul);
    }

    feedbackEl.hidden = false;
  }

  function gradeRecording() {
    if (!gradeBtn || isGrading || !currentRecording || !currentRecording.blob) return;
    const word = typeof getWord === "function" ? (getWord() || "").trim() : "";
    if (!word) return;

    abortGradeRequest();
    const myGen = generation;
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    gradeController = controller;
    isGrading = true;
    gradeBtn.disabled = true;
    gradeBtn.classList.add("is-loading");
    gradeBtn.textContent = uiText("pron_grading", null, "Grading…");

    const mime = (currentRecording.mimeType || "audio/webm").split(";")[0].trim() || "audio/webm";
    const ext = mime.includes("mp4") || mime.includes("m4a")
      ? "m4a"
      : mime.includes("ogg")
        ? "ogg"
        : mime.includes("wav")
          ? "wav"
          : "webm";
    const fd = new FormData();
    fd.append("audio", currentRecording.blob, "recording." + ext);
    fd.append("word", word);
    const ipa = typeof getIpa === "function" ? (getIpa() || "").trim() : "";
    if (ipa) fd.append("ipa", ipa);

    fetch("/api/v1/pronunciation/grade", {
      method: "POST",
      headers: Object.assign({ Accept: "application/json" }, csrfHeaders()),
      body: fd,
      signal: controller ? controller.signal : undefined,
    })
      .then(handleProtectedResponse)
      .then((resp) =>
        resp
          .json()
          .catch(() => ({}))
          .then((data) => {
            if (!resp.ok) {
              throw new Error(
                (data && data.detail) ||
                  uiText("pron_grade_failed", null, "Could not grade pronunciation.")
              );
            }
            return data;
          })
      )
      .then((data) => {
        if (myGen !== generation || (signal && signal.aborted)) return;
        renderGradeFeedback(data);
      })
      .catch((err) => {
        if (err && err.name === "AbortError") return;
        if (myGen !== generation || (signal && signal.aborted)) return;
        showToast(
          (err && err.message) ||
            uiText("pron_grade_failed", null, "Could not grade pronunciation."),
          { type: "error" }
        );
      })
      .finally(() => {
        if (gradeController === controller) {
          gradeController = null;
          isGrading = false;
          if (gradeBtn) {
            gradeBtn.disabled = false;
            gradeBtn.classList.remove("is-loading");
            gradeBtn.textContent = uiText("pron_grade", null, "Grade");
          }
        }
      });
  }

  function stopStreamTracks(stream) {
    if (!stream) return;
    stream.getTracks().forEach((track) => {
      try {
        track.stop();
      } catch (_) {}
    });
  }

  function clearRecordTimers() {
    if (timerInterval) {
      clearInterval(timerInterval);
      timerInterval = null;
    }
    if (autoStopTimer) {
      clearTimeout(autoStopTimer);
      autoStopTimer = null;
    }
  }

  function clearPlaybackVisuals() {
    if (compareGapTimer) {
      clearTimeout(compareGapTimer);
      compareGapTimer = null;
    }
    mineAudio.onended = null;
    mineAudio.onerror = null;
    try {
      mineAudio.pause();
      mineAudio.currentTime = 0;
    } catch (_) {}
    activePlayMode = null;
    compareBtn.classList.remove("is-playing");
    mineBtn.classList.remove("is-playing");
  }

  function revokeRecording() {
    if (currentRecording && currentRecording.url) {
      try {
        URL.revokeObjectURL(currentRecording.url);
      } catch (_) {}
    }
    currentRecording = null;
    mineAudio.removeAttribute("src");
  }

  function syncUi() {
    const isRecording = state === "recording";
    const isRequesting = state === "requesting";
    const hasRecording = Boolean(currentRecording) && state === "ready";

    rootEl.dataset.pronState = state;
    micBtn.classList.toggle("is-recording", isRecording);
    micBtn.disabled = isRequesting;
    micBtn.setAttribute("aria-pressed", isRecording ? "true" : "false");
    micBtn.setAttribute(
      "aria-label",
      isRecording
        ? uiText("pron_stop_aria", null, "Stop recording")
        : hasRecording
          ? uiText("pron_rerecord_aria", null, "Record again")
          : uiText("pron_record_aria", null, "Record your pronunciation")
    );

    statusEl.hidden = !isRecording;
    playbackEl.hidden = !hasRecording;
  }

  function stopActiveRecording({ discard = false } = {}) {
    clearRecordTimers();
    if (discard) {
      generation += 1;
    }
    if (recorder && recorder.state !== "inactive") {
      try {
        recorder.stop();
      } catch (_) {
        stopStreamTracks(mediaStream);
        mediaStream = null;
        recorder = null;
      }
    } else if (mediaStream) {
      stopStreamTracks(mediaStream);
      mediaStream = null;
    }
  }

  async function startRecording() {
    if (state === "requesting" || state === "recording") return;
    if (!window.isSecureContext) {
      showToast(uiText("pron_err_insecure", null, "Microphone recording requires HTTPS."));
      return;
    }
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function" || typeof MediaRecorder === "undefined") {
      showToast(uiText("pron_err_unsupported", null, "Microphone recording isn't supported in this browser."));
      return;
    }

    stopWordPronunciation();
    clearPlaybackVisuals();

    const myGen = ++generation;
    state = "requesting";
    syncUi();

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (myGen !== generation) return;
      state = currentRecording ? "ready" : "idle";
      syncUi();
      const name = err && err.name ? err.name : "";
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        showToast(uiText("pron_err_denied", null, "Microphone permission was denied."));
      } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
        showToast(uiText("pron_err_not_found", null, "No microphone was found on this device."));
      } else {
        showToast(uiText("pron_err_failed", null, "Could not start recording."));
      }
      return;
    }

    if (myGen !== generation || (signal && signal.aborted)) {
      stopStreamTracks(stream);
      return;
    }

    mediaStream = stream;
    chunks = [];
    const mimeType = pickRecorderMimeType();
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    } catch (_) {
      try {
        recorder = new MediaRecorder(stream);
      } catch (err) {
        stopStreamTracks(stream);
        mediaStream = null;
        recorder = null;
        state = currentRecording ? "ready" : "idle";
        syncUi();
        showToast(uiText("pron_err_failed", null, "Could not start recording."));
        return;
      }
    }

    recorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) {
        chunks.push(event.data);
      }
    };

    recorder.onerror = () => {
      clearRecordTimers();
      stopStreamTracks(stream);
      if (mediaStream === stream) mediaStream = null;
      recorder = null;
      if (myGen !== generation) return;
      state = currentRecording ? "ready" : "idle";
      syncUi();
      showToast(uiText("pron_err_failed", null, "Could not start recording."));
    };

    recorder.onstop = () => {
      clearRecordTimers();
      stopStreamTracks(stream);
      if (mediaStream === stream) mediaStream = null;
      const recordedMime = (recorder && recorder.mimeType) || mimeType || "audio/webm";
      recorder = null;

      if (myGen !== generation || (signal && signal.aborted)) {
        return;
      }

      const elapsed = Date.now() - recordStartMs;
      const blob = new Blob(chunks, { type: recordedMime });
      chunks = [];

      if (elapsed < MIN_RECORD_MS || blob.size === 0) {
        state = currentRecording ? "ready" : "idle";
        syncUi();
        showToast(uiText("pron_err_too_short", null, "Recording was too short — try speaking a bit longer."));
        return;
      }

      revokeRecording();
      clearGradeFeedback();
      const url = URL.createObjectURL(blob);
      currentRecording = { blob, mimeType: recordedMime, url };
      mineAudio.src = url;
      mineAudio.load();
      state = "ready";
      syncUi();
    };

    recordStartMs = Date.now();
    timerEl.textContent = "0.0s";
    state = "recording";
    syncUi();

    try {
      // Do not pass a timeslice — Safari/iOS audio/mp4 clips can corrupt when chunked.
      recorder.start();
    } catch (_) {
      stopStreamTracks(stream);
      mediaStream = null;
      recorder = null;
      state = currentRecording ? "ready" : "idle";
      syncUi();
      showToast(uiText("pron_err_failed", null, "Could not start recording."));
      return;
    }

    timerInterval = setInterval(() => {
      const secs = Math.min(MAX_RECORD_MS / 1000, (Date.now() - recordStartMs) / 1000);
      timerEl.textContent = secs.toFixed(1) + "s";
    }, 100);

    autoStopTimer = setTimeout(() => {
      if (state === "recording") {
        stopActiveRecording({ discard: false });
      }
    }, MAX_RECORD_MS);
  }

  function toggleRecord() {
    if (state === "recording") {
      stopActiveRecording({ discard: false });
    } else if (state === "idle" || state === "ready") {
      startRecording();
    }
  }

  function playMine({ asCompare = false } = {}) {
    if (!currentRecording || !currentRecording.url) return;
    if (!asCompare && activePlayMode === "mine") {
      stopWordPronunciation();
      return;
    }
    if (!asCompare) {
      stopWordPronunciation();
    }

    const mode = asCompare ? "compare" : "mine";
    const targetBtn = asCompare ? compareBtn : mineBtn;
    activePlayMode = mode;
    targetBtn.classList.add("is-playing");
    registerAudioCleanup(clearPlaybackVisuals);

    mineAudio.muted = false;
    mineAudio.src = currentRecording.url;
    mineAudio.currentTime = 0;
    mineAudio.onended = () => {
      if (activePlayMode === mode) {
        registerAudioCleanup(null);
        clearPlaybackVisuals();
      }
    };
    mineAudio.onerror = () => {
      if (activePlayMode === mode) {
        registerAudioCleanup(null);
        clearPlaybackVisuals();
        showToast(uiText("pron_err_playback", null, "Could not play your recording."));
      }
    };
    const p = mineAudio.play();
    if (p && typeof p.catch === "function") {
      p.catch(() => {
        if (activePlayMode === mode) {
          registerAudioCleanup(null);
          clearPlaybackVisuals();
          showToast(uiText("pron_err_playback", null, "Could not play your recording."));
        }
      });
    }
  }

  function playCompare() {
    if (!currentRecording || !currentRecording.url) return;
    if (activePlayMode === "compare") {
      stopWordPronunciation();
      return;
    }

    const word = typeof getWord === "function" ? (getWord() || "").trim() : "";
    const refBtn = typeof getRefButton === "function" ? getRefButton() : null;

    // Prime reusable mineAudio synchronously inside the user gesture so iOS/Safari
    // permits playback after the reference clip and 250ms gap.
    try {
      mineAudio.src = currentRecording.url;
      mineAudio.muted = true;
      const unlock = mineAudio.play();
      if (unlock && typeof unlock.then === "function") {
        unlock.then(() => {
          mineAudio.pause();
          mineAudio.currentTime = 0;
          mineAudio.muted = false;
        }).catch(() => {
          mineAudio.muted = false;
        });
      } else {
        mineAudio.pause();
        mineAudio.currentTime = 0;
        mineAudio.muted = false;
      }
    } catch (_) {
      mineAudio.muted = false;
    }

    if (!word || !refBtn) {
      playMine({ asCompare: false });
      return;
    }

    stopWordPronunciation();
    activePlayMode = "compare";
    compareBtn.classList.add("is-playing");
    const seqGen = generation;

    playWordPronunciation(word, refBtn, {
      toggle: false,
      onEnded: () => {
        if (seqGen !== generation || activePlayMode !== "compare") return;
        compareGapTimer = setTimeout(() => {
          compareGapTimer = null;
          if (seqGen !== generation || activePlayMode !== "compare") return;
          playMine({ asCompare: true });
        }, COMPARE_GAP_MS);
      },
    });
    // Register cleanup AFTER playWordPronunciation's internal stopWordPronunciation()
    registerAudioCleanup(clearPlaybackVisuals);
  }

  function clear() {
    if (activePlayMode) {
      stopWordPronunciation();
    }
    stopActiveRecording({ discard: true });
    clearPlaybackVisuals();
    clearGradeFeedback();
    revokeRecording();
    state = "idle";
    syncUi();
  }

  function reset() {
    clear();
  }

  micBtn.addEventListener("click", toggleRecord, listenerOpts);
  compareBtn.addEventListener("click", playCompare, listenerOpts);
  mineBtn.addEventListener("click", () => playMine({ asCompare: false }), listenerOpts);
  if (gradeBtn) {
    gradeBtn.addEventListener("click", gradeRecording, listenerOpts);
  }
  clearBtn.addEventListener("click", clear, listenerOpts);

  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.hidden && state === "recording") {
        stopActiveRecording({ discard: false });
      }
    },
    listenerOpts
  );

  window.addEventListener(
    "pagehide",
    () => {
      reset();
    },
    listenerOpts
  );

  if (signal) {
    signal.addEventListener("abort", () => {
      reset();
    });
  }

  syncUi();
  return {
    toggleRecord,
    playCompare,
    playMine,
    grade: gradeRecording,
    clear,
    reset,
    getRecording: () => currentRecording,
  };
}

function getCsrfToken() {
  const token = document.querySelector('meta[name="csrf-token"]');
  return token ? token.content : "";
}

function initEntrySheet(article, { mode = "standalone", onUpdated, onDeleted, onCopy, signal } = {}) {
  if (!article) return;
  const entryId = article.dataset.entryId || "";
  const definitionId = article.dataset.definitionId || "";
  const csrfToken = getCsrfToken();
  const isSplit = mode === "split";
  const listenerOpts = signal ? { signal } : undefined;

  if (entryId) {
    const rawEntryText = article.dataset.entryText || "";
    const sepIdx = rawEntryText.lastIndexOf(" - ");
    const entryContext = sepIdx >= 0 ? rawEntryText.slice(0, sepIdx).trim() : "";
    const entryWord = (article.dataset.word || "").trim();
    if (entryWord) {
      recordRecentEntry({ id: entryId, word: entryWord, context: entryContext });
    }
  }

  function notifyUpdated(meta) {
    if (typeof onUpdated === "function") {
      onUpdated(Object.assign({ entryId }, meta || {}));
    } else {
      location.reload();
    }
  }

  function notifyDeleted() {
    removeRecentEntry(entryId);
    if (typeof onDeleted === "function") {
      onDeleted(entryId);
    } else {
      window.location.href = "/entries";
    }
  }

  const audioBtn = article.querySelector("#entry-audio-btn");
  if (audioBtn) {
    audioBtn.addEventListener("click", () => {
      playWordPronunciation(audioBtn.dataset.word || "", audioBtn);
    }, listenerOpts);
  }

  const pronEl = article.querySelector("[data-pron-practice]");
  const pronPractice = pronEl
    ? createPronunciationPractice(pronEl, {
        getWord: () => (audioBtn ? audioBtn.dataset.word : article.dataset.word) || "",
        getIpa: () => {
          const ipaEl = article.querySelector(".ipa-text");
          return ipaEl ? ipaEl.textContent.replace(/^\/|\/$/g, "").trim() : "";
        },
        getRefButton: () => audioBtn,
        feedbackEl: article.querySelector("[data-pron-feedback]"),
        signal,
      })
    : null;

  // Delete entry
  const delEntryBtn = article.querySelector('[data-action="delete-entry"]');
  if (delEntryBtn) {
    delEntryBtn.addEventListener("click", () => {
      confirmDialog(
        uiText("confirm_delete_entry", {}, "Are you sure you want to delete this entry?"),
        { danger: true }
      ).then((confirmed) => {
        if (!confirmed) return;
        fetch("/delete_entry/" + encodeURIComponent(entryId), {
          method: "DELETE",
          headers: csrfHeaders(),
        })
          .then(handleProtectedResponse)
          .then((resp) => {
            if (resp.ok) notifyDeleted();
          });
      });
    }, listenerOpts);
  }

  // Delete definition
  const delDefBtn = article.querySelector('[data-action="delete-definition"]');
  if (delDefBtn) {
    delDefBtn.addEventListener("click", () => {
      const defId = delDefBtn.dataset.definitionId || definitionId;
      if (!defId) return;
      confirmDialog(
        uiText("confirm_delete_def", null, "Are you sure you want to delete this definition?"),
        { danger: true }
      ).then((confirmed) => {
        if (!confirmed) return;
        fetch("/delete_definition/" + encodeURIComponent(defId), {
          method: "DELETE",
          headers: csrfHeaders(),
        })
          .then(handleProtectedResponse)
          .then((resp) => {
            if (resp.ok) notifyUpdated({ action: "delete-definition" });
          });
      });
    }, listenerOpts);
  }

  // Bookmark set / clear
  const setBmBtn = article.querySelector('[data-action="set-bookmark"]');
  if (setBmBtn) {
    setBmBtn.addEventListener("click", () => {
      fetch("/entry/" + encodeURIComponent(entryId) + "/set_review_bookmark", {
        method: "POST",
        headers: csrfHeaders(),
      })
        .then(handleProtectedResponse)
        .then((resp) => {
          if (resp.ok) notifyUpdated({ action: "bookmark", bookmarked: true });
          else showToast(uiText("bookmark_set_failed", null, "Failed to set resume point."), { type: "error" });
        });
    }, listenerOpts);
  }

  const clearBmBtn = article.querySelector('[data-action="clear-bookmark"]');
  if (clearBmBtn) {
    clearBmBtn.addEventListener("click", () => {
      fetch("/entry/" + encodeURIComponent(entryId) + "/clear_review_bookmark", {
        method: "POST",
        headers: csrfHeaders(),
      })
        .then(handleProtectedResponse)
        .then((resp) => {
          if (resp.ok) notifyUpdated({ action: "bookmark", bookmarked: false });
          else showToast(uiText("bookmark_clear_failed", null, "Failed to clear resume point."), { type: "error" });
        });
    }, listenerOpts);
  }

  // Inline Word/Context edit toggle & XHR submit
  const toggleEntryBtn = article.querySelector("#toggle-entry-edit");
  const toggleContextBtn = article.querySelector("#toggle-context-edit");
  const inlineEntryForm = article.querySelector("#inline-entry-form");
  const inlineEntryErr = article.querySelector("#inline-entry-error");
  const cancelEntryBtn = article.querySelector("#cancel-entry-edit");

  function setEntryEditOpen(open, focusFieldId) {
    if (!inlineEntryForm) return;
    inlineEntryForm.hidden = !open;
    if (inlineEntryErr) inlineEntryErr.hidden = true;
    if (toggleEntryBtn) toggleEntryBtn.classList.toggle("active", open);
    if (toggleContextBtn) toggleContextBtn.classList.toggle("active", open);
    if (open) {
      inlineEntryForm.scrollIntoView({ behavior: "smooth", block: "nearest" });
      const input = article.querySelector("#" + (focusFieldId || "inline-word-input"));
      if (input) input.focus();
    }
  }

  if (toggleEntryBtn && inlineEntryForm) {
    toggleEntryBtn.addEventListener("click", () => {
      setEntryEditOpen(inlineEntryForm.hidden, "inline-word-input");
    }, listenerOpts);
  }
  if (toggleContextBtn && inlineEntryForm) {
    toggleContextBtn.addEventListener("click", () => {
      setEntryEditOpen(true, "inline-context-input");
    }, listenerOpts);
  }
  if (cancelEntryBtn && inlineEntryForm) {
    cancelEntryBtn.addEventListener("click", () => setEntryEditOpen(false), listenerOpts);
  }
  if (inlineEntryForm) {
    inlineEntryForm.addEventListener("submit", (event) => {
      event.preventDefault();
      if (inlineEntryErr) inlineEntryErr.hidden = true;
      const fd = new FormData(inlineEntryForm);
      if (!fd.get("csrf_token")) fd.set("csrf_token", csrfToken);
      fetch("/edit_entry/" + encodeURIComponent(entryId), {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" },
        body: fd,
      })
        .then(handleProtectedResponse)
        .then((resp) =>
          resp.json().catch(() => ({})).then((data) => ({ ok: resp.ok, data }))
        )
        .then(({ ok, data }) => {
          if (ok) {
            updateRecentEntry(entryId, { word: data.word, context: data.context });
            showToast(uiText("entry_updated_toast", null, "Saved"));
            notifyUpdated({ action: "edit-entry", word: data.word, context: data.context });
          } else {
            const msg = (data && data.detail) || uiText("entry_save_failed", null, "Could not save changes.");
            if (inlineEntryErr) {
              inlineEntryErr.textContent = msg;
              inlineEntryErr.hidden = false;
            } else {
              showToast(msg, { type: "error" });
            }
          }
        })
        .catch(() => {
          showToast(uiText("entry_save_failed", null, "Could not save changes."), { type: "error" });
        });
    }, listenerOpts);
  }

  let rawCache = null;
  function ensureRawLoaded() {
    if (rawCache) return Promise.resolve(rawCache);
    return fetchJson("/entry/" + encodeURIComponent(entryId) + "/raw").then((data) => {
      rawCache = data || { definition_text: "", example_text: "" };
      return rawCache;
    });
  }

  // Inline Definition edit/add
  const toggleDefBtn = article.querySelector("#toggle-def-edit");
  const inlineDefForm = article.querySelector("#inline-def-form");
  const cancelDefBtn = article.querySelector("#cancel-def-edit");
  const defDiv = article.querySelector("#definition-div");
  const aiDraftDefBtn = article.querySelector("#ai-draft-def-btn");
  const aiDraftAddDefBtn = article.querySelector("#ai-draft-add-def-btn");

  function runEntryAiDraft(triggerBtn) {
    const ta = article.querySelector("#inline-def-textarea");
    const word = (article.dataset.word || (audioBtn && audioBtn.dataset.word) || "").trim();
    if (!word || !ta || !triggerBtn || triggerBtn.disabled) return;
    const ctxEl = article.querySelector(".entry-context");
    const context = ctxEl ? ctxEl.textContent.trim() : "";
    const origLabel = triggerBtn.textContent;
    triggerBtn.disabled = true;
    triggerBtn.textContent = uiText("ai_drafting", null, "Drafting…");
    requestAiDraft({ word, context, compact: false })
      .then((data) => {
        if (signal && signal.aborted) return;
        let draftDef = (data.definition_md || "").trim();
        if (data.nuance_note && data.nuance_note.trim()) {
          draftDef = draftDef
            ? draftDef + "\n\n*" + data.nuance_note.trim() + "*"
            : data.nuance_note.trim();
        }
        if (draftDef) {
          ta.value = draftDef;
          ta.focus();
        }
        showToast(uiText("ai_draft_ready", null, "AI draft ready — review and save"));
      })
      .catch((err) => {
        if (signal && signal.aborted) return;
        showToast(
          (err && err.message) || uiText("ai_draft_failed", null, "Could not generate AI draft."),
          { type: "error" }
        );
      })
      .finally(() => {
        triggerBtn.disabled = false;
        triggerBtn.textContent = origLabel;
      });
  }

  if (aiDraftDefBtn && inlineDefForm) {
    aiDraftDefBtn.addEventListener("click", () => runEntryAiDraft(aiDraftDefBtn), listenerOpts);
  }
  if (aiDraftAddDefBtn && inlineDefForm) {
    aiDraftAddDefBtn.addEventListener("click", () => {
      inlineDefForm.hidden = false;
      if (defDiv) defDiv.hidden = true;
      runEntryAiDraft(aiDraftAddDefBtn);
    }, listenerOpts);
  }
  if (toggleDefBtn && inlineDefForm) {
    toggleDefBtn.addEventListener("click", () => {
      const opening = inlineDefForm.hidden;
      inlineDefForm.hidden = !opening;
      if (defDiv) defDiv.hidden = opening;
      if (opening) {
        const ta = article.querySelector("#inline-def-textarea");
        ensureRawLoaded()
          .then((data) => {
            if (ta && !ta.value) ta.value = data.definition_text || "";
            if (ta) ta.focus();
          })
          .catch(() => {
            if (ta) ta.focus();
          });
      }
    }, listenerOpts);
  }
  if (cancelDefBtn && inlineDefForm) {
    cancelDefBtn.addEventListener("click", () => {
      inlineDefForm.hidden = true;
      if (defDiv) defDiv.hidden = false;
    }, listenerOpts);
  }
  if (inlineDefForm) {
    inlineDefForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const ta = article.querySelector("#inline-def-textarea");
      const text = ta ? ta.value.trim() : "";
      if (!text) return;
      const fd = new FormData();
      fd.append("csrf_token", csrfToken);
      fd.append("definition_text", text);
      let url = "/edit_definition/" + encodeURIComponent(definitionId);
      const isAdd = !definitionId;
      if (isAdd) {
        url = "/add_definition";
        fd.append("entry_id", entryId);
      }
      fetch(url, {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" },
        body: fd,
      })
        .then(handleProtectedResponse)
        .then((resp) => {
          if (resp.ok) {
            showToast(uiText("entry_updated_toast", null, "Saved"));
            notifyUpdated({ action: isAdd ? "add-definition" : "edit-definition" });
          } else {
            showToast(uiText("entry_save_failed", null, "Could not save changes."), { type: "error" });
          }
        })
        .catch(() => {
          showToast(uiText("entry_save_failed", null, "Could not save changes."), { type: "error" });
        });
    }, listenerOpts);
  }

  // Inline Example edit
  const toggleExBtn = article.querySelector("#edit-example");
  const inlineExForm = article.querySelector("#inline-example-form");
  const cancelExBtn = article.querySelector("#cancel-example-edit");
  const exDiv = article.querySelector("#example-div");
  if (toggleExBtn && inlineExForm) {
    toggleExBtn.addEventListener("click", () => {
      const opening = inlineExForm.hidden;
      inlineExForm.hidden = !opening;
      if (exDiv) exDiv.hidden = opening;
      if (opening) {
        const ta = article.querySelector("#inline-example-textarea");
        ensureRawLoaded()
          .then((data) => {
            if (ta && !ta.value) ta.value = data.example_text || "";
            if (ta) ta.focus();
          })
          .catch(() => {
            if (ta) ta.focus();
          });
      }
    }, listenerOpts);
  }
  if (cancelExBtn && inlineExForm) {
    cancelExBtn.addEventListener("click", () => {
      inlineExForm.hidden = true;
      if (exDiv) exDiv.hidden = false;
    }, listenerOpts);
  }
  if (inlineExForm) {
    inlineExForm.addEventListener("submit", (event) => {
      event.preventDefault();
      const ta = article.querySelector("#inline-example-textarea");
      const fd = new FormData();
      fd.append("csrf_token", csrfToken);
      fd.append("example_text", ta ? ta.value : "");
      fetch("/edit_example/" + encodeURIComponent(entryId), {
        method: "POST",
        headers: { "X-Requested-With": "XMLHttpRequest", Accept: "application/json" },
        body: fd,
      })
        .then(handleProtectedResponse)
        .then((resp) => {
          if (resp.ok) {
            showToast(uiText("entry_updated_toast", null, "Saved"));
            notifyUpdated({ action: "edit-example" });
          } else {
            showToast(uiText("entry_save_failed", null, "Could not save changes."), { type: "error" });
          }
        })
        .catch(() => {
          showToast(uiText("entry_save_failed", null, "Could not save changes."), { type: "error" });
        });
    }, listenerOpts);
  }

  // Lazy Synonyms section
  const synDetails = article.querySelector("#entry-synonyms-details");
  const synPanel = article.querySelector("#entry-synonyms-panel");
  let synLoaded = false;
  if (synDetails && synPanel) {
    synDetails.addEventListener("toggle", () => {
      if (!synDetails.open || synLoaded) return;
      synLoaded = true;
      synPanel.textContent = uiText("synonyms_loading", null, "Loading synonyms…");
      const word = article.dataset.word || "";
      fetchJson("/api/v1/lookup?word=" + encodeURIComponent(word) + "&include_synonym_links=true")
        .then((data) => {
          synPanel.textContent = "";
          if (data.thesaurus_error) {
            const p = document.createElement("p");
            p.className = "quiz-empty";
            p.textContent = uiText("synonyms_error", null, "Thesaurus lookup temporarily unavailable.");
            synPanel.appendChild(p);
            return;
          }
          const senses = Array.isArray(data.senses) ? data.senses : [];
          if (!senses.length) {
            const p = document.createElement("p");
            p.className = "quiz-empty";
            p.textContent = uiText("synonyms_empty", null, "No synonyms found for this word.");
            synPanel.appendChild(p);
            return;
          }
          const links = data.synonym_links || {};
          const table = document.createElement("table");
          table.className = "synonyms-table";
          const tbody = document.createElement("tbody");
          senses.forEach((sense) => {
            const tr = document.createElement("tr");
            const tdPos = document.createElement("td");
            tdPos.textContent = sense.part_of_speech || "";
            const tdMean = document.createElement("td");
            tdMean.textContent = sense.meaning || "";
            const tdSyns = document.createElement("td");
            const syns = Array.isArray(sense.synonyms) ? sense.synonyms : [];
            syns.forEach((syn, idx) => {
              if (idx > 0) tdSyns.appendChild(document.createTextNode(", "));
              const linkedId = links[String(syn).toLowerCase()];
              if (linkedId) {
                const a = document.createElement("a");
                a.href = "/entry/" + encodeURIComponent(linkedId);
                a.textContent = syn;
                tdSyns.appendChild(a);
              } else {
                tdSyns.appendChild(document.createTextNode(syn));
              }
            });
            tr.appendChild(tdPos);
            tr.appendChild(tdMean);
            tr.appendChild(tdSyns);
            tbody.appendChild(tr);
          });
          table.appendChild(tbody);
          synPanel.appendChild(table);
        })
        .catch(() => {
          synPanel.textContent = uiText("synonyms_error", null, "Thesaurus lookup temporarily unavailable.");
        });
    }, listenerOpts);
  }

  // Shortcuts dialog (standalone only)
  const shortcutsDialog = !isSplit ? document.getElementById("entry-shortcuts-dialog") : null;
  const openShortcutsBtn = !isSplit ? article.querySelector("#open-entry-shortcuts") : null;
  const closeShortcutsBtn = !isSplit ? document.getElementById("close-entry-shortcuts") : null;
  if (openShortcutsBtn && shortcutsDialog) {
    openShortcutsBtn.addEventListener("click", () => shortcutsDialog.showModal(), listenerOpts);
  }
  if (closeShortcutsBtn && shortcutsDialog) {
    closeShortcutsBtn.addEventListener("click", () => shortcutsDialog.close(), listenerOpts);
  }
  if (shortcutsDialog) {
    shortcutsDialog.addEventListener("click", (event) => {
      if (event.target === shortcutsDialog) shortcutsDialog.close();
    }, listenerOpts);
  }

  document.addEventListener("keydown", (event) => {
    if (event.repeat || shouldIgnoreShortcut(event)) return;
    if (event.key === "p") {
      if (audioBtn) audioBtn.click();
    } else if (event.key === "r" && pronPractice) {
      event.preventDefault();
      pronPractice.toggleRecord();
    } else if (event.key === "c" && pronPractice) {
      if (pronPractice.getRecording()) {
        event.preventDefault();
        pronPractice.playCompare();
      }
    } else if (event.key === "e") {
      if (toggleExBtn) toggleExBtn.click();
    } else if (event.key === "Q") {
      const textToCopy = article.dataset.entryText || "";
      if (typeof onCopy === "function") {
        onCopy(textToCopy);
      } else if (navigator.clipboard) {
        navigator.clipboard.writeText(textToCopy).then(() => {
          showToast(uiText("entry_copied", null, "Copied to clipboard"));
        }).catch(() => {});
      }
    } else if (!isSplit) {
      if (event.key === "?" && shortcutsDialog) {
        event.preventDefault();
        shortcutsDialog.showModal();
      } else if (event.key === "b") {
        if (document.referrer && new URL(document.referrer).origin === window.location.origin) {
          history.back();
        } else {
          window.location.href = "/entries";
        }
      } else if (event.key === "D" && delEntryBtn) {
        delEntryBtn.click();
      } else if (event.key === "a") {
        window.open("/add_entry", "_blank").focus();
      } else if (event.key === "A") {
        window.location.href = "/add_entry";
      }
    }
  }, listenerOpts);
}

// Close the header account menu on outside click or Escape, restoring focus.
document.addEventListener("click", function (event) {
  document.querySelectorAll("details.nav-account-menu[open]").forEach((menu) => {
    if (!menu.contains(event.target)) {
      menu.open = false;
    }
  });
});

document.addEventListener("keydown", function (event) {
  if (event.key !== "Escape") return;
  document.querySelectorAll("details.nav-account-menu[open]").forEach((menu) => {
    const hadFocus = menu.contains(document.activeElement);
    menu.open = false;
    if (hadFocus) {
      const summary = menu.querySelector("summary");
      if (summary) summary.focus();
    }
  });
});

function initChangelogIndicator() {
  const latestId = document.body ? document.body.dataset.latestChangelog : "";
  if (!latestId) return;
  const storageKey = "glossbook_seen_changelog";
  const pageEl = document.querySelector("[data-changelog-page]");
  if (pageEl) {
    try {
      localStorage.setItem(storageKey, pageEl.dataset.changelogPage || latestId);
    } catch (_) {}
    document.querySelectorAll("[data-changelog-dot]").forEach((dot) => {
      dot.hidden = true;
    });
    return;
  }
  let seen = "";
  try {
    seen = localStorage.getItem(storageKey) || "";
  } catch (_) {}
  const hasUnread = seen !== latestId;
  document.querySelectorAll("[data-changelog-dot]").forEach((dot) => {
    dot.hidden = !hasUnread;
  });
}

document.addEventListener("DOMContentLoaded", function () {
  applyThemePreference(getThemePreference());
  initRailAndDrawer();
  initQuickSearch();
  initChangelogIndicator();
  document.querySelectorAll(".quiz-card").forEach((card) => {
    const sentenceEl = card.querySelector(".quiz-sentence");
    if (!sentenceEl) return;
    try {
      const parts = JSON.parse(card.dataset.parts || "[]");
      const matches = JSON.parse(card.dataset.matches || "[]");
      if (parts.length > 1) {
        renderClozeSentence(sentenceEl, parts, matches, false, card.dataset.blanked || "");
      }
    } catch (_) {}
  });
  document.querySelectorAll(".theme-toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const current = getThemePreference();
      const next = current === "auto" ? "light" : current === "light" ? "dark" : "auto";
      applyThemePreference(next);
    });
  });
  document.querySelectorAll(".theme-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyThemePreference(btn.dataset.themeValue || "auto");
    });
  });

  document.addEventListener("submit", function (event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    const msg = form.dataset.confirm || (form.dataset.confirmKey ? uiText(form.dataset.confirmKey, null, form.dataset.confirmKey) : "");
    if (!msg || form.dataset.confirmed === "true") return;
    event.preventDefault();
    confirmDialog(msg, { danger: form.dataset.confirmDanger === "true" }).then((ok) => {
      if (ok) {
        form.dataset.confirmed = "true";
        form.submit();
      }
    });
  });

  if (
    "serviceWorker" in navigator &&
    (location.protocol === "https:" ||
      location.hostname === "localhost" ||
      location.hostname === "127.0.0.1")
  ) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  }
});
