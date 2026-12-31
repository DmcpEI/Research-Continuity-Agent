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
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from functools import cached_property
from math import isfinite
from operator import itemgetter
from typing import Annotated, Any, Literal
from weakref import WeakKeyDictionary

from pydantic import BaseModel, Field, model_validator

Value = str | int | float | bool | None
State = Literal["complete", "failed", "running", "unknown"]
Kind = Literal["best", "list", "compare", "average", "count"]
Op = Literal["=", "!=", ">", ">=", "<", "<="]

# In this order: "not finished" is not "finished", nor is "finished with errors".
_STATES: tuple[tuple[State, re.Pattern[str]], ...] = tuple(
    (state, re.compile(rf"(?<![^\W_])(?:{words})", re.IGNORECASE))
    for state, words in (
        ("complete", r"early[\s_-]*stop|stopped[\s_-]+early"),
        ("running", r"(?:not|never|n[ãa]o)[\s_-]+(?:yet[\s_-]+)?(?:finish|complet|done|start|conclu|termin|acab)"
                    r"|incomplet|unfinish"
                    r"|in[\s_-]*progress|em[\s_-]+curso|a[\s_-]+correr"),
        ("failed", r"unsucc|(?:not|n[ãa]o)[\s_-]+succ|fail|crash|err(?:or)?|kill|abort|cancel|time[\s_-]*d?[\s_-]*out"
                   r"|out[\s_-]*of[\s_-]*mem|oom|preempt|interrupt|diverge|stopped|terminated|node_fail"
                   r"|falh|cancelad"),
        ("complete", r"complet|finish|done|succe|ok(?![^\W_])|passed|conclu|terminad|acabad"),
        ("running", r"running|pending|queue|start|schedul|paus"),
    )
)  # fmt: skip
STATE_NAMES = ("status", "state")
DATE_NAMES = ("date", "started", "started_at", "start_time", "created", "created_at", "timestamp")
# What a file puts its values under. Left out of their names when that leaves them different.
_CHOSEN = frozenset(
    "config configuration params parameters hyperparameters hparams settings args".split()
)
_MEASURED = frozenset("metrics results result summary".split())
_WRAPPERS = _CHOSEN | _MEASURED | {"metadata", "meta"}
_LONGEST_LIST = 20  # a longer one is the course of a run, not a measure of it
MOST_BESIDE = 4  # runs, each with all its values; more are a list
_MOST_VALUES = 1000  # of one run, those that stand highest in the file first
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d{1,3})?")
# Read off the name of a measure: which end is the good one.
_LESS_IS_BETTER = re.compile(
    r"(?:^|[^a-z])(?:loss|errors?|err|latency|time|runtime|elapsed|delay|duration|ms|secs?|seconds"
    r"|minutes|mins?|hours|collisions?|failures?|perplexity|ppl|nll|entropy|kl|bpd|regret|mae|mse"
    r"|rmse|mape|wer|cer|eer|ece|fpr|fnr|brier|fid|fvd|lpips|ade|fde|chamfer|cost|memory|vram"
    r"|drops?)(?:$|[^a-z])"
)
_MORE_IS_BETTER = re.compile(
    r"(?:^|[^a-z])(?:acc|accuracy|precision|recall|sensitivity|specificity|f|auc|auroc|auprc|ap|map"
    r"|iou|miou|dice|scores?|success|successes|reward|returns?|bleu|rouge|meteor|cider|psnr|ssim|r"
    r"|throughput|fps|correct|solved|wins?|free|to_failure|coverage|utili[sz]ation)(?:$|[^a-z])"
)
# Parts of a whole, which one file writes as 0.89 and another as 89. Not a loss or a time: those can
# be 0.5 in one run and 12 in another.
_SHARES = re.compile(
    r"(?:^|[^a-z])(?:acc|accuracy|precision|recall|sensitivity|specificity|f_?\d|auc|auroc|auprc|ap"
    r"|iou|miou|dice|scores?|success|bleu|rouge|meteor|coverage|utili[sz]ation)(?:$|[^a-z])"
)
_RATES = re.compile(  # whichever end is the good one
    r"(?:^|[^a-z])(?:(?:error|win|pass|hit|solve|success|failure|collision|completion|detection)_rate"
    r"|wer|cer|eer|ece|fpr|fnr|top_?\d+|hits?@\d+|exact_match)(?:$|[^a-z])"
)
_MEAN_AP = re.compile(  # "map_size" is of a map
    r"mAP(?![a-z])|(?:^|[^a-zA-Z])map(?:$|[_@]?\d|_(?:small|medium|large)$)"
)
_NO_SHARE = re.compile(
    r"(?:^|[^a-z])(?:weights?|coef\w*|threshold|std|stdev|var|variance|reward|bonus|penalty|size"
    r"|resolution|margin|radius|[mc]m)(?:$|[^a-z])|_m(?:$| )"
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
    # What the question also says and this cannot hold. For the answer, not kept.
    left_out: list[str] = Field(default_factory=list, exclude=True)

    @model_validator(mode="after")
    def _one_value_in_one_place(self) -> RunQuery:
        """ "Split test or train, and latency below 150": the two of an "or" stand together, however
        they were given, or the words of the filter say something else than it does."""
        place: dict[str | int, int] = {}
        self.where.sort(
            key=lambda c: place.setdefault(c.field if c.op == "=" else id(c), len(place))
        )
        return self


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


class Scales(BaseModel):
    """A share that some runs seem to give as a part of 1 and others as a part of 100."""

    field: str
    of_one: list[Run]
    of_hundred: list[Run]


class Comparison(BaseModel):
    query: RunQuery
    rows: list[Run]  # in order, the ones the answer is about first
    best: list[Run] = Field(default_factory=list)  # more than one when they are equal
    average: str | None = None
    apart: str | None = None  # between the two runs of a comparison
    unfinished: list[Run] = Field(default_factory=list)  # left out: failed or still going
    without: list[Run] = Field(default_factory=list)  # left out: no such value
    differ: list[Difference] = Field(default_factory=list)
    unknown: list[Run] = Field(default_factory=list)  # left out: no value for a condition
    scales: list[Scales] = Field(default_factory=list)

    def is_mixed(self, field: str) -> bool:
        """Whether the runs are ranked or left out by a value that is on two scales."""
        # "Above 0" is met on either scale.
        decides = {self.query.measure, *(c.field for c in self.query.where if as_number(c.value))}
        return field in decides and any(scales.field == field for scales in self.scales)

    @property
    def has_no_order(self) -> bool:
        """No run is the best, and there is no average: that would mix two scales."""
        return bool(self.query.measure) and any(self.is_mixed(one.field) for one in self.scales)


def state_of(value: Any) -> State:
    """ "FAILED: OOM" and "timeout" are failed too; "0 errors" says nothing of it."""
    text = str(value)[:200]
    text = re.sub(r"\([^)]*\)", " ", text).strip() or text  # "complete (failed twice before)"
    text = re.sub(r"\b(?:no|0|without|sem)\s+\w+", " ", text)
    text = re.sub(r"\berr\w*\s*[:=]\s*(?:0|no|none|null|false|n/a)\b", " ", text, flags=re.I)
    return next((state for state, words in _STATES if words.search(text)), "unknown")


def says_state(field: str) -> bool:
    return field.rpartition(".")[2].casefold() in STATE_NAMES


def as_number(value: Value) -> Fraction | None:
    """Exactly what the file says: 0.86 - 0.82 is 0.04. YAML reads "2e-5" as text."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        bare = text.removesuffix("%").rstrip()
        if not re.fullmatch(r"[-+]?[1-9]\d{0,2}(?:,\d{3})+", bare):  # 1,234 can be either
            bare = re.sub(r"^([-+]?\d+),(\d+)$", r"\1.\2", bare)
        if len(bare) >= 40 or not _NUMBER.fullmatch(bare) or not isfinite(float(bare)):
            return None
        return Fraction(bare) / (100 if text.endswith("%") else 1)
    try:
        return Fraction(str(value)) if isfinite(value) else None
    except (OverflowError, ValueError):  # a whole number of hundreds of digits
        return None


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
    texts = [str(value).strip().lower().replace(",", ".") for value in like]
    if texts and all(text.endswith("%") for text in texts):
        return _written(number * 100, [text.removesuffix("%").rstrip() for text in texts]) + "%"
    texts = [f"{as_number(text)}" if text.endswith("%") else text for text in texts]
    if any("e" in text or "/" in text for text in texts):
        try:
            return f"{float(number):.4g}"
        except OverflowError:
            return f"{Decimal(number.numerator) / Decimal(number.denominator):.4g}"
    places = max((len(text.partition(".")[2]) for text in texts), default=0) + 1
    text = f"{float(round(number, places)):.{places}f}"
    return text.rstrip("0").rstrip(".")


def _flat(data: Mapping[str, Any]) -> tuple[dict[tuple[str, ...], Value], bool]:
    """The values by where they stand, level by level, and whether that is all of them."""
    found: dict[tuple[str, ...], Value] = {}
    level: list[tuple[tuple[str, ...], Any]] = [((), data)]
    while level:
        below: list[tuple[tuple[str, ...], Any]] = []
        for path, value in level:
            if isinstance(value, dict):
                below += [((*path, str(name)), item) for name, item in value.items()]
            elif isinstance(value, list) and any(isinstance(item, dict | list) for item in value):
                if len(value) > _LONGEST_LIST:
                    found[path] = f"{len(value)} entries"
                else:
                    below += [((*path, str(place)), item) for place, item in enumerate(value, 1)]
            elif isinstance(value, list):
                more = f", … ({len(value)} values)" if len(value) > _LONGEST_LIST else ""
                found[path] = ", ".join(shown(item) for item in value[:_LONGEST_LIST]) + more
            else:
                found[path] = value
            if len(found) >= _MOST_VALUES:
                return found, False
        level = below
    return found, True


def _first(data: Mapping[str, Any], names: Sequence[str]) -> Any:
    """A value by one of its usual names, at the top of the file or one group down."""
    groups = [data, *(item for item in data.values() if isinstance(item, dict))]
    lowered = [{str(name).casefold(): value for name, value in group.items()} for group in groups]
    return next((g[n] for g in lowered for n in names if g.get(n) not in (None, "")), None)


def _same_text(text: str) -> str:
    """ "Unseen mugs" and "unseen_mugs" are one value."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s_-]+", "", text) or text.strip()


