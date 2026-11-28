"""Curated user-facing release notes for Glossbook (English & Simplified Chinese)."""

from __future__ import annotations

from typing import Any

CHANGELOG_ENTRIES: list[dict[str, Any]] = [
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
