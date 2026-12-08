const DUE_BADGE_ALARM = "glossbook-due-badge";
const DUE_BADGE_PERIOD_MINUTES = 15;
const DUE_BADGE_BG = "#0F6B56";

function getLocalTimeZone() {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return tz && tz.length <= 64 ? tz : "";
  } catch {
    return "";
  }
}

async function applyDueBadge(dueCount) {
  const n = Number(dueCount) || 0;
  const text = n > 99 ? "99+" : n > 0 ? String(n) : "";
  try {
    await chrome.action.setBadgeText({ text });
    if (text) {
      await chrome.action.setBadgeBackgroundColor({ color: DUE_BADGE_BG });
      if (typeof chrome.action.setBadgeTextColor === "function") {
        await chrome.action.setBadgeTextColor({ color: "#FFFFFF" });
      }
    }
  } catch (err) {
    console.warn("setBadgeText failed:", err);
  }
}

async function ensureBadgeAlarm() {
  if (!chrome.alarms) return;
  try {
    const existing = await chrome.alarms.get(DUE_BADGE_ALARM);
    if (!existing) {
      chrome.alarms.create(DUE_BADGE_ALARM, {
        periodInMinutes: DUE_BADGE_PERIOD_MINUTES,
      });
    }
  } catch (err) {
    console.warn("ensureBadgeAlarm failed:", err);
  }
}

async function refreshDueBadge() {
  try {
    const stored = await chrome.storage.local.get(["serverUrl", "apiToken"]);
    const serverUrl = (stored.serverUrl || "").trim().replace(/\/+$/, "");
    const apiToken = (stored.apiToken || "").trim();
    if (!serverUrl || !apiToken) {
      await applyDueBadge(0);
      return;
    }
    const tz = getLocalTimeZone();
    const qs = tz ? "?tz=" + encodeURIComponent(tz) : "";
    const signal =
      typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
        ? AbortSignal.timeout(8000)
        : undefined;
    const resp = await fetch(`${serverUrl}/api/v1/summary${qs}`, {
      method: "GET",
      headers: {
        Authorization: `Bearer ${apiToken}`,
        Accept: "application/json",
      },
      cache: "no-store",
      signal,
    });
    if (resp.status === 401 || resp.status === 403) {
      await applyDueBadge(0);
      return;
    }
    if (!resp.ok) return;
    const data = await resp.json().catch(() => null);
    if (data && typeof data.due_count === "number") {
      await applyDueBadge(data.due_count);
    }
  } catch {
    // Keep last known badge on transient network/offline errors.
  }
}

const openPanelTabs = new Set();

function configureTabOnlySidePanel() {
  chrome.sidePanel
    .setPanelBehavior({ openPanelOnActionClick: false })
    .catch((err) => console.error("setPanelBehavior failed:", err));
  chrome.sidePanel
    .setOptions({ enabled: false })
    .catch((err) => console.error("sidePanel.setOptions(global) failed:", err));
}

function openSidePanelForTab(tab) {
  if (!tab || typeof tab.id !== "number") return;
  // Call setOptions and open synchronously in the user-gesture turn so Chrome
  // preserves the user-gesture token for sidePanel.open({ tabId }).
  chrome.sidePanel
    .setOptions({ tabId: tab.id, path: "sidepanel.html", enabled: true })
    .catch((err) => console.error("sidePanel.setOptions failed:", err));
  chrome.sidePanel
    .open({ tabId: tab.id })
    .catch((err) => console.error("sidePanel.open failed:", err));
}

configureTabOnlySidePanel();

chrome.runtime.onConnect.addListener((port) => {
  if (!port || port.name !== "glossbook-sidepanel") return;
  let boundTabId = null;
  port.onMessage.addListener((msg) => {
    if (msg && msg.type === "sidepanelTab" && typeof msg.tabId === "number") {
      if (boundTabId !== null && boundTabId !== msg.tabId) {
        openPanelTabs.delete(boundTabId);
      }
      boundTabId = msg.tabId;
      openPanelTabs.add(boundTabId);
    }
  });
  port.onDisconnect.addListener(() => {
    if (boundTabId !== null) {
      openPanelTabs.delete(boundTabId);
      boundTabId = null;
    }
  });
});

