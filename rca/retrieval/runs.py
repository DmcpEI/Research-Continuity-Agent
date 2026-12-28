"""The user's experiment runs as records, compared in Python (step 68).

A run is an experiment file in the library: any names and any nesting, so nothing is assumed about
them but a name. What is asked of the runs is a `RunQuery`; the model only fills one in
(rca/flows/runs_flow.py), and the user can change it. Every number shown is a value of a file, or
worked out here.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from fractions import Fraction
from math import isfinite
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

Value = str | int | float | bool | None
State = Literal["complete", "failed", "running", "unknown"]
Kind = Literal["best", "list", "compare", "average", "count"]
Op = Literal["=", "!=", ">", ">=", "<", "<="]

_STATES: dict[str, State] = {
    word: state
    for state, words in {
        "complete": "complete completed finished done success succeeded successful ok",
        "failed": "failed failure crashed error errored killed aborted cancelled canceled",
        "running": "running pending queued started scheduled paused in-progress in_progress",
    }.items()
    for word in words.split()
}
STATE_NAMES = ("status", "state")
_DATE_NAMES = ("date", "started", "started_at", "start_time", "created", "created_at", "timestamp")
# What a file puts its values under. Left out of their names when that leaves them different.
_WRAPPERS = frozenset(
    "metrics metadata meta config configuration params parameters hyperparameters hparams results "
    "result summary settings args".split()
)
_LONGEST_LIST = 20
_MOST_VALUES = 300  # of one run: a curve of thousands of steps is no measure
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
# Read off the name of a measure: which end is the good one.
_LESS_IS_BETTER = re.compile(
    r"(?:^|[^a-z])(?:loss|errors?|err|latency|time|duration|ms|secs?|seconds|minutes|mins?|hours"
    r"|collisions?|failures?|perplexity|ppl|mae|mse|rmse|wer|cer|fid|cost|memory|vram|drops?)"
    r"(?:$|[^a-z])"
)
# Runs with other values here were not measured on the same thing.
_MEASURED_ON = frozenset("split dataset data test_set testset benchmark task scene scenes".split())


class Condition(BaseModel):
    field: str = Field(max_length=300)
    op: Op = "="
    value: str = Field(max_length=300)


class RunQuery(BaseModel):
    """What is asked of the runs. Names of values are those of `Runs.fields`."""

    kind: Kind = "list"
    measure: str | None = Field(default=None, max_length=300)
    order: Literal["highest", "lowest"] | None = None
    where: list[Condition] = Field(default_factory=list, max_length=20)
    runs: list[Annotated[str, Field(max_length=300)]] = Field(default_factory=list, max_length=500)
    show: list[Annotated[str, Field(max_length=300)]] = Field(default_factory=list, max_length=8)
    # Runs that failed or are still going have numbers of a part only.
    unfinished: bool = False


class Run(BaseModel):
    id: str
    name: str  # as shown: with the end of the ID when two runs have one title
    title: str = ""
    state: State = "unknown"
    date: str | None = None
    values: dict[str, Value] = Field(default_factory=dict)

    def number(self, field: str | None) -> Fraction | None:
        return as_number(self.values.get(field)) if field else None


class Difference(BaseModel):
    """A thing the compared runs were not all measured on: its values, and the runs of each."""

    field: str
    runs: dict[str, list[str]]


class Comparison(BaseModel):
    query: RunQuery
    rows: list[Run]  # in order, the ones the answer is about first
    best: list[Run] = Field(default_factory=list)  # more than one when they are equal
    average: str | None = None
    apart: str | None = None  # between the two runs of a comparison
    unfinished: list[Run] = Field(default_factory=list)  # left out: failed or still going
    without: list[Run] = Field(default_factory=list)  # left out: no such value
    differ: list[Difference] = Field(default_factory=list)


def state_of(value: Any) -> State:
    return _STATES.get(str(value).strip().casefold(), "unknown")


def as_number(value: Value) -> Fraction | None:
    """Exactly what the file says: 0.86 - 0.82 is 0.04. YAML reads "2e-5" as text."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        return Fraction(value) if len(value) < 40 and _NUMBER.fullmatch(value) else None
    return Fraction(str(value)) if isfinite(value) else None


def as_date(value: Value) -> datetime | None:
    """In UTC, so that runs from two computers are in order."""
    if not isinstance(value, str) or not re.match(r"\d{4}-\d\d-\d\d", value):
        return None
    try:
        found = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


