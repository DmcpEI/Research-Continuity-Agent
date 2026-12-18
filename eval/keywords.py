"""Expected-keyword matching for eval answers (step 32).

Kept apart from eval/harness.py so the scorecard can rescore stored answers without importing
the answer pipeline.
"""

from __future__ import annotations

import re
import unicodedata

# A number keeps its decimals, thousands, fraction and percent sign: "80%" is not "80 trials".
_WORD = re.compile(r"\d+(?:[.,/]\d+)*%?|[^\W_]+")
_LETTER_OR_DIGIT = r"[^\W_]"


def _stem(word: str) -> str:
    # ponytail: suffix stripping, not a real stemmer; enough for plurals and -ing/-ed forms.
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if suffix == "s" and word.endswith("ss"):
            continue
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _words(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(unicodedata.normalize("NFKC", text).casefold())]


def _contains_words(answer_words: list[str], keyword: str) -> bool:
    words = _words(keyword)
    n = len(words)
    return n > 0 and any(answer_words[i : i + n] == words for i in range(len(answer_words) - n + 1))


def _starts_a_word(folded_answer: str, keyword: str) -> bool:
    """The keyword where a word starts ("free space" in "free spaces", "interactive" in
    "interactively"). A short or number-final keyword must also end a word: "no" is not "not",
    "6" is not "16", "17.9" is not "17.95"."""
    kw = keyword.casefold()
    whole = len(kw) < 4 or kw[-1].isdigit()
    pattern = f"(?<!{_LETTER_OR_DIGIT}){re.escape(kw)}" + (
        f"(?!{_LETTER_OR_DIGIT})" if whole else ""
    )
    return re.search(pattern, folded_answer) is not None


def keyword_matches(answer: str, expected_keywords: list[str]) -> tuple[list[str], list[str]]:
    """A keyword matches at the start of a word, or as its words in order ignoring hyphens,
    punctuation and simple word endings ("parallel-jaw grippers" for "parallel jaw gripper",
    "monitors" for "monitoring"). It never matches inside a word ("HM" in "algorithm")."""
    folded = answer.casefold()
    answer_words = _words(answer)
    matched = [
        keyword
        for keyword in expected_keywords
        if _starts_a_word(folded, keyword) or _contains_words(answer_words, keyword)
    ]
    missing = [keyword for keyword in expected_keywords if keyword not in matched]
    return matched, missing
