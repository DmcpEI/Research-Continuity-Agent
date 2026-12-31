"""What in the library is the user's own, and when a question asks for it (step 66b)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Literal

from rca.extractors.note_sections import MONTH
from rca.retrieval.terms import query_terms, term_in_text

# Where a question looks: None is everything.
Scope = Literal["papers", "notes"]

# What the user kept about a paper has the paper's ID and a mark: "src:pdf/a#highlight-3f..".
_OF_PAPER = "#"
# ponytail: ranked one by one for each question; an index of their own when hundreds are usual.
MOST_KEPT = 60
_PART = 1200  # characters of "My notes" in one passage, as a chunk

# "I", "my", "me": also in Portuguese, where the verb alone says it ("fiz", "testei", "fizemos").
_FIRST_PERSON = re.compile(
    r"\b(?:I|I['’](?:m|ve|d|ll)|(?i:my|me|myself|we|our)"
    r"|[Ee]u|(?i:meus?|minhas?|noss[ao]s?|fiz|tenho|tive|estou|fui)"
    r"|(?:decid|escrev|aprend|defin|descobr|corr|escolh|percebi?|consegu)i|li(?!-)"
    r"|(?!nuclei\b)[a-zç]{3,}ei|[a-zç]{2,}[aáei]mos)\b"
)
# The user is in the question, but not what it is about: how to do something, what to read, papers
# they collected, what they want explained. Or it is no person at all: a quoted title ("Do As I
# Can"), "Type I error".
_NOT_ABOUT_ME = re.compile(
    r"[\"“][^\"“”]{0,300}[\"”]"
    r"|\b(?:type|phase|stage|part|class|level|table|section|appendix)\s+I\b"
    r"|\b(?:(?:how\s+do|should|can|could|would|may|must|shall)\s+(?:I|we)"
    r"|do\s+(?:I|we)\s+need\s+an?|do\s+we\s+know|I(?:\s+do\s+not|\s+don['’]t)\s+(?:understand|get)"
    r"|(?<!did )I(?:['’]m|\s+am)\s+trying\s+to|(?<!did )I(?:['’]d\s+like|\s+(?:want|need))\s+to"
    r"\s+(?:know|understand|learn)"
    r"|(?:tell|show|give|explain|help|let|remind)\s+me|for\s+me(?=\s*(?:[.,?!]|$))"
    r"|[a-zà-ú]+-me|podemos|devemos|sabemos"
    r"|(?:my|our|meus|nossos|minhas?|a\s+minha)\s+(?:[\w-]+\s+)?"
    r"(?:papers|library|articles|documents|collection|pdfs|artigos|biblioteca))\b",
    re.IGNORECASE,
)
# Only when it asks what papers say, or about "my papers". "Which papers are on the reading list" or "When is the
# literature review due" a note may answer, so there notes stay in.
_ASKS_PAPERS = re.compile(
    r"\b(?:papers|articles|studies|literature|research)\s+"
    r"(?:say|report|show|suggest|find|claim|conclude|recommend|propose|describe)s?\b"
    r"|\baccording\s+to\s+(?:the\s+)?(?:papers|literature)\b"
    r"|\b(?:my|our|meus|nossos)\s+(?:papers|articles|artigos)\b"
    r"|\bdizem\s+os\s+(?:meus\s+)?artigos\b",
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


def source_of(node_id: str) -> str:
    """The source a passage is of: "src:pdf/a" for "chk:pdf/a:0001"."""
    return re.sub(r"^chk:(.*?)(?::\d+)?$", r"src:\1", paper_of(node_id))


def written_in(node_id: str) -> str:
    """What a passage is of and who wrote it: a highlight, and the user's notes on a paper, are not
    the paper, though they have its ID (step 68a)."""
    if _OF_PAPER in node_id:
        return re.sub(rf"({_OF_PAPER}notes)-\d+$", r"\1", node_id)
    return source_of(node_id)


def asks_about_me(question: str) -> bool:
    """Whether a question is about what the user did, thought or wrote down."""
    return bool(
        _ASKS_NOTES.search(question) or _FIRST_PERSON.search(_NOT_ABOUT_ME.sub(" ", question))
    )


# "Week 3 - 12 May" and "Week 3 - 14/03/2026" have a date behind the week, no second week.
_WEEKS = re.compile(
    r"\b(?:week|semana)(s?)\s*#?(\d{1,3})\b"
    rf"((?:\s*(?:[-–—/,&]|to|and|a|e)\s*\d{{1,3}}(?![\w%]|[./]\d|-\d+-|\s*(?:de\s+|of\s+)?{MONTH}))*)",
    re.IGNORECASE,
)
_NEXT_WEEK = re.compile(r"([^\s\d]+)\s*(\d+)")


def weeks_of(text: str) -> set[int]:
    """The weeks a text names: "Weeks 7-8" is 7 and 8, and so is "weeks 7 and 8"."""
    found: set[int] = set()
    for plural, first, others in _WEEKS.findall(text):
        last = int(first)
        found.add(last)
        for between, number in _NEXT_WEEK.findall(others):
            if between.lower() in {",", "&", "and", "e"}:
                if not plural:  # "Week 3, 5 papers read"
                    break
                found.add(int(number))
            else:
                found |= set(range(last, int(number) + 1))
            last = int(number)
    return found


def asks_for_papers(question: str) -> bool:
    """Whether it asks what papers say, so that a note is no answer ("What do the papers say")."""
    return bool(_ASKS_PAPERS.search(question)) and not asks_about_me(question)


# How a category that RCA comes with is said; one with the user's name is quoted.
_AS_KIND = {
    "Important": "as important",
    "Method": "as a method",
    "Result": "as a result",
    "Limitation": "as a limitation",
}


def highlighted(name: str, page: int | None) -> str:
    """What stands above the words of a highlight; no page when they are not found any more."""
    as_kind = _AS_KIND.get(name, f"as “{name}”")
    where = f"on page {page}" if page else "in an earlier version of the PDF"
    return f"Highlighted {as_kind} {where}"


def kept_passages(
    highlights: Iterable[dict[str, Any]], notes: Iterable[dict[str, Any]], with_plain: bool
) -> list[dict[str, Any]]:
    """What the user kept about papers, as passages: each highlight with its note, and "My notes"
    in parts. `with_plain`: also highlights without a note, which only repeat the paper."""
    found = []
    for row in highlights:
        if row["note"].strip() or with_plain:
            words = " ".join(row["text"].split())
            note = row["note"].strip()
            found.append(
                {
                    "id": f"{row['source_id']}{_OF_PAPER}highlight-{row['id']}",
                    "title": row["title"],
                    "under": highlighted(row["kind_name"], row["first_page"]),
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
    passages: list[dict[str, Any]],
    question: str,
    stopwords: Iterable[str],
    most: int = MOST_KEPT,
) -> list[dict[str, Any]]:
    """All of them, or the `most` that share most words with the question."""
    if len(passages) <= most:
        return passages
    terms = set(query_terms(question, frozenset(stopwords)))
    return sorted(
        passages,
        key=lambda p: (
            -sum(term_in_text(term, f"{p['under']} {p['title']} {p['text']}") for term in terms)
        ),
    )[:most]
