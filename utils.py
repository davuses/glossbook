import json
import logging
import math
import os
import random
import re
import threading
import time
import tomllib
import urllib.parse
from collections import OrderedDict
from collections.abc import Collection, Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString
from fastapi import HTTPException
from fsrs import State as FsrsState
import markdown2
from markupsafe import Markup, escape
import nh3
from phonemizer import phonemize

from database import (
    Entry,
    EntrySummary,
    ImportedCaptureItem,
    ImportedEntry,
    ImportedPageNote,
    ImportedReviewState,
    MASTERED_STABILITY_DAYS,
    PageNoteRecord,
    ParsedUserImport,
    ReviewStateRecord,
    SCHEMA_VERSION,
    VALID_REVIEW_MODES,
    db_count_due_definition_mode_reviews,
    db_get_all_entries,
    db_get_entry_visit_stats,
    db_get_meaning_source_entries,
    db_get_primary_definitions_by_entry_ids,
    db_get_quiz_source_entries,
    db_get_review_states_by_entry,
    db_get_review_states_for_mode,
)
from dictionary_api import DictionaryError, fetch_dictionary_senses, lookup_dictionary
from thesaurus import ThesaurusSense, fetch_thesaurus_senses, lookup_thesaurus


logger = logging.getLogger(__name__)

ENTRY_TEXT_SEPARATOR = " - "
EXTENSION_VERSION = "1.3.4"


def parse_entry_text(text: str) -> tuple[str, str]:
    """Split stored entry text ("<context> - <word>" or "<word>") into
    (context, word). Uses rsplit so contexts containing " - " stay intact."""
    if ENTRY_TEXT_SEPARATOR in text:
        context, word = text.rsplit(ENTRY_TEXT_SEPARATOR, 1)
        return context.strip(), word.strip()
    return "", text.strip()


def format_entry_text(word: str, context: str = "") -> str:
    """Combine word and optional context into the stored entry text format."""
    clean_word = " ".join(word.split())
    clean_context = " ".join(context.split())
    if clean_context:
        return f"{clean_context}{ENTRY_TEXT_SEPARATOR}{clean_word}"
    return clean_word


def validate_entry_fields(word: str, context: str = "") -> tuple[str | None, str | None]:
    """Validate and assemble word + optional context into single-line entry text."""
    clean_word = " ".join(word.split())
    if not clean_word:
        return None, "Word cannot be empty."
    if ENTRY_TEXT_SEPARATOR in clean_word:
        return None, 'Word cannot contain " - " (reserved as the context separator).'
    return format_entry_text(clean_word, context), None


_YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
    }
)
_YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_TIMESTAMP_STRIP_HOSTS = frozenset(
    {
        "vimeo.com",
        "www.vimeo.com",
        "player.vimeo.com",
        "twitch.tv",
        "www.twitch.tv",
        "m.twitch.tv",
        "bilibili.com",
        "www.bilibili.com",
        "m.bilibili.com",
        "dailymotion.com",
        "www.dailymotion.com",
    }
)
_MAX_TIMESTAMP_SECONDS = 86400 * 7
_HMS_TIMESTAMP_RE = re.compile(
    r"^(?:(?P<h>\d+)h)?(?:(?P<m>\d+)m)?(?:(?P<s>\d+)s?)?$", re.IGNORECASE
)
_TRACKING_QUERY_PARAMS = frozenset(
    {
        "fbclid",
        "gclid",
        "igshid",
        "mc_cid",
        "mc_eid",
        "ref",
        "ref_src",
        "si",
        "time_continue",
    }
)


def parse_timestamp_input(raw: str) -> int | None:
    """Parse a timestamp token or user input into non-negative integer seconds.

    Accepts integer seconds ('135', '135s'), HMS notation ('1h2m3s', '2m15s',
    '45s'), and colon notation ('12:34', '1:02:15'). Rejects negative values,
    out-of-range minutes/seconds (e.g. '1:99'), or values above 7 days.
    """
    token = (raw or "").strip()
    if not token or len(token) > 32:
        return None

    if ":" in token:
        parts = token.split(":")
        if len(parts) not in (2, 3) or not all(p.isdigit() for p in parts):
            return None
        nums = [int(p) for p in parts]
        if len(nums) == 2:
            minutes, seconds = nums
            if seconds >= 60:
                return None
            total = minutes * 60 + seconds
        else:
            hours, minutes, seconds = nums
            if minutes >= 60 or seconds >= 60:
                return None
            total = hours * 3600 + minutes * 60 + seconds
        return total if 0 <= total <= _MAX_TIMESTAMP_SECONDS else None

    if token.isdigit():
        total = int(token)
        return total if 0 <= total <= _MAX_TIMESTAMP_SECONDS else None

    m = _HMS_TIMESTAMP_RE.match(token)
    if not m or not any(m.group(k) for k in ("h", "m", "s")):
        return None
    hours = int(m.group("h") or 0)
    minutes = int(m.group("m") or 0)
    seconds = int(m.group("s") or 0)
    total = hours * 3600 + minutes * 60 + seconds
    return total if 0 <= total <= _MAX_TIMESTAMP_SECONDS else None


def extract_youtube_video_id(raw_url: str) -> str | None:
    """Return the YouTube video ID for a YouTube video URL, or None otherwise."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return None
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    if host not in _YOUTUBE_HOSTS:
        return None

    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    path_parts = [p for p in parsed.path.split("/") if p]
    video_id = ""
    if host == "youtu.be" and path_parts:
        video_id = path_parts[0]
    elif parsed.path == "/watch":
        for k, v in query_pairs:
            if k == "v" and v:
                video_id = v
                break
    elif len(path_parts) >= 2 and path_parts[0] in {"shorts", "live", "embed"}:
        video_id = path_parts[1]

    if video_id and _YOUTUBE_VIDEO_ID_RE.match(video_id):
        return video_id
    return None


def extract_timestamp_from_url(raw_url: str) -> int | None:
    """Extract a video/podcast timestamp in seconds from a URL's query or fragment.

    Supports ?t=, &start=, &time_continue=, and fragment #t=... (e.g. YouTube
    'Start at' share links, Vimeo #t=1m20s, Twitch ?t=0h12m34s).
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return None
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None

    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    for key in ("t", "start", "time_continue"):
        for k, v in query_pairs:
            if k.lower() == key:
                ts = parse_timestamp_input(v)
                if ts is not None:
                    return ts

    frag = parsed.fragment.strip()
    if frag:
        frag_pairs = urllib.parse.parse_qsl(frag, keep_blank_values=False)
        for k, v in frag_pairs:
            if k.lower() in {"t", "start"}:
                ts = parse_timestamp_input(v)
                if ts is not None:
                    return ts
        if frag.lower().startswith("t="):
            ts = parse_timestamp_input(frag[2:])
            if ts is not None:
                return ts
    return None


def normalize_page_url(raw_url: str) -> str:
    """Normalize an HTTP(S) page URL for per-page note lookup/storage.

    Canonicalizes YouTube video URLs (watch, youtu.be, shorts, live, embed,
    m., music.) to https://www.youtube.com/watch?v=<id> while leaving non-video
    YouTube pages intact. Strips fragments and common tracking parameters, plus
    timestamp query parameters on known video hosts.
    """
    cleaned = raw_url.strip()
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only http and https URLs are supported")

    host = parsed.hostname.lower()
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)

    yt_video_id = extract_youtube_video_id(cleaned)
    if yt_video_id:
        return f"https://www.youtube.com/watch?v={yt_video_id}"

    netloc = host
    if parsed.port is not None:
        default_port = 80 if scheme == "http" else 443
        if parsed.port != default_port:
            netloc = f"{host}:{parsed.port}"

    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"

    strip_video_ts = host in _TIMESTAMP_STRIP_HOSTS
    kept_params = sorted(
        (k, v)
        for k, v in query_pairs
        if not k.lower().startswith("utm_")
        and k.lower() not in _TRACKING_QUERY_PARAMS
        and not (
            strip_video_ts
            and k.lower() in {"t", "start"}
            and parse_timestamp_input(v) is not None
        )
    )
    query = urllib.parse.urlencode(kept_params, doseq=True)
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def normalize_pronoun_casing(text: str) -> str:
    """Capitalize the standalone pronoun "i" (common in casually-typed
    source text, e.g. "i think it helps") without touching any other
    lowercase word. Display-time fix only — the stored data is left as
    saved.

    Must run before highlight_matches(), never after: this returns a plain
    str (re.sub doesn't preserve Markup), so calling it on an
    already-highlighted value would silently drop the "already escaped"
    flag and the literal <mark> tags would come out escaped on the page."""
    if not text:
        return text
    return re.sub(r"(?<!\w)i(?!\w)", "I", text)


def highlight_matches(text: str, query: str) -> Markup:
    """Wrap every case-insensitive occurrence of `query` in `text` with
    <mark>, HTML-escaping everything else. Used by /entries live search to
    show why a row matched (main.py's entries_page).

    Matches against the raw, unescaped `text` and only escapes each
    fragment while reassembling the result — escaping `text` up front and
    then regex-matching the *raw* query against the escaped string would
    silently fail to find/highlight any match that straddles an
    HTML-special character (e.g. an entry containing "&", "<", ">"): the
    row would still show up (the SQL ILIKE match runs on raw text) but
    with no highlight at all."""
    if not query:
        return escape(text)

    pattern = re.compile(re.escape(query), re.IGNORECASE)
    parts = pattern.split(text)
    matches = pattern.findall(text)

    result = escape(parts[0])
    for match, rest in zip(matches, parts[1:]):
        result += Markup("<mark>") + escape(match) + Markup("</mark>") + escape(rest)
    return result


_ipa_lock = threading.Lock()
_words_cache_lock = threading.Lock()
_quiz_pool_lock = threading.Lock()

_IPA_CACHE_MAX = 4096
_ipa_cache: OrderedDict[str, str] = OrderedDict()


def _format_ipa(raw: object) -> str:
    text = raw if isinstance(raw, str) else str(raw)
    return text.replace("ɹ", "r").replace("ɐ", "ə")


def _clear_ipa_cache() -> None:
    with _ipa_lock:
        _ipa_cache.clear()


def get_IPA(word: str) -> str:
    # libespeak-ng is not thread-safe, so serialize phonemize() on cache misses.
    with _ipa_lock:
        cached = _ipa_cache.get(word)
        if cached is not None:
            _ipa_cache.move_to_end(word)
            return cached
        raw = phonemize(word, strip=True, with_stress=True)
        formatted = _format_ipa(raw)
        _ipa_cache[word] = formatted
        if len(_ipa_cache) > _IPA_CACHE_MAX:
            _ipa_cache.popitem(last=False)
        return formatted