chrome.action.onClicked.addListener((tab) => {
  if (!tab || typeof tab.id !== "number") return;
  if (openPanelTabs.has(tab.id)) {
    openPanelTabs.delete(tab.id);
    chrome.sidePanel
      .setOptions({ tabId: tab.id, enabled: false })
      .catch((err) => console.error("sidePanel close failed:", err));
    return;
  }
  openSidePanelForTab(tab);
});

chrome.runtime.onInstalled.addListener(() => {
  configureTabOnlySidePanel();
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: "jot-to-dictionary",
      title: "Jot to Glossbook",
      contexts: ["selection", "page"],
    });
  });
  ensureBadgeAlarm();
  refreshDueBadge();
});

chrome.runtime.onStartup.addListener(() => {
  configureTabOnlySidePanel();
  ensureBadgeAlarm();
  refreshDueBadge();
});

if (chrome.alarms) {
  chrome.alarms.onAlarm.addListener((alarm) => {
    if (alarm && alarm.name === DUE_BADGE_ALARM) {
      refreshDueBadge();
    }
  });
}

chrome.storage.onChanged.addListener((changes, areaName) => {
  if (areaName !== "local") return;
  if (changes.serverUrl || changes.apiToken) {
    refreshDueBadge();
  }
});

async function getStoredAuth() {
  const stored = await chrome.storage.local.get([
    "serverUrl",
    "apiToken",
    "popoverTrigger",
    "mutedHosts",
    "themePref",
    "langPref",
  ]);
  const serverUrl = (stored.serverUrl || "").trim().replace(/\/+$/, "");
  const apiToken = (stored.apiToken || "").trim();
  const popoverTrigger =
    stored.popoverTrigger === "alt_dblclick" || stored.popoverTrigger === "off"
      ? stored.popoverTrigger
      : "dblclick_select";
  const mutedHosts = Array.isArray(stored.mutedHosts)
    ? stored.mutedHosts.filter((h) => typeof h === "string" && h.trim())
    : [];
  const themePref =
    stored.themePref === "light" || stored.themePref === "dark"
      ? stored.themePref
      : "auto";
  const langPref =
    stored.langPref === "en" || stored.langPref === "zh-CN"
      ? stored.langPref
      : "auto";
  return { serverUrl, apiToken, popoverTrigger, mutedHosts, themePref, langPref };
}

