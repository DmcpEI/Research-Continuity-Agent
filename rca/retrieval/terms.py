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
