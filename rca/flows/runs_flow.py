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
    better,
    says_state,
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
_RUN_OF_PAPER = re.compile(
    rf"{_RUN_WORDS.pattern}\s+(?:(?:reported|described|presented)\s+)?"
    r"(?:of|in|from|by|d[oa]s?|n[oa]s?|deste|neste)\s+(?:(?:the|this|that|these|those)\s+)?"
    rf"(?:\w+\s+)?{_OF_PAPERS.pattern}",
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
    r"\bhow\s+many\s+(?:(?!do\b|does\b|did\b|have\b|has\b|had\b|are\b|were\b|in\b)\S+\s+){0,3}?"
    r"(?:runs|experiments)\b"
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
# With its sign, and "20k" or "1 million".
_NUMBER = (
    r"(?:(?<![\w.,)])[-\u2212])?\d+(?:[.,]\d+)*(?:e-?\d+)?"
    r"(?:\s*(?:(?-i:[kKM])|thousand|million|mil|milh(?:[ãa]o|[õo]es))\b)?"
)
_SCALES = {"k": 1000, "thousand": 1000, "mil": 1000, "m": 10**6, "mi": 10**6}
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
# What may stand after the number of a limit on the measure; another word is what is counted.
_AFTER_LIMIT = re.compile(
    r"\s*(?:$|[^\w\s]|(?:and|or|in|on|for|of|at|with|when|by|from|is|are|was|were|did|do|have|e|ou|em"
    r"|n[oa]s?|d[eoa]s?|com|para|percent|points?|m?s|secs?|seconds?|mins?|minutes?|hours?|[gm]b)\b)",
    re.IGNORECASE,
)
_LOW_END = re.compile(
    r"\b(?:lowest|smallest|fewest|shortest|minimum|oldest|earliest|menor(?:es)?|m[íi]nim[ao]"
    r"|mais\s+baix[ao]s?|mais\s+antig[ao]s?)\b",
    re.IGNORECASE,
)
_HIGH_END = re.compile(
    r"\b(?:highest|largest|biggest|greatest|longest|maximum|newest|latest|most\s+recent"
    r"|maior(?:es)?|m[áa]xim[ao]|mais\s+alt[ao]s?|mais\s+recentes?)\b",
    re.IGNORECASE,
)
_FAST = re.compile(r"\b(?:fastest|quickest|faster|quicker|mais\s+r[áa]pid[ao]s?)\b", re.IGNORECASE)
_SLOW = re.compile(r"\b(?:slowest|slower|mais\s+lent[ao]s?)\b", re.IGNORECASE)

_NOT = r"(?:not|never|without|n[ãa]o|sem|\w+n['’]t)"
_NOT_FAILED = re.compile(
    rf"\b{_NOT}\s+(?:\w+\s+)?(?:fail|crash|error|break|abort|falh|erro)", re.IGNORECASE
)
_EXCEPT = (
    r"(?:except|excepting|excluding|exclude|excludes|without|besides|apart\s+from|other\s+than"
    r"|but\s+not|not\s+counting|leaving\s+out|exceto|excepto|excluindo|tirando|sem)"
)
_END = (
    r"(?:best|worst|highest|lowest|fastest|slowest|quickest|latest|last|newest|first|largest"
    r"|smallest|longest|shortest|most|least|melhor(?:es)?|pior(?:es)?)"
)
_FEW = r"(?:\d{1,3}|two|three|four|five|ten|duas|dois|tr[êe]s|quatro|cinco|dez)"
# What a RunQuery cannot hold. The answer says so: read as if it were not there, "the second best
# run" would be the best one.
_BEYOND = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\b(?:second|third|fourth|fifth|2nd|3rd|4th|5th|next)[\s-]+{_END}\b|\brunners?-up\b"
        r"|\b(?:segund|terceir)[ao]\s+(?:\w+\s+)?(?:melhor|pior|mais|maior|menor)\b",
        rf"\b(?:top|{_END})\s+{_FEW}\b|\b{_FEW}\s+{_END}\b",
        r"\b(?:than|above|below|over|under|beats?|do\s+que)\s+(?:the\s+|an?\s+|[oa]s?\s+)?"
        r"(?:average|mean|median|m[ée]dia|others?|rest|outr[ao]s?)\b",
        r"\b(?:median|mediana|sum|soma|variance|standard\s+deviation|correlat\w+|trend)\b",
        r"\b(?:runs?|experiments?|experi[êe]ncias?)\s+#?\d+\s*(?:to|-|–|through|until|a|at[ée])\s*\d+",
        rf"\b{_EXCEPT}\s+(?:[^\s?.,]+\s+){{0,2}}[^\s?.,]+",
        r"\b(?:yesterday|today|tonight|ontem|hoje|recently"
        r"|(?:this|last|past|previous)\s+(?:\w+\s+)?(?:day|week|weekend|month|year|hour)s?"
        r"|(?:esta|nesta|[úu]ltim[ao]s?|este|neste)\s+(?:\w+\s+)?(?:dias?|semanas?|m[êe]s|meses|ano)"
        r"|(?:semana|m[êe]s|ano)\s+passad[ao])\b",
        r"\b(?:per|for\s+each|for\s+every|por\s+cada|broken\s+down\s+by)\s+\w+",
    )
]
_BETWEEN = re.compile(rf"\b(?:between|entre)\s+{_NUMBER}\s*%?\s*(?:and|to|e|a)\s+{_NUMBER}", re.I)
_NEGATED = re.compile(rf"\b{_NOT}\b(?:\s+[^\s?.,]+){{0,3}}", re.IGNORECASE)
_EITHER = re.compile(r"\b[^\s?.,]+\s+(?:or|ou)\s+[^\s?.,]+", re.IGNORECASE)
_MOST_NAMES, _MOST_EXAMPLES, _MOST_FIELDS = 150, 8, 80
NONE, ABSENT, ELSE = "none", "not in the files", "something else"
_REASON = re.compile(r"error|reason|cause|message|exception|traceback", re.IGNORECASE)
_NAMES = ("name", "title")  # the run itself
_SAYS_STATE = {
    "complete": re.compile(r"\b(?:complet|finish|done|success|succeed|conclu|termin|acab)", re.I),
    "failed": re.compile(
        r"\b(?:fail|crash|error|broke|abort|kill|cancel|time[ds]?[\s-]*out|falh|erro)", re.I
    ),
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
    """The runs a question names, and the question without their names. A run called "3" or "test"
    is only named as "run 3": else each number or "test F1" would name it."""
    found = []
    plain_words = {word for name in runs.fields for word in _tokens(name)} | {"best", "run"}
    for title in sorted({run.title for run in runs.runs}, key=lambda title: (-len(title), title)):
        has_digit = re.search(r"\d", title)
        flags = re.IGNORECASE if has_digit else 0
        pattern = rf"(?<!\w){re.escape(title)}(?!\w)"
        if re.fullmatch(r"[\d.,]+", title) or title.casefold() in plain_words:
            pattern = rf"{_RUN_WORDS.pattern}\s+#?{re.escape(title)}(?![.,]?\w)"
            flags = re.IGNORECASE
        if (len(title) > 2 or has_digit) and re.search(pattern, question, flags):
            found += [run for run in runs.runs if run.title == title]
            question = re.sub(pattern, " ", question, flags=flags)
    return found, question


def _said_number(text: str) -> Fraction | None:
    """A number as a person writes it: "85%", "0,85", "1,000", "20k", "−3"."""
    text = text.strip().removesuffix("%").strip().replace("\u2212", "-")
    scale = re.search(r"(?<=[\d\s])([a-zã-õ]+)$", text, re.IGNORECASE)
    if scale:
        text = text[: scale.start()].strip()
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))(?<!\b0,)", "", text)
    number = as_number(text.replace(",", "."))
    if number is None or not scale:
        return number
    word = scale.group(1).casefold()
    times = _SCALES.get(word) or (10**6 if word.startswith(("million", "milh")) else None)
    return number * times if times else None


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
    """ "The best run of the paper" is none of the user's own. "The experiments for the paper" can
    be: that is no reason to leave out what they wrote."""
    return bool(
        _RUN_OF_PAPER.search(question)
        and not asks_about_me(question)
        and not _names_in(question, runs)
    )