get_IPA.cache_clear = _clear_ipa_cache  # type: ignore[attr-defined]


def get_IPA_batch(words: Iterable[str]) -> dict[str, str]:
    """Return {word: ipa} using the shared IPA cache and at most one batched
    phonemize() call for all cache-miss words (returns '' on failure)."""
    unique_words = [w for w in dict.fromkeys(words) if w and w.strip()]
    if not unique_words:
        return {}

    result: dict[str, str] = {}
    missing: list[str] = []
    with _ipa_lock:
        for w in unique_words:
            cached = _ipa_cache.get(w)
            if cached is not None:
                _ipa_cache.move_to_end(w)
                result[w] = cached
            else:
                missing.append(w)

        if missing:
            try:
                raw_list = phonemize(missing, strip=True, with_stress=True)
                if isinstance(raw_list, str):
                    raw_list = [raw_list]
                if len(raw_list) == len(missing):
                    for w, raw in zip(missing, raw_list):
                        formatted = _format_ipa(raw)
                        _ipa_cache[w] = formatted
                        if len(_ipa_cache) > _IPA_CACHE_MAX:
                            _ipa_cache.popitem(last=False)
                        result[w] = formatted
                else:
                    for w in missing:
                        result[w] = ""
            except Exception:
                for w in missing:
                    result[w] = ""
    return result


_cached_all_words: dict[int, dict[str, list[int]]] = {}


def invalidate_words_cache(user_id: int | None = None) -> None:
    with _words_cache_lock:
        if user_id is None:
            _cached_all_words.clear()
        else:
            _cached_all_words.pop(user_id, None)


def get_all_words(user_id: int) -> dict[str, list[int]]:
    with _words_cache_lock:
        cached = _cached_all_words.get(user_id)
        if cached is not None:
            return cached
        words: dict[str, list[int]] = {}
        for entry in db_get_all_entries(user_id):
            _, word = parse_entry_text(entry.text)
            key = word.lower()
            if not key:
                continue
            if ids := words.get(key):
                ids.append(entry.id)
            else:
                words[key] = [entry.id]
        _cached_all_words[user_id] = words
        return words


QUIZ_MIN_SENTENCE_WORDS = 5
_MAX_CLOZE_WORD_LEN = 80
_VOWELS = frozenset("aeiou")

# Base -> irregular inflected forms (mapped base-forward only so homographs like
# "found" [to establish] don't spuriously match "find").
_IRREGULAR_VERBS: dict[str, tuple[str, ...]] = {
    "arise": ("arose", "arisen"),
    "awake": ("awoke", "awoken"),
    "bear": ("bore", "borne", "born"),
    "beat": ("beaten",),
    "become": ("became",),
    "begin": ("began", "begun"),
    "bend": ("bent",),
    "bet": ("bet",),
    "bid": ("bade", "bidden"),
    "bind": ("bound",),
    "bite": ("bit", "bitten"),
    "bleed": ("bled",),
    "blow": ("blew", "blown"),
    "break": ("broke", "broken"),
    "breed": ("bred",),
    "bring": ("brought",),
    "broadcast": ("broadcast",),
    "build": ("built",),
    "burn": ("burnt",),
    "burst": ("burst",),
    "buy": ("bought",),
    "cast": ("cast",),
    "catch": ("caught",),
    "choose": ("chose", "chosen"),
    "cling": ("clung",),
    "come": ("came",),
    "cost": ("cost",),
    "creep": ("crept",),
    "cut": ("cut",),
    "deal": ("dealt",),
    "dig": ("dug",),
    "do": ("did", "done", "does"),
    "draw": ("drew", "drawn"),
    "dream": ("dreamt",),
    "drink": ("drank", "drunk"),
    "drive": ("drove", "driven"),
    "eat": ("ate", "eaten"),
    "fall": ("fell", "fallen"),
    "feed": ("fed",),
    "feel": ("felt",),
    "fight": ("fought",),
    "find": ("found",),
    "flee": ("fled",),
    "fling": ("flung",),
    "fly": ("flew", "flown"),
    "forbid": ("forbade", "forbidden"),
    "forget": ("forgot", "forgotten"),
    "forgive": ("forgave", "forgiven"),
    "forsake": ("forsook", "forsaken"),
    "freeze": ("froze", "frozen"),
    "get": ("got", "gotten"),
    "give": ("gave", "given"),
    "go": ("went", "gone", "goes"),
    "grind": ("ground",),
    "grow": ("grew", "grown"),
    "hang": ("hung",),
    "have": ("had", "has"),
    "hear": ("heard",),
    "hide": ("hid", "hidden"),
    "hit": ("hit",),
    "hold": ("held",),
    "hurt": ("hurt",),
    "keep": ("kept",),
    "kneel": ("knelt",),
    "know": ("knew", "known"),
    "lay": ("laid",),
    "lead": ("led",),
    "lean": ("leant",),
    "leap": ("leapt",),
    "learn": ("learnt",),
    "leave": ("left",),
    "lend": ("lent",),
    "let": ("let",),
    "lie": ("lay", "lain", "lying"),
    "light": ("lit",),
    "lose": ("lost",),
    "make": ("made",),
    "mean": ("meant",),
    "meet": ("met",),
    "mislead": ("misled",),
    "overcome": ("overcame",),
    "overtake": ("overtook", "overtaken"),
    "pay": ("paid",),
    "prove": ("proven",),
    "put": ("put",),
    "quit": ("quit",),
    "read": ("read",),
    "rid": ("rid",),
    "ride": ("rode", "ridden"),
    "ring": ("rang", "rung"),
    "rise": ("rose", "risen"),
    "run": ("ran",),
    "say": ("said",),
    "see": ("saw", "seen"),
    "seek": ("sought",),
    "sell": ("sold",),
    "send": ("sent",),
    "set": ("set",),
    "sew": ("sewn",),
    "shake": ("shook", "shaken"),
    "shed": ("shed",),
    "shine": ("shone",),
    "shoot": ("shot",),
    "show": ("shown",),
    "shrink": ("shrank", "shrunk"),
    "shut": ("shut",),
    "sing": ("sang", "sung"),
    "sink": ("sank", "sunk"),
    "sit": ("sat",),
    "slay": ("slew", "slain"),
    "sleep": ("slept",),
    "slide": ("slid",),
    "sling": ("slung",),
    "slink": ("slunk",),
    "slit": ("slit",),
    "speak": ("spoke", "spoken"),
    "speed": ("sped",),
    "spend": ("spent",),
    "spill": ("spilt",),
    "spin": ("spun",),
    "spit": ("spat",),
    "split": ("split",),
    "spoil": ("spoilt",),
    "spread": ("spread",),
    "spring": ("sprang", "sprung"),
    "stand": ("stood",),
    "steal": ("stole", "stolen"),
    "stick": ("stuck",),
    "sting": ("stung",),
    "stink": ("stank", "stunk"),
    "stride": ("strode", "stridden"),
    "strike": ("struck", "stricken"),
    "string": ("strung",),
    "strive": ("strove", "striven"),
    "swear": ("swore", "sworn"),
    "sweep": ("swept",),
    "swell": ("swollen",),
    "swim": ("swam", "swum"),
    "swing": ("swung",),
    "take": ("took", "taken"),
    "teach": ("taught",),
    "tear": ("tore", "torn"),
    "tell": ("told",),
    "think": ("thought",),
    "thrive": ("throve", "thriven"),
    "throw": ("threw", "thrown"),
    "thrust": ("thrust",),
    "tread": ("trod", "trodden"),
    "undergo": ("underwent", "undergone"),
    "understand": ("understood",),
    "undertake": ("undertook", "undertaken"),
    "undo": ("undid", "undone"),
    "uphold": ("upheld",),
    "upset": ("upset",),
    "wake": ("woke", "woken"),
    "wear": ("wore", "worn"),
    "weave": ("wove", "woven"),
    "weep": ("wept",),
    "win": ("won",),
    "wind": ("wound",),
    "withdraw": ("withdrew", "withdrawn"),
    "withhold": ("withheld",),
    "withstand": ("withstood",),
    "wring": ("wrung",),
    "write": ("wrote", "written"),
}


def _single_word_inflections(token: str) -> list[str]:
    """Generate regular + irregular surface forms for a single alphabetic English
    headword (e.g., compel -> compels/compelled/compelling, blow -> blew/blown)."""
    w = token.lower()
    forms: list[str] = [w]
    if not w.isalpha() or len(w) < 2:
        return forms

    # Irregular verb forms (base-forward)
    if irregular := _IRREGULAR_VERBS.get(w):
        forms.extend(irregular)

    # Plural / 3rd-person singular
    forms.append(w + "s")
    if w.endswith(("s", "x", "z", "ch", "sh", "o")):
        forms.append(w + "es")
    if len(w) >= 3 and w.endswith("y") and w[-2] not in _VOWELS:
        forms.append(w[:-1] + "ies")
        forms.append(w[:-1] + "ied")
        forms.append(w[:-1] + "ier")
        forms.append(w[:-1] + "iest")
        forms.append(w + "ing")
    elif w.endswith("ie") and len(w) >= 3:
        forms.append(w + "d")
        forms.append(w[:-2] + "ying")
    elif w.endswith("e") and len(w) >= 3:
        forms.append(w + "d")
        forms.append(w + "r")
        forms.append(w + "st")
        if w.endswith(("ee", "ye", "oe")):
            forms.append(w + "ing")
        else:
            forms.append(w[:-1] + "ing")
    else:
        forms.append(w + "ed")
        forms.append(w + "ing")
        forms.append(w + "er")
        forms.append(w + "est")
        # Doubled final consonant (compel -> compelled/compelling, sap -> sapping, snag -> snagged)
        if (
            len(w) >= 3
            and w[-1] not in _VOWELS
            and w[-1] not in ("w", "x", "y")
            and w[-2] in _VOWELS
            and (len(w) == 3 or w[-3] not in _VOWELS)
        ):
            doubled = w + w[-1]
            forms.extend((doubled + "ed", doubled + "ing", doubled + "er", doubled + "est"))

    # If headword itself is stored plural (e.g. "rites"), also allow singular
    if len(w) >= 4 and w.endswith("ies"):
        forms.append(w[:-3] + "y")
    elif len(w) >= 4 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        forms.append(w[:-1])

    return list(dict.fromkeys(forms))


