import re
import urllib.parse
from dataclasses import dataclass
from functools import lru_cache

import requests

_MW_DICTIONARY_URLS = {
    "learners": "https://www.dictionaryapi.com/api/v3/references/learners/json/{word}?key={key}",
    "collegiate": "https://www.dictionaryapi.com/api/v3/references/collegiate/json/{word}?key={key}",
}
_VALID_WORD_RE = re.compile(r"^[a-zA-Z0-9'\-\s/]+$")
_DX_BLOCK_RE = re.compile(r"\{dx(?:_def|_ety)?\}.*?\{/dx(?:_def|_ety)?\}")
_LINK_TAG_RE = re.compile(
    r"\{(?:sx|a_link|d_link|i_link|et_link|mat|dxt)\|([^|}]+)(?:\|[^}]*)?\}"
)
_HOMOGRAPH_SUFFIX_RE = re.compile(r":\d+$")
_MW_MARKUP_RE = re.compile(r"\{[^}]+\}")
_MAX_SENSES = 6


class DictionaryError(RuntimeError):
    """Raised when the upstream Merriam-Webster Collegiate Dictionary API fails."""


@dataclass(frozen=True)
class DictionarySense:
    part_of_speech: str
    meaning: str
    headword: str


def _clean_mw_text(raw: str) -> str:
    """Convert Merriam-Webster Collegiate markup into clean plain text."""
    if not raw:
        return ""
    text = _DX_BLOCK_RE.sub("", raw)
    text = text.replace("{bc}", "")
    text = text.replace("{ldquo}", '"').replace("{rdquo}", '"')
    text = _LINK_TAG_RE.sub(
        lambda m: _HOMOGRAPH_SUFFIX_RE.sub("", m.group(1)).strip(), text
    )
    text = _MW_MARKUP_RE.sub("", text)
    text = " ".join(text.split()).strip(" :;")
    return text


def _iter_senses(sseq: list):
    """Yield sense dicts from an MW sseq list, handling sense, bs, and pseq wrappers."""
    for sense_group in sseq:
        if not isinstance(sense_group, list):
            continue
        for item in sense_group:
            if not isinstance(item, list) or len(item) < 2:
                continue
            tag, body = item[0], item[1]
            if tag == "sense" and isinstance(body, dict):
                yield body
            elif tag == "bs" and isinstance(body, dict):
                sense = body.get("sense")
                if isinstance(sense, dict):
                    yield sense
            elif tag == "pseq" and isinstance(body, list):
                yield from _iter_senses([body])


def _extract_def_texts(def_blocks: list, limit: int = 3) -> list[str]:
    """Extract clean plain-text sense definitions from MW def blocks."""
    out: list[str] = []
    for def_block in def_blocks:
        if not isinstance(def_block, dict):
            continue
        for sense in _iter_senses(def_block.get("sseq", [])):
            for dt_entry in sense.get("dt", []):
                if (
                    isinstance(dt_entry, list)
                    and len(dt_entry) >= 2
                    and dt_entry[0] == "text"
                    and isinstance(dt_entry[1], str)
                ):
                    cleaned = _clean_mw_text(dt_entry[1])
                    if cleaned:
                        out.append(cleaned)
                        if len(out) >= limit:
                            return out
                    break
    return out


def _normalize_phrase(text: str) -> str:
    return " ".join(text.replace("*", "").lower().split())


def _phrase_matches(query: str, candidate: str) -> bool:
    if not candidate:
        return False
    if candidate == query:
        return True
    # Handle leading "be " or possessive "one's" variations in idioms
    q_stripped = re.sub(r"^(?:be|to)\s+", "", query)
    c_stripped = re.sub(r"^(?:be|to)\s+", "", candidate)
    if q_stripped and q_stripped == c_stripped:
        return True
    return False