def _offered(question: str, runs: Runs) -> dict[str, list[Value]]:
    """The values the model can pick from. Of too many: first those the question has a word of,
    then those that differ between the runs."""
    said = _starts(question)
    listed = [(name, values) for name, values in runs.fields.items() if name not in _NAMES]
    listed.sort(key=lambda one: (not _starts(one[0]) & said, len(one[1]) == 1))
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
        if re.search(MONTH, question, re.IGNORECASE) or re.search(r"\d[/.-]\d+[/.-]?", question):
            return True
        day = rf"\b0?{date.day}(?:st|nd|rd|th)\b|\bdia\s+0?{date.day}\b|\b{date.year}\b"
        return bool(re.search(day, question, re.IGNORECASE))
    if condition.op not in ("=", "!="):
        return False
    state = state_of(condition.value) if says_state(condition.field) else "unknown"
    if state == "complete" and _SAYS_STATE["running"].search(question):
        return False  # "not finished yet"
    if state != "unknown":
        return bool(_SAYS_STATE[state].search(question) or _NOT_FAILED.search(question))
    said = _starts(question)
    if condition.value.casefold() in ("true", "false"):
        return bool(_starts(condition.field) & said)
    words = _starts(condition.value)
    others = [shown(value) for value in values if shown(value) != condition.value]
    only_its = words - _starts(" ".join(others))  # "the small model", of small and large-encoder
    return bool(words) and (words <= said or bool(only_its & said))


