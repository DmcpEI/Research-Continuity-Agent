"""A question about the user's runs, answered by code (step 68).

The model turns the question into a `RunQuery`; it sees the names of the values and some examples,
and can only pick names that are in the files. rca/retrieval/runs.py does the comparing, and the
answer is written here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from fractions import Fraction
from typing import Any

from pydantic import ValidationError

from rca.extractors.note_sections import MONTH
from rca.llm.client import ChatMessage, LLMClient
from rca.retrieval.own_notes import asks_about_me, asks_for_papers
from rca.retrieval.runs import (
    STATE_NAMES,
    Comparison,
    Condition,
    Op,
    Run,
    RunQuery,
    Runs,
    Value,
    as_date,
    as_number,
    less_is_better,
    shown,
    state_of,
)

_RUN_WORDS = re.compile(
    r"\b(?:runs?|experiments?|experi[êe]ncias?|ensaios?|treinos?)\b", re.IGNORECASE
)
_OF_PAPERS = re.compile(
    r"\b(?:papers?|articles?|artigos?|authors?|autores|survey|literature|literatura)\b",
    re.IGNORECASE,
)
_BEST = re.compile(r"\b(?:best|better|melhor(?:es)?)\b", re.IGNORECASE)
_WORST = re.compile(r"\b(?:worst|worse|pior(?:es)?)\b", re.IGNORECASE)
_SUPERLATIVE = re.compile(
    r"\b(?:best|worst|highest|lowest|most|fewest|least|fastest|slowest|quickest|longest|shortest"
    r"|largest|biggest|smallest|first|last|latest|newest|oldest|earliest"
    r"|melhor(?:es)?|pior(?:es)?|mais|menos|maior(?:es)?|menor(?:es)?"
    r"|primeir[ao]|[úu]ltim[ao])\b",
    re.IGNORECASE,
)
_ORDERED = re.compile(r"\b(?:rank|sort|order|ordena|ordem|classifica)\w*\b", re.IGNORECASE)
_AVERAGE = re.compile(r"\b(?:average|mean|m[ée]dia)\b", re.IGNORECASE)
_HOW_MANY_RUNS = re.compile(
    r"\bhow\s+many\s+(?:\S+\s+){0,3}?(?:runs|experiments)\b"
    r"|\bquant[ao]s\s+(?:\S+\s+){0,3}?(?:runs|experi[êe]ncias|ensaios|treinos)\b",
    re.IGNORECASE,
)
# "at least 85%": read here, as the model often leaves it out.
_LIMITS: tuple[tuple[Op, str], ...] = (
    (">=", r"at\s+least|no\s+less\s+than|not\s+below|pelo\s+menos|no\s+m[íi]nimo|>=|≥"),
    ("<=", r"at\s+most|no\s+more\s+than|not\s+above|up\s+to|no\s+m[áa]ximo|<=|≤"),
    (">", r"above|over|more\s+than|greater\s+than|higher\s+than|better\s+than|acima\s+d[eo]"
          r"|mais\s+d[eo]|superior\s+a|>"),
    ("<", r"below|under|less\s+than|fewer\s+than|lower\s+than|abaixo\s+d[eo]|menos\s+d[eo]"
          r"|inferior\s+a|<"),
)  # fmt: skip
_NUMBER = r"\d+(?:[.,]\d+)*(?:e-?\d+)?"
_LIMIT = re.compile(
    "|".join(f"(?P<op{place}>{words})" for place, (_, words) in enumerate(_LIMITS)).join(
        (r"(?<!\w)(?:", rf")\s*(?P<number>{_NUMBER}\s*%?)")
    ),
    re.IGNORECASE,
)
_SPEED = re.compile(
    r"\b(?:fast|quick|slow|long|short|time|took|r[áa]pid|lent|tempo|demor|dur)", re.IGNORECASE
)
_TIME = re.compile(r"time|latency|duration|(?:^|[\W_])(?:m?s|secs?|seconds?|mins?|minutes?|hours?)$",
                   re.IGNORECASE)  # fmt: skip
_MOST_NAMES, _MOST_EXAMPLES, _MOST_FIELDS = 150, 8, 80
NONE, ABSENT, ELSE = "none", "not in the files", "something else"
_REASON = re.compile(r"error|reason|cause|message|exception|traceback", re.IGNORECASE)
_NAMES = ("name", "title")  # the run itself
_SAYS_STATE = {
    "complete": re.compile(r"\b(?:complet|finish|done|success|succeed|conclu|termin|acab)", re.I),
    "failed": re.compile(r"\b(?:fail|crash|error|broke|abort|kill|cancel|falh|erro)", re.I),
    "running": re.compile(
        r"\b(?:running|going|progress|pending|unfinished|not\s+(?:yet\s+)?(?:finished|done|complete)"
        r"|em\s+curso|a\s+correr|por\s+(?:acabar|terminar))",
        re.IGNORECASE,
    ),
}

SYSTEM = """You turn a question about a researcher's own experiment runs into a filter. Code runs the filter and does all the counting and arithmetic, so you never answer the question yourself.
- kind: "best" for one end of an order (best, worst, fastest, first, latest, most, fewest); "compare" for named runs against each other, or how much better or slower one is; "average" for a mean; "count" for how many runs; "list" for which runs, a ranking, or a value, status or error of a run; "something else" when no listed value answers it: a reason that is not listed, or a question about papers, notes, plans or people.
- measure: the value the runs are ordered or compared by, or that is asked for. "not in the files" when the question names a measure that is not listed, even if another one is near. "none" when no value is asked for.
- order: "highest" or "lowest" value first. The best success, accuracy or score is the highest; the best time, latency, loss or number of errors is the lowest. The latest date is the highest.
- where: only the conditions the question states, each with the listed name and value. Never one it does not state.
- show: other listed values the question asks to see, such as an error or a setting.
Reply with JSON."""


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


def _names_in(question: str, runs: Runs) -> list[Run]:
    """The runs a question names. A name like "Falcon" as it is written, since it can be a word."""
    return _split_names(question, runs)[0]


def _split_names(question: str, runs: Runs) -> tuple[list[Run], str]:
    """The runs a question names, and the question without their names."""
    found = []
    for title in sorted({run.title for run in runs.runs}, key=lambda title: (-len(title), title)):
        has_digit = re.search(r"\d", title)
        flags = re.IGNORECASE if has_digit else 0
        pattern = rf"(?<!\w){re.escape(title)}(?!\w)"
        if (len(title) > 2 or has_digit) and re.search(pattern, question, flags):
            found += [run for run in runs.runs if run.title == title]
            question = re.sub(pattern, " ", question, flags=flags)
    return found, question


def _said_number(text: str) -> Fraction | None:
    """A number as a person writes it: "85%", "0,85", "1,000"."""
    text = text.strip().removesuffix("%").strip()
    text = re.sub(r"(?<=[1-9]),(?=\d{3}(?!\d))", "", text)
    return as_number(text.replace(",", "."))


def may_be_about_runs(question: str, runs: Runs) -> bool:
    """Whether to ask the model for a filter at all."""
    if not runs.runs or _OF_PAPERS.search(question) or asks_for_papers(question):
        return False
    if _RUN_WORDS.search(question) or _names_in(question, runs):
        return True
    words = _tokens(question)
    named = [name for name in runs.fields if (own := _tokens(name)) and own <= words]
    return len(named) > 1 or bool(named and asks_about_me(question))


def asks_for_runs_of_a_paper(question: str, runs: Runs) -> bool:
    """ "The best run of the paper" is none of the user's own."""
    return bool(
        _OF_PAPERS.search(question)
        and _RUN_WORDS.search(question)
        and not asks_about_me(question)
        and not _names_in(question, runs)
    )


