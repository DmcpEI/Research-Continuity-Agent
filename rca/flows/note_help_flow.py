"""Help with the user's own notes: what is in one, and its pieces under topics (step 72e).

The model writes nothing that is shown, but the names of topics. A small one that writes over a few
lines of a note invents: a percentage of its own, a reason, the value from before a correction. Even
one line made into a whole sentence came out turned around, "0.8 m without sonar" for "0.8 m, without
sonar it was 2.1", which no check of words and numbers sees. So it only judges: what kind each line
is, whether it is one of the main ones, and which topic a piece belongs to. What is shown is the
note's own text. The measurements are in docs/EVAL.md, "Help with notes".
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any, NamedTuple

from pydantic import BaseModel, Field

from rca.flows.facts_check import json_object
from rca.llm.client import ChatMessage, LLMClient

_WORTH = ("main", "detail", "past")
KINDS = ("result", "decision", "todo", "question")
_OTHER = "other"
# What one call reads: more did not fit in the 4,096 tokens Ollama gives a model by default.
_LINES, _LETTERS, _LONGEST_LINE = 40, 5000, 400
MOST_MAIN = 12


class Piece(NamedTuple):
    """What belongs together in a note: a point with the points under it, a paragraph, a table."""

    under: str  # the headings it stands under, the last one last
    line: int  # its first line, from 0
    text: str  # as it is written
    label: tuple[int, str, str] | None = None  # the line over it: where, its words, over what


class Sentence(NamedTuple):
    line: int
    text: str  # as it is written, without the sign of a list
    under: str = ""  # the headings it stands under, such as a day
    about: str = ""  # the points it stands under
    depth: int = 0  # how many of those there are
    at: int = 0  # where on its line it starts, counted as JavaScript does


_POINT = re.compile(r"(\s*)(?:[-*+•]|\d{1,3}[.)])\s+(?:\[[ xX]\]\s+)?")
_NUMBER = re.compile(r"(\d{1,3})([.)])")
_FENCE = re.compile(r"`{3,}(?=[^`]*$)|~{3,}")  # with a "`" after it, it is code within a line
_RULE = re.compile(r"\s*([-*_=])(?:\s*\1){2,}\s*$")
_TABLE = re.compile(r"\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+$")  # the line under the head of one
# What a note says of itself to other programs, as in frontend/src/components/viewer/MarkedNote.tsx.
_TOP = re.compile(
    r"---[ \t]*\n[\w-]+[ \t]*:.*\n(?:(?:[\w-]+[ \t]*:|- |[ \t]+\S).*\n)*---[ \t]*(?=\n|$)"
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"“«(]?[A-ZÀ-ÖØ-Þ])")
_LABEL_LENGTH, _BROKEN_AT = 60, 70
_LABEL = 7  # its level: under the six of Markdown


def _heading(line: str) -> tuple[int, str] | None:
    """The level and the words of a heading, without the signs that may close it."""
    signs, space, words = line.partition(" ")
    if not space or not 1 <= len(signs) <= 6 or signs.strip("#") or len(line) > _LONGEST_LINE:
        return None
    words = words.strip()
    bare = words.rstrip("#")
    return len(signs), bare.rstrip() if not bare or bare[-1].isspace() else words  # "Learn C#"


def _fence(line: str) -> tuple[str, str] | None:
    """What opens code on this line, also in a point, and how far in it stands."""
    point = _POINT.match(line)
    start = point.end() if point else len(line) - len(line.lstrip())
    opened = _FENCE.match(line, start)
    return (opened[0], re.sub(r"\S", " ", line[:start])) if opened else None


def _closes(line: str, fence: str) -> bool:
    signs = line.strip()
    return len(signs) >= len(fence) and set(signs) == {fence[0]}


def _depth(line: str) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


def _goes_on(before: str, line: str) -> bool:
    """Whether a line is the rest of the one before it, which was broken to fit a width."""
    return len(before) >= _BROKEN_AT and before.rstrip()[-1] not in ".!?:" and line[0].islower()


def _is_words(line: str) -> bool:
    """A short line that can be a heading without the sign of one."""
    return (
        len(line) <= _LABEL_LENGTH
        and not line[0].isspace()
        and line[0] not in "|>"
        and any(letter.isalnum() for letter in line)
        and not _POINT.match(line)
    )


def pieces_of(text: str) -> list[Piece]:
    """The pieces of a note in order. Each line that says something is in one of them, or is the
    title or a heading that stands over one."""
    lines = text.split("\n")
    after = ["", *lines[:0:-1]]  # the next line that says something, for each line
    for number in range(1, len(after)):
        after[number] = after[number] if after[number].strip() else after[number - 1]
    after.reverse()
    pieces: list[tuple[str, int, list[str], tuple[int, str, str] | None]] = []
    heads: list[tuple[int, str, int]] = []  # level, words, line; those that hold here
    unused: list[tuple[int, str, int]] = []  # with nothing under them yet
    label = ""
    fence: tuple[str, str] | None = None
    is_open = False  # the last line belongs to the last piece
    is_table = False
    is_ended = False  # by a rule: what is further in does not belong to the point before it
    top = _TOP.match(text)
    said = top[0].count("\n") + 1 if top else 0
    empty: list[str] = []  # the empty lines since then

    def add(number: int, line: str) -> None:
        nonlocal is_open, is_ended
        over = ", ".join(words for _, words, _ in heads if words)
        own = unused[-1] if label and unused and unused[-1][0] == _LABEL else None
        pieces.append(
            (
                ", ".join(words for words in (over, label) if words),
                number,
                [line],
                (own[2], own[1], over) if own else None,
            )
        )
        unused.clear()
        is_open, is_ended = True, False

    def lone(kept: Iterable[tuple[int, str, int]]) -> None:
        """A heading with nothing under it is something the note says."""
        pieces.extend(("", number, [words], None) for _, words, number in kept if words)

    for number, line in enumerate(lines):
        if number < said:
            continue
        if fence:
            pieces[-1][2].append(line)
            if _closes(line, fence[0]):
                fence = None
            continue
        if not line.strip():
            is_open = is_table = False
            empty.append(line)
            continue
        between, empty = empty, []
        if is_table:
            pieces[-1][2].append(line)
            continue
        if _RULE.match(line):
            is_open, is_ended = False, True
            continue
        before = lines[number - 1] if number else ""
        point = _POINT.match(line)
        fence = _fence(line)
        heading = _heading(line)
        below = lines[number + 1] if number + 1 < len(lines) else ""
        is_table = not fence and "|" in line and _TABLE.match(below) is not None
        is_words = not fence and not is_table and _is_words(line)
        is_words = is_words and not (is_open and _goes_on(before, line))
        if is_words and below[:1] in ("=", "-") and _RULE.match(below):
            heading = heading or (1 if below[0] == "=" else 2, line.strip())
        if number == 0 and heading and line.startswith("# "):
            continue  # the title
        if heading:
            level, words = heading
            lone(one for one in unused if one[0] >= level)
            unused[:] = [one for one in unused if one[0] < level]
            label, is_open = "", False
            heads[:] = [one for one in heads if one[0] < level]
            heads.append((level, words, number))
            unused.append(heads[-1])
            continue
        first = pieces[-1][2][0] if pieces and not unused and not is_ended else ""
        ends_text = is_open and not _POINT.match(first)
        is_label = is_words and not ends_text and line.strip()[-1] not in ".!?,;"
        if is_label and _POINT.match(after[number]):
            # "Thursday" over a list.
            if label and unused and unused[-1][1] == label:
                lone([unused.pop()])
            label, is_open = line.strip(), False
            unused.append((_LABEL, label, number))
            continue
        # What is further in than a point stays with it, also after an empty line.
        is_in = _POINT.match(first) is not None and _depth(line) > _depth(first)
        is_row = line.lstrip()[0] in "|>" and before.lstrip()[:1] == line.lstrip()[0]
        goes_on = is_row or fence or line[0].isspace() or _goes_on(before, line)
        if is_in or (is_open and not point and goes_on):
            pieces[-1][2].extend([*between, line])
            is_open = True
        else:
            add(number, line)
    if fence:  # or all that is put after this piece would be code too
        pieces[-1][2].append(fence[1] + fence[0])
    lone(unused)
    found = [Piece(under, at, "\n".join(own), over) for under, at, own, over in pieces]
    return sorted(found, key=lambda piece: piece.line)


def sentences_of(pieces: Sequence[Piece]) -> list[Sentence]:
    """The sentences of the pieces, each with what it stands under."""
    found: list[Sentence] = []
    for piece in pieces:
        if piece.label:  # it can say more than a day
            found.append(Sentence(*piece.label))
        above: list[tuple[int, str]] = []  # how far in, and the words
        written: list[tuple[int, list[str]]] = []  # a line broken to fit a width is one
        fence: tuple[str, str] | None = None
        for number, line in enumerate(piece.text.split("\n"), piece.line):
            if fence:
                fence = None if _closes(line, fence[0]) else fence
                continue
            fence = _fence(line)
            if fence or not line.strip():
                continue
            last = written[-1] if written else (0, [""])
            is_next = last[0] + len(last[1]) == number and not _POINT.match(line)
            if written and is_next and _goes_on(last[1][-1], line.lstrip()):
                last[1].append(line)
            else:
                written.append((number, [line]))
        for number, own in written:
            whole = "\n".join(own)
            point = _POINT.match(whole)
            depth = len(point[1].expandtabs(4)) if point else 0
            above = [one for one in above if one[0] < depth]
            about = ", ".join(text for _, text in above)
            at = point.end() if point else len(whole) - len(whole.lstrip("# \t"))
            words = whole[at:]
            wide = 0  # letters that count twice in JavaScript, before this sentence
            for text in _SENTENCE_END.split(words):
                at = whole.index(text, at)
                if any(letter.isalnum() for letter in text):
                    start = at + wide + len(text) - len(text.lstrip())
                    found.append(
                        Sentence(number, text.strip(), piece.under, about, len(above), start)
                    )
                at += len(text)
                wide += sum(letter > "\uffff" for letter in text)
            above.append((depth, _one_line(words)))
    return found


def _one_line(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _LONGEST_LINE else text[:_LONGEST_LINE] + " …"


class NoteHelpError(RuntimeError):
    """The model gave nothing that can be shown."""


class NoteLine(BaseModel):
    """A sentence of the note and what kind it is; None for one that is none of them."""

    line: int
    at: int = 0  # where on its line it starts, counted as JavaScript does
    text: str
    under: str = ""  # the headings it stands under, such as a day
    about: str = ""  # the points it stands under
    kind: str | None = None
    is_main: bool = False
    by_me: bool = False  # the user said which kind


class NoteHelp(BaseModel):
    model: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NoteLines(NoteHelp):
    lines: list[NoteLine]


class OrderedNote(NoteHelp):
    text: str  # Markdown, to read here or to keep as a note


# Told before each call: how many of how many are done. It can raise, to stop.
Progress = Callable[[int, int], None]

_KIND_PROMPT = """You read the notes of a researcher, in any language. The lines are numbered. For each line, in order, say what it is:
- result: something the writer measured, saw or found out in their own work, also when it went wrong
- decision: something the writer chose, changed, agreed or will do from now on
- todo: something that still has to be done, asked for, sent, bought or handed in
- question: something the writer does not know yet or wonders about
- other: a heading, background, what others did, a plain fact about the setup"""

_WORTH_PROMPT = """You read the notes of a researcher, in any language, who wants to see at a glance where the work stands. The lines are numbered. For each line, say what it is worth:
- main: one of the few things to remember from these notes: a main finding, a decision that shapes the work, or a question or task that holds up the rest
- detail: true, but small
- past: no longer so, because a later line corrects it, answers it or says it was done"""

_TOPICS_PROMPT = """You put a researcher's messy notes in order. The notes are in numbered pieces. Give "topics": two to six short headings under which the pieces can be put, in the language of the notes. A topic is a subject of the work, such as one part of what is built or studied, and has several pieces. A topic is not a day, and not "notes", "results" or "other"."""