def _variant_regex_fragment(variant: str) -> str:
    """Build a non-capturing regex matching a single headword or multi-word phrase
    (with phrasal-verb head inflection, 2-word noun pluralization, and hyphen/space
    equivalence)."""
    clean = " ".join(variant.split()).strip()
    if not clean:
        return ""
    tokens = re.split(r"[\s-]+", clean)
    tokens = [t for t in tokens if t]
    if not tokens:
        return ""

    if len(tokens) == 1:
        forms = _single_word_inflections(tokens[0])
        forms.sort(key=len, reverse=True)
        return "(?:" + "|".join(re.escape(f) for f in forms) + ")"

    sep = r"[\s-]+"
    patterns: list[str] = []

    # 1) Exact phrase (allowing space/hyphen equivalence)
    patterns.append(sep.join(re.escape(t) for t in tokens))

    # 2) Phrasal verb / verb phrase: inflect the first token ("speak to" -> "speaks to", "blow up" -> "blew up")
    if tokens[0].isalpha() and len(tokens[0]) >= 2:
        head_forms = _single_word_inflections(tokens[0])
        head_forms.sort(key=len, reverse=True)
        head_re = "(?:" + "|".join(re.escape(f) for f in head_forms) + ")"
        rest_re = sep.join(re.escape(t) for t in tokens[1:])
        patterns.append(head_re + sep + rest_re)

    # 3) 2-word noun/collocation phrase: inflect the last token ("pipe dream" -> "pipe dreams")
    if len(tokens) == 2 and tokens[1].isalpha() and len(tokens[1]) >= 3:
        tail_forms = _single_word_inflections(tokens[1])
        tail_forms.sort(key=len, reverse=True)
        tail_re = "(?:" + "|".join(re.escape(f) for f in tail_forms) + ")"
        patterns.append(re.escape(tokens[0]) + sep + tail_re)

    return "(?:" + "|".join(dict.fromkeys(patterns)) + ")"


@lru_cache(maxsize=8192)
def _compile_cloze_pattern(word: str) -> re.Pattern[str] | None:
    """Compile a cached whole-word case-insensitive regex for cloze matching.

    Supports exact matches, regular/irregular inflections, phrasal-verb head
    inflection, slash-separated variants ("fit in / fit in with"), and
    hyphen/space equivalence ("so-and-so" <-> "so and so"). All internal groups
    are non-capturing so `pattern.split()` and `pattern.findall()` stay aligned.
    """
    clean = (word or "").strip()
    if not clean:
        return None

    # Guard against malformed/pasted multi-line headwords: fall back to exact match only.
    if len(clean) > _MAX_CLOZE_WORD_LEN or "\n" in clean or "\r" in clean:
        return re.compile(r"(?<!\w)" + re.escape(clean) + r"(?!\w)", re.IGNORECASE)

    raw_variants = [v.strip() for v in re.split(r"\s*/\s*", clean) if v.strip()]
    # Longest variant first so "fit in with" matches before "fit in"
    raw_variants.sort(key=len, reverse=True)

    fragments = [f for f in (_variant_regex_fragment(v) for v in raw_variants) if f]
    if not fragments:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(fragments) + r")(?!\w)", re.IGNORECASE)


def _word_in_text(word: str, text: str | None) -> bool:
    """Whole-word (not substring) case-insensitive match supporting inflections,
    phrasal verbs, and slash variants, e.g. "cat" must not match inside "category"."""
    if not text:
        return False
    pattern = _compile_cloze_pattern(word)
    if pattern is None:
        return False
    return pattern.search(text) is not None


def _is_quizzable_sentence(word: str, text: str | None) -> bool:
    """Whole-word match is necessary but not sufficient: some "examples"
    are really just usage notes or alternate phrasings ("Or well-balanced",
    "grind away at*"), too short to give a test-taker enough to work with.
    Require enough surrounding context beyond the matched phrase itself so a
    multi-word entry never blanks out the entire sentence."""
    if not text:
        return False
    pattern = _compile_cloze_pattern(word)
    if pattern is None:
        return False
    match = pattern.search(text)
    if match is None:
        return False
    matched_word_count = len(match.group(0).split())
    min_words = max(QUIZ_MIN_SENTENCE_WORDS, matched_word_count + 3)
    return len(text.split()) >= min_words


def _blank_word(sentence: str, word: str) -> tuple[str, str]:
    """Blank every occurrence, not just the first — a sentence can
    legitimately use the same word twice (e.g. two clauses joined into one
    quote), and leaving a second instance visible would give the answer
    away.

    Returns (blanked_sentence, display_word). The display word is taken
    from how it actually appears in the sentence, not from the entry's
    stored headword.
    """
    pattern = _compile_cloze_pattern(word)
    if pattern is None:
        return sentence, word
    match = pattern.search(sentence)
    display_word = match.group(0) if match else word
    return pattern.sub("_____", sentence), display_word


def _split_cloze_sentence(
    sentence: str, word: str
) -> tuple[list[str], list[str], str]:
    """Split `sentence` around whole-word matches of `word`.

    Returns (parts, matches, blanked_sentence) where len(parts) == len(matches) + 1,
    so the UI can show `blanked_sentence` before reveal and reconstruct the filled
    sentence with safe DOM text + `<mark>` nodes on reveal.
    """
    pattern = _compile_cloze_pattern(word)
    if pattern is None:
        return [sentence], [], sentence
    parts = pattern.split(sentence)
    matches = pattern.findall(sentence)
    return parts, matches, "_____".join(parts)


_HINT_STOPWORDS = frozenset(
    {
        "the", "and", "for", "off", "out", "with", "into", "from", "over",
        "down", "back", "away", "upon", "onto", "that", "this", "one", "your",
        "some", "someone", "something", "oneself",
    }
)
_HINT_SKIP_LINE_RE = re.compile(
    r"^(?:example|examples|e\.g\.|usage|synonym|synonyms|syn|antonym|antonyms|"
    r"opp|opposite|origin|etymology|note|notes|related|see also|collocations?)\b\s*[:\-—]?",
    re.IGNORECASE,
)
_HINT_IPA_RE = re.compile(r"/[^/\s]{1,40}/")
_HINT_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def build_letter_hint(word: str) -> str:
    """Return a leak-proof first-letter + length cue for a word or phrase.

    Examples: "milk" -> "m___", "pipe dream" -> "p___ d____", "a" -> "_".
    """
    clean = " ".join((word or "").split())
    if not clean:
        return "_____"

    def _mask_alpha(match: re.Match[str]) -> str:
        token = match.group(0)
        if len(token) <= 1:
            return "_"
        return token[0] + ("_" * (len(token) - 1))

    return re.sub(r"[A-Za-z]+", _mask_alpha, clean)


def _stem_mask_patterns(words: Collection[str]) -> list[str]:
    """Build whole-word regex fragments covering target words and common English
    inflections/derivatives so definition hints don't leak the answer."""
    tokens: set[str] = set()
    for raw in words:
        cleaned = " ".join((raw or "").split())
        if not cleaned:
            continue
        tokens.add(cleaned.lower())
        parts = re.findall(r"[A-Za-z]+", cleaned.lower())
        if len(parts) > 1:
            for part in parts:
                if len(part) >= 3 and part not in _HINT_STOPWORDS:
                    tokens.add(part)

    suffix_re = (
        r"(?:s|es|ed|d|ing|er|ers|est|ly|al|ally|ment|ness|ion|tion|ation|ive|able|ible)?"
    )
    fragments: list[str] = []
    # Longest first so full phrases match before single sub-tokens.
    for tok in sorted(tokens, key=len, reverse=True):
        if " " in tok or "-" in tok:
            fragments.append(re.escape(tok))
            continue
        if len(tok) < 2:
            continue
        bases: set[str] = {tok}
        if len(tok) >= 4:
            if tok.endswith("ied"):
                bases.add(tok[:-3] + "y")
            elif tok.endswith("ies"):
                bases.add(tok[:-3] + "y")
            elif tok.endswith("ing") and len(tok) >= 5:
                stem = tok[:-3]
                bases.add(stem)
                bases.add(stem + "e")
                if len(stem) >= 3 and stem[-1] == stem[-2]:
                    bases.add(stem[:-1])
            elif tok.endswith("ed") and len(tok) >= 4:
                stem = tok[:-2]
                bases.add(stem)
                bases.add(stem + "e")
                if len(stem) >= 3 and stem[-1] == stem[-2]:
                    bases.add(stem[:-1])
            elif tok.endswith("es") and len(tok) >= 4:
                bases.add(tok[:-2])
                bases.add(tok[:-1])
            elif tok.endswith("s") and not tok.endswith("ss"):
                bases.add(tok[:-1])

        for base in sorted(bases, key=len, reverse=True):
            if len(base) < 2:
                continue
            if irregular := _IRREGULAR_VERBS.get(base):
                for form in irregular:
                    fragments.append(re.escape(form))
            if len(base) >= 3:
                fragments.append(re.escape(base) + suffix_re)
                if len(base) >= 4 and base.endswith("e"):
                    fragments.append(
                        re.escape(base[:-1]) + r"(?:e|es|ed|ing|er|ers|ion|ation|ive|able)"
                    )
                elif len(base) >= 4 and base.endswith("y"):
                    fragments.append(
                        re.escape(base[:-1]) + r"(?:y|ies|ied|ier|iest|ying)"
                    )
            else:
                fragments.append(re.escape(base))

    # Deduplicate while preserving order
    return list(dict.fromkeys(fragments))