def joined(text: str, chunk: str, overlap: int) -> str:
    """A passage added to the text before it, without the words the two share."""
    shortest = 19 if overlap >= 40 else overlap // 2  # fewer are the same by chance
    for shared in range(min(len(text), len(chunk), overlap), shortest, -1):
        if text.endswith(chunk[:shared]):
            return text + chunk[shared:]
    return f"{text}\n\n{chunk}" if text else chunk


def _read(passages: Sequence[tuple[str, str]], overlap: int) -> dict[str, Any] | None:
    """The file its passages are of. They were cut with the overlap set at the time, so when they
    do not fit together with the one of today, others are tried."""
    for tried in (overlap, 2000, 0):
        if tried:
            text = ""
            for _, passage in passages:
                text = joined(text, passage, tried)
        else:
            text = "".join(passage for _, passage in passages)
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            continue
        return data if isinstance(data, dict) else None
    return None


def short(path: tuple[str, ...]) -> str:
    """The name of a value without the groups that files put values under."""
    while len(path) > 1 and path[0].casefold() in _WRAPPERS:
        path = path[1:]
    return ".".join(path)


def measured(path: tuple[str, ...]) -> bool | None:
    """Whether a value was measured or is a setting; None when its place does not say."""
    group = path[0].casefold()
    return group in _MEASURED if len(path) > 1 and group in _CHOSEN | _MEASURED else None


