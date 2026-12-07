(() => {
  if (window.__glossbookContentLoaded) return;
  window.__glossbookContentLoaded = true;

  const lifecycleController = new AbortController();
  const { signal } = lifecycleController;

  function isExtensionAlive() {
    try {
      return Boolean(typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.id);
    } catch {
      return false;
    }
  }

  function teardownIfInvalidated() {
    if (isExtensionAlive()) return false;
    lifecycleController.abort();
    closePopover();
    return true;
  }

  const STRINGS = {
    en: {
      looking_up: "Looking up…",
      lookup_failed: "Lookup failed: {err}",
      in_glossbook: "In your Glossbook ↗",
      add_usage: "+ Add usage",
      adding_usage: "Adding…",
      usage_added: "Usage added ✓",
      usage_exists: "Already in entry ✓",
      no_definitions: "No dictionary definitions found.",
      synonyms_prefix: "Synonyms: ",
      ai_explain: "AI Explain",
      ai_explaining: "Explaining…",
      ai_failed: "AI explain failed: {err}",
      jot: "Jot",
      jot_and_add: "Jot & Add",
      jotting: "Saving…",
      jotted: "Jotted ✓",
      added: "Added ✓",
      mute_site: "Mute {host}",
      close: "Close",
      play_audio: "Play pronunciation",
    },
    "zh-CN": {
      looking_up: "正在查询…",
      lookup_failed: "查询失败：{err}",
      in_glossbook: "词库已有 ↗",
      add_usage: "+ 添为用例",
      adding_usage: "添加中…",
      usage_added: "已添加用例 ✓",
      usage_exists: "该用例已存在 ✓",
      no_definitions: "未找到词典释义。",
      synonyms_prefix: "同义词：",
      ai_explain: "AI 解释",
      ai_explaining: "生成中…",
      ai_failed: "AI 解释失败：{err}",
      jot: "记录",
      jot_and_add: "记录并入库",
      jotting: "保存中…",
      jotted: "已记录 ✓",
      added: "已入库 ✓",
      mute_site: "静音 {host}",
      close: "关闭",
      play_audio: "播放发音",
    },
  };

  let popupConfig = {
    configured: false,
    serverUrl: "",
    popoverTrigger: "dblclick_select",
    mutedHosts: [],
    themePref: "auto",
    langPref: "auto",
  };
  let configLoaded = false;

  function resolveLang(pref) {
    if (pref === "en" || pref === "zh-CN") return pref;
    const navLang = (navigator.language || "en").toLowerCase();
    return navLang.startsWith("zh") ? "zh-CN" : "en";
  }

  function t(key, vars) {
    const lang = resolveLang(popupConfig.langPref);
    const dict = STRINGS[lang] || STRINGS.en;
    let text = Object.prototype.hasOwnProperty.call(dict, key)
      ? dict[key]
      : STRINGS.en[key] || key;
    if (vars) {
      text = text.replace(/\{(\w+)\}/g, (match, name) =>
        Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : match
      );
    }
    return text;
  }

  async function refreshPopupConfig() {
    if (teardownIfInvalidated()) return;
    try {
      const resp = await chrome.runtime.sendMessage({ type: "getPopupConfig" });
      if (resp && resp.ok) {
        popupConfig = {
          configured: Boolean(resp.configured),
          serverUrl: resp.serverUrl || "",
          popoverTrigger: resp.popoverTrigger || "dblclick_select",
          mutedHosts: Array.isArray(resp.mutedHosts) ? resp.mutedHosts : [],
          themePref: resp.themePref || "auto",
          langPref: resp.langPref || "auto",
        };
        configLoaded = true;
      }
    } catch {
      teardownIfInvalidated();
    }
  }

  refreshPopupConfig();

  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener((changes, areaName) => {
      if (teardownIfInvalidated()) return;
      if (areaName !== "local") return;
      if (
        changes.serverUrl ||
        changes.apiToken ||
        changes.popoverTrigger ||
        changes.mutedHosts ||
        changes.themePref ||
        changes.langPref
      ) {
        refreshPopupConfig();
      }
    });
  }

  function extractSentenceAroundMatch(node, matchText) {
    const el = node && node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
    const block =
      el && el.closest
        ? el.closest("p, li, blockquote, dd, td, th, figcaption, article, section, div")
        : null;
    const blockText = ((block && block.innerText) || (node && node.nodeValue) || "")
      .replace(/\s+/g, " ")
      .trim();
    if (!blockText) return "";
    const sentences = blockText.match(/[^.!?]+(?:[.!?]+["'”’)\]]*|$)/g) || [blockText];
    const lowerNeedle = matchText.toLowerCase();
    const matched = sentences.find((s) => s.toLowerCase().includes(lowerNeedle));
    let sentence = (matched || blockText).trim();
    if (sentence.length > 360) {
      const idx = sentence.toLowerCase().indexOf(lowerNeedle);
      if (idx > 80) {
        sentence = "…" + sentence.slice(Math.max(0, idx - 80), idx + 260).trim() + "…";
      } else {
        sentence = sentence.slice(0, 357).trim() + "…";
      }
    }
    return sentence;
  }

  // -------------------------------------------------------------------------
  // Unified Double-Click / Selection Lookup Popover (Shadow DOM)
  // -------------------------------------------------------------------------

  const POPOVER_HOST_ID = "glossbook-popover-host";
  const EDITABLE_SELECTOR =
    'input, textarea, select, [contenteditable="true"], [contenteditable=""], .cm-editor, .cm-content, .CodeMirror, .monaco-editor, .ProseMirror, .ace_editor, .ql-editor, [role="textbox"]';
  const INTERACTIVE_DBLCLICK_SELECTOR =
    'button, [role="button"], [role="slider"], video, audio, canvas';

  let popoverHost = null;
  let popoverCard = null;
  let popoverOpenScrollY = 0;
  let lookupGeneration = 0;
  let mouseupTimer = null;
  let activeAudio = null;

  const POPOVER_CSS = `
:host {
  all: initial;
  position: fixed;
  z-index: 2147483647;
  top: 0;
  left: 0;
  pointer-events: none;
}
.gb-pop {
  --gb-accent: #0F6B56;
  --gb-accent-dark: #0B5242;
  --gb-accent-ink: #FFFFFF;
  --gb-accent-soft: #E5F1ED;
  --gb-bg: #FFFFFF;
  --gb-surface: #F6F6F4;
  --gb-border: #D5D8D4;
  --gb-border-subtle: #E5E7E2;
  --gb-heading: #111316;
  --gb-ink: #1C2023;
  --gb-muted: #5A626A;
  --gb-danger: #B42318;
  --gb-shadow: 0 10px 30px rgba(17, 19, 22, 0.16), 0 2px 8px rgba(17, 19, 22, 0.08);
  pointer-events: auto;
  position: fixed;
  width: 340px;
  max-width: calc(100vw - 24px);
  max-height: min(410px, calc(100vh - 24px));
  display: flex;
  flex-direction: column;
  background: var(--gb-bg);
  color: var(--gb-ink);
  border: 1px solid var(--gb-border);
  border-radius: 10px;
  box-shadow: var(--gb-shadow);
  font-family: system-ui, -apple-system, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  font-size: 13px;
  font-weight: 400;
  line-height: 1.48;
  overflow: hidden;
  box-sizing: border-box;
}
.gb-pop[data-theme="dark"] {
  --gb-accent: #3EC9A7;
  --gb-accent-dark: #2FB594;
  --gb-accent-ink: #071A15;
  --gb-accent-soft: #132C26;
  --gb-bg: #141B19;
  --gb-surface: #0E1412;
  --gb-border: #26332F;
  --gb-border-subtle: #1B2522;
  --gb-heading: #F1F6F4;
  --gb-ink: #DCE5E1;
  --gb-muted: #8E9C96;
  --gb-danger: #F97066;
  --gb-shadow: 0 12px 32px rgba(0, 0, 0, 0.48), 0 2px 8px rgba(0, 0, 0, 0.3);
}
@media (prefers-color-scheme: dark) {
  .gb-pop:not([data-theme="light"]) {
    --gb-accent: #3EC9A7;
    --gb-accent-dark: #2FB594;
    --gb-accent-ink: #071A15;
    --gb-accent-soft: #132C26;
    --gb-bg: #141B19;
    --gb-surface: #0E1412;
    --gb-border: #26332F;
    --gb-border-subtle: #1B2522;
    --gb-heading: #F1F6F4;
    --gb-ink: #DCE5E1;
    --gb-muted: #8E9C96;
    --gb-danger: #F97066;
    --gb-shadow: 0 12px 32px rgba(0, 0, 0, 0.48), 0 2px 8px rgba(0, 0, 0, 0.3);
  }
}
.gb-pop * { box-sizing: border-box; }
.gb-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px 8px;
  border-bottom: 1px solid var(--gb-border-subtle);
  background: var(--gb-bg);
  flex-shrink: 0;
}
.gb-head-left {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}
.gb-word {
  color: var(--gb-heading);
  font-family: Georgia, "Times New Roman", serif;
  font-size: 16px;
  font-weight: 700;
  word-break: break-word;
}
.gb-ipa {
  color: var(--gb-muted);
  font-size: 12px;
  font-weight: 400;
}
.gb-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--gb-accent);
  cursor: pointer;
  padding: 0;
  flex-shrink: 0;
  font-size: 15px;
  line-height: 1;
}
.gb-icon-btn:hover { background: var(--gb-accent-soft); }
.gb-close { color: var(--gb-muted); font-size: 18px; }
.gb-close:hover { color: var(--gb-heading); }
.gb-body {
  padding: 10px 12px;
  overflow-y: auto;
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.gb-saved-card {
  background: var(--gb-accent-soft);
  border: 1px solid var(--gb-border-subtle);
  border-left: 3px solid var(--gb-accent);
  border-radius: 6px;
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.gb-saved-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.gb-saved-link {
  color: var(--gb-accent-dark);
  font-size: 12px;
  font-weight: 700;
  text-decoration: none;
}
.gb-saved-link:hover { text-decoration: underline; }
.gb-saved-def {
  margin: 0;
  color: var(--gb-ink);
  font-size: 12.5px;
}
.gb-senses {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.gb-sense {
  font-size: 12.5px;
  color: var(--gb-ink);
}
.gb-pos {
  color: var(--gb-accent);
  font-weight: 700;
  margin-right: 5px;
  font-size: 11.5px;
}
.gb-syns {
  color: var(--gb-muted);
  font-size: 12px;
  border-top: 1px solid var(--gb-border-subtle);
  padding-top: 6px;
}
.gb-ai-box {
  background: var(--gb-surface);
  border-left: 2.5px solid var(--gb-accent);
  border-radius: 6px;
  padding: 7px 9px;
  font-size: 12.5px;
  color: var(--gb-ink);
  white-space: pre-line;
}
.gb-status {
  color: var(--gb-muted);
  font-size: 12px;
}
.gb-status.is-error { color: var(--gb-danger); }
.gb-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 8px 12px;
  border-top: 1px solid var(--gb-border-subtle);
  background: var(--gb-surface);
  flex-shrink: 0;
  flex-wrap: wrap;
}
.gb-foot-left {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.gb-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 26px;
  padding: 0 9px;
  border-radius: 6px;
  border: 1px solid var(--gb-border);
  background: var(--gb-bg);
  color: var(--gb-ink);
  font-family: inherit;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}
.gb-btn:hover:not(:disabled) {
  border-color: var(--gb-accent);
  color: var(--gb-accent);
}
.gb-btn:disabled { opacity: 0.55; cursor: not-allowed; }
.gb-btn-primary {
  background: var(--gb-accent);
  border-color: var(--gb-accent);
  color: var(--gb-accent-ink);
}
.gb-btn-primary:hover:not(:disabled) {
  background: var(--gb-accent-dark);
  border-color: var(--gb-accent-dark);
  color: var(--gb-accent-ink);
}
.gb-link-btn {
  background: none;
  border: 0;
  color: var(--gb-muted);
  font-family: inherit;
  font-size: 11.5px;
  font-weight: 400;
  cursor: pointer;
  padding: 2px 4px;
}
.gb-link-btn:hover { color: var(--gb-heading); text-decoration: underline; }
`;

  function stopPopoverAudio() {
    if (activeAudio) {
      activeAudio.onended = null;
      activeAudio.onerror = null;
      activeAudio.pause();
      activeAudio = null;
    }
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Ignore
      }
    }
  }

  function playPopoverAudio(word) {
    const clean = (word || "").trim().split(/\s*\/\s*/)[0].trim();
    if (!clean) return;
    stopPopoverAudio();

    function speakFallback() {
      if (!("speechSynthesis" in window)) return;
      try {
        const utter = new SpeechSynthesisUtterance(clean);
        utter.lang = "en-US";
        window.speechSynthesis.speak(utter);
      } catch {
        // Ignore
      }
    }

    if (/\s/.test(clean)) {
      speakFallback();
      return;
    }

    const slug = encodeURIComponent(clean.toLowerCase());
    const urls = [
      `https://ssl.gstatic.com/dictionary/static/sounds/oxford/${slug}--_us_1.mp3`,
      `https://ssl.gstatic.com/dictionary/static/sounds/oxford/x${slug}--_us_1.mp3`,
    ];

    function tryUrl(idx) {
      if (idx >= urls.length) {
        speakFallback();
        return;
      }
      const audio = new Audio();
      audio.referrerPolicy = "no-referrer";
      audio.src = urls[idx];
      activeAudio = audio;
      let failed = false;
      const onFail = () => {
        if (failed) return;
        failed = true;
        if (activeAudio === audio) activeAudio = null;
        tryUrl(idx + 1);
      };
      audio.onerror = onFail;
      audio.onended = () => {
        if (activeAudio === audio) activeAudio = null;
      };
      const p = audio.play();
      if (p && typeof p.catch === "function") {
        p.catch(() => onFail());
      }
    }
    tryUrl(0);
  }

  function isEventInsideAnyPopover(event) {
    const path = typeof event.composedPath === "function" ? event.composedPath() : [];
    for (const node of path) {
      if (node === popoverHost || (node && node.id === POPOVER_HOST_ID)) {
        return true;
      }
    }
    return false;
  }

  function closePopover() {
    lookupGeneration += 1;
    stopPopoverAudio();
    document.querySelectorAll("#" + POPOVER_HOST_ID).forEach((el) => el.remove());
    popoverHost = null;
    popoverCard = null;
  }

  function positionPopover(card, anchorRect) {
    const margin = 12;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const cardWidth = Math.min(340, vw - margin * 2);
    card.style.width = cardWidth + "px";

    let left = anchorRect.left;
    if (left + cardWidth > vw - margin) {
      left = vw - cardWidth - margin;
    }
    if (left < margin) left = margin;

    const measuredH = card.offsetHeight || 220;
    const spaceBelow = vh - anchorRect.bottom - margin;
    const spaceAbove = anchorRect.top - margin;
    let top;
    if (spaceBelow >= Math.min(measuredH, 240) || spaceBelow >= spaceAbove) {
      top = Math.min(anchorRect.bottom + 8, vh - Math.min(measuredH, vh - margin * 2) - margin);
    } else {
      top = Math.max(margin, anchorRect.top - measuredH - 8);
    }

    card.style.left = Math.round(left) + "px";
    card.style.top = Math.round(Math.max(margin, top)) + "px";
  }

  function isOwnGlossbookOrigin() {
    if (!popupConfig.serverUrl) return false;
    try {
      return new URL(popupConfig.serverUrl).origin === window.location.origin;
    } catch {
      return false;
    }
  }

  function isHostMuted() {
    const host = (window.location.hostname || "").toLowerCase();
    return popupConfig.mutedHosts.some((h) => h.toLowerCase() === host);
  }

  function isEditableOrIgnoredTarget(target, isDblClick) {
    if (!target || target.nodeType !== Node.ELEMENT_NODE) return false;
    if (target.isContentEditable) return true;
    if (target.closest && target.closest(EDITABLE_SELECTOR)) return true;
    if (isDblClick && target.closest && target.closest(INTERACTIVE_DBLCLICK_SELECTOR)) {
      return true;
    }
    return false;
  }

  function getCleanSelectionPayload() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
    const raw = sel.toString().replace(/\s+/g, " ").trim();
    if (!raw || raw.length < 2 || raw.length > 60) return null;
    if (!/[A-Za-z]/.test(raw)) return null;
    const wordCount = raw.split(/\s+/).length;
    if (wordCount > 5) return null;

    const range = sel.getRangeAt(0);
    const rect = range.getBoundingClientRect();
    if (!rect || (rect.width === 0 && rect.height === 0)) return null;

    const sentence = extractSentenceAroundMatch(range.commonAncestorContainer, raw);
    return { word: raw, sentence, rect };
  }

  function createSvgPlayIcon() {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("aria-hidden", "true");
    const circle = document.createElementNS(ns, "circle");
    circle.setAttribute("cx", "12");
    circle.setAttribute("cy", "12");
    circle.setAttribute("r", "10");
    circle.setAttribute("fill", "none");
    circle.setAttribute("stroke", "currentColor");
    circle.setAttribute("stroke-width", "1.8");
    const poly = document.createElementNS(ns, "polygon");
    poly.setAttribute("points", "10,8 16.5,12 10,16");
    poly.setAttribute("fill", "currentColor");
    svg.appendChild(circle);
    svg.appendChild(poly);
    return svg;
  }

  async function openLookupPopover(word, sentence, anchorRect) {
    if (teardownIfInvalidated()) return;
    closePopover();
    const gen = ++lookupGeneration;
    popoverOpenScrollY = window.scrollY;

    const host = document.createElement("div");
    host.id = POPOVER_HOST_ID;
    const shadow = host.attachShadow({ mode: "open" });

    const styleEl = document.createElement("style");
    styleEl.textContent = POPOVER_CSS;
    shadow.appendChild(styleEl);

    const card = document.createElement("div");
    card.className = "gb-pop";
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-label", word);
    if (popupConfig.themePref === "light" || popupConfig.themePref === "dark") {
      card.setAttribute("data-theme", popupConfig.themePref);
    }

    // Prevent clicks/releases inside the popover from re-triggering document listeners
    ["mousedown", "mouseup", "dblclick"].forEach((evtName) => {
      card.addEventListener(evtName, (ev) => ev.stopPropagation());
    });

    const head = document.createElement("div");
    head.className = "gb-head";
    const headLeft = document.createElement("div");
    headLeft.className = "gb-head-left";

    const wordEl = document.createElement("span");
    wordEl.className = "gb-word";
    wordEl.textContent = word;
    headLeft.appendChild(wordEl);

    const ipaEl = document.createElement("span");
    ipaEl.className = "gb-ipa";
    headLeft.appendChild(ipaEl);

    const audioBtn = document.createElement("button");
    audioBtn.type = "button";
    audioBtn.className = "gb-icon-btn";
    audioBtn.title = t("play_audio");
    audioBtn.setAttribute("aria-label", t("play_audio"));
    audioBtn.appendChild(createSvgPlayIcon());
    audioBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      playPopoverAudio(word);
    });
    headLeft.appendChild(audioBtn);

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "gb-icon-btn gb-close";
    closeBtn.textContent = "×";
    closeBtn.title = t("close");
    closeBtn.setAttribute("aria-label", t("close"));
    closeBtn.addEventListener("click", closePopover);

    head.appendChild(headLeft);
    head.appendChild(closeBtn);

    const body = document.createElement("div");
    body.className = "gb-body";
    const loadingEl = document.createElement("div");
    loadingEl.className = "gb-status";
    loadingEl.textContent = t("looking_up");
    body.appendChild(loadingEl);

    const foot = document.createElement("div");
    foot.className = "gb-foot";
    const footLeft = document.createElement("div");
    footLeft.className = "gb-foot-left";

    let aiDefText = "";

    const jotBtn = document.createElement("button");
    jotBtn.type = "button";
    jotBtn.className = "gb-btn gb-btn-primary";
    jotBtn.textContent = t("jot");

    const jotAddBtn = document.createElement("button");
    jotAddBtn.type = "button";
    jotAddBtn.className = "gb-btn";
    jotAddBtn.textContent = t("jot_and_add");

    async function handleJot(promoteNow, btn) {
      if (teardownIfInvalidated()) return;
      btn.disabled = true;
      const orig = btn.textContent;
      btn.textContent = t("jotting");
      try {
        const resp = await chrome.runtime.sendMessage({
          type: promoteNow ? "popupJotAndAdd" : "popupJot",
          word,
          context: sentence,
          definitionText: aiDefText,
        });
        if (gen !== lookupGeneration) return;
        if (resp && resp.ok) {
          btn.textContent = promoteNow ? t("added") : t("jotted");
        } else {
          btn.disabled = false;
          btn.textContent = orig;
        }
      } catch {
        btn.disabled = false;
        btn.textContent = orig;
      }
    }

    jotBtn.addEventListener("click", () => handleJot(false, jotBtn));
    jotAddBtn.addEventListener("click", () => handleJot(true, jotAddBtn));
    footLeft.appendChild(jotBtn);
    footLeft.appendChild(jotAddBtn);

    const hostName = (window.location.hostname || "").toLowerCase();
    const muteBtn = document.createElement("button");
    muteBtn.type = "button";
    muteBtn.className = "gb-link-btn";
    muteBtn.textContent = t("mute_site", { host: hostName });
    muteBtn.addEventListener("click", async () => {
      if (!teardownIfInvalidated()) {
        try {
          await chrome.runtime.sendMessage({ type: "muteHost", host: hostName, muted: true });
          await refreshPopupConfig();
        } catch {
          // Ignore
        }
      }
      closePopover();
    });

    foot.appendChild(footLeft);
    foot.appendChild(muteBtn);

    card.appendChild(head);
    card.appendChild(body);
    card.appendChild(foot);
    shadow.appendChild(card);

    document.documentElement.appendChild(host);
    popoverHost = host;
    popoverCard = card;
    positionPopover(card, anchorRect);

    try {
      const resp = await chrome.runtime.sendMessage({ type: "popupLookup", word });
      if (gen !== lookupGeneration || !popoverCard) return;
      if (!resp || !resp.ok || !resp.data) {
        body.replaceChildren();
        const err = document.createElement("div");
        err.className = "gb-status is-error";
        err.textContent = t("lookup_failed", { err: (resp && resp.error) || "Unknown" });
        body.appendChild(err);
        positionPopover(card, anchorRect);
        return;
      }

      const data = resp.data;
      const serverUrl = resp.serverUrl || popupConfig.serverUrl;
      if (data.ipa) {
        ipaEl.textContent = "/" + data.ipa + "/";
      }

      body.replaceChildren();

      // 1. Saved Glossbook entry card (if already in user's dictionary)
      const existing = Array.isArray(data.existing_entries) ? data.existing_entries : [];
      if (existing.length > 0) {
        const entry = existing[0];
        const savedCard = document.createElement("div");
        savedCard.className = "gb-saved-card";

        const savedTop = document.createElement("div");
        savedTop.className = "gb-saved-top";
        const link = document.createElement("a");
        link.className = "gb-saved-link";
        link.href = `${serverUrl}/entry/${encodeURIComponent(entry.id)}`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = t("in_glossbook");
        savedTop.appendChild(link);

        if (sentence) {
          const addUsageBtn = document.createElement("button");
          addUsageBtn.type = "button";
          addUsageBtn.className = "gb-btn";
          addUsageBtn.textContent = t("add_usage");
          addUsageBtn.addEventListener("click", async () => {
            if (teardownIfInvalidated()) return;
            addUsageBtn.disabled = true;
            addUsageBtn.textContent = t("adding_usage");
            try {
              const uResp = await chrome.runtime.sendMessage({
                type: "popupAppendUsage",
                entryId: entry.id,
                sentence,
              });
              if (gen !== lookupGeneration) return;
              if (uResp && uResp.ok) {
                addUsageBtn.textContent =
                  uResp.data && uResp.data.status === "already_present"
                    ? t("usage_exists")
                    : t("usage_added");
              } else {
                addUsageBtn.disabled = false;
                addUsageBtn.textContent = t("add_usage");
              }
            } catch {
              addUsageBtn.disabled = false;
              addUsageBtn.textContent = t("add_usage");
            }
          });
          savedTop.appendChild(addUsageBtn);
        }

        savedCard.appendChild(savedTop);
        if (entry.definition_preview) {
          const defP = document.createElement("p");
          defP.className = "gb-saved-def";
          defP.textContent = entry.definition_preview;
          savedCard.appendChild(defP);
        }
        body.appendChild(savedCard);
      }

      // 2. MW Collegiate Dictionary senses (primary)
      const dictSenses = Array.isArray(data.dictionary_senses)
        ? data.dictionary_senses.slice(0, 4)
        : [];
      const thesSenses = Array.isArray(data.senses) ? data.senses : [];

      if (dictSenses.length > 0) {
        const list = document.createElement("div");
        list.className = "gb-senses";
        for (const sense of dictSenses) {
          const row = document.createElement("div");
          row.className = "gb-sense";
          if (sense.part_of_speech) {
            const pos = document.createElement("span");
            pos.className = "gb-pos";
            pos.textContent = sense.part_of_speech;
            row.appendChild(pos);
          }
          const meaning = document.createElement("span");
          meaning.textContent = sense.meaning || "";
          row.appendChild(meaning);
          list.appendChild(row);
        }
        body.appendChild(list);
      } else if (thesSenses.length > 0) {
        const list = document.createElement("div");
        list.className = "gb-senses";
        for (const sense of thesSenses.slice(0, 3)) {
          const row = document.createElement("div");
          row.className = "gb-sense";
          if (sense.part_of_speech) {
            const pos = document.createElement("span");
            pos.className = "gb-pos";
            pos.textContent = sense.part_of_speech;
            row.appendChild(pos);
          }
          const meaning = document.createElement("span");
          meaning.textContent = sense.meaning || "";
          row.appendChild(meaning);
          list.appendChild(row);
        }
        body.appendChild(list);
      } else if (!existing.length) {
        const empty = document.createElement("div");
        empty.className = "gb-status";
        empty.textContent = data.dictionary_error || t("no_definitions");
        body.appendChild(empty);
      }

      // 3. Compact synonyms from MW Thesaurus
      const syns = [];
      const synSeen = new Set();
      for (const s of thesSenses) {
        for (const syn of s.synonyms || []) {
          const key = String(syn).toLowerCase();
          if (key && !synSeen.has(key)) {
            synSeen.add(key);
            syns.push(syn);
            if (syns.length >= 6) break;
          }
        }
        if (syns.length >= 6) break;
      }
      if (syns.length > 0) {
        const synEl = document.createElement("div");
        synEl.className = "gb-syns";
        synEl.textContent = t("synonyms_prefix") + syns.join(", ");
        body.appendChild(synEl);
      }

      // 4. Optional 1-click AI Explain button
      if (data.ai_enabled) {
        const aiBtn = document.createElement("button");
        aiBtn.type = "button";
        aiBtn.className = "gb-btn";
        aiBtn.textContent = t("ai_explain");
        aiBtn.addEventListener("click", async () => {
          if (teardownIfInvalidated()) return;
          aiBtn.disabled = true;
          aiBtn.textContent = t("ai_explaining");
          try {
            const aiResp = await chrome.runtime.sendMessage({
              type: "popupAiExplain",
              word,
              context: sentence,
              lang: resolveLang(popupConfig.langPref),
            });
            if (gen !== lookupGeneration || !popoverCard) return;
            if (aiResp && aiResp.ok && aiResp.data) {
              const parts = [];
              if (aiResp.data.definition_md) parts.push(aiResp.data.definition_md.trim());
              if (aiResp.data.nuance_note) parts.push(aiResp.data.nuance_note.trim());
              aiDefText = parts.join("\n");
              const aiBox = document.createElement("div");
              aiBox.className = "gb-ai-box";
              aiBox.textContent = aiDefText || t("no_definitions");
              aiBtn.remove();
              body.appendChild(aiBox);
              positionPopover(card, anchorRect);
            } else {
              aiBtn.disabled = false;
              aiBtn.textContent = t("ai_explain");
              const errEl = document.createElement("div");
              errEl.className = "gb-status is-error";
              errEl.textContent = t("ai_failed", {
                err: (aiResp && aiResp.error) || "Error",
              });
              body.appendChild(errEl);
            }
          } catch {
            aiBtn.disabled = false;
            aiBtn.textContent = t("ai_explain");
          }
        });
        footLeft.appendChild(aiBtn);
      }

      positionPopover(card, anchorRect);
    } catch (err) {
      if (teardownIfInvalidated()) return;
      if (gen !== lookupGeneration || !popoverCard) return;
      body.replaceChildren();
      const errEl = document.createElement("div");
      errEl.className = "gb-status is-error";
      errEl.textContent = t("lookup_failed", { err: err.message || String(err) });
      body.appendChild(errEl);
    }
  }

  function shouldTriggerPopover(event, isDblClick) {
    if (teardownIfInvalidated()) return false;
    if (!configLoaded || !popupConfig.configured) return false;
    if (popupConfig.popoverTrigger === "off") return false;
    if (popupConfig.popoverTrigger === "alt_dblclick" && !event.altKey) return false;
    if (isOwnGlossbookOrigin() || isHostMuted()) return false;
    if (isEventInsideAnyPopover(event)) return false;
    if (isEditableOrIgnoredTarget(event.target, isDblClick)) return false;
    return true;
  }

  document.addEventListener(
    "dblclick",
    (event) => {
      if (mouseupTimer) {
        clearTimeout(mouseupTimer);
        mouseupTimer = null;
      }
      if (!shouldTriggerPopover(event, true)) return;
      const payload = getCleanSelectionPayload();
      if (!payload) return;
      openLookupPopover(payload.word, payload.sentence, payload.rect);
    },
    { signal }
  );

  document.addEventListener(
    "mouseup",
    (event) => {
      if (event.button !== 0 || event.detail >= 2) return;
      if (isEventInsideAnyPopover(event)) return;
      if (!shouldTriggerPopover(event, false)) return;
      if (mouseupTimer) clearTimeout(mouseupTimer);
      mouseupTimer = setTimeout(() => {
        mouseupTimer = null;
        if (teardownIfInvalidated()) return;
        const payload = getCleanSelectionPayload();
        if (!payload) return;
        openLookupPopover(payload.word, payload.sentence, payload.rect);
      }, 220);
    },
    { signal }
  );

  document.addEventListener(
    "mousedown",
    (event) => {
      if (!popoverHost) return;
      if (isEventInsideAnyPopover(event)) return;
      closePopover();
    },
    { signal }
  );

  document.addEventListener(
    "keydown",
    (event) => {
      if (event.key === "Escape" && popoverHost) {
        closePopover();
      }
    },
    { signal }
  );

  window.addEventListener(
    "scroll",
    () => {
      if (popoverHost && Math.abs(window.scrollY - popoverOpenScrollY) > 90) {
        closePopover();
      }
    },
    { passive: true, signal }
  );

  // 1-click Extension Connect bridge on Glossbook /account page
  if (
    (window.location.protocol === "http:" || window.location.protocol === "https:") &&
    window.location.pathname === "/account" &&
    document.querySelector("[data-glossbook-ext-connect]")
  ) {
    try {
      const version =
        chrome.runtime && typeof chrome.runtime.getManifest === "function"
          ? chrome.runtime.getManifest().version || "1.3.2"
          : "1.3.2";
      document.documentElement.dataset.glossbookExtensionVersion = version;
      window.dispatchEvent(new CustomEvent("glossbook:extension-ready", { detail: { version } }));
    } catch (_) {}

    window.addEventListener(
      "message",
      (event) => {
        if (teardownIfInvalidated()) return;
        if (event.source !== window || event.origin !== window.location.origin) return;
        const msg = event.data;
        if (!msg || typeof msg !== "object" || !msg.requestId) return;

        if (msg.type === "glossbook:get-connect-status") {
          try {
            chrome.runtime.sendMessage({ type: "getConnectStatus" }, (resp) => {
              if (chrome.runtime.lastError) {
                window.postMessage(
                  {
                    type: "glossbook:get-connect-status-result",
                    requestId: msg.requestId,
                    ok: false,
                    error: "runtime_error",
                  },
                  window.location.origin
                );
                return;
              }
              window.postMessage(
                Object.assign(
                  { type: "glossbook:get-connect-status-result", requestId: msg.requestId },
                  resp || { ok: false, error: "no_response" }
                ),
                window.location.origin
              );
            });
          } catch (_) {
            teardownIfInvalidated();
          }
          return;
        }

        if (msg.type === "glossbook:connect-extension") {
          if (!navigator.userActivation || !navigator.userActivation.isActive) {
            window.postMessage(
              {
                type: "glossbook:connect-extension-result",
                requestId: msg.requestId,
                ok: false,
                error: "user_activation_required",
              },
              window.location.origin
            );
            return;
          }
          try {
            chrome.runtime.sendMessage(
              { type: "connectExtension", apiToken: String(msg.apiToken || "") },
              (resp) => {
                if (chrome.runtime.lastError) {
                  window.postMessage(
                    {
                      type: "glossbook:connect-extension-result",
                      requestId: msg.requestId,
                      ok: false,
                      error: "runtime_error",
                    },
                    window.location.origin
                  );
                  return;
                }
                window.postMessage(
                  Object.assign(
                    { type: "glossbook:connect-extension-result", requestId: msg.requestId },
                    resp || { ok: false, error: "no_response" }
                  ),
                  window.location.origin
                );
              }
            );
          } catch (_) {
            teardownIfInvalidated();
          }
        }
      },
      { signal }
    );
  }
})();