def _limit(plain: str, measure: str | None, where: list[Condition], runs: Runs) -> Condition | None:
    """ "At least 85%" as a condition: on what the model has it on, on what stands after the number
    ("more than 15 epochs"), or on the measure. None when it is of something else."""
    limit = _LIMIT.search(plain)
    if limit is None:
        return None
    op = next(op for place, (op, _) in enumerate(_LIMITS) if limit.group(f"op{place}"))
    text = limit.group("number").strip()
    number = _said_number(text)
    if number is None:
        return None
    after = plain[limit.end() :]
    counted = _starts(" ".join(re.split(r"[?.,;]", after)[0].split()[:3]))
    field = next((c.field for c in where if _said_number(c.value) in (number, number / 100)), None)
    if field is None:
        fields = [name for name in runs.measures if _starts(name.rpartition(".")[2]) & counted]
        if measure and (measure in fields or _starts(measure) & counted or not fields):
            fits = _AFTER_LIMIT.match(after) or _starts(measure) & counted
            field = measure if fits else None
        else:
            field = fields[0] if fields else None
    if field is None:
        return None
    if limit.group(0).casefold().startswith("better") and better(field) == "lowest":
        op = "<"
    return Condition(field=field, op=op, value=f"{float(number):.12g}{'%' if '%' in text else ''}")


def _without_named(question: str, runs: Runs) -> tuple[list[Condition], str]:
    """ "Except Falcon" as conditions, and the question without it."""
    where = []
    for run in sorted(runs.runs, key=lambda run: -len(run.title)):
        name = rf"(?:(?:my|the|run|experiment|[oa])\s+)*{re.escape(run.title)}(?!\w)"
        pattern = (
            rf"\b({_EXCEPT}\s+(?:for\s+)?)((?:\S+?\s*(?:,|\band\b|\bor\b|\be\b|\bou\b)\s*){{0,5}})"
        )
        if found := re.search(pattern + name, question, re.IGNORECASE):
            where.append(Condition(field="name", op="!=", value=run.title))
            question = question.replace(found.group(0), found.group(1) + found.group(2), 1)
    if where:  # what is left of the list
        question = re.sub(rf"\b{_EXCEPT}\s+(?:for\s+)?(?:(?:,|and|or|e|ou)\s*)*(?=$|[?.,]|by\b|on\b"
                          r"|in\b|for\b|with\b|\s)", " ", question, flags=re.IGNORECASE)  # fmt: skip
    return where, question


