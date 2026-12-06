"""Curated user-facing release notes for Glossbook (English & Simplified Chinese)."""

from __future__ import annotations

from typing import Any

CHANGELOG_ENTRIES: list[dict[str, Any]] = [
    {
        "id": "2026-12-07-cws-launch-mobile-yt-capture",
        "date": "2026-12-07",
        "tag": "new",
        "en": {
            "title": "Chrome Web Store Launch & Mobile YouTube Transcript Capture",
            "summary": "Install Glossbook Side Panel directly from the Chrome Web Store with automatic updates, and capture YouTube vocabulary on mobile with one-tap transcript word chips.",
            "items": [
                "Published on the Chrome Web Store: Glossbook Side Panel v1.3.1 is now a 1-click install with automatic updates — linked directly from Today Desk, /account#extension, and /inbox.",
                "Mobile Quick Link Capture on /inbox: paste any YouTube or webpage link (even raw share-sheet text) to resolve the title automatically and group multiple words under the same page or video.",
                "YouTube Transcript Context Capture: links with a timestamp (?t=) fetch the surrounding captions with −10s / mm:ss / +10s fine-tuning so you can grab the exact spoken quote.",
                "Smart tappable word chips: common stop words (the, a, is, you, with…) stay quiet inline so real vocabulary words stand out, while adjacent stop words light up on demand so you can still tap through phrasal verbs like come up with.",
            ],
        },
        "zh-CN": {
            "title": "Chrome 应用商店正式上架与移动端 YouTube 字幕抓词",
            "summary": "现可从 Chrome 应用商店一键安装并自动更新 Glossbook 侧边栏扩展；收集箱新增移动端快捷链接收集与 YouTube 字幕点选抓词。",
            "items": [
                "上架 Chrome 应用商店：Glossbook Side Panel v1.3.1 现支持一键安装与自动更新，在「今日」页、/account#extension 与收集箱均可直达商店页面。",
                "收集箱移动端快捷链接收集：粘贴任意 YouTube 或网页链接（支持直接粘贴手机分享文本），自动解析标题并将同一视频/网页下收集的多个生词自动归组。",
                "YouTube 字幕语境抓取：带时间点（?t=）的链接会自动拉取对应片段字幕，并支持 −10s / mm:ss / +10s 微调，快速截取原声例句。",
                "智能点选词条芯片：常见功能词（the、a、is、you、with 等）静默弱化，让核心生词一目了然；选中单词后相邻功能词会自动变为可点选状态，轻松拼出 come up with 等短语动词。",
            ],
        },
    },
    {
        "id": "2026-12-04-extension-v130-mw-onpage-popover",
        "date": "2026-12-04",
        "tag": "new",
        "en": {
            "title": "Extension v1.3.1: Instant Lookup Popover, MW Collegiate Dictionary & Recent History",
            "summary": "Double-click or select any word on the web for instant Merriam-Webster Collegiate definitions, IPA, audio, AI Explain, and 1-click saving — plus a 10-entry browse history in Quick Search and /entries.",
            "items": [
                "Merriam-Webster Collegiate Dictionary lookup: /api/v1/lookup now returns crisp modern Collegiate definitions (including idioms & phrasal verbs) alongside Thesaurus synonyms.",
                "Unified Double-Click / Selection Lookup Popover: double-click or highlight 1–5 words on any webpage to see your saved Glossbook entry, IPA, audio, Collegiate definitions, 1-click AI Explain, and Jot / Jot & Add / + Add usage (configurable in Settings with per-site mute).",
                "10-entry recent browse history: revisit your last 10 viewed entries instantly from Quick Search (/ or Cmd/Ctrl+K) or the compact Recent strip on /entries.",
            ],
        },
        "zh-CN": {
            "title": "扩展 v1.3.1：划词查词浮窗、韦氏大学词典与最近浏览记录",
            "summary": "在任意网页双击或划词即可弹出浮窗，即时查看韦氏大学词典释义、音标、发音、AI 解释并一键记录或添为用例；网页版新增最近 10 条浏览记录。",
            "items": [
                "接入韦氏大学词典（Merriam-Webster Collegiate）：/api/v1/lookup 现优先返回清晰的现代英英释义（含习语与短语动词），并保留同义词参考。",
                "统一双击 / 划词查词浮窗：在网页双击或选中 1–5 个词即可查看词库已有释义、IPA、发音、韦氏词典释义、一键 AI 解释及「记录 / 记录并入库 / + 添为用例」（可在设置中调整触发方式或按网站静音）。",
                "最近浏览记录（10 条）：在快捷搜索（/ 或 Cmd/Ctrl+K）空状态及词库页顶部快速回到最近查看过的 10 个词条。",
            ],
        },
    },
    {
        "id": "2026-12-04-real-usage-srs-heatmap-story",
        "date": "2026-12-04",
        "tag": "new",
        "en": {
            "title": "Real-Usage Accumulation, FSRS Filters, Study Heatmap & Reading Passages",
            "summary": "Accumulate real quotes into existing words with one click, filter your lexicon by FSRS status, inspect your 12-week activity heatmap, and read ephemeral AI passages.",
            "items": [
                "1-click + Add usage on Capture Inbox and Chrome Side Panel Extension v1.2.0: when a captured word is already in your dictionary, append the newly encountered real sentence straight into its Examples (Cloze-ready) without creating duplicates; v1.2.0 also improves multi-window tab targeting.",
                "Real-usage archive alignment: AI Draft now generates Longman/Oxford Learner-style plain-English definitions only and never plants synthetic sentences into your Examples or Context.",
                "FSRS filters & mastery dots on /entries: filter by Due, Struggling (most lapsed first), or Mastered, with quiet status dots beside studied words.",
                "12-week Study Activity Heatmap & per-mode breakdown: tap Activity → on Today Desk to see daily review density and Cloze / Meaning / Listen accuracy.",
                "Ephemeral AI Reading Passages (/story): weave up to 5 due or struggling words into a fresh plain-English micro-story with clickable word lookup & audio, never saved into your examples.",
            ],
        },
        "zh-CN": {
            "title": "真实用例积累、FSRS 词库筛选、学习热力图与语境短文",
            "summary": "一键把阅读中遇到的新例句追加到已有词条，按 FSRS 状态筛选词库，查看 12 周学习热力图，并用临时 AI 语境短文巩固生词。",
            "items": [
                "收集箱与 Chrome 侧边栏扩展 v1.2.0 新增一键「+ 添为用例」：遇到词库里已有的词，可直接把新抓取的真实原句追加到该词条的例句区（兼容填空复习），自动去重不建重复词条；v1.2.0 同时优化了多窗口标签页定位。",
                "坚守真实用例收藏理念：AI 释义草稿现在仅生成朗文 / 牛津高阶风格的浅显英英释义，不再向例句或语境栏填入机器合成例句。",
                "词库页（/entries）新增 FSRS 复习状态筛选（待复习 / 易错词 / 已掌握），并在已学词条旁显示克制的状态圆点。",
                "12 周学习活动热力图与分模式统计：点击「今日」页学习进度条右侧的「学习记录 →」，即可查看每日复习密度及填空 / 释义 / 听写模式正确率。",
                "临时 AI 语境短文（/story）：将最多 5 个待复习或易错词编织进 1–2 段自然浅显的英文短文，点击高亮词即可查释义与听发音，仅作本次阅读绝不写入用例收藏。",
            ],
        },
    },
    {
        "id": "2026-12-02-progress-listen-ai",
        "date": "2026-12-02",
        "tag": "new",
        "en": {
            "title": "Daily Progress, Listening / Dictation Mode & Gemini AI Coach",
            "summary": "Track daily review habits on Today Desk, train audio-first recall in Listen mode, and get optional Gemini AI pronunciation coaching & draft definitions.",
            "items": [
                "Today Desk progress strip: see how many cards you reviewed today, your local-timezone study streak, and your FSRS Learning vs Mastered breakdown.",
                "Listening / Dictation mode (/review?mode=listen): hear words at 1× or 0.75× slow speed, type what you hear with typo tolerance, and use homophone-aware progressive hints.",
                "Optional Gemini AI Pronunciation Grading: tap Grade (or press g) after recording your voice on any entry sheet or Review card for stress & phoneme coaching.",
                "Optional AI Draft definitions on Capture Inbox, Add Entry, and entry sheets — tailored to your captured context without overwriting your sentences.",
                "Chrome Side Panel Extension v1.1.0: toolbar due-review badge + streak pill, AI Draft on captured items, in-panel Glossbook Search tab (even on New Tab), and one-click Jot & Add.",
            ],
        },
        "zh-CN": {
            "title": "学习进度、听写模式与 Gemini AI 教练",
            "summary": "「今日」页新增每日复习统计与掌握度进度条，专注复习新增听写模式，并支持可选的 Gemini AI 发音点评与释义草稿。",
            "items": [
                "「今日」页学习进度：直观展示今日已复习卡片数、本地时区连续打卡天数，以及 FSRS「学习中 / 已掌握」分布。",
                "听写模式（/review?mode=listen）：支持常速与 0.75× 慢速听音拼写、单字母笔误容错，以及针对同音词优化的渐进提示。",
                "可选 Gemini AI 发音评分：在词条页或复习卡片录音后点击「AI 评分」（或按 g），即时获取重音与音素改进建议。",
                "可选 AI 释义草稿：在收集箱、新增词条与词条释义编辑区一键生成贴合语境的释义与例句，绝不覆盖已抓取的原句。",
                "Chrome 侧边栏扩展 v1.1.0：新增工具栏待复习角标与连续打卡提示、收集词条 AI 释义、侧边栏全词库搜索（新标签页也可用）以及一键「记录并入库」。",
            ],
        },
    },
    {
        "id": "2026-12-01-srs-and-review-modes",
        "date": "2026-12-01",
        "tag": "new",
        "en": {
            "title": "FSRS Spaced Repetition, Progressive Hints & Review Modes",
            "summary": "A smarter Review session with real memory scheduling, two-step hints, Meaning mode, and optional typing checks.",
            "items": [
                "FSRS spaced repetition: pressing Again (1) schedules words back sooner without inflating mastery, and due words surface automatically on Today and at the top of Review.",
                "2-step progressive Hint (h): first reveals the first-letter + length cue right inside the blank, then a leak-proof masked meaning gloss.",
                "Receptive Meaning mode & optional Type-to-Answer (with typo tolerance): switch anytime from the Review topbar menu.",
                "Smarter cloze matching now recognizes inflections, irregular verbs, phrasal verbs, and slash variants — unlocking hundreds more entries for Review.",
            ],
        },
        "zh-CN": {
            "title": "FSRS 间隔重复、渐进提示与多种复习模式",
            "summary": "复习体验全面升级：更科学的记忆调度、两步防剧透提示、释义回忆模式与可选拼写检验。",
            "items": [
                "FSRS 间隔重复：点击「再来一次 (1)」会将遗忘词条安排更快回访，待复习词条会自动提示在「今日」页并优先出现在复习队列顶部。",
                "两步渐进提示 (h)：第一次在空位直接显示首字母与长度线索，第二次显示自动屏蔽目标词的精简释义。",
                "新增「释义」回忆模式与可选「拼写检验」（支持单字母笔误识别），可随时在复习页顶部菜单切换。",
                "更智能的填空匹配现支持词形变化、不规则动词、动词短语与斜杠变体，大幅扩展可复习词条覆盖率。",
            ],
        },
    },
    {
        "id": "2026-11-29-pronunciation",
        "date": "2026-11-29",
        "tag": "new",
        "en": {
            "title": "Pronunciation Practice (Record & Shadow)",
            "summary": "Practice saying words out loud and compare your voice directly against the reference audio.",
            "items": [
                "Tap the mic icon beside any word's IPA on entry sheets, the Words split pane, or revealed Review cards to record up to 6 seconds locally in your browser.",
                "Play Compare (Reference → Yours) or Mine back-to-back; recordings stay strictly in memory and are never uploaded.",
                "Keyboard shortcuts: press r to start/stop recording and c to compare.",
            ],
        },
        "zh-CN": {
            "title": "发音跟读练习（录音对比）",
            "summary": "大声跟读单词，并与标准发音直接对比。",
            "items": [
                "在词条详情页、词库分栏阅读或复习卡片展开答案后，点击音标旁的麦克风图标即可在浏览器本地录制最长 6 秒的跟读。",
                "支持「对比」（标准发音 → 我的录音）与单独回放「我的」；录音仅暂存于内存，不上传服务器。",
                "支持快捷键：按 r 开始 / 停止录音，按 c 立即对比发音。",
            ],
        },
    },
    {
        "id": "2026-11-27-archival-lexicon",
        "date": "2026-11-27",
        "tag": "release",
        "en": {
            "title": "Archival Lexicon Redesign & Chrome Extension v1.0",
            "summary": "A calmer editorial workspace with split-pane reading, distraction-free review, and a refreshed Side Panel extension.",
            "items": [
                "Master–Detail Split Workbench on /entries: browse your word list on the left while reading and editing full sheets on the right (toggle Split / Ledger anytime).",
                "Zen Focus Review (/review): full-focus cloze flashcards with Again / Got it, session sizing (10 / 20 / 30), and keyboard-first controls.",
                "Chrome Side Panel Extension v1.0.0: 2-tab capture + instant lookup workflow with YouTube subtitle timestamps and one-click batch promotion via Capture Inbox.",
                "Drag-and-drop Glossbook .json backup import on /account, plus an intro overview on /login.",
            ],
        },
        "zh-CN": {
            "title": "Archival Lexicon 全新界面与 Chrome 扩展 v1.0",
            "summary": "更安静的纸感阅读体验：分栏词库、专注复习模式与焕新的侧边栏扩展。",
            "items": [
                "词库分栏工作台（/entries）：左侧浏览词汇列表，右侧直接阅读与原地编辑完整词条（可随时切换分栏 / 列表视图）。",
                "专注复习（/review）：无干扰语境填空卡片，支持「再来一次 / 记住了」、自定义每轮张数（10 / 20 / 30）与全键盘操作。",
                "Chrome 侧边栏扩展 v1.0.0：双标签随手收集与即时查词，支持 YouTube 字幕时间点抓取，可在「收集箱」批量入库。",
                "账户页新增拖拽导入 .json 词库备份，登录页新增产品功能概览。",
            ],
        },
    },
    {
        "id": "2026-11-26-editor-and-polish",
        "date": "2026-11-26",
        "tag": "improved",
        "en": {
            "title": "CodeMirror 6 Markdown Editor & Inline Editing",
            "summary": "Faster, cleaner editing for definitions and examples across the app.",
            "items": [
                "Upgraded the full-page Markdown editor to self-hosted CodeMirror 6 with live split preview.",
                "Added inline editing for headwords, contexts, definitions, and examples right inside entry sheets.",
                "Added quick search (/ or Ctrl/Cmd+K) and Light / Dark / Auto theme switching.",
            ],
        },
        "zh-CN": {
            "title": "CodeMirror 6 Markdown 编辑器与原地编辑",
            "summary": "更流畅的释义与例句编辑体验。",
            "items": [
                "完整编辑器升级为本地托管的 CodeMirror 6，支持 Markdown 实时分栏预览。",
                "词条页支持原地编辑单词、语境、释义与例句，无需频繁跳转。",
                "新增全局快速搜索（按 / 或 Ctrl/Cmd+K）以及浅色 / 深色 / 自动主题切换。",
            ],
        },
    },
]

LATEST_CHANGELOG_ID: str = CHANGELOG_ENTRIES[0]["id"]


def get_changelog(lang: str) -> list[dict[str, Any]]:
    locale = "zh-CN" if lang == "zh-CN" else "en"
    result: list[dict[str, Any]] = []
    for entry in CHANGELOG_ENTRIES:
        localized = entry.get(locale) or entry["en"]
        result.append(
            {
                "id": entry["id"],
                "date": entry["date"],
                "tag": entry["tag"],
                "title": localized["title"],
                "summary": localized["summary"],
                "bullets": localized["items"],
            }
        )
    return result
