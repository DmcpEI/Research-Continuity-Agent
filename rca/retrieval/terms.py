"""Query terms for lexical retrieval, and how one matches a passage (step 35).

Used by `RetrieveFlow`'s lexical score and `GraphStore`'s full-text query, so both read a
question the same way.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache

_TOKEN = re.compile(r"[a-z0-9][a-z0-9+_.-]*")
# "Table 3", "Fig. 2", "Eq. 4": kept as one term, the number alone says nothing.
_REFERENCE = re.compile(
    r"\b(table|figure|fig|section|sec|eq|equation|listing|appendix)\.?\s+([a-z]?\d+[a-z]?)\b"
)
_REFERENCE_NAMES = {
    "table",
    "figure",
    "fig",
    "section",
    "sec",
    "eq",
    "equation",
    "listing",
    "appendix",
}
_PARTS = re.compile(r"[a-z0-9]+")
# What PDFs and authors put between the parts of one identifier: YOLO+VLM, YOLO + VLM, YOLO–VLM,
# YOLOVLM. A dot only when no space follows, so "YOLO. VLM" (two sentences) is not YOLO+VLM.
_SEPARATOR = r"(?:\s*[+\-\u2010-\u2015_/]\s*|\.(?!\s)|\s+)?"
_JOINERS = re.compile(r"[+_.\-/]")
# An identifier with letters and digits this long may be glued to the word before it by PDF text
# extraction ("InSelfCheckoutEasy2"). Shorter ones, or joined words without a digit ("on-device"),
# matched inside unrelated words ("llama3" in "ollama3", "on-device" in "region devices").
_GLUED_MIN_LENGTH = 8


def query_terms(query: str, stopwords: Iterable[str]) -> list[str]:
    """Distinct lower-case terms in question order: words of 3+ characters, 2-character ones
    with a letter and a digit (V4, F1, 3D), and references like "table 3"."""
    stop = set(stopwords)
    text = query.lower()
    terms = [f"{name} {number}" for name, number in _REFERENCE.findall(text)]
    for token in _TOKEN.findall(text):
        token = token.rstrip("_.-")  # sentence punctuation: "V4." is "v4"; C++ keeps its "+"
        if token in stop:
            continue
        short_identifier = (
            len(token) == 2 and token.isalnum() and not token.isalpha() and not token.isdigit()
        )
        if len(token) >= 3 or short_identifier:
            terms.append(token)
    return list(dict.fromkeys(terms))


# Before a word whose capital says nothing: a sentence start (not after "vs." or "e.g."), or
# 'In , What' (a paper's name taken out of "In the X paper, What").
_SENTENCE_START = re.compile(
    r"(?:^|(?<!\bvs)(?<!\be\.g)(?<!\bi\.e)\.|[?!:;])\W*(?:in\s*,\W*)?$", re.I
)


def name_terms(query: str, stopwords: Iterable[str]) -> list[str]:
    """The query terms written as a name: with a digit, or somewhere with a capital after the
    first letter (UniMiSS, DVA) or a first capital where no sentence starts (Kinect). A question
    all in capitals or in Title Case has only names."""

    def is_name(found: re.Match[str]) -> bool:
        written, start = found.group(), found.start()
        if any(ch.isupper() for ch in written[1:]):
            return True
        # The last characters are enough, and keep a long question of punctuation fast.
        before = query[:start] if start <= 40 else "x" + query[start - 40 : start]
        return written[0].isupper() and not _SENTENCE_START.search(before)

    return [
        term
        for term in query_terms(query, stopwords)
        if any(ch.isdigit() for ch in term)
        or any(map(is_name, re.finditer(rf"(?<![A-Za-z0-9]){re.escape(term)}", query, re.I)))
    ]


def is_identifier(term: str) -> bool:
    """A term with a digit or a joiner (v4, yolo+vlm, table 3): written in many ways."""
    return any(ch.isdigit() for ch in term) or bool(_JOINERS.search(term))


@lru_cache(maxsize=4096)
def _pattern(term: str) -> re.Pattern[str]:
    parts = _PARTS.findall(term)
    compact = "".join(parts)
    if not any(ch.isalpha() for ch in compact) or term.endswith("+"):
        # Numbers (1.5 is not "1-5" or "1/5") and C++, g++: only as written.
        return re.compile(r"(?<![a-z0-9.])" + re.escape(term) + r"(?![a-z0-9+]|\.\d)")
    glued = (
        len(compact) >= _GLUED_MIN_LENGTH
        and any(ch.isdigit() for ch in compact)
        and not compact.isdigit()
    )
    # A reference ("table 3") is a closed list of names, safe to find glued: "inTable 3".
    reference = len(parts) == 2 and parts[0] in _REFERENCE_NAMES and parts[1][:1].isdigit()
    before = "" if glued or reference else r"(?<![a-z0-9])"
    if compact[-1:].isdigit():
        after = r"(?!\d)"  # v4 is not v40; "SelfCheckoutEasy2it" (glued) still matches
    elif glued:
        after = ""
    else:
        after = r"(?![a-z0-9])"
    body = re.escape(parts[0])
    for previous, part in zip(parts, parts[1:]):
        # "Fig. 2", "Eq. 4": a reference name may end with a dot and a space.
        separator = r"\.?\s*" if previous in _REFERENCE_NAMES else _SEPARATOR
        body += separator + re.escape(part)
    return re.compile(before + body + after)


def term_in_text(term: str, text: str) -> bool:
    """Whether the term occurs in the text, case ignored. A term's parts may be joined by spaces,
    + - – _ . / or nothing; ordinary words match whole words only."""
    if not _PARTS.search(term):
        return False
    return _pattern(term).search(text.lower()) is not None


# Step 36: up to this much text before the first matched term, cut at a sentence start when one
# is there, so the window starts where the passage does rather than mid-sentence.
_WINDOW_LEAD = 60
_SENTENCE_END = re.compile(r"[.!?;:]\s|\n")


def query_window(terms: set[str], text: str, size: int = 240) -> str:
    """The `size` characters of `text` holding the most distinct question terms (the earliest such
    stretch), or its opening when none occurs. What the reranker reads of a long chunk."""
    lower = text.lower()
    if len(lower) != len(text):  # "İ" lower-cases to two characters: keep offsets aligned
        lower = "".join(ch.lower() if len(ch.lower()) == 1 else ch for ch in text)
    hits = sorted(
        (match.start(), match.end(), term)
        for term in terms
        if _PARTS.search(term)
        for match in _pattern(term).finditer(lower)
    )
    if not hits:
        return text[:size]
    reach = size - _WINDOW_LEAD
    best_start, best_count = hits[0][0], 0
    for i, (first, _, _) in enumerate(hits):
        seen = set()
        for start, end, term in hits[i:]:
            if start > first + reach:
                break  # sorted by start: nothing later fits
            if end <= first + reach:
                seen.add(term)
        if len(seen) > best_count:  # strictly more: ties keep the earlier stretch
            best_start, best_count = first, len(seen)
    start = max(0, best_start - _WINDOW_LEAD)
    lead = _SENTENCE_END.search(text, start, best_start)
    if lead is not None:
        *_, lead = _SENTENCE_END.finditer(text, start, best_start)  # the last sentence end
        start = lead.end()
    # Near the end of the chunk, start earlier rather than read less than `size` characters.
    start = max(0, min(start, len(text) - size))
    return text[start : start + size]
