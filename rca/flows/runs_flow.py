"""A question about the user's runs, answered by code (step 68).

The model turns the question into a `RunQuery`; it sees the names of the values and some examples,
and can only pick names that are in the files. rca/retrieval/runs.py does the comparing, and the
answer is written here. How the filter is held against the question: runs_question.py.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from rca.flows.runs_question import (
    ELSE,
    NAMES,
    names_measure,
    read_filter,
    says_day,
    split_names,
    tokens,
)
from rca.llm.client import ChatMessage, LLMClient
from rca.retrieval.own_notes import asks_about_me, asks_for_papers
from rca.retrieval.runs import (
    MOST_BESIDE,
    STATE_NAMES,
    Comparison,
    Op,
    Run,
    RunQuery,
    Runs,
    Value,
    as_date,
    shown,
)

_RUN_WORDS = re.compile(
    r"\b(?:runs?|experiments?|experi[êe]ncias?|ensaios?|treinos?)\b", re.IGNORECASE
)
_OF_PAPERS = re.compile(
    r"\b(?:papers?|articles?|artigos?|authors?|autores|survey|literature|literatura)\b",
    re.IGNORECASE,
)
_RUN_OF_PAPER = re.compile(
    rf"{_RUN_WORDS.pattern}\s+(?:(?:reported|described|presented)\s+)?"
    r"(?:of|in|from|by|d[oa]s?|n[oa]s?|deste|neste)\s+(?:(?:the|this|that|these|those)\s+)?"
    rf"(?:\w+\s+)?{_OF_PAPERS.pattern}",
    re.IGNORECASE,
)
_LONGEST_QUESTION = 1000  # one with a text pasted into it is about the text
_MOST_NAMES, _MOST_EXAMPLES, _MOST_FIELDS = 150, 8, 80
NONE, ABSENT = "none", "not in the files"

SYSTEM = """You turn a question about a researcher's own experiment runs into a filter. Code runs the filter and does all the counting and arithmetic, so you never answer the question yourself.
- kind: "best" for one end of an order (best, worst, fastest, first, latest, most, fewest); "compare" for named runs against each other, or how much better or slower one is; "average" for a mean; "count" for how many runs; "list" for which runs, a ranking, or a value, status or error of a run; "something else" when no listed value answers it: a reason that is not listed, or a question about papers, notes, plans or people.
- measure: the value the runs are ordered or compared by, or that is asked for. "not in the files" when the question names a measure that is not listed, even if another one is near. "none" when no value is asked for.
- order: "highest" or "lowest" value first. The best success, accuracy or score is the highest; the best time, latency, loss or number of errors is the lowest. The latest date is the highest.
- where: only the conditions the question states, each with the listed name and value. Never one it does not state.
- show: other listed values the question asks to see, such as an error or a setting.
Reply with JSON."""


def may_be_about_runs(question: str, runs: Runs) -> bool:
    """Whether to ask the model for a filter at all."""
    if len(question) > _LONGEST_QUESTION:
        return False
    if not runs.runs or _OF_PAPERS.search(question) or asks_for_papers(question):
        return False
    if _RUN_WORDS.search(question) or split_names(question, runs)[0]:
        return True
    words = tokens(question)
    named = [name for name in runs.fields if (own := tokens(name)) and own <= words]
    if len(named) > 1 or (named and asks_about_me(question)):
        return True
    if named and says_day(question):  # "since 12 October": no paper is asked for by its day
        return True
    # "Grasp success on unseen mugs": a value of the files and what another one is.
    values = (shown(value) for name in runs.fields for value in runs.fields[name] if named)
    return any(len(own := tokens(value[:100])) > 1 and own <= words for value in values)


def asks_for_runs_of_a_paper(question: str, runs: Runs) -> bool:
    """ "The best run of the paper" is none of the user's own. "The experiments for the paper" can
    be: that is no reason to leave out what they wrote."""
    return bool(
        _RUN_OF_PAPER.search(question)
        and not asks_about_me(question)
        and not split_names(question, runs)[0]
    )


def _offered(question: str, runs: Runs) -> dict[str, list[Value]]:
    """The values the model can pick from. Of too many: first those the question has a word of,
    then those that differ between the runs."""
    said = tokens(question)
    listed = [(name, values) for name, values in runs.fields.items() if name not in NAMES]
    listed.sort(key=lambda one: (not tokens(one[0]) & said, len(one[1]) == 1))
    kept = dict(listed[:_MOST_FIELDS])
    return {name: values for name, values in runs.fields.items() if name in kept}


def filter_messages(question: str, runs: Runs) -> list[ChatMessage]:
    lines = []
    for name, values in _offered(question, runs).items():
        some = ", ".join(shown(value)[:40] for value in values[:_MOST_EXAMPLES])
        lines.append(f"- {name}: {some}{', ...' if len(values) > _MOST_EXAMPLES else ''}")
    names = ", ".join(run.name for run in runs.runs[:_MOST_NAMES])
    content = f"Runs: {names}\n\nValues of the runs, with examples:\n" + "\n".join(lines)
    return [
        ChatMessage(role="system", content=SYSTEM),
        ChatMessage(role="user", content=f"{content}\n\nQuestion: {question}"),
    ]


def filter_schema(runs: Runs, question: str = "") -> dict[str, Any]:
    fields = list(_offered(question, runs))
    measures = [name for name in runs.measures if name in fields]
    kinds = ["best", "list", "compare", "average", "count", ELSE]  # only the last is used
    condition = {
        "type": "object",
        "properties": {
            "field": {"type": "string", "enum": fields},
            "op": {"type": "string", "enum": ["=", "!=", ">", ">=", "<", "<="]},
            # Also bare numbers: held to text, a small model that means 2 writes blanks to its end.
            "value": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]},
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
    reply = llm.chat_json(filter_messages(question, runs), filter_schema(runs, question))
    return read_filter(reply.text, question, runs), reply.raw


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


def _unfinished(run: Run) -> str:
    return f" ({run.state})" if run.state in ("failed", "running") else ""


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

    limits: list[str] = []
    for place, c in enumerate(query.where):
        if c.op == "=" and any(o.op == "=" and o.field == c.field for o in query.where[:place]):
            limits[-1] += f" or {_safe(c.value)}"
        else:
            limits.append(f"{_safe(c.field)} {_OPS[c.op]}{_safe(c.value)}")
    where = f" with {_listed(limits)}" if limits else ""
    rows = found.rows
    is_date = any(as_date(run.values.get(measure or "")) for run in rows)
    top, bottom = ("latest", "earliest") if is_date else ("highest", "lowest")
    end = bottom if query.order == "lowest" else top
    lines: list[str] = []
    columns = [*([measure] if measure else []), *query.show]
    columns += [difference.field for difference in found.differ]
    fields = [c.field for c in query.where if c.op == "="]
    fixed = {name for name in fields if fields.count(name) == 1}  # one value, which is said
    columns = [c for c in dict.fromkeys(columns) if c not in NAMES and c not in fixed]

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
    elif query.kind == "best" and found.best:
        of = f"of {_count(len(rows))}{where}" if len(rows) > 1 else f"the only run{where}"
        if len(found.best) == 1:  # cited at the value: the app marks what a citation follows
            [best] = found.best
            lines.append(
                f"**{_safe(best.name)}** has the {end} {field}, {of}: "
                f"**{value(best)}** {cite(best)}."
            )
            if beside := [of for of in query.show if of in best.values]:
                said = _listed([f"{_safe(of)} **{value(best, of)}**" for of in beside])
                lines[-1] += f" It has {said}."
        else:
            names = _listed([name(run) for run in found.best[:_MOST_ROWS]])
            lines.append(f"{names} have the {end} {field}, {of}: **{value(found.best[0])}**.")
    elif query.kind == "average" and not found.has_no_order:
        if len(rows) == 1:
            lines.append(
                f"Only 1 {'finished ' if found.unfinished else ''}run{where} has a value for {field}, so there is no average: "
                f"**{_safe(rows[0].name)}**, **{value(rows[0])}** {cite(rows[0])}."
            )
        elif found.average is None:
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
        said = [name(run) + _unfinished(run) for run in rows[: _MOST_ROWS + 1]]
        said += [""] * (len(rows) - len(said))  # only counted
        lines.append(f"**{_count(len(rows))}**{where}: {_listed(said)}.")
    elif len(rows) == 1 and columns:
        said = "; ".join(f"{_safe(column)} **{value(rows[0], column)}**" for column in columns)
        lines.append(f"{name(rows[0])}{where}: {said}.")
    elif len(rows) == 1:
        lines.append(f"{name(rows[0])}{where}:")
    elif measure and query.order and not found.has_no_order:
        lines.append(f"{_count(len(rows))}{where}, {end} {field} first:")
    else:
        lines.append(f"{_count(len(rows))}{where}:")

    if question and measure and rows and not names_measure(question, measure, runs):
        lines.append(f"Your question does not name {field}: RCA took it as the value you meant.")

    listed = rows[:_MOST_ROWS]
    if query.kind == "count":
        pass
    elif len(rows) > 1 and (columns or len(rows) > MOST_BESIDE):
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
        names = [column for column in runs.fields if column not in NAMES]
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
    if found.unknown:
        names = _listed([_safe(run.name) for run in found.unknown])
        of = _listed([_safe(name) for name in dict.fromkeys(c.field for c in query.where)])
        lines.append(f"Not looked at, as {of} is not in the file: {names}.")
    for scales in reversed(found.scales):  # first: it can make the rest wrong
        small, large = (
            _listed([f"{_safe(run.name)} ({value(run, scales.field)})" for run in some])
            for some in (scales.of_one, scales.of_hundred)
        )
        lines.insert(
            0,
            f"The values of {_safe(scales.field)} seem to be on two scales: {small} against "
            f"{large}. "
            + (
                "RCA takes them as they are written, so what follows may be wrong."
                if found.is_mixed(scales.field) and not (measure and rows)
                else "RCA does not convert them, so RCA names no best run, average or difference: "
                "these are the values as they are written."
                if found.is_mixed(scales.field)
                else "They are shown as they are written."
            ),
        )
    if query.left_out:
        said = _listed([f"“{_safe(text)}”" for text in query.left_out])
        lines.insert(0, f"RCA could not use {said} from your question.")
    if runs.cut:
        names = _listed([_safe(title) for title in runs.cut])
        lines.append(f"Too many values to read them all: {names}.")
    if runs.unread:
        lines.append(f"Could not be read: {_listed([_safe(title) for title in runs.unread])}.")
    return "\n\n".join(lines), list(cited.values())


# Code, links, addresses and citations: no place for a citation.
_NO_PROSE = re.compile(
    r"(```.*?(?:```|$)|`[^`]*`|\[\[.*?\]\]|\[[^\]\n]*\]\([^)\n]*\)|https?://\S+)", re.DOTALL
)


def with_run_tags(answer: str, runs: Runs) -> str:
    """The answer of a model that read the runs, with a citation at the first mention of each run
    it names without one: a small model often leaves them out."""
    parts = _NO_PROSE.split(answer)  # every second one is what splits them
    named = split_names(" ".join(parts[::2]), runs)[0]
    for run in named:
        tag = f"[[{runs.passage_with(run, None)[0]}]]"
        if tag in answer or [other.title for other in named].count(run.title) > 1:
            continue
        others = [
            re.escape(other.title) for other in runs.runs if len(other.title) > len(run.title)
        ]
        longer = rf"(?!{'|'.join(others)})" if others else ""  # "Falcon" is not in "Falcon 2"
        if re.fullmatch(r"[\d.,]+", run.title):
            continue  # a run called "3"
        flags = re.IGNORECASE if re.search(r"\d", run.title) else 0
        name = re.compile(rf"(?<!\w){longer}{re.escape(run.title)}(?!-?\w)\**", flags)
        for place in range(0, len(parts), 2):
            if found := name.search(parts[place]):
                parts[place] = f"{parts[place][: found.end()]} {tag}{parts[place][found.end() :]}"
                break
    return "".join(parts)


def is_answered(found: Comparison) -> bool:
    asks_value = found.query.kind in ("best", "average")
    return bool(found.rows) and not (asks_value and not found.query.measure)