_MERGE_PROMPT = """These are headings for the parts of one researcher's notes. Give "topics": two to eight short headings that cover all of them, in the language of the notes. Join those that are about the same subject."""

_PLACE_PROMPT = """You put a researcher's messy notes in order. The notes are in numbered pieces. Say for each piece under which heading it belongs:
{topics}
- other: when it belongs under none of them"""


def _asked(llm: LLMClient, system: str, lines: Iterable[str], schema: dict[str, Any]) -> dict:
    listed = "\n".join(f"[{number}] {line}" for number, line in enumerate(lines, 1))
    reply = llm.chat_json(
        [
            ChatMessage(role="system", content=system),
            ChatMessage(role="user", content=f"Notes:\n{listed}\n\nReply with JSON."),
        ],
        schema,
    )
    written = json_object(reply.text)
    if written is None:
        raise NoteHelpError("The model did not finish. Try again, or choose another model.")
    return written


def _one_each(count: int, value: dict[str, Any]) -> dict[str, Any]:
    """One answer for each line by its number: lists of numbers were right far less often."""
    names = [str(number) for number in range(1, count + 1)]
    return {"type": "object", "properties": dict.fromkeys(names, value), "required": names}


def _choices(
    llm: LLMClient, system: str, lines: Sequence[str], allowed: Sequence[str]
) -> list[str | None]:
    """What the model chose for each line; None for what is none of the choices."""
    written = _asked(
        llm, system, lines, _one_each(len(lines), {"type": "string", "enum": list(allowed)})
    )
    chosen = (written.get(str(number)) for number in range(1, len(lines) + 1))
    return [one if one in allowed else None for one in chosen]


