# Chrome Web Store Listing — Glossbook Side Panel

> Last Updated: 2026-12-09

## Store Listing

**Store Listing URL**
`https://chromewebstore.google.com/detail/bbflhibkimpjkeangmmdnaeiicgfeefn`

**Extension Name**
Glossbook Side Panel

**Short Description** *(109 / 132 characters — matches `manifest.json`)*
Instant dictionary popover, per-page notes, AI definitions, quick search, and due-review badge for Glossbook.

**Detailed Description**
Look up English words as you read, save real-world context sentences, and take per-page notes directly into your Glossbook vocabulary archive.

Key features:
Instant Lookup Popover — Double-click or highlight any word or short phrase (1–5 words) on a webpage to see definitions, IPA pronunciation, audio playback, synonyms, and whether the word is already in your Glossbook.
One-click real-usage capture — Save new words with their surrounding sentence (Jot or Jot & Add), or append a newly encountered sentence straight into an existing Glossbook entry (+ Add usage).
Optional AI Explain & AI Draft — Request a plain-English contextual explanation for the exact sentence you are reading, only when you click the button.
Per-page Side Panel workspace — Capture vocabulary, take auto-saved Markdown scratchpad notes tied to each webpage or YouTube video, grab YouTube transcript sentences with clickable timestamps, and search your entire Glossbook from any tab.
Toolbar due-review badge — See how many spaced-repetition reviews are due at a glance without opening a new tab.
Flexible controls — Choose when the lookup popover appears (Double-click & selection, Alt + double-click, or Off), mute specific websites with one click, and switch between Light, Dark, and English / Simplified Chinese interfaces.

How to use it:
1. Click the Glossbook Side Panel icon in Chrome and open Settings.
2. Enter your Glossbook server URL and paste a personal API token from your Glossbook Account page, then click Save & test.
3. Double-click or highlight a word on any article to look it up, or press Alt+Shift+D (or right-click → Jot to Glossbook) to capture a word and context sentence into the Side Panel.

Privacy note:
Your API token and preferences stay on your device. Selected words, context sentences, and page URLs are sent only to the Glossbook server you configure. No ads, no analytics, and no third-party tracking.

Support:
Email richardbaker3020@gmail.com or open an issue at https://github.com/davuses/glossbook/issues.

**Category**
Productivity

**Single Purpose**
Look up English words while reading web pages and save real-world vocabulary notes and context sentences to your Glossbook account.

**Primary Language**
English

---

## Graphics & Assets

| Asset | Dimensions | Status | Filename |
|-------|-----------|--------|----------|
| Store Icon | 128×128 PNG | ✅ Ready | `extension/icons/icon-128.png` |
| Screenshot 1 | 1280×800 PNG | ✅ Ready | `store-assets/screenshot-1-popover.png` |
| Screenshot 2 | 1280×800 PNG | ✅ Ready | `store-assets/screenshot-2-sidepanel-words.png` |
| Screenshot 3 | 1280×800 PNG | ✅ Ready | `store-assets/screenshot-3-dark-search.png` |
| Small Promo Tile | 440×280 PNG | ✅ Ready | `store-assets/promo-tile-440x280.png` |

### Screenshot Notes
- **Screenshot 1 (`screenshot-1-popover.png`):** Double-click lookup popover on an English article showing IPA, audio playback, saved Glossbook card with `+ Add usage`, dictionary definitions, synonyms, AI Explain, and Jot / Jot & Add actions.
- **Screenshot 2 (`screenshot-2-sidepanel-words.png`):** Chrome Side Panel open beside an article showing the due-review pill, Quick Jot composer, captured words with IPA/audio/lookup, and `+ Add usage`.
- **Screenshot 3 (`screenshot-3-dark-search.png`):** Dark mode Side Panel showcasing in-panel Glossbook Search and Settings (Lookup Popover trigger & Muted sites).

---

## Permissions Justification

| Permission | Type | Justification |
|------------|------|---------------|
| `sidePanel` | permissions | Displays the Glossbook companion workspace in Chrome's Side Panel so users can jot vocabulary, search their dictionary, and take per-page notes beside the webpage they are reading. |
| `tabs` | permissions | Reads the active tab's URL and title so the Side Panel automatically loads and saves per-page notes and captured words for the current webpage or YouTube video. |
| `contextMenus` | permissions | Adds the "Jot to Glossbook" right-click menu item so users can send a selected word or page directly to the Side Panel composer. |
| `storage` | permissions | Stores the user's Glossbook server URL, API token, theme, language, popover trigger preference, and muted-site list locally in `chrome.storage.local`, and passes pending quick-jot captures via `chrome.storage.session`. |
| `scripting` | permissions | Runs on user action (Grab button, context menu, `Alt+Shift+D` shortcut, or timestamp click) to read the highlighted sentence or YouTube transcript/caption line and jump to a saved YouTube video timestamp. |
| `alarms` | permissions | Periodically (every 15 minutes) fetches the user's due spaced-repetition review count from their configured Glossbook server to keep the toolbar badge up to date. |
| `http://*/*`, `https://*/*` | host_permissions | Required so users can double-click or highlight words to look them up on any article or webpage they read, capture context sentences and YouTube captions on any site, and connect to their chosen Glossbook server URL (including self-hosted instances). |

---

## Privacy & Data Use

### Data Collection

**Does the extension collect user data?** Yes

