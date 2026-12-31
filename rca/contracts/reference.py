"""The details of a paper that a reference to it needs (step 74a)."""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Collection
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

ReferenceType = Literal[
    "article", "inproceedings", "book", "incollection", "thesis", "report", "misc"
]
MOST_AUTHORS = 10_000  # an experiment in physics had 5,154
LONGEST_NAME = 300
AUTHOR = r"^\{?[^,]*\w"  # a family name, with a letter in it
# Those of HTML, MathML and JATS: "vector<int>" and "k<n and m>n" are words.
_TAG = re.compile(
    r"</?(?:[biup]|em|strong|su[bp]|scp?|tt|br|span|font|(?:mml|jats):[\w-]+"
    r"|m(?:ath|[ions]|text|row|su[bp]|subsup|over|under|frac|sqrt|style|space))"
    r"(?:\s+[\w:.-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*\s*/?>",
    re.I,
)
_NO_WORD = re.compile(r"[^\w+#]+|_+")  # C++ and C# are two languages
_SMALL_WORDS = frozenset("a an the on of in for to and or with from by at is are how what".split())
_LETTERS = str.maketrans(
    {"ø": "o", "ł": "l", "ß": "ss", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "þ": "th", "ı": "i"}
)


def in_one_line(value: object) -> object:
    """Text without line ends, half characters and what is not seen."""
    if not isinstance(value, str):
        return value
    seen = "".join(
        " " if char.isspace() else char
        for char in value
        if char.isspace() or unicodedata.category(char) not in ("Cc", "Cf", "Cs")
    )
    return unicodedata.normalize("NFC", " ".join(seen.split()))


def as_text(value: object) -> str:
    """Words of a record from outside; "" when it is no text."""
    return str(in_one_line(value)) if isinstance(value, str) else ""


def without_markup(value: object) -> str:
    """The same of a record that has HTML in it, which some publishers escape once more."""
    text = html.unescape(html.unescape(value)) if isinstance(value, str) else ""
    return as_text(_TAG.sub("", text))


def _line(longest: int, **more: Any) -> Any:
    return Annotated[str, BeforeValidator(in_one_line), Field(max_length=longest, **more)]


class Reference(BaseModel):
    """What is not known is ""; it is never guessed."""

    # A later version can keep more than this one knows.
    model_config = ConfigDict(extra="ignore")

    type: ReferenceType = "misc"
    title: _line(1000) = ""
    # "Family, Given" or "Family, Jr, Given"; without a comma, or in braces, it is that of an
    # institution.
    authors: list[_line(LONGEST_NAME, pattern=AUTHOR)] = Field(
        default_factory=list, max_length=MOST_AUTHORS
    )
    year: _line(4, pattern=r"^([12][0-9]{3})?$") = ""
    venue: _line(500) = ""
    volume: _line(50) = ""
    number: _line(50) = ""
    pages: _line(50) = ""
    publisher: _line(300) = ""
    doi: _line(300, pattern=r"^(10\.[0-9]{4,9}/\S+)?$") = ""
    arxiv: _line(40, pattern=r"^([0-9]{4}\.[0-9]{4,5}|[A-Za-z.-]+/[0-9]{7})?$") = ""
    url: _line(2000, pattern=r"^(https?://\S+)?$") = ""
    # What \cite names it by. "": to be given one.
    key: _line(100, pattern=r"^[A-Za-z0-9_:.+/-]*$") = ""

    def is_empty(self) -> bool:
        return not any(self.model_dump(exclude={"type"}).values())


def letters_of(text: str) -> str:
    """Only its letters, digits, + and #, in lower case and without accents."""
    plain = unicodedata.normalize("NFKD", text.casefold().translate(_LETTERS))
    return _NO_WORD.sub("", "".join(char for char in plain if not unicodedata.combining(char)))


def is_same_title(one: str, other: str) -> bool:
    """Whether two titles name one paper: the same letters. Not when one goes on where the other
    ends: that can be "Part II", or the paper of somebody else."""
    return bool(letters_of(one)) and letters_of(one) == letters_of(other)


def new_key(reference: Reference, title: str, taken: Collection[str]) -> str:
    """As Google Scholar makes them: family name, year, first word of the title. `taken`: in lower
    case, because BibTeX does not tell capitals from others."""

    def plain(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", letters_of(text))

    words = [plain(word) for word in re.split(r"[^\w]+", reference.title or title)]
    word = next((word for word in words if word and word not in _SMALL_WORDS), "")
    family = plain(reference.authors[0].split(",")[0]) if reference.authors else ""
    whole = f"{family[:40]}{reference.year}{word[:40]}" or "paper"
    ends = ["", *"bcdefghijklmnopqrstuvwxyz"]
    ends += [f"-{number}" for number in range(27, len(taken) + 28)]
    return next(whole + end for end in ends if (whole + end) not in taken)