@lru_cache(maxsize=512)
def fetch_dictionary_senses(
    normalized_word: str, api_key: str, reference: str = "collegiate"
) -> tuple[DictionarySense, ...]:
    url_template = _MW_DICTIONARY_URLS.get(reference)
    if not url_template:
        raise ValueError(f"Unsupported Merriam-Webster reference: {reference!r}")
    encoded_word = urllib.parse.quote(normalized_word, safe="")
    url = url_template.format(word=encoded_word, key=api_key)
    try:
        response = requests.get(url, timeout=(5, 10))
    except requests.RequestException as error:
        raise DictionaryError("Merriam-Webster dictionary request failed") from error

    if response.status_code != 200:
        raise DictionaryError(
            f"Merriam-Webster dictionary returned HTTP {response.status_code}"
        )

    try:
        data = response.json()
    except ValueError as error:
        raise DictionaryError("Merriam-Webster dictionary returned invalid JSON") from error

    # MW returns a list of spelling suggestions (strings) when no exact entry exists.
    if not isinstance(data, list) or not data or isinstance(data[0], str):
        return ()

    dro_matches: list[DictionarySense] = []
    exact_matches: list[DictionarySense] = []
    stem_matches: list[DictionarySense] = []

    for entry in data:
        if not isinstance(entry, dict):
            continue
        meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
        meta_id = str(meta.get("id", "")).split(":")[0].strip()
        hw_raw = (
            entry.get("hwi", {}).get("hw", "")
            if isinstance(entry.get("hwi"), dict)
            else ""
        )
        hw_clean = hw_raw.replace("*", "").strip()
        hw_norm = _normalize_phrase(hw_clean)
        meta_id_norm = _normalize_phrase(meta_id)
        display_hw = hw_clean or meta_id or normalized_word
        pos = str(entry.get("fl", "") or "").strip()

        stems = {
            _normalize_phrase(s)
            for s in meta.get("stems", [])
            if isinstance(s, str) and s.strip()
        }

        # 1. Check defined run-ons (dros) for idioms/phrasal expressions
        matched_dro = False
        for dro in entry.get("dros", []) or []:
            if not isinstance(dro, dict):
                continue
            drp_raw = str(dro.get("drp", "") or "").replace("*", "").strip()
            drp_norm = _normalize_phrase(drp_raw)
            if _phrase_matches(normalized_word, drp_norm):
                texts = _extract_def_texts(dro.get("def", []) or [], limit=3)
                for meaning in texts:
                    dro_matches.append(
                        DictionarySense(
                            part_of_speech="idiom",
                            meaning=meaning,
                            headword=drp_raw or display_hw,
                        )
                    )
                if texts:
                    matched_dro = True

        if matched_dro:
            continue

        shortdefs = [
            s.strip()
            for s in (entry.get("shortdef") or [])
            if isinstance(s, str) and s.strip()
        ]
        if not shortdefs:
            continue

        is_exact = hw_norm == normalized_word or meta_id_norm == normalized_word
        is_stem = normalized_word in stems

        if not is_exact and not is_stem:
            continue

        bucket = exact_matches if is_exact else stem_matches
        for meaning in shortdefs[:3]:
            bucket.append(
                DictionarySense(
                    part_of_speech=pos,
                    meaning=meaning,
                    headword=display_hw,
                )
            )

    combined = dro_matches + exact_matches + stem_matches
    seen: set[tuple[str, str]] = set()
    deduped: list[DictionarySense] = []
    for sense in combined:
        key = (sense.part_of_speech.lower(), sense.meaning.lower())
        if key in seen:
            continue
        seen.add(key)
        deduped.append(sense)
        if len(deduped) >= _MAX_SENSES:
            break

    return tuple(deduped)


def lookup_dictionary(
    word: str, api_key: str, reference: str = "collegiate"
) -> tuple[DictionarySense, ...]:
    normalized = " ".join(word.split()).lower()
    if not normalized or not _VALID_WORD_RE.match(normalized):
        return ()
    clean_key = api_key.strip()
    if not clean_key:
        return ()
    return fetch_dictionary_senses(normalized, clean_key, reference=reference)
