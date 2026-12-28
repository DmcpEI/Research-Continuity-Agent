"""Which passage a cited statement is from (step 66c).

A small model often gives the number of the passage before or after the right one. The words of the
statement tell: the passage it is from holds most of them, the one it names next to none. This only
moves a citation to another passage the model has read; whether that passage says the same is not
checked here (docs/EVAL.md, "Citation Support Labels": no check of that passed its bar).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

# A cited passage is weak when it holds under half of what the best one holds, and clearly less.
_WEAK, _CLEARLY_LESS = 0.5, 0.2
# Two shared words say little: "Falcon: 86%" stays as it is.
_FEWEST_WORDS = 3

_WORD = re.compile(r"\d+(?:\.\d+)?|[^\W\d_][\w'’-]*")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_COMMON = frozenset(
    # English
    "the and for are was were been with from its this that these those which who what when where "
    "why how not but also into than then their they you your did does can could would should may "
    "might has have had will shall based provided context note noted notes paper papers user "
    # Portuguese
    "uma dos das nos nas para por com que aos sua seu foi são ser está você deve mais como não "
    "nota notas artigo artigos".split()
)
_SENTENCE_START = re.compile(r"(?<=[.!?;])\s+")
# "... comes from Table II", "as stated in block [[3]]": about where something stands, and those
# words are in every passage with a table.
_NAMES_A_PLACE = re.compile(
    r"\b(?:tables?|tabelas?|fig(?:ures?|uras?|s?\.)|eq(?:uations?|s?\.)|algorithms?|sections?)"
    r"\s*(?:\d|[IVX]+\b)|\b(?:blocks?|passages?|sources?|blocos?)\W*$",
    re.IGNORECASE,
)


def _words(text: str) -> set[str]:
    """Its telling words by their first letters, so that "grasping" is found in "grasps"."""
    found = set()
    for word in _WORD.findall(_THOUSANDS.sub("", text).casefold()):
        if word[0].isdigit():
            found.add(word)
        elif word not in _COMMON:
            found |= {part[:6] for part in (word, *word.split("-")) if len(part) > 2}
    return found


def better_passage(statement: str, cited: Sequence[int], passages: Sequence[str]) -> int | None:
    """The place in `passages` of the one the statement is from, or None when what it cites
    (places too) may stand: a cited passage holds enough of its words, or none holds many. `cited`
    is empty when it cites a number no passage has."""
    statement = _SENTENCE_START.split(statement.strip())[-1]
    if _NAMES_A_PLACE.search(statement):
        return None
    words = _words(statement)
    held = [words & _words(passage) for passage in passages]
    # A word that is in few of the passages tells more, and a number twice as much.
    seen = Counter(word for some in held for word in some)
    weight = {
        word: math.log(1 + len(passages) / count) * (2 if word[0].isdigit() else 1)
        for word, count in seen.items()
    }
    total = sum(weight.values())
    if not total:
        return None
    shares = [sum(weight[word] for word in some) / total for some in held]
    best = max(range(len(shares)), key=shares.__getitem__)
    if len(held[best]) < max(_FEWEST_WORDS, len(words) / 3):
        return None  # another language, or the model's own words
    most = max((shares[place] for place in cited), default=0.0)
    is_weak = most < _WEAK * shares[best] and shares[best] - most >= _CLEARLY_LESS
    return best if is_weak else None