def shown(value: Value) -> str:
    if value is None or isinstance(value, bool):
        return {None: "none", True: "true", False: "false"}[value]
    return str(value)


def _written(number: Fraction, like: Iterable[Value]) -> str:
    """A worked-out number with one decimal more than the ones it is from, at most."""
    texts = [str(value).lower() for value in like]
    if any("e" in text for text in texts):
        return f"{float(number):.4g}"
    places = max((len(text.partition(".")[2]) for text in texts), default=0) + 1
    text = f"{float(round(number, places)):.{places}f}"
    return text.rstrip("0").rstrip(".")


def _flat(value: Any, path: tuple[str, ...], into: dict[tuple[str, ...], Value]) -> None:
    if len(into) >= _MOST_VALUES:
        return
    if isinstance(value, dict):
        for name, item in value.items():
            _flat(item, (*path, str(name)), into)
    elif isinstance(value, list) and any(isinstance(item, dict | list) for item in value):
        for place, item in enumerate(value, 1):
            _flat(item, (*path, str(place)), into)
    elif isinstance(value, list):
        more = f", … ({len(value)} values)" if len(value) > _LONGEST_LIST else ""
        into[path] = ", ".join(shown(item) for item in value[:_LONGEST_LIST]) + more
    else:
        into[path] = value


def _first(data: Mapping[str, Any], names: Sequence[str]) -> Any:
    """A value by one of its usual names, at the top of the file or one group down."""
    groups = [data, *(item for item in data.values() if isinstance(item, dict))]
    lowered = [{str(name).casefold(): value for name, value in group.items()} for group in groups]
    return next((g[n] for g in lowered for n in names if g.get(n) not in (None, "")), None)


