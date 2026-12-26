"""The summary of one paper: five fields, each statement with the passages it comes from (step 66).

One call over the opening of the paper, its end and the passages found for each field. Asking the
five as questions took twice as long, missed the abstract and made limitations of other people's
methods (docs/EVAL.md, "Summary of a paper"). What the model writes is checked here: a statement
that names no passage, or gives a number no passage has, is left out.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from rca.contracts.nodes import NodeKind
from rca.flows.facts_check import json_object
from rca.flows.generate_flow import CitedPassage, GenerateFlow, text_sha256
from rca.flows.retrieve_flow import RetrievalHit, RetrieveFlow, demote_back_matter
from rca.llm.client import ChatMessage, LLMClient

# What each field is found with; the order is the order it is shown in.
QUESTIONS = {
    "problem": "What problem does this paper address?",
    "approach": "What is the approach or method of this paper?",
    "evaluation": "What data, tasks or setup did this paper use for its evaluation?",
    "results": "What are the main results of this paper?",
    "limitations": "What limitations does this paper state?",
}
_OPENING, _END, _PER_FIELD = 3, 2, 3
# A statement stands on at most three passages, which hold at least half of its words; a second or
# third one is named when it adds a number or a fifth of the words.
_MOST_PASSAGES, _MOST_WORDS, _WORTH_NAMING = 3, 0.5, 0.2

SYSTEM_PROMPT = """You summarise one paper for a researcher, using ONLY the numbered passages of it below. The fields:
- problem: the problem the paper addresses
- approach: what the authors propose or do
- evaluation: the data, tasks or equipment used to evaluate it
- results: the main results, with their numbers
- limitations: the limits of this work that its authors state
Rules:
- Each field is a list of one or two statements. A statement is one sentence in "text", with the numbers of the passages it comes from in "passages".
- Keep what a number or a comparison is about as the passage has it: which method, which task, compared with what. Never give the number of one row or column of a table to another.
- If the passages do not state a field, give an empty list. Never guess.
- What the paper says about earlier methods, their results and their limits is not about this paper: leave it out."""

_STATEMENTS = {
    "type": "array",
    "maxItems": 2,
    "items": {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "passages": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["text", "passages"],
    },
}
SCHEMA = {
    "type": "object",
    "properties": dict.fromkeys(QUESTIONS, _STATEMENTS),
    "required": list(QUESTIONS),
}


class Statement(BaseModel):
    text: str
    passages: list[CitedPassage]


class PaperSummary(BaseModel):
    """Every field is there; an empty one is not stated in the passages that were read."""

    fields: dict[str, list[Statement]]
    model: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SummaryError(RuntimeError):
    """The model gave nothing that can be shown."""


# "Table 2" and "[47]" number a table and a reference: they say nothing about what was found.
_LABEL = re.compile(
    r"\b(?:tables?|tab\.|fig(?:ures?|s?\.)|sec(?:tions?|\.)|eq(?:uations?|s?\.)|algorithms?)"
    r"\s*\(?\d+(?:\.\d+)*|\[\d{1,3}\]",
    re.IGNORECASE,
)
# A number, as 10^7 or as digits with an exponent, then what multiplies it. In "GPT-4" or "Phase 2b"
# a digit is part of a name; in "-0.681" and "10-90%" it is not.
_NUMBER = re.compile(
    r"(?<![\w.])(?:10\^\{?(?P<power>[-\u2212]?\d{1,3})\}?"
    r"|(?P<digits>\d+(?:\.\d+)?|\.\d+)(?P<exponent>e[-+\u2212]?\d{1,3}\b)?)"
    r"(?:\s?(?P<percent>%|percent\b|per cent\b)"
    r"|\s?(?P<scale>thousand|million|billion)\b|(?P<kilo>k)\b)?",
    re.IGNORECASE,
)
_IN_A_NAME = re.compile(r"[A-Za-z]-")
_SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
_SMALL = "one two three four five six seven eight nine ten eleven twelve"
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety"
_NUMBER_WORDS = {word: float(n) for n, word in enumerate(_SMALL.split(), 1)} | {
    word: float(n * 10) for n, word in enumerate(_TENS.split(), 2)
}
# A value, and whether it was written as a percentage.
_Number = tuple[float, bool]

_SAYING = r"(?:state|mention|discuss|specif|describ|report|list|detail)"
_NOTHING = r"(?:limitations?|limits|information|details)"
_NO_STATEMENT = re.compile(
    rf"\W*(?:none\W*$|n/a\b|not (?:\w+ly )?{_SAYING}\w*\b"
    # The authors do not discuss ... / The given passages do not contain ...
    rf"|(?:the )?(?:paper|authors?|study) (?:do|does|did) not (?:\w+ly )?{_SAYING}"
    rf"|(?:the )?(?:\w+ )?(?:passages?|text|excerpts?|context)(?: \w+)? "
    rf"(?:(?:do|does|did) not (?:\w+ly )?(?:{_SAYING}|contain|provide|include|give)"
    rf"|(?:contain|provide|include|give|{_SAYING})\w* no\b)"
    # No limitations are stated / There is no mention of ... / Limitations are not discussed
    rf"|there (?:is|are|was|were) no (?:\w+ )?(?:mention|discussion|description|{_NOTHING})\b"
    rf"|no (?:\w+ )?{_NOTHING}\b.{{0,60}}\b(?:is|are|was|were) (?:\w+ly )?{_SAYING}"
    rf"|(?:\w+ )?{_NOTHING}\b.{{0,60}}\b(?:is|are|was|were) not (?:\w+ly )?{_SAYING})",
    re.IGNORECASE,
)


def _joined(text: str) -> str:
    """ "800,000" and "800 000", as PDF text and models write them, as one number."""
    return re.sub(r"(?<=\d)[,\s](?=\d{3}(?!\d))", "", text)


def _numbers(text: str) -> set[_Number]:
    """The numbers written in digits, by their value."""
    found = set()
    for match in _NUMBER.finditer(text):
        if _IN_A_NAME.match(text, max(0, match.start() - 2), match.start()):
            continue
        if match["power"]:
            value = float("1e" + match["power"].replace("\u2212", "-"))
        else:
            value = float(match["digits"] + (match["exponent"] or "").replace("\u2212", "-"))
        value *= _SCALES.get((match["scale"] or "").lower(), 1000 if match["kilo"] else 1)
        found.add((float(f"{value:.12g}"), bool(match["percent"])))
    return found


def _spelled_numbers(text: str) -> set[_Number]:
    words = set(re.findall(r"[a-z]+", text.lower()))
    return {(value, False) for word, value in _NUMBER_WORDS.items() if word in words}


def _stated_numbers(text: str) -> set[_Number]:
    """The numbers a statement gives."""
    # "One of" and "two-stage" are mostly no count.
    counts = {(value, False) for value, _ in _spelled_numbers(text) if value > 2}
    return _numbers(_joined(_LABEL.sub(" ", text))) | counts


def _known_numbers(text: str) -> set[_Number]:
    """The numbers a passage gives, in every form a statement can give them in."""
    text = _LABEL.sub(" ", text)
    # With and without joining: in a table, "2 300" can be two numbers.
    numbers = _numbers(text) | _numbers(_joined(text))
    # The digit of a name counts here ("3D"), and "107" can be a 10^7 that lost its superscript.
    numbers |= {(float(n), False) for n in re.findall(r"(?<![\d.])\d+(?:\.\d+)?", text)}
    for sign, power in re.findall(r"(?<![\d.])10([-\u2212]?)(\d{1,2})(?!\d)", text):
        numbers.add((float(f"1e{'-' if sign else ''}{power}"), False))
    known = numbers | _spelled_numbers(text)
    for value, is_percent in numbers:
        if is_percent:
            known |= {(value, False), (round(value / 100, 8), False)}
        else:
            known.add((value, True))  # the sign can stand in the head of the table
    # 0.85 is 85%, but the 3 of "3 cameras" is not 300%.
    fractions = re.findall(r"(?<![\d.])(?:0?\.\d+|1\.0+)(?!\d)", text)
    return known | {(round(float(n) * 100, 6), True) for n in fractions}


def _words(text: str) -> set[str]:
    """Its content words by their first letters, so "grasping" is found in "grasps"."""
    return {word[:5] for word in GenerateFlow._content_tokens(text) if not word.isdigit()}


def supporting(text: str, shown: list[RetrievalHit], named: Collection[int]) -> list[RetrievalHit]:
    """The passages that hold a statement's numbers and most of its words, best first; none when
    they do not. `named` are the places in `shown` the model gave: a hint, since it often names the
    passage before or after the right one."""
    numbers = _stated_numbers(text)
    words = _words(text)
    left: list[tuple[int, set[str], set[_Number]]] = [
        (place, words & _words(hit.shown_text()), numbers & _known_numbers(hit.shown_text()))
        for place, hit in enumerate(shown)
    ]
    chosen: list[int] = []
    words_left, numbers_left = set(words), set(numbers)
    while len(chosen) < _MOST_PASSAGES and left:
        gains = [
            3 * len(n & numbers_left) + len(w & words_left) + (1.5 if place in named else 0)
            for place, w, n in left
        ]
        best = gains.index(max(gains))
        place, its_words, its_numbers = left.pop(best)
        gained = len(its_words & words_left)
        if not its_numbers & numbers_left and gained < max(2, _WORTH_NAMING * len(words)):
            break
        chosen.append(place)
        words_left -= its_words
        numbers_left -= its_numbers
    if numbers_left or not words or len(words_left) > (1 - _MOST_WORDS) * len(words):
        return []
    return [shown[place] for place in chosen]


def _checked(item: object, shown: list[RetrievalHit]) -> Statement | None:
    """A statement as the model wrote it, with its passages, or None when it cannot be shown."""
    if not isinstance(item, dict) or not isinstance(item.get("text"), str):
        return None
    text, named = " ".join(item["text"].split()), item.get("passages")
    if not text or _NO_STATEMENT.match(text) or not isinstance(named, list) or not named:
        return None
    cited = supporting(text, shown, {n - 1 for n in named if type(n) is int})
    if not cited:
        return None
    return Statement(
        text=text,
        passages=[
            CitedPassage(
                node_id=hit.node_id,
                text=hit.text or "",
                text_sha256=text_sha256(hit.text or ""),
                page_start=hit.metadata.get("page_start"),
                page_end=hit.metadata.get("page_end"),
                revision_id=hit.metadata.get("revision_id"),
            )
            for hit in cited
        ],
    )


def passages_to_read(flow: RetrieveFlow, source_id: str) -> list[RetrievalHit]:
    """The opening of a paper, its end and what is found for each field, in reading order."""
    store = flow.graph_store
    nodes = [store.get_node(chunk_id) for chunk_id in store.list_source_chunk_ids(source_id)]
    body = [
        RetrievalHit(
            node_id=node.id,
            score=0.0,
            title=node.title,
            excerpt=(node.text or "")[:240],
            text=node.text or "",
            metadata=node.metadata,
        )
        for node in nodes
        if node is not None and node.metadata.get("section") is None
    ]
    hits = {hit.node_id: hit for hit in body[:_OPENING] + body[-_END:]}
    for question in QUESTIONS.values():
        found = flow.retrieve(question, limit=_PER_FIELD, within={source_id}).hits
        for hit in demote_back_matter(found, question)[:_PER_FIELD]:
            hits[hit.node_id] = hit  # with the column names of its table
    hits.pop(source_id, None)  # the paper itself is no passage
    return [hits[node_id] for node_id in sorted(hits)]


def summarise(flow: RetrieveFlow, llm: LLMClient, source_id: str) -> PaperSummary:
    """Write the summary of a paper; LookupError when it is not in the library."""
    paper = flow.graph_store.get_node(source_id)
    if paper is None or paper.kind is not NodeKind.paper:
        raise LookupError(source_id)
    shown = passages_to_read(flow, source_id)
    if not shown:
        raise SummaryError("RCA has no text of this paper to summarise.")
    text = "\n\n".join(f"[{number}] {hit.shown_text()}" for number, hit in enumerate(shown, 1))
    title = " ".join(paper.title.split())
    reply = llm.chat_json(
        [
            ChatMessage(role="system", content=SYSTEM_PROMPT),
            ChatMessage(
                role="user",
                content=f'Paper: "{title}"\n\n{text}\n\nFill the fields from the passages above. '
                "Reply with JSON.",
            ),
        ],
        SCHEMA,
    )
    written = json_object(reply.text)
    if written is None:
        raise SummaryError("The model did not finish the summary. Try again, or another model.")
    fields = {}
    for name in QUESTIONS:
        items = written.get(name)
        checked = [_checked(item, shown) for item in (items if isinstance(items, list) else [])]
        once = {statement.text: statement for statement in checked if statement}
        fields[name] = list(once.values())[:2]
    if not any(fields.values()):
        raise SummaryError(
            "The model wrote no statement that a passage of the paper supports. Try another model."
        )
    return PaperSummary(fields=fields, model=getattr(llm, "model", type(llm).__name__))