def _than(question: str, measure: str | None, named: list[Run]) -> Condition | None:
    """ "Better than Falcon" is a limit: the value Falcon has."""
    if measure is None or len(named) != 1 or named[0].number(measure) is None:
        return None
    [run] = named
    found = re.search(
        r"\b(?:(better|worse|higher|lower|more|less|fewer|greater|faster|slower|melhor|pior|maior"
        r"|menor|mais|menos)\b[^.?]{0,40}?\b(?:than|que)|(beats?|beat|outperforms?|superam?))\s+"
        rf"(?:(?:my|the|run|experiment|[oa])\s+)*{re.escape(run.title)}(?!\w)",
        question,
        re.IGNORECASE,
    )
    if found is None:
        return None
    word = (found.group(1) or "better").casefold()
    good = better(measure) or "highest"
    if word in ("higher", "more", "greater", "maior", "mais"):
        op = ">"
    elif word in ("lower", "less", "fewer", "menor", "menos"):
        op = "<"
    elif word in ("worse", "slower", "pior"):
        op = "<" if good == "highest" else ">"
    else:
        op = ">" if good == "highest" else "<"
    return Condition(field=measure, op=op, value=shown(run.values[measure]))


def _end_of(measure: str, plain: str, said: Any) -> str | None:
    """Which end of the measure comes first: by the question's own words, by which end is the good
    one, and only then as the model has it."""
    is_low, is_high = _LOW_END.search(plain), _HIGH_END.search(plain)
    if bool(is_low) != bool(is_high):
        return "lowest" if is_low else "highest"
    if _TIME.search(measure) and (_FAST.search(plain) or _SLOW.search(plain)):
        return "lowest" if _FAST.search(plain) else "highest"
    good = better(measure)
    if good and _WORST.search(plain):
        return "highest" if good == "lowest" else "lowest"
    if good and _BEST.search(plain):
        return good
    return said if said in ("highest", "lowest") else None


def _left_out(plain: str, query: RunQuery) -> list[str]:
    """The words of the question that say something the query does not hold."""
    own = _starts(query.measure or "")
    found = [match.group(0) for words in _BEYOND if (match := words.search(plain))]
    is_equal = [c.field for c in query.where if c.op == "="]
    numbers = [c for c in query.where if as_number(c.value) is not None]
    if len(numbers) < 2 and (match := _BETWEEN.search(plain)):
        found.append(match.group(0))
    asks_state = any(says_state(c.field) for c in query.where)
    is_negative = asks_state or any(c.op == "!=" for c in query.where)
    if not is_negative and not found and (match := _NEGATED.search(plain)):
        found.append(match.group(0))
    if query.where and len(set(is_equal)) == len(is_equal) and len(query.runs) < 2:
        words = [match.group(0) for match in _EITHER.finditer(plain)]
        values = _starts(" ".join(c.value for c in query.where))
        found += [text for text in words[:1] if _starts(text) & values]
    return [" ".join(text.split()) for text in found if not _starts(text) <= own][:3]