def filter_messages(question: str, runs: Runs) -> list[ChatMessage]:
    lines = []
    listed = [(name, values) for name, values in runs.fields.items() if name not in _NAMES]
    for name, values in listed[:_MOST_FIELDS]:
        some = ", ".join(shown(value)[:40] for value in values[:_MOST_EXAMPLES])
        lines.append(f"- {name}: {some}{', ...' if len(values) > _MOST_EXAMPLES else ''}")
    names = ", ".join(run.name for run in runs.runs[:_MOST_NAMES])
    content = f"Runs: {names}\n\nValues of the runs, with examples:\n" + "\n".join(lines)
    return [
        ChatMessage(role="system", content=SYSTEM),
        ChatMessage(role="user", content=f"{content}\n\nQuestion: {question}"),
    ]


def filter_schema(runs: Runs) -> dict[str, Any]:
    fields = [name for name in runs.fields if name not in _NAMES][:_MOST_FIELDS]
    measures = [name for name in runs.measures if name in fields]
    kinds = ["best", "list", "compare", "average", "count", ELSE]  # only the last is used
    condition = {
        "type": "object",
        "properties": {
            "field": {"type": "string", "enum": fields},
            "op": {"type": "string", "enum": ["=", "!=", ">", ">=", "<", "<="]},
            "value": {"type": "string"},
        },
        "required": ["field", "op", "value"],
    }
    return {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": kinds},
            "measure": {"type": "string", "enum": [*measures, NONE, ABSENT]},
            "order": {"type": "string", "enum": ["highest", "lowest", NONE]},
            "where": {"type": "array", "items": condition, "maxItems": 4},
            "show": {"type": "array", "items": {"type": "string", "enum": fields}, "maxItems": 4},
        },
        "required": ["kind", "measure", "order", "where", "show"],
    }