class Runs:
    """The runs of a library, with one name for each value whatever group it stands in."""

    def __init__(
        self,
        stored: Mapping[str, tuple[str, Sequence[tuple[str, str]]]],
        overlap: int = 0,
        only: Collection[str] | None = None,
    ) -> None:
        """`stored`: title and passages of each experiment (GraphStore.experiment_passages).
        `only`: the ones to have. Names are given with all of them in view, so that a value has one
        name whichever are chosen."""
        self._passages = {source_id: passages for source_id, (_, passages) in stored.items()}
        self.runs: list[Run] = []
        self.unread: list[str] = []
        self.cut: list[str] = []  # with more values than are read
        read = []
        titles = Counter(title for title, _ in stored.values())
        for source_id, (title, passages) in stored.items():
            data = _read(passages, overlap)
            is_chosen = only is None or source_id in only
            if data is None:
                if is_chosen:
                    self.unread.append(title)
                continue
            flat, is_all = _flat(data)
            if is_chosen and not is_all:
                self.cut.append(title)
            read.append((source_id, title, data, flat))
        names = self._names([flat for *_, flat in read])
        # Every name in the library, and whether it is of settings, of what was measured, or both.
        self._kinds: dict[str, set[bool | None]] = {}
        for path, name in names.items():
            self._kinds.setdefault(name, set()).add(measured(path))
        self._ordered = {  # those that can be a measure
            names[path]
            for *_, flat in read
            for path, value in flat.items()
            if as_number(value) is not None or as_date(value)
        }
        for source_id, title, data, flat in read:
            if only is not None and source_id not in only:
                continue
            state = state_of(_first(data, STATE_NAMES))
            date = _first(data, DATE_NAMES)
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
    def _names(files: Sequence[Mapping[tuple[str, ...], Value]]) -> dict[tuple[str, ...], str]:
        """A short name for the value at each path. "Accuracy", `metrics.accuracy` and
        `results.accuracy` of three runs are one; two of one run are not. A setting (`config.loss`)
        is another value than what was measured (`results.loss`, or `loss` of its own); each then has
        the full name it has in the first file."""

        def key(path: tuple[str, ...]) -> str:
            return short(path).casefold()

        settings, results, spelled = set(), set(), {}
        for file in files:
            of_file = {key(path) for path in file if measured(path) is False}
            settings |= of_file
            results |= {
                key(path)
                for path in file
                if measured(path) or (measured(path) is None and key(path) in of_file)
            }
            for path in file:
                spelled.setdefault(key(path), short(path))
        both = settings & results

        def value(path: tuple[str, ...]) -> tuple[str, bool]:
            return key(path), key(path) in both and measured(path) is False

        first: dict[tuple[str, bool], str] = {}
        apart: set[tuple[str, bool]] = set()
        for file in files:
            count = Counter(value(path) for path in file)
            apart |= {one for one, times in count.items() if times > 1}
            for path in file:
                first.setdefault(value(path), ".".join(path))

        def name(path: tuple[str, ...]) -> str:
            if value(path) in apart:
                return ".".join(path)
            return first[value(path)] if key(path) in both else spelled[key(path)]

        return {path: name(path) for file in files for path in file}

    def _as_named_now(self, query: RunQuery) -> RunQuery:
        """A kept query with the names of today: "loss" is "metrics.loss" once some run has a setting
        of that name, and may be "loss" again when that run is gone. A setting is never taken for
        what was measured, nor one of two for the other: then no run has the value, and that is
        said."""

        def now(field: str, needs_order: bool = False) -> str:
            if field in self._kinds or field == "name":
                return field
            path = tuple(field.split("."))
            same = [
                name
                for name, kinds in self._kinds.items()
                if short(tuple(name.split("."))).casefold() == short(path).casefold()
                and not (measured(path) and kinds == {False})
                and not (measured(path) is False and False not in kinds)
                and (not needs_order or name in self._ordered)
            ]
            return same[0] if len(same) == 1 else field

        measure = now(query.measure, True) if query.measure else None
        return query.model_copy(
            update={
                "measure": measure,
                "where": [
                    c.model_copy(update={"field": now(c.field, c.op not in ("=", "!="))})
                    for c in query.where
                ],
                "show": [measure if one == query.measure else now(one) for one in query.show],
            }
        )

    @cached_property
    def fields(self) -> dict[str, list[Value]]:
        """Every value the runs have, by name, each different one once."""
        found: dict[str, dict[str, Value]] = {}
        for run in self.runs:
            for name, value in run.values.items():
                found.setdefault(name, {}).setdefault(shown(value), value)
        return {name: list(values.values()) for name, values in found.items()}

    @cached_property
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
        if condition.field == "name":
            return (_same_text(run.title) == _same_text(condition.value)) == (condition.op == "=")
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
            states = state_of(value), state_of(condition.value)
            if says_state(condition.field) and "unknown" not in states:
                left, right = states  # "crashed" is "failed"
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
        """ "85%" is 0.85 of a value that is written 0.86, and 85 of one that is written 86."""
        number = as_number(condition.value)
        if number is None or not condition.value.strip().endswith("%"):
            return number
        values = [as_number(run.values.get(condition.field)) for run in self.runs]
        is_share = all(0 <= value <= 1 for value in values if value is not None)
        return number if is_share else number * 100

    def compare(self, query: RunQuery) -> Comparison:
        query = self._as_named_now(query)
        if query.kind == "count":  # of runs, whatever they have
            query = query.model_copy(update={"measure": None, "order": None})
        named = [run for run in self.runs if not query.runs or run.id in query.runs]
        # "Seed 1 or 2": no run has both.
        either: dict[str, list[Condition]] = {}
        for place, one in enumerate(query.where):
            key = one.field if one.op == "=" else f"{place}"
            either.setdefault(f"{one.op} {key}", []).append(one)

        def meets(run: Run, but: str = "") -> bool:
            """All conditions, or all that are not of the value `but`."""
            conditions = (some for some in either.values() if some[0].field != but)
            return all(any(self._meets(run, c) for c in some) for some in conditions)

        chosen = [run for run in named if meets(run)]
        asked = {c.field for c in query.where if c.field != "name"}
        unknown = [run for run in self.runs if not asked <= run.values.keys()] if asked else []
        measure = query.measure
        # "Did not fail" does not ask for those that are still going.
        asks_state = any(says_state(c.field) and c.op == "=" for c in query.where) or any(
            says_state(c.field) and state_of(c.value) == "complete" for c in query.where
        )
        is_date = measure is not None and any(as_date(run.values.get(measure)) for run in chosen)
        is_any = not measure or is_date or query.unfinished or query.runs or asks_state
        left_out = () if is_any else ("failed", "running")
        unfinished = [run for run in chosen if run.state in left_out]
        chosen = [run for run in chosen if run.state not in left_out]
        found = Comparison(query=query, rows=chosen, unfinished=unfinished, unknown=unknown)
        # What is shown or decides what is: a run that a condition left out for its scale counts too.
        fields = [c.field for c in query.where if as_number(c.value) is not None]
        fields += [measure] if measure else []
        fields += query.show if query.kind != "count" else []
        is_beside = not measure and not query.show and len(chosen) <= MOST_BESIDE
        if query.kind in ("best", "average") and not measure:
            fields = []  # nothing is compared or shown
        elif is_beside and query.kind != "count":
            fields += [
                name for run in chosen for name in run.values
            ]  # they are shown beside each other, with all they have
        for field in filter(_is_share, dict.fromkeys(fields)):
            some = [run for run in named if run.state not in left_out and meets(run, but=field)]
            if measure and not is_date:  # without it, a run is not compared
                some = [run for run in some if run.number(measure) is not None]
            if scales := _scales(field, some):
                found.scales.append(scales)
        if not measure:
            return found

        def place(run: Run) -> Any:
            return as_date(run.values.get(measure)) if is_date else run.number(measure)

        found.without = [run for run in chosen if place(run) is None]
        rows = [run for run in chosen if place(run) is not None]
        if (query.order or query.kind in ("best", "compare")) and not found.has_no_order:
            rows.sort(key=place, reverse=query.order != "lowest")
        found.rows = rows
        if not rows:
            return found
        if query.kind == "best" and not found.has_no_order:
            found.best = [run for run in rows if place(run) == place(rows[0])]
        if not is_date:
            values = [run.values[measure] for run in rows]
            numbers = [run.number(measure) for run in rows]
            if query.kind == "average" and not found.has_no_order:
                found.average = _written(sum(numbers) / len(numbers), values)
            if query.kind == "compare" and len(rows) == 2 and not found.has_no_order:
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