| Data Type | Collected? | Transmitted Off-Device? | Purpose | Shared with Third Parties? |
|-----------|-----------|------------------------|---------|---------------------------|
| Personally identifiable info | No | No | — | No |
| Health info | No | No | — | No |
| Financial info | No | No | — | No |
| Authentication info | Yes | Yes (to user's configured Glossbook server only) | Authenticates API requests via Bearer API token stored locally in `chrome.storage.local` | No |
| Personal communications | No | No | — | No |
| Location | No | No | — | No |
| Web history | Yes | Yes (to user's configured Glossbook server only) | Canonical URL and title of pages where the user opens the Side Panel or saves notes/words | No |
| User activity | No | No | — | No |
| Website content | Yes | Yes (to user's configured Glossbook server only) | User-selected word/phrase and surrounding context sentence (or YouTube caption line) when the user initiates lookup or capture | No |

*Note: Pronunciation playback fetches Oxford/Google TTS audio directly from the browser on user click with `referrerPolicy="no-referrer"`. The extension does not use `chrome.storage.sync`, analytics, or advertising trackers.*

### Data Use Certification
- [x] Data is NOT sold to third parties
- [x] Data is NOT used for purposes unrelated to the extension's core functionality
- [x] Data is NOT used for creditworthiness or lending purposes

---

## Privacy Policy

**Privacy Policy URL**
`https://dictionary.1000022.xyz/privacy`

---

## Distribution

**Visibility:** Unlisted *(recommended initially while Glossbook is invite-only; switch to Public when open signups launch)*
**Regions:** All regions

---

## Developer Info

**Publisher Name:** Richard Baker (Glossbook)
**Contact Email:** `richardbaker3020@gmail.com`
**Support URL:** `https://github.com/davuses/glossbook/issues`
**Homepage URL:** `https://dictionary.1000022.xyz`

---

## Version History

| Version | Date | Changes | Status |
|---------|------|---------|--------|
| 1.3.4 | 2026-12-09 | Make lookup popover double-click only for single words on key release (fixes double-lookup race and prevents accidental drag-selection popups). | Pending review |
| 1.3.3 | 2026-12-09 | Simplified Connection Settings (1-click Connect card + collapsible manual setup), distinct recessed active-page banner, and tab-only Chrome Side Panel behavior (click-to-toggle on active tab only). | Published |
| 1.3.2 | 2026-12-07 | Zero-friction 1-click Extension Sign-In from Glossbook `/account`, live Side Panel auto-sync on credential change, and Connect via Glossbook Account shortcut in Settings. | Published |
| 1.3.1 | 2026-12-05 | Initial Chrome Web Store submission: MW Collegiate Dictionary lookup, Double-Click / Selection Lookup Popover, per-page Side Panel notes & capture, YouTube timestamp capture, AI Explain/Draft, Glossbook Search, and due-review badge. | Published |

---

## Review Notes

### Reviewer Test Instructions (Paste into CWS "Test Instructions" field)
```
Glossbook Side Panel connects to a Glossbook vocabulary server.
To test all features during review:
1. Click the Glossbook Side Panel icon in the Chrome toolbar to open Settings.
2. Enter Server URL: https://dictionary.1000022.xyz
3. Enter API Token: <CREATE_A_DEDICATED_NON_ADMIN_DEMO_USER_TOKEN_IN_/account>
4. Click "Save & test" (shows "Connected!").
5. Open any English news article (e.g., https://en.wikipedia.org/wiki/Cryptography) and double-click any English word to verify the Lookup Popover (definitions, IPA, audio, Jot / Jot & Add).
6. Use the Side Panel Words, Notes, and Search tabs to verify per-page note saving and dictionary search.
```

### Known Issues / Limitations
- Remember to create a dedicated non-admin `cws-reviewer` account with 3–5 sample words and a fresh API token before submitting, and revoke or keep it isolated afterwards.
- Never include `CHROMEWEBSTORE.md` or `store-assets/` inside the uploaded ZIP (package only the contents of `extension/`).

---

## Automated Publishing (GitHub Actions + CWS API v2)

Pushing a version tag (e.g. `git tag extension-v1.3.2 && git push origin extension-v1.3.2`) or manually running **Actions → Publish Chrome Extension** triggers `.github/workflows/publish-extension.yml`, which:
1. Verifies `extension/manifest.json` matches `utils.py` (`EXTENSION_VERSION`) and the git tag.
2. Packages `extension/` into `glossbook-extension-v<version>.zip` and attaches it to the matching GitHub Release.
3. Uploads the `.zip` and submits it for review via the **Chrome Web Store API v2** (`:upload` → `:fetchStatus` → `:publish`).

### One-Time GitHub Repository Secrets
Add these 5 secrets under **GitHub Repo → Settings → Secrets and variables → Actions**:
- `CWS_PUBLISHER_ID`: `af55c59f-fb94-4d84-b6dd-df825b53d515`
- `CWS_EXTENSION_ID`: `bbflhibkimpjkeangmmdnaeiicgfeefn`
- `CWS_CLIENT_ID`: OAuth Desktop Client ID from Google Cloud Console (with **Chrome Web Store API** enabled)
- `CWS_CLIENT_SECRET`: OAuth Desktop Client Secret
- `CWS_REFRESH_TOKEN`: OAuth refresh token granted with scope `https://www.googleapis.com/auth/chromewebstore`