def _same_text(text: str) -> str:
    """ "Unseen mugs" and "unseen_mugs" are one value."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\W_]+", "", text) or text.strip()


def joined(text: str, chunk: str, overlap: int) -> str:
    """A passage added to the text before it, without the words the two share."""
    for shared in range(min(len(text), len(chunk), overlap), 19, -1):
        if text.endswith(chunk[:shared]):
            return text + chunk[shared:]
    return f"{text}\n\n{chunk}" if text else chunk


class Runs:
    """The runs of a library, with one name for each value whatever group it stands in."""

    def __init__(
        self, stored: Mapping[str, tuple[str, Sequence[tuple[str, str]]]], overlap: int = 0
    ) -> None:
        """`stored`: title and passages of each experiment (GraphStore.experiment_passages)."""
        self._passages = {source_id: passages for source_id, (_, passages) in stored.items()}
        self.runs: list[Run] = []
        self.unread: list[str] = []
        read = []
        titles = Counter(title for title, _ in stored.values())
        for source_id, (title, passages) in stored.items():
            text = ""
            for _, passage in passages:
                text = joined(text, passage, overlap)
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):
                data = None
            if not isinstance(data, dict):
                self.unread.append(title)
                continue
            flat: dict[tuple[str, ...], Value] = {}
            _flat(data, (), flat)
            read.append((source_id, title, data, flat))
        names = self._names(path for *_, flat in read for path in flat)
        for source_id, title, data, flat in read:
            state = state_of(_first(data, STATE_NAMES))
            date = _first(data, _DATE_NAMES)
            self.runs.append(
                Run(
                    id=source_id,
                    name=title
                    if titles[title] == 1
                    else f"{title} ({source_id.rpartition('/')[2]})",
                    title=title,
                    state=state,
                    date=date if as_date(date) else None,
                    values={names[path]: value for path, value in flat.items()},
                )
            )
        latest = datetime.min.replace(tzinfo=UTC)
        self.runs.sort(key=lambda run: (as_date(run.date) or latest, run.name), reverse=True)

    @staticmethod
    def _names(paths: Iterable[tuple[str, ...]]) -> dict[tuple[str, ...], str]:
        def short(path: tuple[str, ...]) -> str:
            while len(path) > 1 and path[0].casefold() in _WRAPPERS:
                path = path[1:]
            return ".".join(path)

        found = dict.fromkeys(paths)
        taken: dict[str, int] = {}
        for path in found:
            taken[short(path)] = taken.get(short(path), 0) + 1
        return {path: short(path) if taken[short(path)] == 1 else ".".join(path) for path in found}

    @property
    def fields(self) -> dict[str, list[Value]]:
        """Every value the runs have, by name, each different one once."""
        found: dict[str, dict[str, Value]] = {}
        for run in self.runs:
            for name, value in run.values.items():
                found.setdefault(name, {}).setdefault(shown(value), value)
        return {name: list(values.values()) for name, values in found.items()}

    @property
    def measures(self) -> list[str]:
        """The values that have an order: numbers and dates."""
        return [
            name
            for name, values in self.fields.items()
            if any(as_number(value) is not None or as_date(value) for value in values)
        ]

    def passage_with(self, run: Run, field: str | None) -> tuple[str, str]:
        """The passage of the run (ID and text) that has the value; the first when none does."""
        passages = self._passages[run.id]
        own = json.dumps((field or "").rpartition(".")[2]) + ": "
        line = own + json.dumps(run.values.get(field or ""))
        return next(
            (p for looked in (line, own) for p in passages if field and looked in p[1]),
            passages[0],
        )

    def _meets(self, run: Run, condition: Condition) -> bool:
        """False too when the run does not have the value: nothing is known of it."""
        value = run.values.get(condition.field)
        if value is None:
            return False
        number, asked = as_number(value), self.asked_number(condition)
        if number is not None and asked is not None:
            left, right = number, asked
        elif as_date(value) and as_date(condition.value):
            left, right = as_date(value), as_date(condition.value)
            if len(condition.value.strip()) == 10:  # a day, not its first second
                left = left.replace(hour=0, minute=0, second=0, microsecond=0)
        elif condition.op in ("=", "!="):
            left, right = _same_text(shown(value)), _same_text(condition.value)
            if (state := state_of(value)) != "unknown" and state_of(condition.value) != "unknown":
                left, right = state, state_of(condition.value)  # "crashed" is "failed"
        else:
            return False
        return {
            "=": left == right,
            "!=": left != right,
            ">": left > right,
            ">=": left >= right,
            "<": left < right,
            "<=": left <= right,
        }[condition.op]

    def asked_number(self, condition: Condition) -> Fraction | None:
        """ "85%" of a value that is written 0.86 is 0.85."""
        text = condition.value.strip()
        number = as_number(text.removesuffix("%").strip())
        if number is None or abs(number) <= 1:
            return number
        values = [as_number(run.values.get(condition.field)) for run in self.runs]
        is_share = all(0 <= value <= 1 for value in values if value is not None)
        return number / 100 if is_share and any(v is not None for v in values) else number

    def compare(self, query: RunQuery) -> Comparison:
        chosen = [run for run in self.runs if not query.runs or run.id in query.runs]
        chosen = [run for run in chosen if all(self._meets(run, c) for c in query.where)]
        measure = query.measure
        asks_state = any(c.field.rpartition(".")[2] in STATE_NAMES for c in query.where)
        is_date = measure is not None and any(as_date(run.values.get(measure)) for run in chosen)
        unfinished = []
        if measure and not (is_date or query.unfinished or query.runs or asks_state):
            unfinished = [run for run in chosen if run.state in ("failed", "running")]
            chosen = [run for run in chosen if run not in unfinished]
        found = Comparison(query=query, rows=chosen, unfinished=unfinished)
        if not measure:
            return found

        def place(run: Run) -> Any:
            return as_date(run.values.get(measure)) if is_date else run.number(measure)

        found.without = [run for run in chosen if place(run) is None]
        rows = [run for run in chosen if place(run) is not None]
        if query.order or query.kind in ("best", "compare"):
            rows.sort(key=place, reverse=query.order != "lowest")
        found.rows = rows
        if not rows:
            return found
        if query.kind == "best":
            found.best = [run for run in rows if place(run) == place(rows[0])]
        if not is_date:
            values = [run.values[measure] for run in rows]
            numbers = [run.number(measure) for run in rows]
            if query.kind == "average":
                found.average = _written(sum(numbers) / len(numbers), values)
            if query.kind == "compare" and len(rows) == 2:
                found.apart = _written(abs(numbers[0] - numbers[1]), values)
            if len(rows) > 1:
                found.differ = self._differences(rows)
        return found

    @staticmethod
    def _differences(rows: Sequence[Run]) -> list[Difference]:
        found = []
        for field in dict.fromkeys(name for run in rows for name in run.values):
            if field.rpartition(".")[2].casefold() not in _MEASURED_ON:
                continue
            groups: dict[str, list[str]] = {}
            for run in rows:
                groups.setdefault(shown(run.values.get(field, "not given")), []).append(run.name)
            if len(groups) > 1:
                found.append(Difference(field=field, runs=groups))
        return found


def less_is_better(measure: str) -> bool:
    return bool(_LESS_IS_BETTER.search(measure.casefold()))