def _is_share(field: str) -> bool:
    name = _spelled(field)
    is_share = better(field) == "highest" and _SHARES.search(name)
    is_share = is_share or _RATES.search(name) or _MEAN_AP.search(field)
    return bool(is_share) and not _NO_SHARE.search(name)


def _scales(field: str, runs: Sequence[Run]) -> Scales | None:
    """The runs of each scale when a share seems to be written on two."""
    values = [(number, run) for run in runs if (number := run.number(field)) is not None]
    of_one = {number for number, _ in values if 0 < number < 1}
    if not of_one or min(values, key=itemgetter(0))[0] < 0:
        return None
    if not 10 * max(of_one) <= max(values, key=itemgetter(0))[0] <= 100:
        return None  # "0.8 and 1.2" are two low ones of 100
    return Scales(
        field=field,
        of_one=[run for number, run in values if number in of_one],
        of_hundred=[run for number, run in values if number > 1],
    )


# What each library's runs were last read from, and the runs.
_kept: WeakKeyDictionary[Any, tuple[object, Runs]] = WeakKeyDictionary()


def runs_of(store: Any, overlap: int, source_ids: Collection[str] | None = None) -> Runs | None:
    """The runs of a library (GraphStore), or of the chosen sources; None without any. Kept until
    one changes: every question asks for them, and a log can be long."""
    versions = store.experiment_versions()
    chosen = {
        source_id for source_id, *_ in versions if source_ids is None or source_id in source_ids
    }
    if not chosen:
        return None
    state = (versions, overlap, chosen)
    kept = _kept.get(store)
    if kept is None or kept[0] != state:
        known = {source_id for source_id, *_ in versions}
        stored = store.experiment_passages()
        runs = Runs({name: run for name, run in stored.items() if name in known}, overlap, chosen)
        kept = _kept[store] = (state, runs)
    return kept[1]


def _spelled(measure: str) -> str:
    """The name as it is, and in words: "testAccuracy" is "test_accuracy"."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", measure).casefold()
    return f"{measure.casefold()} {words}"


def better(measure: str) -> Literal["highest", "lowest"] | None:
    """Which end of a measure is the good one, by its name; None when that does not say it."""
    # "tokens_per_sec" is a rate, and more of what it counts; "sec_per_token" is a time.
    measure, rate = re.subn(
        r"(?:_|\b)(?:per_?|/)(?:s|secs?|seconds?|min|minute|h|hour)$", "", measure
    )
    names = _spelled(measure)
    is_less, is_more = _LESS_IS_BETTER.search(names), _MORE_IS_BETTER.search(names)
    if bool(is_less) == bool(is_more):
        return "highest" if rate and not is_less else None
    return "lowest" if is_less else "highest"