def read_filter(reply: str, question: str, runs: Runs) -> RunQuery | None:
    """The model's reply as a query, held against the question; None when it is about something
    else, or cannot be read."""
    try:
        said = json.loads(reply)
        if said["kind"] == ELSE:
            return None
        where = [
            Condition.model_validate(item | {"value": shown(item["value"])})
            for item in said["where"]
        ]
        show = [str(name) for name in said["show"]]
        measure, order = said["measure"], said["order"]
    except (ValueError, KeyError, TypeError, ValidationError):
        return None
    fields = runs.fields
    measure = measure if measure in runs.measures else None
    # "Grasp success" does not ask for the runs that were a success.
    own_words = "|".join(map(re.escape, _tokens(measure or ""))) or r"(?!)"
    without, rest = _without_named(question, runs)
    named, plain = _split_names(rest, runs)  # "run-03" is neither a number nor a value
    rest = re.sub(rf"\b(?:{own_words})\b", " ", plain, flags=re.IGNORECASE)
    where = [c for c in where if c.field in fields and _is_said(c, rest, fields[c.field])]
    if _NOT_FAILED.search(rest):
        where = [
            c.model_copy(update={"op": "!="})
            if says_state(c.field) and state_of(c.value) == "failed"
            else c
            for c in where
        ]
    where = [c for place, c in enumerate(where) if c not in where[:place]]
    if limit := _limit(plain, measure, where, runs):
        number = _said_number(limit.value)
        same = (number, (number or 0) / 100)
        where = [c for c in where if c.field != limit.field or _said_number(c.value) not in same]
        where.append(limit)
    without_limits = _LIMIT.sub(" ", plain)
    if than := _than(question, measure, named):
        where, named = [*where, than], []
    where += without

    is_end = bool(_SUPERLATIVE.search(without_limits))
    counts = bool(_HOW_MANY_RUNS.search(question))
    if measure:
        order = _end_of(measure, without_limits, order)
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
    asks_failed = any(says_state(c.field) and state_of(c.value) == "failed" for c in where)
    said_names = _starts(_RUN_WORDS.sub(" ", plain))  # "runs" does not ask for "runs.1.score"
    # "Which batch size gave the best score?" asks for it, whether the model says so or not.
    other_words = _starts(_RUN_WORDS.sub(" ", rest))
    settled = {c.field for c in where if c.op == "="}
    show += [
        name
        for name in fields
        if name not in _NAMES
        and name not in settled
        and _starts(name.rpartition(".")[2])
        and _starts(name.rpartition(".")[2]) <= other_words
    ]
    show = [
        name
        for name in dict.fromkeys(show)
        if name in fields
        and name != measure
        and (_starts(name) & said_names or (asks_failed and _REASON.search(name)))
    ]
    query = RunQuery(
        kind=kind,
        measure=None if counts else measure,
        order=order if measure and not counts and order in ("highest", "lowest") else None,
        where=where[:20],
        runs=[run.id for run in named][:500],
        show=show[:4],
    )
    query.left_out = _left_out(without_limits, query)
    counted = _LIMIT.search(plain)
    if counted and not limit:  # "more than 12 widgets"
        after = re.split(r"[?.,;]", plain[counted.end() :])[0].split()[:1]
        query.left_out.append(" ".join([*counted.group(0).split(), *after]))
    if query.left_out and (query.measure or kind == "count"):
        # Not one run as the answer to another question, but all of them, in order.
        query.kind = "list"
        query.measure = measure
        if measure:
            kept = re.sub(rf"\b{_EXCEPT}\s.*", " ", without_limits, flags=re.IGNORECASE)
            query.order = _end_of(measure, kept, None) or better(measure) or order or "highest"
        if len(query.runs) == 1:  # "Is Falcon better than the average?"
            query.runs = []
    return query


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
        said = [name(run) + _unfinished(run) for run in rows[: _MOST_ROWS + 1]]
        said += [""] * (len(rows) - len(said))  # only counted
        lines.append(f"**{_count(len(rows))}**{where}: {_listed(said)}.")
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
    if query.left_out:
        said = _listed([f"“{_safe(text)}”" for text in query.left_out])
        lines.insert(0, f"RCA cannot work out {said}, so it is not applied below.")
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
    named = _split_names(" ".join(parts[::2]), runs)[0]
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