def _parts(lines: Sequence[str]) -> list[range]:
    """The lines in parts that one call can read."""
    parts: list[range] = []
    start = letters = 0
    for at, line in enumerate(lines):
        if at > start and (at - start >= _LINES or letters + len(line) > _LETTERS):
            parts.append(range(start, at))
            start, letters = at, 0
        letters += len(line)
    return [*parts, range(start, len(lines))] if lines else []


def _name(llm: LLMClient) -> str:
    return getattr(llm, "model", type(llm).__name__)


def read_lines(llm: LLMClient, text: str, progress: Progress) -> NoteLines:
    """The kind of each line of a note, and which are the main ones."""
    sentences = sentences_of(pieces_of(text))
    if not sentences:
        raise NoteHelpError("There is nothing in this note yet.")
    shown = [f"{'  ' * one.depth}- {_one_line(one.text)}" for one in sentences]
    parts = _parts(shown)
    lines: list[NoteLine] = []
    for done, part in enumerate(parts):
        progress(done, 2 * len(parts))
        kinds = _choices(llm, _KIND_PROMPT, [shown[at] for at in part], [*KINDS, _OTHER])
        for at, kind in zip(part, kinds, strict=True):
            one = sentences[at]
            lines.append(
                NoteLine(
                    line=one.line,
                    at=one.at,
                    text=one.text,
                    under=one.under,
                    about=one.about,
                    kind=kind if kind in KINDS else None,
                )
            )
    _mark_main(llm, [line for line in lines if line.kind], len(parts), progress)
    return NoteLines(lines=lines, model=_name(llm))


