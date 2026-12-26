"""What in the library is the user's own, and when a question asks for it (step 66b)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Literal

from rca.retrieval.terms import query_terms, term_in_text

# Where a question looks: None is everything.
Scope = Literal["papers", "notes"]

# What the user kept about a paper has the paper's ID and a mark: "src:pdf/a#highlight-3f..".
_OF_PAPER = "#"
# ponytail: ranked one by one for each question; an index of their own when hundreds are usual.
MOST_KEPT = 60
_PART = 1200  # characters of "My notes" in one passage, as a chunk

# "I", "my", "me": also in Portuguese, where the verb alone says it ("fiz", "tenho", "testei").
_FIRST_PERSON = re.compile(
    r"\b(?:I|I['’](?:m|ve|d|ll)|(?i:my|me|myself|we|our)"
    r"|[Ee]u|(?i:meus?|minhas?|fiz|tenho|tive|estou|fui)|(?!nuclei\b)[a-zç]{3,}ei)\b"
)
# The user is in the question, but not what it is about: how to do something, what to read, papers
# they collected. Or it is no person at all: a quoted title ("Do As I Can"), "Type I error".
_NOT_ABOUT_ME = re.compile(
    r"[\"“][^\"”]*[\"”]|\b(?:type|phase|stage|part|class|level|table|section|appendix)\s+I\b"
    r"|\b(?:(?:how\s+do|should|can|could|would|may|must|shall)\s+(?:I|we)"
    r"|(?:tell|show|give|explain|help|let|remind)\s+me"
    r"|(?:my|our|meus|minhas?|a\s+minha)\s+(?:[\w-]+\s+)?"
    r"(?:papers|library|articles|documents|collection|pdfs|artigos|biblioteca))\b",
    re.IGNORECASE,
)
_ASKS_PAPERS = re.compile(
    r"\b(?:(?:the|my|our|these|those|other|which|what|do|of)\s+(?:papers|articles|studies)"
    r"|(?:the|existing|published)\s+(?:literature|research)|(?:os|meus)\s+artigos)\b",
    re.IGNORECASE,
)
_ASKS_NOTES = re.compile(
    r"\b(?:my|our|minhas)\s+(?:\w+\s+)?(?:notes?|highlights?|notas)\b", re.IGNORECASE
)


def is_own(node_id: str) -> bool:
    """Whether the user wrote it: everything but the passages of papers."""
    return _OF_PAPER in node_id or not node_id.startswith(("src:pdf/", "chk:pdf/"))


def paper_of(node_id: str) -> str:
    """The ID without the mark of what the user kept about the paper."""
    return node_id.split(_OF_PAPER, 1)[0]


def asks_about_me(question: str) -> bool:
    """Whether a question is about what the user did, thought or wrote down."""
    return bool(
        _ASKS_NOTES.search(question) or _FIRST_PERSON.search(_NOT_ABOUT_ME.sub(" ", question))
    )


_WEEKS = re.compile(
    r"\b(?:weeks?|semanas?)\s+(\d{1,3})(?:\s*(?:[-–—,&]|to|and|a|e)\s*(\d{1,3})\b)?", re.IGNORECASE
)


def weeks_of(text: str) -> set[int]:
    """The weeks a text names: "Weeks 7-8" is 7 and 8."""
    found: set[int] = set()
    for first, last in _WEEKS.findall(text):
        found |= {int(first)} | set(range(int(first), int(last or first) + 1))
    return found


def asks_for_papers(question: str) -> bool:
    """Whether it asks what papers say, so that a note is no answer ("What do the papers say")."""
    return bool(_ASKS_PAPERS.search(question)) and not asks_about_me(question)


def kept_passages(
    highlights: Iterable[dict[str, Any]], notes: Iterable[dict[str, Any]], with_plain: bool
) -> list[dict[str, Any]]:
    """What the user kept about papers, as passages: each highlight with its note, and "My notes"
    in parts. `with_plain`: also highlights without a note, which only repeat the paper."""
    found = []
    for row in highlights:
        if row["note"].strip() or with_plain:
            words = " ".join(row["text"].split())
            as_kind = "as important" if row["kind"] == "important" else f"as a {row['kind']}"
            note = row["note"].strip()
            found.append(
                {
                    "id": f"{row['source_id']}{_OF_PAPER}highlight-{row['id']}",
                    "title": row["title"],
                    "under": f"Highlighted {as_kind} on page {row['first_page']}",
                    # Whose words: else the paper's results are told as the user's.
                    "text": f"The paper's words: “{words}”"
                    + (f"\nThe user's note on these words: {note}" if note else ""),
                    "words": words,
                    "note": note,
                    "page_start": row["first_page"],
                    "page_end": row["last_page"],
                }
            )
    for row in notes:
        for number, part in enumerate(_parts(row["notes"].strip())):
            found.append(
                {
                    "id": f"{row['source_id']}{_OF_PAPER}notes-{number}",
                    "title": row["title"],
                    "under": "Notes on this paper",
                    "text": part,
                }
            )
    return found


def _parts(text: str) -> list[str]:
    parts: list[str] = []
    while text:
        cut = len(text)
        if cut > _PART:
            cut = max(text.rfind("\n", _PART // 2, _PART), text.rfind(" ", _PART // 2, _PART))
            cut = cut if cut > 0 else _PART
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return parts


def nearest_by_words(
    passages: list[dict[str, Any]], question: str, stopwords: Iterable[str]
) -> list[dict[str, Any]]:
    """All of them, or the MOST_KEPT that share most words with the question."""
    if len(passages) <= MOST_KEPT:
        return passages
    terms = set(query_terms(question, frozenset(stopwords)))
    return sorted(
        passages,
        key=lambda p: (
            -sum(term_in_text(term, f"{p['under']} {p['title']} {p['text']}") for term in terms)
        ),
    )[:MOST_KEPT]