def ask_filter(llm: LLMClient, question: str, runs: Runs) -> tuple[RunQuery | None, dict[str, Any]]:
    """What the question asks of the runs, read by the model, and its raw reply; None when it is
    about something else."""
    reply = llm.chat_json(filter_messages(question, runs), filter_schema(runs))
    return read_filter(reply.text, question, runs), reply.raw


def _starts(text: str) -> set[str]:
    """The starts of its words: "mugs" and "mug" are one, "training" and "trained" too."""
    return {word[:5] if len(word) > 5 else word.removesuffix("s") for word in _tokens(text)}


def _names_measure(question: str, measure: str, runs: Runs) -> bool:
    """Whether the question says the measure in some word: a small model takes another one when the
    runs do not have what is asked for."""
    said = _starts(question)
    if any(
        word.startswith(other) or other.startswith(word)  # "mAP" of mAP50
        for word in _starts(measure)
        for other in said
        if min(len(word), len(other)) > 1
    ):
        return True
    if any(as_date(value) for value in runs.fields.get(measure, [])):
        return True  # "the latest"
    return bool(_TIME.search(measure) and _SPEED.search(question))


def _is_said(condition: Condition, question: str, values: list[Value]) -> bool:
    """Whether the question states the condition: a small model adds some of its own.
    `values`: those the runs have there."""
    asked = _said_number(condition.value)
    if asked is not None:
        said = map(_said_number, re.findall(_NUMBER, question.casefold()))
        return any(number in (asked, asked * 100) for number in said)
    if date := as_date(condition.value):
        numbers = {int(number) for number in re.findall(r"\d{1,4}", question)}
        parts = {date.year, date.month, date.day}
        return bool(numbers & parts or re.search(MONTH, question, re.IGNORECASE))
    if condition.op not in ("=", "!="):
        return False
    state = state_of(condition.value)
    if state != "unknown":
        return bool(_SAYS_STATE[state].search(question))
    said = _starts(question)
    if condition.value.casefold() in ("true", "false"):
        return bool(_starts(condition.field) & said)
    words = _starts(condition.value)
    others = [shown(value) for value in values if shown(value) != condition.value]
    only_its = words - _starts(" ".join(others))  # "the small model", of small and large-encoder
    return bool(words) and (words <= said or bool(only_its & said))


