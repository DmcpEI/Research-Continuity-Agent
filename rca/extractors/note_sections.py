"""Which part of a note a passage comes from: "Dissertation › Week 7-8 › Work" (step 66b).

Notes are often kept without any markup: a week, or "What to do", is a line of its own above a
list. A passage that starts in the middle of a week does not say which one, so neither the search
nor the model can tell. Read from the text alone:

- a Markdown heading, at its own level;
- a line that is a time ("Week 7-8", "2026-03-04", "Day 3"), above what follows until the next;
- a short line of its own with a time below it ("Dissertation", then "Week 1"), above the times,
  unless it comes back elsewhere ("Notes", left empty at the end of a week);
- any other short line of its own above a list or another heading ("What to do"), below them.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

_MARKDOWN = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_MONTH = (
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|fev|abr|mai|ago|set|out|dez)[a-zç]*\.?"
)
_TIME = re.compile(
    r"^(?:(?:week|day|month|sprint|semana|dia|mês|mes)s?\s*\d+(?:\s*(?:-|–|to|a|/)\s*\d+)?"
    r"|\d{4}-\d\d(?:-\d\d)?|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:de\s+|of\s+)?{_MONTH}(?:\s+(?:de\s+)?\d{{4}})?"
    rf"|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?)\b[^.!?]{{0,40}}$",
    re.IGNORECASE,
)
_LIST_ITEM = re.compile(r"^(?:[*+•-]\s|\d+[.)]\s|>|\||```|[*+-]$)")
_BOLD = re.compile(r"^(\*\*|__)([^*_]+)\1:?$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_MAX_HEADING = 60  # characters

_PART, _PERIOD, _TOPIC = 7, 8, 9  # below the six levels of Markdown


@dataclass(frozen=True, slots=True)
class NoteSection:
    start: int  # of the heading line, in the text of the note
    level: int
    heading: str


def _bare(line: str) -> str:
    """The line without what makes it bold, or the colon at its end."""
    bold = _BOLD.match(line)
    return (bold.group(2) if bold else line).rstrip(": ")


def _is_short_line(line: str) -> bool:
    return (
        0 < len(line) <= _MAX_HEADING
        and not _LIST_ITEM.match(line)
        and line[0].isupper()
        and line[-1] not in ".!?,;"
        and "http" not in line
        and ": " not in line  # "Attendees: User A"
        and len(line.split()) <= 8
    )


def note_sections(text: str) -> list[NoteSection]:
    """The headings of a note, in order."""
    lines: list[tuple[int, str, bool]] = []  # (offset, line, is indented); none of code
    offset, in_code = 0, False
    for raw in text.split("\n"):
        if _FENCE.match(raw):
            in_code = not in_code
        elif not in_code and raw.strip():
            lines.append((offset, raw.strip(), raw[:1].isspace()))
        offset += len(raw) + 1

    times_seen = Counter(_bare(line) for _, line, _ in lines)
    found: list[NoteSection] = []
    follows: str | None = None  # what the line after this one is
    for start, line, is_indented in reversed(lines):
        markdown = _MARKDOWN.match(line)
        bare = _bare(line)
        kind = None
        if markdown and markdown.group(2):
            kind = "markdown"
            found.append(NoteSection(start, len(markdown.group(1)), markdown.group(2)))
        elif _TIME.match(bare) and not is_indented:
            kind = "period"
            found.append(NoteSection(start, _PERIOD, bare))
        elif is_indented or not _is_short_line(bare):
            kind = "item" if _LIST_ITEM.match(line) else None
        elif follows is not None or start == lines[-1][0]:
            kind = "part" if follows == "period" and times_seen[bare] == 1 else "topic"
            found.append(NoteSection(start, _PART if kind == "part" else _TOPIC, bare))
        follows = kind
    found.reverse()
    return found


def period_starts(text: str, sections: list[NoteSection]) -> list[int]:
    """Where a new time begins, with the headings right above it: no passage holds two weeks."""
    starts = []
    for index, section in enumerate(sections):
        if not _TIME.match(section.heading):
            continue
        start = section.start
        for above in reversed(sections[:index]):
            if above.level >= section.level or "\n" in text[above.start : start].strip():
                break
            start = above.start
        starts.append(start)
    return starts


def heading_path(text: str, sections: list[NoteSection], start: int) -> list[str]:
    """The headings a passage starting here is under, the outermost first. One that opens with a
    part and its first week is of that week; the topics below come one after the other in it."""
    above: list[NoteSection] = []
    for section in sections:
        if section.start > start and (
            section.level > _PERIOD
            or above[-1:] == []
            or above[-1].level >= section.level
            or "\n" in text[above[-1].start : section.start].strip()
        ):
            break
        above = [*(kept for kept in above if kept.level < section.level), section]
    return [kept.heading for kept in above]