def say_kind(lines: Iterable[NoteLine], text: str, kind: str | None) -> bool:
    """What the user says of a line, in place of the model; whether there is such a line."""
    is_there = False
    for line in lines:
        if line.text == text:
            # One that was nothing before is one the user missed in the overview.
            line.is_main = kind is not None and (line.is_main or line.kind is None)
            line.kind, line.by_me, is_there = kind, True, True
    return is_there


def _mark_main(llm: LLMClient, lines: list[NoteLine], before: int, progress: Progress) -> None:
    """Marks the few lines that say where the work stands."""
    main, holding = lines, lines
    # A part is judged by itself, so that many parts give many main lines: asked again of those.
    for turn in range(4):
        shown = [_one_line(line.text) for line in main]
        parts = _parts(shown)
        worth: list[str | None] = []
        for done, part in enumerate(parts):
            progress(before + done, before + len(parts))
            worth += _choices(llm, _WORTH_PROMPT, [shown[at] for at in part], _WORTH)
        judged = list(zip(main, worth, strict=True))
        if turn == 0:
            holding = [line for line, one in judged if one != "past"]
        kept = [line for line, one in judged if one == "main"]
        if not kept or len(kept) == len(main):
            break
        main = kept
        if len(main) <= MOST_MAIN:
            break
    for line in main[-MOST_MAIN:]:  # the last ones say where the work stands
        line.is_main = True
    # The model leaves out a whole kind at times: then the last line of it that still holds. Not
    # of the questions: mostly they were answered.
    for kind in ("result", "decision", "todo"):
        of_kind = [line for line in holding if line.kind == kind]
        if of_kind and not any(line.is_main for line in lines if line.kind == kind):
            of_kind[-1].is_main = True


