"""Which part of a note a passage comes from: "Dissertation › Week 7-8 › Work" (step 66b).

Notes are often kept without any markup: a week, or "What to do", is a line of its own above a
list. A passage that starts in the middle of a week does not say which one, so neither the search
nor the model can tell. Read from the text alone:

- a Markdown heading, at its own level;
- a line that is a time ("Week 7-8", "2026-03-04", "Day 3"), above what follows until the next: a
  day is part of its week, and a week of its month or sprint;
- a short line of its own with a time below it ("Dissertation", then "Week 1"), above the times
  (above a day only in a note without weeks), unless it comes back elsewhere ("Notes", left empty at the end of a week);
- any other short line of its own above a list or another heading ("What to do"), below them.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import islice

_MARKDOWN = re.compile(r"^(#{1,6})\s+(\S.*)$")
_ENGLISH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
# "Set" and "out" are words too ("5 out of 9"): as months only with a year or nothing after them.
MONTH = (
    rf"(?:{_ENGLISH}|janeiro|fev(?:ereiro)?|março|abr(?:il)?|maio?|junho|julho|ago(?:sto)?"
    r"|setembro|outubro|novembro|dez(?:embro)?|(?:set|out)(?=\.?(?:\s+(?:de\s+)?\d{4}\b|$)))\b\.?"
)
_STARTS_WITH_TIME = (
    r"(?:(?:\w+day|\w+-feira|sábado|domingo),?\s+)?"
    r"(?:(?P<unit>week|day|month|sprint|semana|dia|mês|mes)s?\s*#?\d+(?:\s*(?:-|–|to|a|/)\s*\d+)?"
    r"|\d{4}-\d\d(?:-\d\d)?|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:de\s+|of\s+)?{MONTH}(?:\s+(?:de\s+)?\d{{4}})?"
    rf"|{_ENGLISH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?)(?!\w)"
)
# After the time: a few words, or more behind a colon, but no sentence. "(10.03 - 16.03)" is none.
_REST = r"(?:[^.!?]|(?<=\d)\.(?=\d|\s*[-–)]))"
_HEADING_TIME = re.compile(_STARTS_WITH_TIME, re.IGNORECASE)
_TIME = re.compile(rf"{_STARTS_WITH_TIME}(?:\s*:{_REST}{{0,80}}|{_REST}{{0,40}})$", re.IGNORECASE)
_LIST_ITEM = re.compile(r"^(?:[*+•-]\s|\d+[.)]\s|>|\||```|[*+-]$)")
_BOLD = re.compile(r"^(\*\*|__)([^*_]+)\1:?$")
_BOLD_START = re.compile(r"^(\*\*|__)([^*_]+)\1")
_FENCE = re.compile(r"^\s*(```|~~~)(?!.*\1)")  # not one that also ends on its line
_MAX_HEADING = 60  # characters

# Below the six levels of Markdown; a day also stands for a date.
_PART, _MONTH, _WEEK, _DAY, _TOPIC = 7, 8, 9, 10, 11
_LEVELS = {"month": _MONTH, "mês": _MONTH, "mes": _MONTH, "sprint": _MONTH}
_LEVELS |= {"week": _WEEK, "semana": _WEEK}


@dataclass(frozen=True, slots=True)
class NoteSection:
    start: int  # of the heading line, in the text of the note
    level: int
    heading: str
    is_time: bool = False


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
    periods = {
        start: _LEVELS.get((time["unit"] or "").lower(), _DAY)
        for start, line, is_indented in lines
        if not is_indented and (time := _TIME.match(_BOLD_START.sub(r"\2", _bare(line))))
    }
    longest = min(periods.values(), default=_DAY)
    found: list[NoteSection] = []
    follows: str | int | None = None  # what the line after this one is; of a time its level
    for start, line, is_indented in reversed(lines):
        markdown = _MARKDOWN.match(line)
        heading = markdown.group(2).rstrip("#").rstrip() if markdown else ""
        bare = _bare(line)
        kind: str | int | None = None
        if markdown and heading:
            kind = "markdown"
            is_time = bool(_HEADING_TIME.match(heading))
            found.append(NoteSection(start, len(markdown.group(1)), heading, is_time))
        elif start in periods:
            kind = periods[start]
            found.append(NoteSection(start, kind, _BOLD_START.sub(r"\2", bare), is_time=True))
        elif is_indented or not _is_short_line(bare):
            kind = "item" if _LIST_ITEM.match(line) else None
        elif follows is not None or start == lines[-1][0]:
            kind = "part" if follows == longest and times_seen[bare] == 1 else "topic"
            found.append(NoteSection(start, _PART if kind == "part" else _TOPIC, bare))
        follows = kind
    found.reverse()
    return found


def period_starts(text: str, sections: list[NoteSection]) -> list[int]:
    """Where a new time begins, with the headings right above it: no passage holds two weeks."""
    starts = []
    for index, section in enumerate(sections):
        if not section.is_time:
            continue
        start = section.start
        for above in reversed(sections[:index]):
            if above.level >= section.level or "\n" in text[above.start : start].strip():
                break
            start = above.start
        starts.append(start)
    return list(dict.fromkeys(starts))


def heading_paths(
    text: str, sections: Sequence[NoteSection], starts: Iterable[int]
) -> Iterator[list[str]]:
    """The headings each passage is under, the outermost first, for passages in order. One that
    opens with a part and its first week is of that week; the topics below come one after the
    other in it."""

    def under(above: list[NoteSection], section: NoteSection) -> list[NoteSection]:
        return [*(kept for kept in above if kept.level < section.level), section]

    above: list[NoteSection] = []
    next_one = 0
    for start in starts:
        while next_one < len(sections) and sections[next_one].start <= start:
            above = under(above, sections[next_one])
            next_one += 1
        path = above
        for section in islice(sections, next_one, None):
            if (
                section.level > _DAY
                or not path
                or path[-1].level >= section.level
                or "\n" in text[path[-1].start : section.start].strip()
            ):
                break
            path = under(path, section)
        yield [kept.heading for kept in path]