def read_filter(reply: str, question: str, runs: Runs) -> RunQuery | None:
    """The model's reply as a query, held against the question; None when it is about something
    else, or cannot be read."""
    try:
        said = json.loads(reply)
        if said["kind"] == ELSE:
            return None
        where = [Condition.model_validate(item) for item in said["where"]]
        show = [str(name) for name in said["show"]]
        measure, order = said["measure"], said["order"]
    except (ValueError, KeyError, TypeError, ValidationError):
        return None
    fields = runs.fields
    measure = measure if measure in runs.measures else None
    # "Grasp success" does not ask for the runs that were a success.
    own_words = "|".join(map(re.escape, _tokens(measure or ""))) or r"(?!)"
    named, plain = _split_names(question, runs)  # "run-03" is neither a number nor a value
    rest = re.sub(rf"\b(?:{own_words})\b", " ", plain, flags=re.IGNORECASE)
    where = [c for c in where if c.field in fields and _is_said(c, rest, fields[c.field])]
    where = [c for place, c in enumerate(where) if c not in where[:place]]
    limit = _LIMIT.search(plain)
    if limit:
        plain = plain.replace(limit.group(0), " ")
        op = next(op for place, (op, _) in enumerate(_LIMITS) if limit.group(f"op{place}"))
        said_number = limit.group("number").replace(" ", "")
        number = f"{float(_said_number(said_number) or 0):.12g}{'%' if '%' in said_number else ''}"
        same = [c for c in where if _said_number(c.value) is not None]
        same = [c for c in same if _is_said(c, limit.group(0), [])]
        field = same[0].field if same else measure
        if field and limit.group(0).casefold().startswith("better") and less_is_better(field):
            op = "<"
        if field:
            where = [c for c in where if c not in same]
            where.append(Condition(field=field, op=op, value=number))

    is_end = bool(_SUPERLATIVE.search(plain))
    counts = bool(_HOW_MANY_RUNS.search(question))
    if measure and (_BEST.search(plain) or _WORST.search(plain)):
        is_low = less_is_better(measure) != bool(_WORST.search(plain))
        order = "lowest" if is_low else "highest"
    if counts:
        kind = "count"
    elif measure and _AVERAGE.search(plain):
        kind = "average"
    elif measure and len(named) > 1:
        kind = "compare"
    elif measure and is_end and not _ORDERED.search(plain):
        kind, named = "best", []  # "Is Falcon my best run?" is about all of them
    elif not (measure or named) and (is_end or _AVERAGE.search(plain)):
        kind = "best"  # of a value that no run has
    else:
        kind = "list"
    said_names = _starts(_RUN_WORDS.sub(" ", plain))  # "runs" does not ask for "runs.1.score"
    asks_failed = any(state_of(c.value) == "failed" for c in where)
    show = [
        name
        for name in dict.fromkeys(show)
        if name in fields
        and name != measure
        and (_starts(name) & said_names or (asks_failed and _REASON.search(name)))
    ]
    return RunQuery(
        kind=kind,
        measure=None if counts else measure,
        order=order if measure and order in ("highest", "lowest") else None,
        where=where,
        runs=[run.id for run in named],
        show=show[:4],
    )


_OPS: dict[Op, str] = {
    "=": "", "!=": "other than ", ">": "above ", ">=": "at least ", "<": "below ", "<=": "at most ",
}  # fmt: skip
_MOST_ROWS = 20  # of a table


def _safe(value: Any) -> str:
    """Text of a file as text: a name cannot make a link, a citation or a column."""
    text = " ".join(str(value).split())
    text = text if len(text) <= 200 else f"{text[:200].rstrip()}…"
    return re.sub(r"([\\|\[\]<>*`~$]|(?<!\w)_|_(?!\w))", r"\\\1", text)