def _once(topics: Iterable[str]) -> list[str]:
    first: dict[str, str] = {}
    for topic in topics:
        first.setdefault(topic.casefold(), topic)
    return list(first.values())


def _topics(llm: LLMClient, system: str, lines: Sequence[str], most: int) -> list[str]:
    topics = {"type": "array", "minItems": 1, "maxItems": most, "items": {"type": "string"}}
    schema = {"type": "object", "properties": {"topics": topics}, "required": ["topics"]}
    written = _asked(llm, system, lines, schema).get("topics")
    listed = written if isinstance(written, list) else []
    named = [_one_line(one)[:80] for one in listed if isinstance(one, str)]
    return _once(one for one in named if one and one.casefold() != _OTHER)[:most]


def organise(llm: LLMClient, text: str, progress: Progress) -> OrderedNote:
    """The pieces of a note under topics, each as it is written, with what it stood under."""
    pieces = pieces_of(text)
    if len(pieces) < 2:
        raise NoteHelpError("There is too little in this note to put in order.")
    shown = [_one_line(piece.text) for piece in pieces]
    parts = _parts(shown)
    topics: list[str] = []
    for done, part in enumerate(parts):
        progress(done, 2 * len(parts))
        topics += _topics(llm, _TOPICS_PROMPT, [shown[at] for at in part], 6)
    topics = _once(topics)
    if len(parts) > 1:
        topics = _topics(llm, _MERGE_PROMPT, topics, 8) or topics[:8]
    if not topics:
        raise NoteHelpError("The model found no topics in this note. Try another model.")
    system = _PLACE_PROMPT.format(topics="\n".join(f"- {topic}" for topic in topics))
    under: dict[str | None, list[Piece]] = {topic: [] for topic in [*topics, None]}
    for done, part in enumerate(parts):
        progress(len(parts) + done, 2 * len(parts))
        chosen = _choices(llm, system, [shown[at] for at in part], [*topics, _OTHER])
        for at, topic in zip(part, chosen, strict=True):
            under[topic if topic in topics else None].append(pieces[at])
    if len(under[None]) == len(pieces):
        raise NoteHelpError("The model put nothing under a topic. Try another model.")
    return OrderedNote(text=_ordered(under), model=_name(llm))


def _ordered(under: dict[str | None, list[Piece]]) -> str:
    blocks: list[str] = []
    for topic, pieces in under.items():
        if pieces:
            blocks.append(f"## {topic or 'Other'}")
        last = ""
        numbered = (0, "")  # the last point of the list this one is put in, and its sign
        for piece in pieces:
            if piece.under != last:
                blocks.append(f"*{piece.under}*" if piece.under else "")
                last = piece.under
            # Further in than the list it is put in, it would be under a point of another piece.
            text = textwrap.dedent(piece.text) if _POINT.match(piece.text) else piece.text
            is_joined = _POINT.match(text) and _POINT.match(blocks[-1])
            # "•" is no sign in Markdown: under "-" it would be the rest of that point.
            is_joined = is_joined and (text[0] == "•") == (blocks[-1][0] == "•")
            number = _NUMBER.match(text)
            if number:
                sign = number[2]
                if is_joined and numbered[1]:
                    # A browser counts on in one list; with another sign a new one starts.
                    goes_on = int(number[1]) == numbered[0] + 1
                    sign = numbered[1] if goes_on else ".)"[numbered[1] == "."]
                text = f"{number[1]}{sign}{text[number.end() :]}"
                numbered = (int(number[1]), sign)
            else:
                numbered = (0, "")
            if is_joined:
                blocks[-1] += f"\n{text}"
            else:
                blocks.append(text)
    return "\n\n".join(block for block in blocks if block) + "\n"