async function authedApiFetch(path, options = {}) {
  const { serverUrl, apiToken } = await getStoredAuth();
  if (!serverUrl || !apiToken) {
    throw new Error("Glossbook extension is not configured.");
  }
  const headers = Object.assign(
    {
      Accept: "application/json",
      Authorization: `Bearer ${apiToken}`,
    },
    options.headers || {}
  );
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const signal =
    options.signal ||
    (typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
      ? AbortSignal.timeout(15000)
      : undefined);
  const resp = await fetch(`${serverUrl}${path}`, Object.assign({ cache: "no-store" }, options, { headers, signal }));
  let data = null;
  try {
    data = await resp.json();
  } catch {
    data = null;
  }
  if (!resp.ok) {
    const detail = (data && data.detail) || `HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return { data, serverUrl };
}

function notifyDataChanged(kind, url = "") {
  try {
    chrome.runtime.sendMessage(
      { type: "glossbookDataChanged", kind, url },
      () => {
        void chrome.runtime.lastError;
      }
    );
  } catch {
    // Side panel may not be open
  }
}

async function extractPageCapture(hintWord = "") {
  const host = window.location.hostname.toLowerCase();
  const isYouTube =
    host === "youtu.be" ||
    host === "youtube.com" ||
    host.endsWith(".youtube.com");

  function parseTimestampText(raw) {
    const clean = (raw || "").trim();
    const match = clean.match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?$/);
    if (!match) return null;
    if (match[3] !== undefined) {
      return Number(match[1]) * 3600 + Number(match[2]) * 60 + Number(match[3]);
    }
    return Number(match[1]) * 60 + Number(match[2]);
  }

  function extractSentenceFromSegments(segments, targetSec, targetWord) {
    if (!segments.length) return "";
    const winStart = Math.max(0, targetSec - 28);
    const winEnd = targetSec + 12;
    const inWindow = segments.filter(
      (s) => s.start >= winStart && s.start <= winEnd && s.text
    );
    if (!inWindow.length) return "";

    let fullText = "";
    const chunks = [];
    for (const seg of inWindow) {
      const cleaned = seg.text.replace(/\s+/g, " ").trim();
      if (!cleaned) continue;
      if (fullText) fullText += " ";
      const charStart = fullText.length;
      fullText += cleaned;
      chunks.push({
        start: seg.start,
        charStart,
        charEnd: fullText.length,
      });
    }
    if (!fullText) return "";

    // Account for ~1s human pause reaction delay when locating the active line
    const anchorSec = Math.max(0, targetSec - 1);
    let anchorChunk = chunks[0];
    for (const chunk of chunks) {
      if (chunk.start <= anchorSec) {
        anchorChunk = chunk;
      } else {
        break;
      }
    }
    const anchorChar = Math.floor((anchorChunk.charStart + anchorChunk.charEnd) / 2);

    // Split into sentence spans on . ! ? boundaries
    const sentenceSpans = [];
    const regex = /[^.!?]+(?:[.!?]+["'”’)\]]*|$)/g;
    let m;
    while ((m = regex.exec(fullText)) !== null) {
      const rawSpan = m[0];
      const leadTrim = rawSpan.length - rawSpan.trimStart().length;
      const text = rawSpan.trim();
      if (!text) continue;
      sentenceSpans.push({
        start: m.index + leadTrim,
        end: m.index + leadTrim + text.length,
        text,
      });
    }

    // Unpunctuated auto-captions fallback: take a focused ~18s window around targetSec
    const hasPunctuation = sentenceSpans.length > 1 || /[.!?]["'”’)\]]*$/.test(fullText);
    if (!hasPunctuation && fullText.length > 260) {
      const tight = inWindow
        .filter((s) => s.start >= Math.max(0, targetSec - 12) && s.start <= targetSec + 5)
        .map((s) => s.text.replace(/\s+/g, " ").trim())
        .filter(Boolean)
        .join(" ");
      return tight || fullText;
    }

    const needle = (targetWord || "").trim();
    if (needle) {
      const escaped = needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const wordRe = new RegExp(`(?<!\\w)${escaped}(?!\\w)`, "i");
      const matching = sentenceSpans.filter((sp) => wordRe.test(sp.text));
      if (matching.length) {
        matching.sort((a, b) => {
          const distA = Math.abs((a.start + a.end) / 2 - anchorChar);
          const distB = Math.abs((b.start + b.end) / 2 - anchorChar);
          return distA - distB;
        });
        return matching[0].text;
      }
    }

    const containing = sentenceSpans.find(
      (sp) => anchorChar >= sp.start && anchorChar <= sp.end
    );
    if (containing) return containing.text;

    sentenceSpans.sort((a, b) => {
      const distA = Math.abs((a.start + a.end) / 2 - anchorChar);
      const distB = Math.abs((b.start + b.end) / 2 - anchorChar);
      return distA - distB;
    });
    return sentenceSpans[0] ? sentenceSpans[0].text : fullText;
  }

  function readTranscriptPanelSegments() {
    const nodes = document.querySelectorAll(
      "ytd-transcript-segment-renderer, transcript-segment-view-model"
    );
    if (!nodes.length) return [];
    const segments = [];
    for (const node of nodes) {
      const tsEl = node.querySelector(
        ".segment-timestamp, .ytwTranscriptSegmentViewModelTimestamp, [class*='Timestamp'], [class*='timestamp']"
      );
      const rawTs = tsEl ? tsEl.textContent : "";
      const start = parseTimestampText(rawTs);
      if (start === null) continue;

      const textEl = node.querySelector(
        "yt-formatted-string.segment-text, .segment-text, [class*='SegmentText'], span.yt-core-attributed-string"
      );
      let text = textEl ? textEl.textContent : "";
      if (!text) {
        const clone = node.cloneNode(true);
        clone
          .querySelectorAll(
            ".segment-timestamp, .ytwTranscriptSegmentViewModelTimestamp, [class*='Timestamp'], [class*='timestamp']"
          )
          .forEach((el) => el.remove());
        text = clone.textContent || "";
      }
      text = text.replace(/\s+/g, " ").trim();
      if (text) {
        segments.push({ start, text });
      }
    }
    return segments;
  }

  function getCurrentYouTubeVideoId() {
    const params = new URLSearchParams(window.location.search);
    const vParam = params.get("v");
    if (vParam) return vParam;
    const parts = window.location.pathname.split("/").filter(Boolean);
    if (parts.length >= 2 && ["shorts", "live", "embed"].includes(parts[0])) {
      return parts[1];
    }
    return "";
  }

  async function fetchTimedTextSegments() {
    const videoId = getCurrentYouTubeVideoId();
    if (!videoId) return [];
    const resources = performance.getEntriesByType("resource") || [];
    const timedTextEntries = resources.filter(
      (entry) =>
        typeof entry.name === "string" &&
        entry.name.includes("/api/timedtext") &&
        entry.name.includes("v=" + videoId)
    );
    if (!timedTextEntries.length) return [];

    const latestUrl = timedTextEntries[timedTextEntries.length - 1].name;
    try {
      const url = new URL(latestUrl);
      url.searchParams.set("fmt", "json3");
      const resp = await fetch(url.toString(), { credentials: "include" });
      if (!resp.ok) return [];
      const data = await resp.json();
      const events = Array.isArray(data && data.events) ? data.events : [];
      const segments = [];
      for (const ev of events) {
        if (!Array.isArray(ev.segs) || typeof ev.tStartMs !== "number") continue;
        const text = ev.segs
          .map((s) => (typeof s.utf8 === "string" ? s.utf8 : ""))
          .join("")
          .replace(/\s+/g, " ")
          .trim();
        if (text) {
          segments.push({ start: ev.tStartMs / 1000, text });
        }
      }
      return segments;
    } catch {
      return [];
    }
  }

  let word = "";
  let context = "";
  let timestampSeconds = null;
  let source = "";

  const selection = window.getSelection();
  const selectedText = selection ? selection.toString().trim() : "";
  let selectedTranscriptTs = null;

  if (selectedText) {
    if (selection.rangeCount > 0) {
      let selNode = selection.getRangeAt(0).commonAncestorContainer;
      if (selNode.nodeType === Node.TEXT_NODE) selNode = selNode.parentElement;
      const transcriptSeg =
        isYouTube && selNode && selNode.closest
          ? selNode.closest(
              "ytd-transcript-segment-renderer, transcript-segment-view-model"
            )
          : null;
      if (transcriptSeg) {
        const tsEl = transcriptSeg.querySelector(
          ".segment-timestamp, .ytwTranscriptSegmentViewModelTimestamp, [class*='Timestamp'], [class*='timestamp']"
        );
        selectedTranscriptTs = parseTimestampText(tsEl ? tsEl.textContent : "");
      }
    }

    if (selectedText.split(/\s+/).length <= 6) {
      word = selectedText;
      if (!isYouTube && selection.rangeCount > 0) {
        let node = selection.getRangeAt(0).commonAncestorContainer;
        if (node.nodeType === Node.TEXT_NODE) {
          node = node.parentElement;
        }
        const block =
          node && node.closest
            ? node.closest("p, li, blockquote, dd, td, article, section, div")
            : null;
        const blockText = (block ? block.innerText : "")
          .replace(/\s+/g, " ")
          .trim();
        if (blockText && blockText.length > selectedText.length) {
          const sentences = blockText.match(/[^.!?]+(?:[.!?]+|$)/g) || [
            blockText,
          ];
          const lowerSel = selectedText.toLowerCase();
          const matched = sentences.find((s) =>
            s.toLowerCase().includes(lowerSel)
          );
          context = (matched || blockText).trim();
          if (context.length > 400) {
            context = context.slice(0, 400).trim();
          }
          source = "selection";
        }
      }
    } else {
      context = selectedText.replace(/\s+/g, " ").trim();
      source = "selection";
    }
  }

  if (isYouTube) {
    const video =
      document.querySelector("#movie_player video.html5-main-video") ||
      document.querySelector("video");
    if (selectedTranscriptTs !== null) {
      timestampSeconds = selectedTranscriptTs;
    } else if (video && Number.isFinite(video.currentTime)) {
      timestampSeconds = Math.max(0, Math.floor(video.currentTime));
    }

    if (!context && timestampSeconds !== null) {
      const targetWord = word || hintWord;

      // Tier 1: Open YouTube Transcript panel DOM (instant, already punctuated)
      const panelSegments = readTranscriptPanelSegments();
      if (panelSegments.length) {
        context = extractSentenceFromSegments(
          panelSegments,
          timestampSeconds,
          targetWord
        );
        if (context) source = "transcript";
      }

      // Tier 2: Active player's /api/timedtext track (works even if Transcript panel is closed)
      if (!context) {
        const timedSegments = await fetchTimedTextSegments();
        if (timedSegments.length) {
          context = extractSentenceFromSegments(
            timedSegments,
            timestampSeconds,
            targetWord
          );
          if (context) source = "captions";
        }
      }

      // Tier 3: On-screen rolling caption overlay fallback
      if (!context) {
        const segments = Array.from(
          document.querySelectorAll(".ytp-caption-segment")
        )
          .map((el) => (el.textContent || "").trim())
          .filter(Boolean);
        if (segments.length) {
          context = segments.join(" ").replace(/\s+/g, " ").trim();
          source = "overlay";
        }
      }
    }
  }

  return {
    url: window.location.href,
    title: document.title || "",
    word,
    context,
    timestampSeconds,
    source,
  };
}

function seekYouTubeVideo(targetSeconds) {
  const video =
    document.querySelector("#movie_player video.html5-main-video") ||
    document.querySelector("video");
  if (!video) return false;
  video.currentTime = Math.max(0, Number(targetSeconds) - 2);
  video.play().catch(() => {});
  return true;
}

async function captureTabAndStore(tab, fallbackSelection = "") {
  if (!tab || !tab.id || !tab.url || !/^https?:\/\//i.test(tab.url)) {
    return;
  }
  let captured = {
    url: tab.url,
    title: tab.title || "",
    word: fallbackSelection.trim(),
    context: "",
    timestampSeconds: null,
    source: "",
  };
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: extractPageCapture,
      args: [fallbackSelection.trim()],
    });
    if (results && results[0] && results[0].result) {
      captured = results[0].result;
      if (!captured.word && fallbackSelection.trim()) {
        captured.word = fallbackSelection.trim();
      }
    }
  } catch (err) {
    console.warn("Could not read page capture:", err);
  }
  try {
    await chrome.storage.session.set({
      pendingCapture: Object.assign({}, captured, {
        windowId: tab.windowId,
        capturedAt: Date.now(),
      }),
    });
  } catch (err) {
    console.warn("Could not store pending capture:", err);
  }
}

async function resolveTargetTab(message) {
  if (typeof message.tabId === "number") {
    try {
      const tab = await chrome.tabs.get(message.tabId);
      if (tab && tab.id) return tab;
    } catch {
      // Fall through to window-scoped active tab query if tabId is stale.
    }
  }
  const query =
    typeof message.windowId === "number"
      ? { active: true, windowId: message.windowId }
      : { active: true, currentWindow: true };
  const [tab] = await chrome.tabs.query(query);
  return tab || null;
}

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId !== "jot-to-dictionary" || !tab) return;
  // Open side panel synchronously first to keep Chrome's user-gesture token.
  openSidePanelForTab(tab);
  captureTabAndStore(tab, info.selectionText || "");
});

chrome.commands.onCommand.addListener((command, tab) => {
  if (command !== "quick-jot" || !tab) return;
  openSidePanelForTab(tab);
  captureTabAndStore(tab);
});

function parseAccountTabOrigin(sender) {
  if (!sender || !sender.tab || !sender.tab.active || sender.frameId !== 0) {
    return null;
  }
  const rawUrl = sender.tab.url || "";
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    if (parsed.pathname !== "/account") return null;
    return parsed.origin;
  } catch {
    return null;
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== "object") return false;
  if (sender && sender.id && sender.id !== chrome.runtime.id) return false;

  if (message.type === "getConnectStatus") {
    (async () => {
      try {
        const origin = parseAccountTabOrigin(sender);
        if (!origin) {
          sendResponse({ ok: false, error: "invalid_sender" });
          return;
        }
        const cfg = await getStoredAuth();
        const hasExisting = Boolean(cfg.serverUrl && cfg.apiToken);
        let existingOrigin = "";
        if (hasExisting) {
          try {
            existingOrigin = new URL(cfg.serverUrl).origin;
          } catch {
            existingOrigin = "";
          }
        }
        sendResponse({
          ok: true,
          alreadyConnectedOtherServer: Boolean(
            hasExisting && existingOrigin && existingOrigin !== origin
          ),
          connectedToThisOrigin: Boolean(hasExisting && existingOrigin === origin),
        });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    })();
    return true;
  }

  if (message.type === "connectExtension") {
    (async () => {
      try {
        const origin = parseAccountTabOrigin(sender);
        if (!origin) {
          sendResponse({ ok: false, error: "invalid_sender" });
          return;
        }
        const apiToken = String(message.apiToken || "").trim();
        if (!apiToken) {
          sendResponse({ ok: false, error: "missing_token" });
          return;
        }
        const cfg = await getStoredAuth();
        if (cfg.serverUrl && cfg.apiToken) {
          let existingOrigin = "";
          try {
            existingOrigin = new URL(cfg.serverUrl).origin;
          } catch {
            existingOrigin = "";
          }
          if (existingOrigin && existingOrigin !== origin) {
            sendResponse({ ok: false, error: "already_connected_other_server" });
            return;
          }
        }
        const signal =
          typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
            ? AbortSignal.timeout(8000)
            : undefined;
        const resp = await fetch(`${origin}/api/v1/summary`, {
          method: "GET",
          headers: {
            Authorization: `Bearer ${apiToken}`,
            Accept: "application/json",
          },
          cache: "no-store",
          signal,
        });
        if (!resp.ok) {
          sendResponse({ ok: false, error: "token_validation_failed" });
          return;
        }
        const data = await resp.json().catch(() => null);
        if (!data || typeof data.due_count !== "number") {
          sendResponse({ ok: false, error: "invalid_server_response" });
          return;
        }
        await chrome.storage.local.set({ serverUrl: origin, apiToken });
        await refreshDueBadge();
        sendResponse({ ok: true });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    })();
    return true;
  }

  if (message.type === "syncBadge") {
    (async () => {
      try {
        await applyDueBadge(message.dueCount);
        sendResponse({ ok: true });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    })();
    return true;
  }

  if (message.type === "getPopupConfig") {
    (async () => {
      try {
        const cfg = await getStoredAuth();
        sendResponse({
          ok: true,
          configured: Boolean(cfg.serverUrl && cfg.apiToken),
          serverUrl: cfg.serverUrl,
          popoverTrigger: cfg.popoverTrigger,
          mutedHosts: cfg.mutedHosts,
          themePref: cfg.themePref,
          langPref: cfg.langPref,
        });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    })();
    return true;
  }

  if (message.type === "muteHost") {
    (async () => {
      try {
        const host = String(message.host || "").trim().toLowerCase();
        if (!host) {
          sendResponse({ ok: false, error: "Invalid host" });
          return;
        }
        const cfg = await getStoredAuth();
        const set = new Set(cfg.mutedHosts.map((h) => h.toLowerCase()));
        if (message.muted === false) set.delete(host);
        else set.add(host);
        const next = Array.from(set).sort();
        await chrome.storage.local.set({ mutedHosts: next });
        sendResponse({ ok: true, mutedHosts: next });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    })();
    return true;
  }

  if (message.type === "popupLookup") {
    (async () => {
      try {
        const word = String(message.word || "").trim();
        if (!word) {
          sendResponse({ ok: false, error: "Word is empty" });
          return;
        }
        const { data, serverUrl } = await authedApiFetch(
          `/api/v1/lookup?word=${encodeURIComponent(word)}&include_preview=true`
        );
        sendResponse({ ok: true, data, serverUrl });
      } catch (err) {
        sendResponse({ ok: false, error: err.message || String(err) });
      }
    })();
    return true;
  }

  if (message.type === "popupAiExplain") {
    (async () => {
      try {
        const word = String(message.word || "").trim();
        const context = String(message.context || "").trim();
        const lang = String(message.lang || "").trim();
        const { data } = await authedApiFetch("/api/v1/ai/define", {
          method: "POST",
          body: JSON.stringify({ word, context, compact: true, lang }),
        });
        sendResponse({ ok: true, data });
      } catch (err) {
        sendResponse({ ok: false, error: err.message || String(err) });
      }
    })();
    return true;
  }

  if (message.type === "popupJot" || message.type === "popupJotAndAdd") {
    (async () => {
      try {
        const url = (sender && sender.tab && sender.tab.url) || "";
        const title = (sender && sender.tab && sender.tab.title) || "";
        if (!/^https?:\/\//i.test(url)) {
          sendResponse({ ok: false, error: "Unsupported page URL." });
          return;
        }
        const word = String(message.word || "").trim();
        const context = String(message.context || "").trim();
        const definitionText = String(message.definitionText || "").trim();
        const { data: created } = await authedApiFetch("/api/v1/page-note/items", {
          method: "POST",
          body: JSON.stringify({
            url,
            title,
            word,
            context,
            definition_text: definitionText,
          }),
        });
        if (message.type === "popupJotAndAdd" && created && created.item && created.item.id) {
          const { data: promoted } = await authedApiFetch("/api/v1/page-note/promote", {
            method: "POST",
            body: JSON.stringify({ item_ids: [created.item.id] }),
          });
          refreshDueBadge();
          notifyDataChanged("promote", url);
          sendResponse({ ok: true, item: created.item, promoted });
          return;
        }
        notifyDataChanged("jot", url);
        sendResponse({ ok: true, item: created && created.item });
      } catch (err) {
        sendResponse({ ok: false, error: err.message || String(err) });
      }
    })();
    return true;
  }

  if (message.type === "popupAppendUsage") {
    (async () => {
      try {
        const entryId = Number(message.entryId);
        const sentence = String(message.sentence || "").trim();
        if (!entryId || !sentence) {
          sendResponse({ ok: false, error: "Missing entryId or sentence" });
          return;
        }
        const { data } = await authedApiFetch(
          `/api/v1/entries/${encodeURIComponent(entryId)}/append-usage`,
          {
            method: "POST",
            body: JSON.stringify({ sentence }),
          }
        );
        const url = (sender && sender.tab && sender.tab.url) || "";
        notifyDataChanged("append_usage", url);
        sendResponse({ ok: true, data });
      } catch (err) {
        sendResponse({ ok: false, error: err.message || String(err) });
      }
    })();
    return true;
  }

  if (message.type === "grabFromActiveTab") {
    (async () => {
      try {
        const tab = await resolveTargetTab(message);
        if (!tab || !tab.id || !tab.url || !/^https?:\/\//i.test(tab.url)) {
          sendResponse({ ok: false, error: "Active tab is not an HTTP(S) page." });
          return;
        }
        const results = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: extractPageCapture,
          args: [message.hintWord || ""],
        });
        const data = results && results[0] && results[0].result;
        sendResponse({ ok: true, data });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    })();
    return true;
  }

  if (message.type === "seekYouTube") {
    (async () => {
      try {
        const tab = await resolveTargetTab(message);
        if (!tab || !tab.id) {
          sendResponse({ ok: false });
          return;
        }
        const results = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: seekYouTubeVideo,
          args: [message.seconds],
        });
        sendResponse({ ok: Boolean(results && results[0] && results[0].result) });
      } catch {
        sendResponse({ ok: false });
      }
    })();
    return true;
  }

  return false;
});