def build_meaning_hint(
    raw_definition: str | None,
    headword: str,
    matches: Collection[str] = (),
) -> str:
    """Extract a concise 1-line meaning gloss from a Markdown definition and mask
    occurrences of the target word and its common inflections."""
    if not raw_definition or not raw_definition.strip():
        return ""

    mask_fragments = _stem_mask_patterns([headword, *matches])
    mask_re = (
        re.compile(r"(?<!\w)(?:" + "|".join(mask_fragments) + r")(?!\w)", re.IGNORECASE)
        if mask_fragments
        else None
    )

    chosen_line = ""
    for raw_line in raw_definition.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(">") or line.startswith("```") or line.startswith("|"):
            continue
        if re.match(r"^[-*_]{3,}$", line):
            continue
        # Strip Markdown heading & list prefixes
        is_heading = line.startswith("#")
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", line)
        line = _HINT_MD_LINK_RE.sub(r"\1", line)
        line = re.sub(r"[*_`~]+", "", line)
        line = _HINT_IPA_RE.sub("", line)
        line = " ".join(line.split()).strip()
        if not line:
            continue
        if _HINT_SKIP_LINE_RE.match(line):
            continue
        # Drop bare headings/labels that only repeat the word or part of speech
        if is_heading and len(line.split()) <= 4:
            continue
        # Strip leading headword + optional (pos) + separator echo, e.g. "Milk (verb): to ..."
        if mask_re:
            stripped_echo = re.sub(
                r"^(?:" + "|".join(mask_fragments) + r")(?:\s*\([^)]{1,24}\))?\s*[:\-—–]\s*",
                "",
                line,
                count=1,
                flags=re.IGNORECASE,
            ).strip()
            if stripped_echo:
                line = stripped_echo
            elif len(line.split()) <= 3:
                continue
        if len(re.findall(r"[A-Za-z\u4e00-\u9fff]", line)) < 8:
            continue
        chosen_line = line
        break

    if not chosen_line:
        return ""

    # Trim inline trailing example markers like "e.g., ..." or "Example: ..."
    chosen_line = re.split(
        r"\s+(?:e\.g\.|for example|example\s*:)\s*",
        chosen_line,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip(" ;,-—")

    if mask_re:
        chosen_line = mask_re.sub("_____", chosen_line)

    chosen_line = " ".join(chosen_line.split())
    if len(chosen_line) > 180:
        cut = chosen_line[:177].rsplit(" ", 1)[0].rstrip(" ,;:-—")
        chosen_line = (cut or chosen_line[:177].rstrip()) + "…"

    # Require enough meaningful unmasked text so we never show an empty/useless hint
    unmasked_letters = re.findall(r"[A-Za-z\u4e00-\u9fff]", chosen_line.replace("_____", ""))
    if len(unmasked_letters) < 10:
        return ""

    return chosen_line


# Lexicographic metadata labels seen in this data ("Related: rosy, ...",
# "ADJ: ...", "SYN: pillage, plunder"), as opposed to a real sentence.
# Deliberately a specific denylist rather than a general "Word:" pattern —
# some paragraphs are legitimate speaker-attributed quotes ("Jack Barsky:
# KGB Spy, I threw myself into..."), which a blanket pattern would wrongly
# discard too.
_NON_SENTENCE_LABEL_RE = re.compile(
    r"^(related|also(?:\s+verb)?|noun|adj|verb|syn(?:onyms?)?|adv|opp|"
    r"origin|plural|pronunciation|note|easily confused|always plural|"
    r"generally|figuratively)\s*:",
    re.IGNORECASE,
)

# A whole line wrapped in a single pair of asterisks ("*fit in with*") is
# markdown italic emphasis used as a sub-heading grouping the quotes below
# it, not a sentence — distinct from a real bullet marker ("* content"),
# which has a space right after the asterisk.
_WHOLE_LINE_ITALIC_LABEL_RE = re.compile(r"^\*[^*\s].*[^*\s]\*$")
_BULLET_LINE_RE = re.compile(r"^\*\s")


def _example_sentences(example: str | None) -> list[str]:
    """Split an Entry.example field into individual candidate sentences.

    Many entries store a single plain sentence, but a majority store a
    whole markdown blob instead: a leading gloss/definition line followed
    by several quoted usage examples (each paragraph prefixed with "> "
    or "* "). Only the quoted usage paragraphs make good quiz material —
    the leading gloss is a definition, not a sentence to blank — so quote
    paragraphs are extracted individually and preferred; the raw field is
    only used as-is when it has no such structure at all. Paragraphs that
    are themselves lexicographic labels/notes, not sentences, are dropped
    regardless.
    """
    if not example:
        return []
    example = example.strip()
    if not example:
        return []

    paragraphs = re.split(r"\r?\n\s*\r?\n", example)
    quote_paragraphs = []
    plain_paragraphs = []
    for para in paragraphs:
        lines = [line.strip() for line in para.strip().splitlines()]
        lines = [line for line in lines if line]
        if not lines:
            continue
        if len(lines) == 1 and _WHOLE_LINE_ITALIC_LABEL_RE.match(lines[0]) and not _BULLET_LINE_RE.match(lines[0]):
            continue
        is_quote = all(line.startswith((">", "*")) for line in lines)
        cleaned = " ".join(line.lstrip("> *").strip() for line in lines).strip()
        if not cleaned or _NON_SENTENCE_LABEL_RE.match(cleaned):
            continue
        (quote_paragraphs if is_quote else plain_paragraphs).append(cleaned)

    return quote_paragraphs or plain_paragraphs


@dataclass(frozen=True)
class QuizCandidate:
    entry_id: int
    word: str
    sentences: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class QuizQuestion:
    entry_id: int
    word: str
    blanked_sentence: str
    headword: str = ""
    ipa: str = ""
    sentence_parts: tuple[str, ...] = ()
    sentence_matches: tuple[str, ...] = ()
    definition_preview: str = ""
    letter_hint: str = ""
    meaning_hint: str = ""


@dataclass(frozen=True)
class ReviewCard:
    entry_id: int
    headword: str
    ipa: str
    blanked_sentence: str
    sentence_parts: list[str]
    sentence_matches: list[str]
    definition_html: str
    letter_hint: str = ""
    meaning_hint: str = ""
    mode: str = "cloze"
    is_due: bool = False
    lapses: int = 0


_cached_quiz_pool: dict[int, list[QuizCandidate]] = {}


def invalidate_quiz_pool_cache(user_id: int | None = None) -> None:
    with _quiz_pool_lock:
        if user_id is None:
            _cached_quiz_pool.clear()
        else:
            _cached_quiz_pool.pop(user_id, None)


def get_quiz_pool(user_id: int) -> list[QuizCandidate]:
    """Entries quizzable with a plain fill-in-the-blank: the headword must
    appear as a whole word in the entry's own context clause and/or its
    example. Entries without a clean match are left out rather than
    guessed at (no stemming, no LLM-generated sentences)."""
    with _quiz_pool_lock:
        cached = _cached_quiz_pool.get(user_id)
        if cached is not None:
            return cached
        pool: list[QuizCandidate] = []
        for entry_id, entry_text, entry_example in db_get_quiz_source_entries(user_id):
            context, word = parse_entry_text(entry_text)
            if not word:
                continue

            sentences = [
                s for s in _example_sentences(entry_example)
                if _is_quizzable_sentence(word, s)
            ]
            if context and _is_quizzable_sentence(word, context):
                sentences.insert(0, context)
            if sentences:
                pool.append(
                    QuizCandidate(entry_id=entry_id, word=word, sentences=sentences)
                )
        _cached_quiz_pool[user_id] = pool
        return pool


QUIZ_UNSEEN_BASE_WEIGHT = 4.5
QUIZ_MAX_RECENCY_FACTOR = 6.0
QUIZ_RECENT_COOLDOWN_FACTOR = 0.1
QUIZ_RECENT_COOLDOWN_SECONDS = 86400


def _quiz_weight(visit_count: int, last_visit: int | None, now: int) -> float:
    """Weight a quiz candidate so unvisited and long-neglected entries surface
    more often while every entry keeps a positive weight.

    - Anything visited (or newly created) within the last 24h gets a strong
      cooldown so it doesn't bounce right back.
    - All visit_count == 0 entries past that cooldown share one high baseline
      weight, avoiding a mismatch between legacy rows (last_visit=None) and
      entries added via the UI (last_visit=created_at).
    - Previously visited entries decay by visit_count and grow smoothly with
      log1p(days since last visit).
    """
    visits = max(visit_count, 0)
    if last_visit is not None:
        elapsed = max(0, now - last_visit)
        if elapsed < QUIZ_RECENT_COOLDOWN_SECONDS:
            return QUIZ_RECENT_COOLDOWN_FACTOR / (1.0 + visits)
        if visits == 0:
            return QUIZ_UNSEEN_BASE_WEIGHT
        days = elapsed / 86400
        recency_factor = min(math.log1p(days), QUIZ_MAX_RECENCY_FACTOR)
    else:
        if visits == 0:
            return QUIZ_UNSEEN_BASE_WEIGHT
        recency_factor = QUIZ_UNSEEN_BASE_WEIGHT

    visit_factor = 1.0 / ((1.0 + visits) ** 1.5)
    return visit_factor * recency_factor


def _pick_weighted_candidate(
    pool: list[QuizCandidate],
    visit_stats: dict[int, tuple[int, int | None]],
    exclude_entry_ids: Collection[int] = frozenset(),
    *,
    now: int | None = None,
    rng: random.Random = random,
) -> QuizCandidate | None:
    active_pool = [c for c in pool if c.entry_id in visit_stats]
    if not active_pool:
        return None
    excluded = set(exclude_entry_ids)
    candidates = [c for c in active_pool if c.entry_id not in excluded] or active_pool
    current_time = int(time.time()) if now is None else now
    weights = [
        _quiz_weight(*visit_stats[c.entry_id], now=current_time)
        for c in candidates
    ]
    return rng.choices(candidates, weights=weights, k=1)[0]


def _question_from_candidate(candidate: QuizCandidate, rng: random.Random) -> QuizQuestion:
    sentence = normalize_pronoun_casing(rng.choice(candidate.sentences))
    parts, matches, blanked_sentence = _split_cloze_sentence(sentence, candidate.word)
    display_word = matches[0] if matches else candidate.word
    return QuizQuestion(
        entry_id=candidate.entry_id,
        word=display_word,
        blanked_sentence=blanked_sentence,
        headword=candidate.word,
        sentence_parts=tuple(parts),
        sentence_matches=tuple(matches),
    )


def pick_random_question(
    user_id: int,
    exclude_entry_ids: Collection[int] = frozenset(),
) -> QuizQuestion | None:
    pool = get_quiz_pool(user_id)
    if not pool:
        return None
    visit_stats = db_get_entry_visit_stats(user_id)
    candidate = _pick_weighted_candidate(pool, visit_stats, exclude_entry_ids)
    if not candidate:
        return None
    question = _question_from_candidate(candidate, random)
    ipa = ""
    try:
        ipa = get_IPA(question.headword or question.word)
    except Exception:
        ipa = ""
    def_preview = ""
    raw_def = db_get_primary_definitions_by_entry_ids(user_id, [question.entry_id]).get(
        question.entry_id, ""
    )
    if raw_def:
        plain = normalize_pronoun_casing(strip_markdown_to_plain(raw_def))
        plain = " ".join(plain.split())
        if len(plain) > 220:
            plain = plain[:217].rstrip() + "…"
        def_preview = plain
    return QuizQuestion(
        entry_id=question.entry_id,
        word=question.word,
        blanked_sentence=question.blanked_sentence,
        headword=question.headword,
        ipa=ipa,
        sentence_parts=question.sentence_parts,
        sentence_matches=question.sentence_matches,
        definition_preview=def_preview,
        letter_hint=build_letter_hint(question.word),
        meaning_hint=build_meaning_hint(
            raw_def,
            question.headword or question.word,
            question.sentence_matches,
        ),
    )


def _pick_weighted_candidates(
    pool: list[QuizCandidate],
    visit_stats: dict[int, tuple[int, int | None]],
    limit: int,
    exclude_entry_ids: Collection[int] = frozenset(),
    *,
    now: int | None = None,
    rng: random.Random = random,
) -> tuple[list[QuizCandidate], int]:
    """Sample up to `limit` distinct quiz candidates without replacement using
    log-space Efraimidis-Spirakis keys (`-rng.expovariate(weight)`), avoiding
    float underflow on small cooldown weights. Returns (chosen, active_pool_size)."""
    active_pool = [c for c in pool if c.entry_id in visit_stats]
    if not active_pool or limit <= 0:
        return [], len(active_pool)

    target = min(limit, len(active_pool))
    current_time = int(time.time()) if now is None else now

    def _sample_subset(
        candidates: list[QuizCandidate], k: int
    ) -> list[QuizCandidate]:
        if k <= 0 or not candidates:
            return []
        keyed = [
            (
                -rng.expovariate(
                    max(_quiz_weight(*visit_stats[c.entry_id], now=current_time), 1e-12)
                ),
                c,
            )
            for c in candidates
        ]
        keyed.sort(key=lambda item: item[0], reverse=True)
        return [c for _, c in keyed[:k]]

    excluded = set(exclude_entry_ids)
    fresh = [c for c in active_pool if c.entry_id not in excluded]
    picked = _sample_subset(fresh, target)
    if len(picked) < target:
        fallback = [c for c in active_pool if c.entry_id in excluded]
        picked.extend(_sample_subset(fallback, target - len(picked)))
    return picked, len(active_pool)


def _get_meaning_pool(user_id: int) -> list[QuizCandidate]:
    """Build candidate pool for receptive (Word -> Meaning) review: every active
    entry with a non-empty definition. Only safe quizzable sentences are attached
    as optional context so leading gloss lines in Entry.example never leak the
    definition onto the prompt side."""
    pool: list[QuizCandidate] = []
    for entry_id, entry_text, entry_example in db_get_meaning_source_entries(user_id):
        context, word = parse_entry_text(entry_text)
        if not word:
            continue
        sentences = [
            s for s in _example_sentences(entry_example)
            if _is_quizzable_sentence(word, s)
        ]
        if context and _is_quizzable_sentence(word, context):
            sentences.insert(0, context)
        pool.append(QuizCandidate(entry_id=entry_id, word=word, sentences=sentences))
    return pool


def count_due_reviews(
    user_id: int,
    *,
    mode: str = "cloze",
    now: int | None = None,
) -> int:
    """Count FSRS-due cards intersected with the actual active pool for `mode`
    so the UI due badge never over-reports cards that cannot be served."""
    clean_mode = mode if mode in VALID_REVIEW_MODES else "cloze"
    current_time = int(time.time()) if now is None else int(now)
    if clean_mode in {"meaning", "listen"}:
        return db_count_due_definition_mode_reviews(
            user_id, clean_mode, now=current_time
        )
    review_states = db_get_review_states_for_mode(user_id, clean_mode)
    if not review_states:
        return 0
    due_ids = {
        eid for eid, rs in review_states.items() if rs.due_at <= current_time
    }
    if not due_ids:
        return 0
    pool = get_quiz_pool(user_id)
    pool_ids = {c.entry_id for c in pool}
    return len(due_ids & pool_ids)


def get_due_review_summary(
    user_id: int, *, now: int | None = None
) -> tuple[int, str]:
    """Return (total_due_count, due_review_url) across all review modes."""
    due_cloze = count_due_reviews(user_id, mode="cloze", now=now)
    due_meaning = count_due_reviews(user_id, mode="meaning", now=now)
    due_listen = count_due_reviews(user_id, mode="listen", now=now)
    total_due = due_cloze + due_meaning + due_listen
    if due_cloze > 0 or (due_meaning == 0 and due_listen == 0):
        due_url = "/review"
    elif due_meaning > 0:
        due_url = "/review?mode=meaning"
    else:
        due_url = "/review?mode=listen"
    return total_due, due_url


def _select_srs_candidates(
    pool: list[QuizCandidate],
    visit_stats: dict[int, tuple[int, int | None]],
    review_states: dict[int, ReviewStateRecord],
    limit: int,
    exclude_entry_ids: Collection[int],
    *,
    now: int,
    rng: random.Random,
) -> tuple[list[QuizCandidate], int, int]:
    """Select up to `limit` candidates using 3-tier FSRS priority:
    1. Due / overdue SRS cards (never hidden by `exclude_entry_ids`), most overdue first.
    2. Never-graded-in-this-mode entries, weighted by `_quiz_weight` (respecting `exclude`).
    3. Soonest-due future SRS cards as fallback so `/review` is never empty.

    Returns (chosen, active_pool_count, total_due_count).
    """
    active_pool = [c for c in pool if c.entry_id in visit_stats]
    if not active_pool or limit <= 0:
        return [], len(active_pool), 0

    target = min(limit, len(active_pool))
    excluded = set(exclude_entry_ids)

    due_candidates: list[tuple[int, int, QuizCandidate]] = []
    new_candidates: list[QuizCandidate] = []
    future_candidates: list[tuple[int, QuizCandidate]] = []

    for c in active_pool:
        rs = review_states.get(c.entry_id)
        if rs is None:
            new_candidates.append(c)
        elif rs.due_at <= now:
            due_candidates.append((rs.due_at, -rs.lapses, c))
        else:
            future_candidates.append((rs.due_at, c))

    total_due = len(due_candidates)
    due_candidates.sort(key=lambda item: (item[0], item[1]))
    chosen: list[QuizCandidate] = [c for _, _, c in due_candidates[:target]]

    remaining = target - len(chosen)
    if remaining > 0 and new_candidates:
        picked_new, _ = _pick_weighted_candidates(
            new_candidates,
            visit_stats,
            remaining,
            exclude_entry_ids=excluded,
            now=now,
            rng=rng,
        )
        chosen.extend(picked_new)

    remaining = target - len(chosen)
    if remaining > 0 and future_candidates:
        future_candidates.sort(key=lambda item: item[0])
        non_excluded = [c for _, c in future_candidates if c.entry_id not in excluded]
        excluded_future = [c for _, c in future_candidates if c.entry_id in excluded]
        chosen.extend(non_excluded[:remaining])
        remaining = target - len(chosen)
        if remaining > 0:
            chosen.extend(excluded_future[:remaining])

    return chosen, len(active_pool), total_due


@dataclass(frozen=True)
class StoryWord:
    entry_id: int
    word: str
    ipa: str
    definition_preview: str
    reason: str


_MAX_STORY_WORD_LEN = 60
_MAX_STORY_DEF_LEN = 220


def pick_story_words(
    user_id: int,
    count: int = 5,
    exclude_entry_ids: Collection[int] = frozenset(),
    *,
    now: int | None = None,
    rng: random.Random = random,
) -> list[StoryWord]:
    """Select 2..`count` distinct headwords for an ephemeral AI Context Story,
    prioritizing FSRS due -> lapsed -> learning -> recent entries with
    definitions (falling back to any non-hidden entries if needed).
    Returns [] if fewer than 2 distinct valid headwords exist."""
    target = max(2, min(int(count), 6))
    current_time = int(time.time()) if now is None else int(now)
    excluded = set(exclude_entry_ids)

    defined_rows = db_get_meaning_source_entries(user_id)
    defined_ids = {eid for eid, _, _ in defined_rows}
    all_rows = db_get_quiz_source_entries(user_id)
    review_states_by_entry = db_get_review_states_by_entry(user_id)

    review_val = int(FsrsState.Review.value)

    def _classify_reason(entry_id: int) -> tuple[int, str]:
        states = review_states_by_entry.get(entry_id)
        if not states:
            return (3, "recent")
        if any(rs.due_at <= current_time for rs in states):
            return (0, "due")
        if any(rs.lapses > 0 for rs in states):
            return (1, "lapsed")
        if any(
            rs.state != review_val
            or rs.stability is None
            or rs.stability < MASTERED_STABILITY_DAYS
            for rs in states
        ):
            return (2, "learning")
        return (4, "recent")

    # Build candidate tuples: (priority_tier, has_def_rank, is_excluded_rank, entry_id, word, reason)
    buckets: dict[tuple[int, int, int], list[tuple[int, str, str]]] = {}
    for entry_id, raw_text, _ in all_rows:
        _, word = parse_entry_text(raw_text)
        clean_word = " ".join(word.split()).strip()
        if (
            not clean_word
            or len(clean_word) > _MAX_STORY_WORD_LEN
            or "\n" in word
            or "\r" in word
        ):
            continue
        tier, reason = _classify_reason(entry_id)
        has_def_rank = 0 if entry_id in defined_ids else 1
        excl_rank = 1 if entry_id in excluded else 0
        key = (excl_rank, has_def_rank, tier)
        buckets.setdefault(key, []).append((entry_id, clean_word, reason))

    selected: list[tuple[int, str, str]] = []
    seen_words: set[str] = set()
    for key in sorted(buckets.keys()):
        items = list(buckets[key])
        rng.shuffle(items)
        for entry_id, clean_word, reason in items:
            wkey = clean_word.lower()
            if wkey in seen_words:
                continue
            seen_words.add(wkey)
            selected.append((entry_id, clean_word, reason))
            if len(selected) >= target:
                break
        if len(selected) >= target:
            break

    if len(selected) < 2:
        return []

    selected_ids = [eid for eid, _, _ in selected]
    defs_by_id = db_get_primary_definitions_by_entry_ids(user_id, selected_ids)
    try:
        ipa_map = get_IPA_batch(word for _, word, _ in selected)
    except Exception:
        ipa_map = {}

    story_words: list[StoryWord] = []
    for entry_id, clean_word, reason in selected:
        raw_def = defs_by_id.get(entry_id, "")
        plain_def = ""
        if raw_def:
            plain_def = " ".join(
                normalize_pronoun_casing(strip_markdown_to_plain(raw_def)).split()
            )
            if len(plain_def) > _MAX_STORY_DEF_LEN:
                plain_def = plain_def[: _MAX_STORY_DEF_LEN - 1].rstrip() + "…"
        story_words.append(
            StoryWord(
                entry_id=entry_id,
                word=clean_word,
                ipa=ipa_map.get(clean_word, ""),
                definition_preview=plain_def,
                reason=reason,
            )
        )
    return story_words


def tokenize_story_paragraphs(
    paragraphs: list[str], words: list[StoryWord]
) -> tuple[list[list[dict[str, object]]], set[int]]:
    """Deterministically match target words inside story paragraphs using
    `_compile_cloze_pattern`, resolving overlapping matches longest-first.

    Returns (tokenized_paragraphs, used_entry_ids) where each paragraph is a
    list of safe text/word token dicts for DOM rendering without HTML injection.
    """
    compiled: list[tuple[re.Pattern[str], int]] = []
    for sw in words:
        pat = _compile_cloze_pattern(sw.word)
        if pat is not None:
            compiled.append((pat, sw.entry_id))

    used_ids: set[int] = set()
    tokenized: list[list[dict[str, object]]] = []

    for raw_para in paragraphs:
        para = " ".join((raw_para or "").split()).strip()
        if not para:
            continue
        spans: list[tuple[int, int, int]] = []
        for pat, eid in compiled:
            for m in pat.finditer(para):
                if m.end() > m.start():
                    spans.append((m.start(), m.end(), eid))

        # Earliest start first; tie-break by longest span first
        spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
        kept: list[tuple[int, int, int]] = []
        cursor = 0
        for start, end, eid in spans:
            if start >= cursor:
                kept.append((start, end, eid))
                cursor = end

        tokens: list[dict[str, object]] = []
        pos = 0
        for start, end, eid in kept:
            if start > pos:
                tokens.append({"type": "text", "text": para[pos:start]})
            tokens.append({"type": "word", "text": para[start:end], "entry_id": eid})
            used_ids.add(eid)
            pos = end
        if pos < len(para):
            tokens.append({"type": "text", "text": para[pos:]})
        if tokens:
            tokenized.append(tokens)

    return tokenized, used_ids


def pick_review_session(
    user_id: int,
    limit: int = 10,
    exclude_entry_ids: Collection[int] = frozenset(),
    *,
    mode: str = "cloze",
    now: int | None = None,
    rng: random.Random = random,
) -> tuple[list[ReviewCard], int, int]:
    clean_mode = mode if mode in VALID_REVIEW_MODES else "cloze"
    current_time = int(time.time()) if now is None else int(now)
    pool = get_quiz_pool(user_id) if clean_mode == "cloze" else _get_meaning_pool(user_id)
    if not pool:
        return [], 0, 0
    visit_stats = db_get_entry_visit_stats(user_id)
    review_states = db_get_review_states_for_mode(user_id, clean_mode)
    chosen, active_count, total_due = _select_srs_candidates(
        pool,
        visit_stats,
        review_states,
        limit,
        exclude_entry_ids,
        now=current_time,
        rng=rng,
    )
    if not chosen:
        return [], active_count, total_due

    definitions_by_id = db_get_primary_definitions_by_entry_ids(
        user_id, [c.entry_id for c in chosen]
    )
    ipa_map = get_IPA_batch([c.word for c in chosen])

    cards: list[ReviewCard] = []
    for candidate in chosen:
        raw_def = definitions_by_id.get(candidate.entry_id, "")
        definition_html = (
            render_safe_markdown(raw_def, extras=["strike", "tables"], wrap_ipa=True)
            if raw_def
            else ""
        )
        rs = review_states.get(candidate.entry_id)
        is_due = bool(rs is not None and rs.due_at <= current_time)
        lapses = rs.lapses if rs is not None else 0

        if candidate.sentences:
            sentence = normalize_pronoun_casing(rng.choice(candidate.sentences))
            parts, matches, blanked = _split_cloze_sentence(sentence, candidate.word)
        else:
            parts, matches, blanked = [], [], ""

        cards.append(
            ReviewCard(
                entry_id=candidate.entry_id,
                headword=candidate.word,
                ipa=ipa_map.get(candidate.word, ""),
                blanked_sentence=blanked,
                sentence_parts=parts,
                sentence_matches=matches,
                definition_html=definition_html,
                letter_hint=(
                    build_letter_hint(matches[0] if matches else candidate.word)
                    if clean_mode == "cloze"
                    else (
                        build_letter_hint(candidate.word)
                        if clean_mode == "listen"
                        else ""
                    )
                ),
                meaning_hint=(
                    build_meaning_hint(raw_def, candidate.word, matches)
                    if clean_mode in {"cloze", "listen"}
                    else ""
                ),
                mode=clean_mode,
                is_due=is_due,
                lapses=lapses,
            )
        )
    return cards, active_count, total_due


def get_how_long_ago(
    timestamp: int | None, now: int | None = None, *, lang: str = "en"
) -> str:
    is_zh = lang == "zh-CN"
    if not timestamp:
        return "从未" if is_zh else "never"
    current_time = int(time.time()) if now is None else now
    time_delta = max(0, current_time - timestamp)

    if time_delta < 60:
        return "刚刚" if is_zh else "just now"
    if time_delta < 3600:
        minutes = time_delta // 60
        return f"{minutes} 分钟前" if is_zh else f"{minutes} min ago"
    if time_delta < 86400:
        hours = time_delta // 3600
        return (
            f"{hours} 小时前"
            if is_zh
            else f"{hours} hour{'s' if hours != 1 else ''} ago"
        )

    days = time_delta // 86400
    years = days // 365
    months = (days % 365) // 30
    remaining_days = (days % 365) % 30

    parts = []
    if is_zh:
        if years > 0:
            parts.append(f"{years} 年")
        if months > 0:
            parts.append(f"{months} 个月")
        if years == 0 and (remaining_days > 0 or not parts):
            parts.append(f"{remaining_days} 天")
        return f"{' '.join(parts)}前"

    if years > 0:
        parts.append(f"{years} year{'s' if years != 1 else ''}")
    if months > 0:
        parts.append(f"{months} month{'s' if months != 1 else ''}")
    if years == 0 and (remaining_days > 0 or not parts):
        parts.append(
            f"{remaining_days} day{'s' if remaining_days != 1 else ''}"
        )

    return f"{' '.join(parts)} ago"


def build_directory_tree_markdown(
    base_path: Path, rel_url_base: str = ""
) -> str:
    markdown_lines = []
    for dirpath, dirnames, filenames in os.walk(base_path):
        dirpath = Path(dirpath)

        # Exclude hidden and unwanted directories
        dirnames[:] = [
            d for d in dirnames if not d.startswith(".") and d != "Media"
        ]

        # Filter hidden and unwanted files
        filenames = [
            f
            for f in filenames
            if not f.startswith(".")
            and not f.lower().endswith((".png", ".jpg", ".webp"))
        ]

        rel_path = dirpath.relative_to(base_path)
        indent_level = len(rel_path.parts)
        indent = "  " * indent_level

        if rel_path != Path("."):
            folder_name = dirpath.name
            header_level = min(indent_level + 2, 6)
            markdown_lines.append(f"\n{'#' * header_level} {folder_name}")

        for filename in filenames:
            file_path = (
                rel_path / filename if rel_path != Path(".") else Path(filename)
            )
            display_name = (
                filename[:-3] if filename.endswith(".md") else filename
            )
            safe_label = (
                display_name.replace("\\", "\\\\")
                .replace("[", "\\[")
                .replace("]", "\\]")
            )
            file_url = urllib.parse.quote(
                str((Path(rel_url_base) / file_path).as_posix())
            )
            markdown_lines.append(
                f"{indent}- [{safe_label}](/view_note/{file_url})"
            )

    return "\n".join(markdown_lines)


CONFIG_PATH = Path(__file__).with_name("config.toml")


@lru_cache
def _load_app_config() -> dict[str, object]:
    try:
        with CONFIG_PATH.open("rb") as fp:
            return tomllib.load(fp)
    except FileNotFoundError as error:
        raise RuntimeError(f"Missing configuration file: {CONFIG_PATH}") from error
    except tomllib.TOMLDecodeError as error:
        raise RuntimeError("config.toml contains invalid TOML") from error


@lru_cache
def get_notes_dir() -> Path:
    config = _load_app_config()
    raw_folder = config.get("notes_folder")
    if not isinstance(raw_folder, str) or not raw_folder.strip():
        raise RuntimeError("notes_folder in config.toml must be a non-empty string")
    folder = Path(raw_folder)
    if not folder.is_absolute():
        folder = CONFIG_PATH.parent / folder
    notes_dir = folder.resolve()
    notes_dir.mkdir(exist_ok=True)
    return notes_dir


@lru_cache
def get_mw_thesaurus_api_key() -> str:
    config = _load_app_config()
    api_key = config.get("mw_thesaurus_api_key", "")
    if not isinstance(api_key, str):
        raise RuntimeError("mw_thesaurus_api_key in config.toml must be a string")
    return api_key


@lru_cache
def get_mw_dictionary_api_key() -> str:
    try:
        config = _load_app_config()
    except RuntimeError:
        return ""
    api_key = config.get("mw_dictionary_api_key", "")
    if not isinstance(api_key, str):
        raise RuntimeError("mw_dictionary_api_key in config.toml must be a string")
    return api_key


@lru_cache
def get_mw_learners_api_key() -> str:
    try:
        config = _load_app_config()
    except RuntimeError:
        return ""
    api_key = config.get("mw_learners_api_key", "")
    if not isinstance(api_key, str):
        raise RuntimeError("mw_learners_api_key in config.toml must be a string")
    return api_key


def safe_path_note(subpath: str) -> Path:
    """Ensure subpath is within the configured notes directory to avoid directory traversal."""
    notes_dir = get_notes_dir()
    final_path = (notes_dir / subpath).resolve()
    if not final_path.is_relative_to(notes_dir):
        raise HTTPException(status_code=400, detail="Invalid path")
    if not final_path.exists() or not final_path.suffix == ".md":
        raise HTTPException(status_code=404, detail="Note not found")
    return final_path


_MD_FENCE_RE = re.compile(r"^\s*```[^\n]*\n?", re.MULTILINE)
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BLOCKQUOTE_RE = re.compile(r"^\s*(?:>\s*)+", re.MULTILINE)
_MD_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_MD_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_BOLD_ITALIC_RE = re.compile(r"(\*\*\*|___)(.+?)\1")
_MD_BOLD_RE = re.compile(r"(\*\*|__)(.+?)\1")
_MD_STRIKE_RE = re.compile(r"~~(.+?)~~")
_MD_ITALIC_STAR_RE = re.compile(r"(?<!\*)\*(?!\s)([^*]+?)(?<!\s)\*(?!\*)")
_MD_ITALIC_UNDER_RE = re.compile(r"(?<!\w)_(?!\s)([^_]+?)(?<!\s)_(?!\w)")
_MD_BLANK_LINES_RE = re.compile(r"\n{3,}")


def strip_markdown_to_plain(text: str) -> str:
    """Convert Markdown definition text into clean, scannable plain text
    for table previews without per-row HTML parsing overhead."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _MD_FENCE_RE.sub("", cleaned)
    cleaned = _MD_IMAGE_RE.sub(r"\1", cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _MD_HR_RE.sub("", cleaned)
    cleaned = _MD_BLOCKQUOTE_RE.sub("", cleaned)
    cleaned = _MD_HEADING_RE.sub("", cleaned)
    cleaned = _MD_BULLET_RE.sub("• ", cleaned)
    cleaned = _MD_INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MD_BOLD_ITALIC_RE.sub(r"\2", cleaned)
    cleaned = _MD_BOLD_RE.sub(r"\2", cleaned)
    cleaned = _MD_STRIKE_RE.sub(r"\1", cleaned)
    cleaned = _MD_ITALIC_STAR_RE.sub(r"\1", cleaned)
    cleaned = _MD_ITALIC_UNDER_RE.sub(r"\1", cleaned)
    lines = [line.strip() for line in cleaned.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MD_BLANK_LINES_RE.sub("\n\n", cleaned)
    return cleaned.strip()


@dataclass
class EntryDisplay:
    entry: Entry | EntrySummary
    text: str
    context: str
    definition: str = ""
    definition_is_long: bool = False
    raw_word: str = ""
    example_preview: str = ""
    example_is_long: bool = False
    mastery_status: str = ""


def clear_thesaurus_cache() -> None:
    fetch_thesaurus_senses.cache_clear()


def clear_dictionary_cache() -> None:
    fetch_dictionary_senses.cache_clear()


def get_thesaurus_senses(word: str) -> list[ThesaurusSense]:
    return list(lookup_thesaurus(word, get_mw_thesaurus_api_key()))


def get_thesaurus_senses_plain(word: str) -> tuple[dict[str, object], ...]:
    """Plain-text thesaurus senses for JSON API consumers (backed by thesaurus cache)."""
    senses = lookup_thesaurus(word, get_mw_thesaurus_api_key())
    return tuple(
        {
            "part_of_speech": sense.part_of_speech,
            "meaning": sense.meaning,
            "synonyms": list(sense.synonyms),
        }
        for sense in senses
    )


def get_dictionary_senses_plain(word: str) -> tuple[dict[str, object], ...]:
    """Plain-text MW dictionary senses (Learner's primary, Collegiate fallback)."""
    learners_key = get_mw_learners_api_key().strip()
    collegiate_key = get_mw_dictionary_api_key().strip()

    senses = ()
    if learners_key:
        try:
            senses = lookup_dictionary(word, learners_key, reference="learners")
        except DictionaryError:
            if not collegiate_key:
                raise
            logger.warning(
                "MW Learner's dictionary lookup failed for %r; falling back to Collegiate",
                word,
            )

    if not senses and collegiate_key:
        senses = lookup_dictionary(word, collegiate_key, reference="collegiate")

    return tuple(
        {
            "part_of_speech": sense.part_of_speech,
            "meaning": sense.meaning,
            "headword": sense.headword,
        }
        for sense in senses
    )


_SAFE_MARKDOWN_TAGS = {
    "a",
    "blockquote",
    "br",
    "code",
    "del",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "li",
    "ol",
    "p",
    "pre",
    "s",
    "strong",
    "sub",
    "sup",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}
_SAFE_MARKDOWN_ATTRIBUTES = {
    "a": {"href", "title"},
    "th": {"align"},
    "td": {"align"},
}
_SAFE_URL_SCHEMES = {"http", "https", "mailto"}


def render_safe_markdown(
    text: str, *, extras: list[str] | None = None, wrap_ipa: bool = False
) -> str:
    """Render user-authored Markdown to sanitized HTML via nh3.

    Sanitization runs *before* highlight_ipa() so untrusted Markdown cannot
    inject arbitrary attributes/classes while highlight_ipa() can safely add
    `<span class="ipa">` around text-node IPA transcripts.
    """
    raw_html = markdown2.markdown(text, extras=extras or ["strike"])
    clean_html = nh3.clean(
        raw_html,
        tags=_SAFE_MARKDOWN_TAGS,
        attributes=_SAFE_MARKDOWN_ATTRIBUTES,
        url_schemes=_SAFE_URL_SCHEMES,
    )
    if wrap_ipa:
        return highlight_ipa(clean_html)
    return clean_html


def highlight_ipa(html: str) -> str:
    ipa_pattern = re.compile(
        r"(?:(?<=^)|(?<=\s))(/[^/\s<>]+?/)(?:(?=$)|(?=\s))"
    )
    soup = BeautifulSoup(html, "html.parser")

    for text_node in list(soup.find_all(string=True)):
        parent = text_node.parent
        if parent and parent.name in {"script", "style", "code", "pre"}:
            continue

        raw_text = str(text_node)
        if not ipa_pattern.search(raw_text):
            continue

        nodes = []
        last_end = 0
        for match in ipa_pattern.finditer(raw_text):
            if match.start() > last_end:
                nodes.append(NavigableString(raw_text[last_end : match.start()]))
            span = soup.new_tag("span", attrs={"class": "ipa"})
            span.string = match.group(1)
            nodes.append(span)
            last_end = match.end()
        if last_end < len(raw_text):
            nodes.append(NavigableString(raw_text[last_end:]))
        text_node.replace_with(*nodes)

    return str(soup)


def sanitize_export_slug(username: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", username.strip()).strip(".-")[:40]
    return slug or "user"


def build_user_export_json(
    *,
    username: str,
    last_review_question_id: int | None,
    exported_at: datetime,
    entries: list[Entry],
    page_notes: list[PageNoteRecord],
    review_states_by_entry: dict[int, list[ReviewStateRecord]] | None = None,
) -> str:
    entry_ids = {entry.id for entry in entries}
    bookmark_id = (
        last_review_question_id if last_review_question_id in entry_ids else None
    )
    states_map = review_states_by_entry or {}
    exported_entries = []
    for entry in entries:
        context_text, word = parse_entry_text(entry.text)
        entry_payload: dict[str, object] = {
            "id": entry.id,
            "word": word,
            "context": context_text,
            "text": entry.text,
            "definitions": [d.text for d in entry.definitions],
            "example": entry.example,
            "visit_count": entry.visit_count or 0,
            "last_visit": entry.last_visit,
        }
        rs_list = states_map.get(entry.id)
        if rs_list:
            entry_payload["review_states"] = [
                {
                    "mode": rs.mode,
                    "state": rs.state,
                    "step": rs.step,
                    "stability": rs.stability,
                    "difficulty": rs.difficulty,
                    "reps": rs.reps,
                    "lapses": rs.lapses,
                    "due_at": rs.due_at,
                    "last_review_at": rs.last_review_at,
                }
                for rs in rs_list
            ]
        exported_entries.append(entry_payload)

    payload = {
        "app": "Glossbook",
        "schema_version": SCHEMA_VERSION,
        "exported_at": exported_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "username": username,
        "review_bookmark_entry_id": bookmark_id,
        "entry_count": len(exported_entries),
        "entries": exported_entries,
        "inbox_page_notes": [asdict(note) for note in page_notes],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def build_user_export_markdown(
    *,
    username: str,
    exported_at: datetime,
    entries: list[Entry],
) -> str:
    clean_user = " ".join(username.split()) or "User"
    date_str = exported_at.strftime("%Y-%m-%d")
    count = len(entries)
    lines = [
        f"# Glossbook — {clean_user}",
        "",
        f"Exported on {date_str} UTC · {count} {'entry' if count == 1 else 'entries'}",
    ]
    if not entries:
        lines.extend(["", "_No entries saved yet._"])
        return "\n".join(lines) + "\n"

    for entry in entries:
        context_text, word = parse_entry_text(entry.text)
        heading_word = " ".join(word.split()) or " ".join(entry.text.split())
        clean_context = " ".join(context_text.split())
        defs = [d.text.strip() for d in entry.definitions if d.text and d.text.strip()]
        clean_example = (entry.example or "").strip()

        lines.extend(["", "---", "", f"## {heading_word}"])
        if clean_context:
            lines.extend(["", f"> **Context:** {clean_context}"])
        if defs:
            lines.extend(["", "### Definition", "", "\n\n".join(defs)])
        if clean_example:
            lines.extend(["", "### Example", "", clean_example])

    return "\n".join(lines) + "\n"


MAX_IMPORT_ENTRIES = 50_000
MAX_IMPORT_PAGE_NOTES = 5_000
MAX_IMPORT_ITEMS_PER_NOTE = 2_000
_SQLITE_MAX_INT = 1 << 62


def _parse_strict_int(
    value: object,
    field_name: str,
    *,
    min_value: int = 0,
    allow_none: bool = False,
) -> int | None:
    if value is None:
        if allow_none:
            return None
        raise ValueError(f"{field_name} must be an integer.")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field_name} must be an integer.")
    if value < min_value or value > _SQLITE_MAX_INT:
        raise ValueError(f"{field_name} is out of valid range.")
    return value


def parse_user_import_json(raw_bytes: bytes) -> ParsedUserImport:
    """Validate and parse a Glossbook JSON export into typed import records."""
    try:
        decoded = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Import file must be valid UTF-8 JSON.") from exc

    try:
        data = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON file: {exc.msg}.") from exc

    if not isinstance(data, dict):
        raise ValueError("Import file must contain a JSON object.")

    app_name = data.get("app")
    if app_name is not None and app_name != "Glossbook":
        raise ValueError("Unsupported backup format (expected app='Glossbook').")

    schema_version = data.get("schema_version")
    if schema_version is not None:
        parsed_ver = _parse_strict_int(schema_version, "schema_version", min_value=1)
        if parsed_ver is None or parsed_ver > SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported schema_version {parsed_ver} (max supported: {SCHEMA_VERSION})."
            )

    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        raise ValueError("Import JSON must include an 'entries' list.")
    if len(raw_entries) > MAX_IMPORT_ENTRIES:
        raise ValueError(f"Too many entries in import file (max {MAX_IMPORT_ENTRIES}).")

    entries: list[ImportedEntry] = []
    for idx, raw in enumerate(raw_entries, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"Entry #{idx} must be a JSON object.")

        raw_text = raw.get("text")
        if raw_text is not None and not isinstance(raw_text, str):
            raise ValueError(f"Entry #{idx}: 'text' must be a string.")

        if isinstance(raw_text, str) and raw_text.strip():
            ctx, word = parse_entry_text(raw_text)
        else:
            raw_word = raw.get("word")
            raw_context = raw.get("context", "")
            if not isinstance(raw_word, str):
                raise ValueError(f"Entry #{idx}: 'word' is required.")
            if raw_context is None:
                raw_context = ""
            if not isinstance(raw_context, str):
                raise ValueError(f"Entry #{idx}: 'context' must be a string.")
            word, ctx = raw_word, raw_context

        canonical_text, err = validate_entry_fields(word, ctx)
        if err or not canonical_text:
            raise ValueError(f"Entry #{idx}: {err or 'Invalid entry text.'}")

        raw_defs = raw.get("definitions", [])
        if raw_defs is None:
            raw_defs = []
        if not isinstance(raw_defs, list):
            raise ValueError(f"Entry #{idx}: 'definitions' must be a list of strings.")
        clean_defs: list[str] = []
        for d in raw_defs:
            if not isinstance(d, str):
                raise ValueError(f"Entry #{idx}: every definition must be a string.")
            stripped = d.strip()
            if stripped:
                clean_defs.append(stripped)

        raw_example = raw.get("example")
        if raw_example is not None and not isinstance(raw_example, str):
            raise ValueError(f"Entry #{idx}: 'example' must be a string or null.")
        clean_example = raw_example.strip() if isinstance(raw_example, str) else None
        if clean_example == "":
            clean_example = None

        visit_count = (
            _parse_strict_int(
                raw.get("visit_count", 0),
                f"Entry #{idx}.visit_count",
                min_value=0,
            )
            or 0
        )
        last_visit = _parse_strict_int(
            raw.get("last_visit"),
            f"Entry #{idx}.last_visit",
            min_value=0,
            allow_none=True,
        )
        old_id = _parse_strict_int(
            raw.get("id"),
            f"Entry #{idx}.id",
            min_value=1,
            allow_none=True,
        )

        parsed_states: list[ImportedReviewState] = []
        raw_states = raw.get("review_states")
        if raw_states is not None:
            if not isinstance(raw_states, list):
                raise ValueError(f"Entry #{idx}: 'review_states' must be a list.")
            seen_modes: set[str] = set()
            for rs_idx, raw_rs in enumerate(raw_states, start=1):
                if not isinstance(raw_rs, dict):
                    raise ValueError(
                        f"Entry #{idx}.review_states[{rs_idx}] must be an object."
                    )
                rs_mode = raw_rs.get("mode", "cloze")
                if rs_mode not in VALID_REVIEW_MODES or rs_mode in seen_modes:
                    continue
                seen_modes.add(rs_mode)
                rs_state = _parse_strict_int(
                    raw_rs.get("state", 1),
                    f"Entry #{idx}.review_states[{rs_idx}].state",
                    min_value=1,
                )
                if rs_state is None or rs_state not in (1, 2, 3):
                    continue
                rs_step = _parse_strict_int(
                    raw_rs.get("step"),
                    f"Entry #{idx}.review_states[{rs_idx}].step",
                    min_value=0,
                    allow_none=True,
                )
                raw_stab = raw_rs.get("stability")
                rs_stab = float(raw_stab) if isinstance(raw_stab, (int, float)) and not isinstance(raw_stab, bool) else None
                raw_diff = raw_rs.get("difficulty")
                rs_diff = float(raw_diff) if isinstance(raw_diff, (int, float)) and not isinstance(raw_diff, bool) else None
                rs_reps = _parse_strict_int(
                    raw_rs.get("reps", 0),
                    f"Entry #{idx}.review_states[{rs_idx}].reps",
                    min_value=0,
                ) or 0
                rs_lapses = _parse_strict_int(
                    raw_rs.get("lapses", 0),
                    f"Entry #{idx}.review_states[{rs_idx}].lapses",
                    min_value=0,
                ) or 0
                rs_due = _parse_strict_int(
                    raw_rs.get("due_at"),
                    f"Entry #{idx}.review_states[{rs_idx}].due_at",
                    min_value=0,
                )
                if rs_due is None:
                    continue
                rs_last = _parse_strict_int(
                    raw_rs.get("last_review_at"),
                    f"Entry #{idx}.review_states[{rs_idx}].last_review_at",
                    min_value=0,
                    allow_none=True,
                )
                parsed_states.append(
                    ImportedReviewState(
                        mode=rs_mode,
                        state=rs_state,
                        step=rs_step,
                        stability=rs_stab,
                        difficulty=rs_diff,
                        reps=rs_reps,
                        lapses=rs_lapses,
                        due_at=rs_due,
                        last_review_at=rs_last,
                    )
                )

        entries.append(
            ImportedEntry(
                old_id=old_id,
                text=canonical_text,
                definitions=tuple(clean_defs),
                example=clean_example,
                visit_count=visit_count,
                last_visit=last_visit,
                review_states=tuple(parsed_states),
            )
        )

    bookmark_id = _parse_strict_int(
        data.get("review_bookmark_entry_id"),
        "review_bookmark_entry_id",
        min_value=1,
        allow_none=True,
    )

    raw_notes = data.get("inbox_page_notes", [])
    if raw_notes is None:
        raw_notes = []
    if not isinstance(raw_notes, list):
        raise ValueError("'inbox_page_notes' must be a list.")
    if len(raw_notes) > MAX_IMPORT_PAGE_NOTES:
        raise ValueError(
            f"Too many inbox page notes in import file (max {MAX_IMPORT_PAGE_NOTES})."
        )

    page_notes: list[ImportedPageNote] = []
    for n_idx, raw_note in enumerate(raw_notes, start=1):
        if not isinstance(raw_note, dict):
            raise ValueError(f"Inbox page note #{n_idx} must be a JSON object.")
        raw_url = raw_note.get("url")
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise ValueError(f"Inbox page note #{n_idx}: 'url' must be a non-empty string.")
        try:
            canonical_url = normalize_page_url(raw_url)
        except ValueError as exc:
            raise ValueError(f"Inbox page note #{n_idx}: {exc}") from exc

        title = raw_note.get("title", "")
        if title is None:
            title = ""
        if not isinstance(title, str):
            raise ValueError(f"Inbox page note #{n_idx}: 'title' must be a string.")

        notes_md = raw_note.get("notes_md", "")
        if notes_md is None:
            notes_md = ""
        if not isinstance(notes_md, str):
            raise ValueError(f"Inbox page note #{n_idx}: 'notes_md' must be a string.")

        note_created = _parse_strict_int(
            raw_note.get("created_at"),
            f"Inbox page note #{n_idx}.created_at",
            min_value=0,
            allow_none=True,
        )
        note_updated = _parse_strict_int(
            raw_note.get("updated_at"),
            f"Inbox page note #{n_idx}.updated_at",
            min_value=0,
            allow_none=True,
        )

        raw_items = raw_note.get("items", [])
        if raw_items is None:
            raw_items = []
        if not isinstance(raw_items, list):
            raise ValueError(f"Inbox page note #{n_idx}: 'items' must be a list.")
        if len(raw_items) > MAX_IMPORT_ITEMS_PER_NOTE:
            raise ValueError(
                f"Inbox page note #{n_idx}: too many items (max {MAX_IMPORT_ITEMS_PER_NOTE})."
            )

        parsed_items: list[ImportedCaptureItem] = []
        for i_idx, raw_item in enumerate(raw_items, start=1):
            if not isinstance(raw_item, dict):
                raise ValueError(
                    f"Inbox page note #{n_idx}, item #{i_idx} must be a JSON object."
                )
            item_word = raw_item.get("word")
            if not isinstance(item_word, str) or not " ".join(item_word.split()):
                raise ValueError(
                    f"Inbox page note #{n_idx}, item #{i_idx}: 'word' must be a non-empty string."
                )
            item_ctx = raw_item.get("context", "")
            if item_ctx is None:
                item_ctx = ""
            if not isinstance(item_ctx, str):
                raise ValueError(
                    f"Inbox page note #{n_idx}, item #{i_idx}: 'context' must be a string."
                )
            item_def = raw_item.get("definition_text", "")
            if item_def is None:
                item_def = ""
            if not isinstance(item_def, str):
                raise ValueError(
                    f"Inbox page note #{n_idx}, item #{i_idx}: 'definition_text' must be a string."
                )
            ts_sec = _parse_strict_int(
                raw_item.get("timestamp_seconds"),
                f"Inbox page note #{n_idx}, item #{i_idx}.timestamp_seconds",
                min_value=0,
                allow_none=True,
            )
            prom_id = _parse_strict_int(
                raw_item.get("promoted_entry_id"),
                f"Inbox page note #{n_idx}, item #{i_idx}.promoted_entry_id",
                min_value=1,
                allow_none=True,
            )
            item_created = _parse_strict_int(
                raw_item.get("created_at"),
                f"Inbox page note #{n_idx}, item #{i_idx}.created_at",
                min_value=0,
                allow_none=True,
            )
            parsed_items.append(
                ImportedCaptureItem(
                    word=" ".join(item_word.split()),
                    context=" ".join(item_ctx.split()),
                    definition_text=item_def,
                    timestamp_seconds=ts_sec,
                    promoted_entry_id=prom_id,
                    created_at=item_created,
                )
            )

        page_notes.append(
            ImportedPageNote(
                url=canonical_url,
                title=title.strip(),
                notes_md=notes_md,
                created_at=note_created,
                updated_at=note_updated,
                items=tuple(parsed_items),
            )
        )

    return ParsedUserImport(
        entries=tuple(entries),
        page_notes=tuple(page_notes),
        review_bookmark_entry_id=bookmark_id,
    )