def _listed(names: Sequence[str]) -> str:
    more = [f"{len(names) - _MOST_ROWS} more"] if len(names) > _MOST_ROWS else []
    names = [*names[:_MOST_ROWS], *more]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _count(number: int, noun: str = "run") -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def write_answer(
    found: Comparison, runs: Runs, question: str = ""
) -> tuple[str, list[tuple[Run, str, str]]]:
    """What the comparison found, in words and a table, with a citation at each run; and the
    passages cited (run, ID, text). `question`: what the model read the comparison from, if it did.
    """
    query = found.query
    measure = query.measure
    field = _safe(measure or "")
    cited: dict[str, tuple[Run, str, str]] = {}

    def cite(run: Run) -> str:
        cited[run.id] = (run, *runs.passage_with(run, measure))
        return f"[[{cited[run.id][1]}]]"

    def name(run: Run) -> str:
        return f"**{_safe(run.name)}** {cite(run)}"

    def value(run: Run, of: str | None = measure) -> str:
        return _safe(shown(run.values[of])) if of in run.values else "–"

    limits = [f"{_safe(c.field)} {_OPS[c.op]}{_safe(c.value)}" for c in query.where]
    where = f" with {_listed(limits)}" if limits else ""
    rows = found.rows
    is_date = any(as_date(run.values.get(measure or "")) for run in rows)
    top, bottom = ("latest", "earliest") if is_date else ("highest", "lowest")
    end = bottom if query.order == "lowest" else top
    lines: list[str] = []
    columns = [*([measure] if measure else []), *query.show]
    columns += [difference.field for difference in found.differ]
    fixed = {c.field for c in query.where if c.op == "="}  # one value, which is said
    columns = [c for c in dict.fromkeys(columns) if c not in _NAMES and c not in fixed]

    if query.kind in ("best", "average") and not measure:
        names = [_safe(name) for name in runs.measures]
        lines.append(f"I found no value in your {_count(len(runs.runs))} that matches this.")
        if names:
            lines.append(f"What can be compared: {_listed(names)}.")
        rows = []
    elif not rows:
        if found.without:
            lines.append(f"No run{where} has a value for {field}.")
        elif found.unfinished:
            lines.append(f"No finished run{where} has a value for {field}.")
        else:
            lines.append(f"There is no run{where}, among your {_count(len(runs.runs))}.")
    elif query.kind == "best" and measure:
        of = f"of {_count(len(rows))}{where}" if len(rows) > 1 else f"the only run{where}"
        if len(found.best) == 1:  # cited at the value: the app marks what a citation follows
            [best] = found.best
            lines.append(
                f"**{_safe(best.name)}** has the {end} {field}, {of}: "
                f"**{value(best)}** {cite(best)}."
            )
        else:
            names = _listed([name(run) for run in found.best[:_MOST_ROWS]])
            lines.append(f"{names} have the {end} {field}, {of}: **{value(found.best[0])}**.")
    elif query.kind == "average" and measure:
        if found.average is None:
            lines.append(f"{field} has no average.")
        else:
            of = _count(len(rows)) + where
            lines.append(f"The average {field} of {of} is **{found.average}**.")
    elif query.kind == "compare" and found.apart is not None:
        first, second = rows
        if found.apart == "0":
            lines.append(
                f"{name(first)} and {name(second)} have the same {field}: **{value(first)}**."
            )
        else:
            more = "lower" if query.order == "lowest" else "higher"
            lines.append(
                f"**{_safe(first.name)}** has the {more} {field}: **{value(first)}** "
                f"{cite(first)}, against **{value(second)}** for {name(second)}. "
                f"The difference is **{found.apart}**."
            )
    elif query.kind == "count":
        lines.append(f"**{_count(len(rows))}**{where}: {_listed([name(run) for run in rows])}.")
    elif len(rows) == 1 and columns:
        said = "; ".join(f"{_safe(column)} **{value(rows[0], column)}**" for column in columns)
        lines.append(f"{name(rows[0])}{where}: {said}.")
    elif len(rows) == 1:
        lines.append(f"{name(rows[0])}{where}:")
    elif measure and query.order:
        lines.append(f"{_count(len(rows))}{where}, {end} {field} first:")
    else:
        lines.append(f"{_count(len(rows))}{where}:")

    if question and measure and rows and not _names_measure(question, measure, runs):
        lines.append(f"Your question does not name {field}: RCA took it as the value you meant.")

    listed = rows[:_MOST_ROWS]
    if query.kind == "count":
        pass
    elif len(rows) > 1 and (columns or len(rows) > 4):
        if any(run.state != "complete" for run in rows):
            columns = [column for column in columns if column not in STATE_NAMES] + [""]
        if "date" not in columns and not measure:
            columns.append("date")
        head = ["Run", *(_safe(column) or "status" for column in columns)]
        table = [head, ["---"] * len(head)]
        for run in listed:
            cells = [value(run, column) if column else run.state for column in columns]
            table.append([f"{_safe(run.name)} {cite(run)}", *cells])
        lines.append("\n".join(f"| {' | '.join(row)} |" for row in table))
        if len(rows) > len(listed):
            lines.append(f"The first {len(listed)} of {len(rows)} are shown.")
    elif listed and not columns:  # some runs beside each other: what they do not have in common
        names = [column for column in runs.fields if column not in _NAMES]
        names = [c for c in names if any(c in run.values for run in listed)]
        if len(listed) > 1:
            names = [c for c in names if len({value(run, c) for run in listed}) > 1]
        table = [["", *(f"{_safe(run.name)} {cite(run)}" for run in listed)]]
        table.append(["---"] * len(table[0]))
        table += [[_safe(c), *(value(run, c) for run in listed)] for c in names[:40]]
        lines.append("\n".join(f"| {' | '.join(row)} |" for row in table))

    if found.differ:
        names = _listed([_safe(difference.field) for difference in found.differ])
        lines.append(f"Not all of these runs have the same {names}, so compare them with care.")
    if found.unfinished and rows:
        names = [f"{_safe(run.name)} ({run.state})" for run in found.unfinished]
        lines.append(f"Left out, as not finished: {_listed(names)}.")
    if found.without and rows:
        names = [_safe(run.name) for run in found.without]
        lines.append(f"No value for {field}: {_listed(names)}.")
    if runs.unread:
        lines.append(f"Could not be read: {_listed([_safe(title) for title in runs.unread])}.")
    return "\n\n".join(lines), list(cited.values())


def with_run_tags(answer: str, runs: Runs) -> str:
    """The answer of a model that read the runs, with a citation at the first mention of each run
    it names without one: a small model often leaves them out."""
    named = _split_names(re.sub(r"\[\[.*?\]\]", " ", answer), runs)[0]
    for run in named:
        tag = f"[[{runs.passage_with(run, None)[0]}]]"
        if tag in answer or [other.title for other in named].count(run.title) > 1:
            continue
        others = [
            re.escape(other.title) for other in runs.runs if len(other.title) > len(run.title)
        ]
        longer = rf"(?!{'|'.join(others)})" if others else ""  # "Falcon" is not in "Falcon 2"
        flags = re.IGNORECASE if re.search(r"\d", run.title) else 0
        name = rf"(?<!\w){longer}{re.escape(run.title)}(?!\w)\**"
        answer = re.sub(
            name, lambda found, tag=tag: f"{found.group(0)} {tag}", answer, count=1, flags=flags
        )
    return answer


def is_answered(found: Comparison) -> bool:
    asks_value = found.query.kind in ("best", "average")
    return bool(found.rows) and not (asks_value and not found.query.measure)
