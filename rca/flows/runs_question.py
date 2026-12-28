"""A model's filter for a question about the user's runs, held against the question (step 68).

A small model leaves out what a filter cannot hold ("the second best") and adds what nobody asked
for. So each part of the filter must be said in the question, and each word of the question must be
used: by the filter, or as one of the small words that ask nothing. What is left over goes in
`RunQuery.left_out`, for the answer to say; no single run is then given as the answer.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from fractions import Fraction
from itertools import takewhile
from typing import Any

from pydantic import ValidationError

from rca.extractors.note_sections import MONTH
from rca.retrieval.runs import (
    DATE_NAMES,
    Condition,
    Op,
    Run,
    RunQuery,
    Runs,
    as_date,
    as_number,
    better,
    says_state,
    shown,
    state_of,
)

ELSE = "something else"
_BLANK = "\0"  # in place of each letter of a run's name
NAMES = ("name", "title")  # the run itself
REASON = re.compile(r"error|reason|cause|message|exception|traceback", re.IGNORECASE)
TIME = re.compile(r"time|latency|duration|(?:^|[\W_])(?:m?s|secs?|seconds?|mins?|minutes?|hours?)$",
                  re.IGNORECASE)  # fmt: skip


def _words(pattern: str) -> re.Pattern[str]:
    """Of a question without accents, as `_Question.plain` has it."""
    return re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE)


_RUN = r"(?:runs?|experiments?|experiencias?|ensaios?|treinos?|trials?)"
_NOT = r"(?:w/o|not|never|no|nor|none|nao|nunca|sem|without|\w+n['’]t)"
_EXCEPT = (
    r"(?:except(?:ing)?(?:\s+for)?|exclud(?:e|es|ing)|without|besides|(?:apart|aside)\s+from"
    r"|other\s+than|but\s+not|not\s+counting|not\s+including|leaving\s+out|ignor(?:e|ing)"
    r"|exc?eto|excluindo|tirando|ignorando|sem|fora|(?:para\s+)?alem\s+d[eoa])"
)
_FEW = {
    word: number
    for number, words in enumerate(
        ("two dois duas", "three tres", "four quatro", "five cinco", "six seis", "seven sete",
         "eight oito", "nine nove", "ten dez"), 2
    )
    for word in words.split()
}  # fmt: skip
# With its sign, "20 000", and "20k" or "1 million".
NUMBER = (
    r"(?:(?<![\w.,)])[-\u2212])?(?:\d{1,3}(?:[ \u00a0]\d{3})+(?!\d)|\d+(?:[.,]\d+)*)(?:e-?\d+)?"
    r"(?:\s*(?:(?-i:[kKM])|thousand|million|mil|milh(?:ao|oes))\b)?"
)
_PERCENT = r"(?:%|per\s?cent\b|por\s+cento\b)"
_AMOUNT = rf"(?:{NUMBER}(?:\s*{_PERCENT})?|(?:zero|{'|'.join(_FEW)})\b)"
_SCALES = {"k": 1000, "thousand": 1000, "mil": 1000, "m": 10**6}
_LIMITS: tuple[tuple[Op, str], ...] = (
    (">=", r"at\s+least|no\s+less\s+than|not\s+below|reach(?:es|ed)?|pelo\s+menos|no\s+minimo"
           r"|>=|≥"),
    ("<=", r"at\s+most|no\s+more\s+than|not\s+above|up\s+to|no\s+maximo|ate|<=|≤"),
    (">", r"above|over|(?:more|greater|higher|larger|better|longer|slower)\s+than|exceed(?:s|ed|ing)?|pass(?:a|am|ou|aram)(?:\s+d[eo]s?)?"
          r"|acima\s+d[eo]s?|mais\s+(?:lent[ao]s?\s+)?(?:do\s+que|que|d[eo]s?)|(?:maior|superior)\s+(?:do\s+que|que|a)|>"),
    ("<", r"below|under|(?:less|fewer|lower|smaller|shorter|faster|quicker)\s+than|abaixo\s+d[eo]s?"
          r"|(?:menos|mais\s+rapid[ao]s?)\s+(?:do\s+que|que|d[eo]s?)|(?:menor|inferior)\s+(?:do\s+que|que|a)|<"),
)  # fmt: skip
_OPPOSITE: dict[Op, Op] = {">": "<=", ">=": "<", "<": ">=", "<=": ">", "=": "!=", "!=": "="}
_LIMIT = re.compile(
    "|".join(f"(?P<op{place}>{words})" for place, (_, words) in enumerate(_LIMITS)).join(
        (r"(?<!\w)(?:", rf")\s*(?P<number>{_AMOUNT})")
    ),
    re.IGNORECASE,
)
_OR_MORE = re.compile(
    rf"(?<![\w.,])(?P<number>{_AMOUNT})\s*(?:\w+\s+)?(?:or|and|ou|e)\s+(?:(?P<up>more|higher|above|greater"
    r"|better|over|longer|mais|superior|acima)|(?P<down>less|lower|below|under|fewer|smaller|menos"
    r"|inferior|abaixo))\b(?!\s*[-\d])",
    re.IGNORECASE,
)
_BETWEEN = re.compile(
    rf"\b(?:between|entre)\s+(?P<number>{_AMOUNT})\s*(?:and|to|e|a)\s+(?P<other>{_AMOUNT})",
    re.IGNORECASE,
)
# How far a "not" reaches: "did not get a score above", but not "did not fail with more than" or
# "without dropout got more than".
_NEGATION = re.compile(rf"\b(?:{_NOT}|{_EXCEPT})\b", re.IGNORECASE)
_JOINS = frozenset("and but or nor with while e mas ou com sem without".split())
_UNITS = {
    unit: seconds
    for seconds, units in (
        (Fraction(1, 1000), "ms millisecond milliseconds"),
        (Fraction(1), "s sec secs second seconds segundo segundos"),
        (Fraction(60), "min mins minute minutes minuto minutos"),
        (Fraction(3600), "h hour hours hora horas"),
    )
    for unit in units.split()
}

# The end of an order that is asked for: which one it is depends on the measure.
_ENDS = re.compile(
    r"\b(?:(?P<new>newest|latest|most\s+recent(?:ly)?|mais\s+recentes?)"
    r"|(?P<old>oldest|earliest|mais\s+antig[ao]s?)"
    rf"|(?P<last>last|ultim[ao]s?)(?=\s+(?:\w+\s+)?{_RUN}\b|\s+(?:ones?|to)\b|\s*(?:$|[?.,!]))"
    rf"|(?P<first>first|primeir[ao]s?)(?=\s+(?:\w+\s+)?{_RUN}\b|\s+ones?\b|\s*(?:$|[?.,!]))"
    r"|(?P<fast>fastest|quickest|mais\s+rapid[ao]s?)|(?P<slow>slowest|mais\s+lent[ao]s?)"
    r"|(?P<low>lowest|smallest|fewest|least|shortest|minimum|min|menor(?:es)?|minim[ao]"
    r"|mais\s+(?:baix|curt)[ao]s?|menos)"
    r"|(?P<high>highest|largest|biggest|greatest|longest|most|maximum|max|maior(?:es)?|maxim[ao]"
    r"|mais(?:\s+(?:alt|long)[ao]s?)?)"
    r"|(?P<best>best|top(?!\s*-?\d)|melhor(?:es)?)|(?P<worst>worst|pior(?:es)?))\b",
    re.IGNORECASE,
)
_AN_END = re.sub(r"\?P<\w+>", "?:", _ENDS.pattern)
_FROM_TO = re.compile(  # "from slowest to fastest"
    rf"\b(?:from|d[oae])\s+(?:the\s+)?{_AN_END}\s+(?:to|a|ao|para|ate)\s+(?:the\s+|o\s+)?{_AN_END}",
    re.IGNORECASE,
)
_MORE_LESS = (
    r"(?:(?P<good>better|melhor(?:es)?)|(?P<bad>worse|pior(?:es)?)"
    r"|(?P<up>higher|more|greater|larger|longer|above|over|maior(?:es)?|mais|acima)"
    r"|(?P<down>lower|less|fewer|smaller|shorter|below|under|menor(?:es)?|menos|abaixo)"
    r"|(?P<quick>faster|quicker)|(?P<late>slower))"
)
_ONE_NAME = rf"(?:(?:my|the|both|{_RUN}|[oa]s?|minhas?)\s+)*\0+"
_SOME_NAMES = rf"{_ONE_NAME}(?:\s*(?:,|\band\b|\bor\b|\bnor\b|\be\b|\bou\b)+\s*{_ONE_NAME})*"
_THAN_RUN = re.compile(
    rf"(?:\b{_MORE_LESS}\b(?P<of>[^.,?\0]{{0,40}}?)\s*\b(?:than|do\s+que|que)"
    r"|\b(?:(?P<over>above|over|acima\s+d[eoa])|(?P<under>below|under|abaixo\s+d[eoa]))\b"
    r"(?P<that>[^.,?\0]{0,40}?)"
    rf"|\b(?P<beats>beat(?:s|en)?|outperform(?:s|ed)?|superam?|bate(?:m|u)?))\s+(?P<names>{_SOME_NAMES})",
    re.IGNORECASE,
)
_NOT_RUN = re.compile(
    rf"\b(?:{_EXCEPT}|(?P<next>after|depois\s+d[eoa]))\s+(?P<names>{_SOME_NAMES})|(?P<named>{_SOME_NAMES})\s+(?:is\s+|are\s+)?"
    r"(?:excluded|left\s+out|aside|excluid[ao]s?|a\s+parte)\b",
    re.IGNORECASE,
)

_FAILS = r"(?:fail|crash|error|br[eo]a?k|abort|kill|cancel|time[ds]?[\s-]*out|falh|erro)\w*"
_ENDED = r"(?:complet|finish|done|succe|conclu|termin|acab)\w*"
_NOT_FAILED = re.compile(rf"\b(?:{_NOT}|{_EXCEPT})\s+(?:\w+\s+)?{_FAILS}", re.IGNORECASE)
_NOT_ENDED = re.compile(
    rf"\b(?:{_NOT}\s+(?:yet\s+)?(?:\w+\s+)?{_ENDED}|unfinished|incomplet\w*|unsuccess\w*)",
    re.IGNORECASE,
)
_SAYS_STATE = {
    "failed": _words(_FAILS),
    "complete": _words(rf"{_ENDED}|worked|funcion(?:ou|aram)"),
    "running": _words(
        r"running|going|progress|pending|em\s+curso|a\s+correr|por\s+(?:acab|term)ar"
    ),
}

# Said of the runs, and not "what I have done" or "running with adam".
_ASKS_STATE = {
    "failed": _words(r"(?:fail|crash|falh)(?:ed|s|ing|aram|ou)?"),
    "running": _words(
        r"(?:still|are|is)\s+(?:running|going)|in\s+progress|pending|ongoing|em\s+curso|a\s+correr"
    ),
    "complete": _words(
        r"finished|completed|succeeded|worked|(?:are|is)\s+done|(?:conclu|termin|acab|funcion)(?:iram|aram|id[ao]s?)"
    ),
}

_IS_RUN = _words(_RUN)
_ORDERED = _words(r"(?:rank|sort|order|ordena|ordem|classifica)\w*")
_AVERAGE = _words(r"average[sd]?|mean|medias?|on\s+average")
_HOW_MANY_RUNS = _words(
    r"(?:how\s+many|number\s+of)\s+(?:(?!do\b|does\b|did\b|have\b|has\b|had\b|are\b|were\b|in\b)\S+\s+)"
    rf"{{0,3}}?{_RUN}|quant[ao]s\s+(?:\S+\s+){{0,3}}?{_RUN}"
)
_SPEED = _words(r"(?:fast|quick|slow|long|short|time|took|take|rapid|lent|tempo|demor|dur)\w*")
# "How long did it take", but not "my slow runs" or "the slowest".
_ASKS_TIME = _words(r"(?:how|quao)\s+\w+|time|took|takes?|taken|tempo|demor\w*|dur\w*")
_IS_IT = re.compile(r"\s*(?:is|was|are|were|does|did|e|foi|sera)\b", re.IGNORECASE)
_SMALL_TALK = re.compile(
    r"\bI\s+(?:can(?:['’]t|not|\s+not)|do(?:n['’]t|\s+not)|am\s+not|['’]m\s+not)\s+"
    r"(?:quite\s+|really\s+)?(?:remember|recall|know|sure)\b|\bnao\s+(?:me\s+lembro|sei)(?:\s+d[eo])?\b"
    r"|\b(?:so\s+far|until\s+now|up\s+to\s+now|to\s+date|as\s+of\s+(?:today|now)|right\s+now"
    r"|ate\s+(?:agora|hoje))\b|['’](?:s|re|ve|d|ll)\b|\bI['’]m\b",
    re.IGNORECASE,
)
# Words that ask nothing of the runs. One that is missing here is said to be left out, which is
# harmless; one that changes the question ("not", "than", "per") must never be added.
_SMALL = frozenset(
    """a an the of in on at to for from with and as if so is are was were be been being am do
    does did has have had having can could would should will i me my mine we our us you your it its
    they them their this that these those there here which what who when where how much many any
    some all both one ones now currently overall just only also then please hi hello thanks tell
    show shows shown list give gives gave given get gets got getting reach reached achieve achieves
    achieved obtain obtained produce produced come came turned ended went see seen look find found
    did do done make made use used uses using ran running compare compared comparing comparison compares
    versus vs against but still yet already set sets differ differs difference rank ranked ranking sort sorted order ordered
    perform performs performed performing performance score scores scored value values number
    numbers result results resulting metric metrics measure measured measures rate rates
    percentage percent according terms respect regarding among across out say says report reported
    recorded settings setting configuration work works happen happens happened
    o os as um uma uns umas de do da dos das em no na nos nas para com e mas foi sao foram era eram ainda numero numeros
    esta estao ser que qual quais quem quando onde como quanto quanta quantos quantas minha meu
    minhas meus nossa nosso este estas estes essa esse isso eu tive teve tiveram tem ter deu deram
    mostra mostrar lista compara comparar comparacao diferenca valor valores resultado resultados
    taxa ja todas todos se usei usou usaram usa usam fiz fez treinar correr obtive obteve conseguiu alcancou""".split()
)
# A word that says nothing without the next one.
_NEEDS_NEXT = _words(
    rf"\d\S*|{'|'.join(_FEW)}|top|second|third|fourth|fifth|next|segund[ao]|terceir[ao]|depois|per|by|por|or|ou|over"
    rf"|each|every|cada|than|since|after|before|until|from|between|entre|desde|antes|{_NOT}|{_EXCEPT}"
    r"|lowest|highest|best|worst|last|first|most|least|higher|lower|more|less|fewer|better|worse"
)


def _fold(text: str) -> str:
    """Without accents, letter by letter, so that places in it are places in the text."""
    return "".join(unicodedata.normalize("NFD", letter)[0] for letter in text)


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", _fold(text).casefold()))


# "No kitchen" is "in the kitchen" in a Portuguese question only.
_PORTUGUESE = _words(r"qual|quais|que|quant[ao]s|com|uma?|foi|tem|tiveram|minhas?|meus?|d[ao]s|os")


def _parts(name: str) -> set[str]:
    """The words of the name of a value: "valLoss" and "val_loss" have two."""
    return tokens(re.sub(r"(?<=[a-z0-9])(?=[A-Z][a-z])", "_", name)) | tokens(name)


def _last(name: str) -> str:
    return name.rpartition(".")[2]


def _is_same_word(word: str, other: str) -> bool:
    """ "mugs" and "mug", "val" and "validation", "sucesso" and "success"."""
    if word == other:
        return True
    if word.isdigit() or other.isdigit() or min(len(word), len(other)) < 3:
        return min(len(word), len(other)) == 2 and word.rstrip("s") == other.rstrip("s")
    if word.startswith(other) or other.startswith(word):
        return True
    if min(len(word), len(other)) < 5:
        return False
    return word[:5] == other[:5] or (
        word[0] == other[0] and SequenceMatcher(None, word, other).ratio() >= 0.75
    )


def _is_among(word: str, others: Iterable[str]) -> bool:
    return any(_is_same_word(word, other) for other in others)


def _is_value(said: str, value: str) -> bool:
    """Stricter than for the name of a value: "adamw" is not "adam", nor "resnet101" "resnet50"."""
    said, value = said.rstrip("s") or said, value.rstrip("s") or value
    if said == value:
        return True
    if re.search(r"\d", said) or min(len(said), len(value)) < 3:
        return False
    if value.startswith(said) and value[len(said)].isdigit():  # "resnet" for "resnet50"
        return True
    if value.startswith(said) or said.startswith(value):  # "val" and "validation"
        return abs(len(value) - len(said)) >= 3
    is_long = min(len(said), len(value)) >= 6 and value.isalpha()
    return is_long and SequenceMatcher(None, said, value).ratio() >= 0.8


def _name(name: str) -> set[str]:
    """The words that a name is asked for by: "latency" of `latency_ms`."""
    return tokens(_last(name)) - _UNITS.keys() or tokens(_last(name))


# In "ATE after ten epochs" the last three words are not what ATE stands for.
_NO_NAME = (
    rf"{'|'.join(_FEW)}|{_NOT}|{_EXCEPT}|after|before|since|until|from|for|with|and|or|the|each|every"
    r"|than|have|has|are|were|depois|antes|com"
)


def _spelled(name: str) -> list[str]:
    """Patterns for a name written another way: "top 5 accuracy", and "frames per second" of fps."""
    letters = [re.escape(letter) for letter in re.sub(r"[\W_]+", "", _fold(_last(name)))]
    found = [r"[\W_]*".join(letters)] if letters else []
    return found + [
        r"\s+".join(rf"(?!(?:{_NO_NAME})\b){letter}[a-z]+" for letter in part)
        for part in _parts(name)
        if 3 <= len(part) <= 5 and part.isalpha() and not TIME.search(part)
    ]


def names_measure(question: str, measure: str, runs: Runs) -> bool:
    """Whether the question says the measure in some word: a small model takes another one when the
    runs do not have what is asked for."""
    plain, parts = _fold(question), _parts(measure)
    if any(len(word) > 1 and _is_among(word, parts) for word in tokens(question) - _SMALL_NAMES):
        return True
    if any(re.search(rf"\b{pattern}\b", plain, re.IGNORECASE) for pattern in _spelled(measure)):
        return True
    if any(as_date(value) for value in runs.fields.get(measure, [])):
        return True  # "the latest"
    return bool(TIME.search(measure) and _SPEED.search(plain))


_SMALL_NAMES = _SMALL - {"score", "scores", "rate", "rates"}


def named_spans(question: str, runs: Runs) -> list[tuple[int, int, str]]:
    """Where a question names runs, and by which title. One like "Falcon" as it is written, since
    it can be a word. A run called "3", "test" or "Last" is only named as "run 3": else each number,
    "test F1" or "last run" would name it."""
    found = []
    ordinary = {word for name in runs.fields for word in tokens(name)} | _SMALL
    for title in sorted({run.title for run in runs.runs}, key=lambda title: (-len(title), title)):
        has_digit = re.search(r"\d", title)
        if len(title) <= 2 and not has_digit:
            continue
        flags = re.IGNORECASE if has_digit else 0
        pattern = rf"(?<!\w)(?P<title>{re.escape(title)})(?!\w)"
        is_word = (
            title.casefold() in ordinary or _ENDS.fullmatch(title) or _AVERAGE.fullmatch(title)
        )
        if re.fullmatch(r"[\d.,]+", title) or is_word:
            pattern = rf"\b{_RUN}\s+#?(?P<title>{re.escape(title)})(?![.,]?\w)"
            flags = re.IGNORECASE
        for match in re.finditer(pattern, question, flags):
            start, end = match.span("title")
            found.append((start, end, title))
            question = f"{question[:start]}{_BLANK * (end - start)}{question[end:]}"
    return sorted(found)


def split_names(question: str, runs: Runs) -> tuple[list[Run], str]:
    """The runs a question names, and the question with those names blank."""
    spans = named_spans(question, runs)
    for start, end, _ in spans:
        question = f"{question[:start]}{_BLANK * (end - start)}{question[end:]}"
    titles = dict.fromkeys(title for *_, title in spans)
    return [run for title in titles for run in runs.runs if run.title == title], question


def _said_number(text: str) -> Fraction | None:
    """A number as a person writes it: "85%", "0,85", "1,000", "20.000", "20 000", "20k", "−3"."""
    text = re.sub(rf"\s*{_PERCENT}$", "", text.strip(), flags=re.IGNORECASE).replace("\u2212", "-")
    if text.casefold() == "zero":
        return Fraction(0)
    if text.casefold() in _FEW:
        return Fraction(_FEW[text.casefold()])
    scale = re.search(r"(?<=[\d\s])([a-z]+)$", text, re.IGNORECASE)
    if scale:
        text = text[: scale.start()].strip()
    text = re.sub(r"(?<=\d)[ \u00a0](?=\d)", "", text)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))(?<!\b0,)", "", text)
    if re.fullmatch(r"-?[1-9]\d{0,2}(?:\.000)+", text):
        text = text.replace(".", "")
    number = as_number(text.replace(",", "."))
    if number is None or not scale:
        return number
    word = scale.group(1).casefold()
    times = _SCALES.get(word) or (10**6 if word.startswith(("million", "milh")) else None)
    return number * times if times else None


_ANY_NUMBER = re.compile(rf"(?<![\w.]){NUMBER}(?![\w])|\b(?:{'|'.join(_FEW)})\b", re.IGNORECASE)


def _is_equal(said: Fraction | None, asked: Fraction | None) -> bool:
    """Also 85 for 0.85."""
    return said is not None and asked is not None and said in (asked, asked * 100)


_SHORT = {
    "lr": "learning rate", "bs": "batch size", "wd": "weight decay", "acc": "accuracy",
    "params": "parameters",
}  # fmt: skip


@dataclass
class _Question:
    """A question, and which of its letters the filter uses."""

    text: str
    runs: Runs
    plain: str = ""  # without accents, and with \0 for the names of runs
    names: list[tuple[int, int, str]] = field(default_factory=list)
    used: set[int] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.text = unicodedata.normalize("NFC", self.text)
        self.names = named_spans(self.text, self.runs)
        self.plain = _fold(split_names(self.text, self.runs)[1])
        parts = {part for name in self.runs.fields for part in tokens(name)}
        for short, long in _SHORT.items():
            if short in parts and not tokens(long) <= parts:  # in as many letters
                self.plain = re.sub(
                    rf"\b{long}\b", short.ljust(len(long)), self.plain, flags=re.IGNORECASE
                )

    def use(self, start: int, end: int) -> None:
        self.used.update(range(start, end))

    def use_all(self, pattern: re.Pattern[str]) -> bool:
        found = [match.span() for match in pattern.finditer(self.plain)]
        for span in found:
            self.use(*span)
        return bool(found)

    def is_free(self, start: int, end: int) -> bool:
        return self.used.isdisjoint(range(start, end))

    def words(self) -> Iterator[tuple[int, int, str]]:
        """The words that are not used yet."""
        pattern = rf"{NUMBER}%?|[^\W_]+(?:['’]t\b)?"
        for match in re.finditer(pattern, self.plain, re.IGNORECASE):
            if self.is_free(*match.span()):
                yield *match.span(), match.group().casefold()

    def named(self, start: int = 0, end: int | None = None) -> list[Run]:
        end = len(self.text) if end is None else end
        titles = dict.fromkeys(title for at, _, title in self.names if start <= at < end)
        return [run for title in titles for run in self.runs.runs if run.title == title]

    def after(self, end: int, most: int) -> list[str]:
        """The words after a place, up to the end of the clause."""
        clause = re.split(r"[?.,;](?!\d)|\0", self.plain[end:])[0]
        return re.findall(r"[^\W_]+", clause.casefold())[:most]

    def before(self, start: int, most: int) -> list[str]:
        clause = re.split(r"[?.,;](?!\d)|\0", self.plain[:start])[-1]
        return re.findall(r"[^\W_]+", clause.casefold())[-most:]

    def negation(self, start: int, own: Iterable[str]) -> tuple[int, int] | None:
        """The "not" or "without" that a place stands under: nothing but small words and those of
        the value itself (`own`) are between."""
        found = None
        for found in _NEGATION.finditer(self.plain, 0, start):  # noqa: B007
            pass
        if not found or re.search(r"[.?;\0]", between := self.plain[found.end() : start]):
            return None
        words = re.findall(r"[^\W_]+", between.casefold())
        if len(words) > 1 and words[-1] in ("or", "nor", "ou"):  # "without sgd or adam"
            words = words[:-2]
        is_near = all(word in _SMALL - _JOINS or _is_among(word, own) for word in words)
        return found.span() if is_near else None

    def has(self, name: str) -> tuple[bool, tuple[int, int]] | None:
        """Whether it says "with dropout" or "no dropout", and where."""
        parts = _name(name)
        for match in _WITH.finditer(self.plain):
            words = self.after(match.end(), len(parts))
            if len(words) == len(parts) and all(_is_among(word, parts) for word in words):
                return not match.group("no"), match.span()
        return None


_WITH = re.compile(
    r"\b(?:(?P<no>no|zero|0|without|w/o|sem|nenhum\w*|not\s+(?:using|with))|with|using|use[ds]?|has|have|had|com|usando|usa(?:m|ram)?|usou|tem|tiveram)\s+"
    r"(?:(?:an?|any|the|some|uma?)\s+)*",
    re.IGNORECASE,
)

_MONTHS = {
    start: number
    for number, starts in enumerate(
        "jan;feb fev;mar;apr abr;may mai;jun;jul;aug ago;sep set;oct out;nov;dec dez".split(";"), 1
    )
    for start in starts.split()
}
_ORDINAL = r"(?:st|nd|rd|th)"
_DATE = re.compile(
    r"\b(?:(?P<op1>after|later\s+than|depois\s+d[eo])|(?P<op2>since|from|between|desde|entre"
    r"|a\s+partir\s+d[eo])|(?P<op3>before|earlier\s+than|antes\s+d[eo])"
    r"|(?P<op4>until|till|up\s+to|and|to|ate(?:\s+ao?)?|e|a)|on|in|em|no)?\s*(?:\b(?:the|o|dia|early)\s+)*"
    r"(?<!\w)(?:(?P<y1>\d{4})-(?P<m1>\d\d)(?:-(?P<d1>\d\d))?"
    rf"|(?P<d2>\d{{1,2}}){_ORDINAL}?\s+(?:de\s+|of\s+)?(?P<n2>{MONTH})(?:\s+(?:de\s+)?(?P<y2>\d{{4}}))?"
    rf"|(?P<n3>{MONTH})\s+(?:the\s+)?(?P<d3>\d{{1,2}}){_ORDINAL}?\b(?:,?\s+(?P<y3>\d{{4}}))?"
    rf"|(?P<n4>{MONTH})(?:\s+(?:de\s+)?(?P<y4>\d{{4}}))?"
    r"|(?P<d5>\d{1,2})[/.-](?P<m5>\d{1,2})(?:[/.-](?P<y5>\d{4}))?"
    rf"|(?P<d6>\d{{1,2}}){_ORDINAL}|(?<=dia\s)(?P<d7>\d{{1,2}})|(?P<y8>20\d\d))(?!\w)",
    re.IGNORECASE,
)


def says_day(question: str) -> bool:
    return any(m.group("d1") or m.group("d2") or m.group("d3") for m in _DATE.finditer(question))


def _dates(question: _Question, where: list[Condition]) -> list[Condition]:
    """The conditions, those on a date only if the question has that date, and with its sign."""
    found = []
    for condition in where:
        date = as_date(condition.value)
        if not (date and _is_date(condition.field, question.runs)):
            found.append(condition)
            continue
        for match in _DATE.finditer(question.plain):
            if not question.is_free(*match.span()):
                continue
            of = {key[0]: text for key, text in match.groupdict().items() if text and key[1] != "p"}
            said = [(int(of[k]), getattr(date, name)) for k, name in
                    (("y", "year"), ("m", "month"), ("d", "day")) if k in of]  # fmt: skip
            if "n" in of:
                said.append((_MONTHS[of["n"][:3].casefold()], date.month))
            is_same = all(one == other for one, other in said)
            if match.group("m5"):  # "4/15" and "15/4"
                is_same |= (int(of["m"]), int(of["d"])) == (date.day, date.month)
            op = next((o for n, o in enumerate((">", ">=", "<", "<="), 1) if match.group(f"op{n}")),
                      "=")  # fmt: skip
            if not is_same or ("d" not in of and op == "="):
                continue  # a whole month is not one date
            question.use(*match.span())
            found.append(condition.model_copy(update={"op": op}))
            break
    return found


def _is_said(condition: Condition, question: _Question, own: set[str]) -> bool:
    """Whether the question states the condition: a small model adds some of its own. `own`: the
    words of the measure, as "grasp success" does not ask for the runs that were a success."""
    plain, values = question.plain, question.runs.fields[condition.field]
    asked = as_number(condition.value)
    if asked == 0 and (has := question.has(condition.field)):
        question.use(*has[1])
        return has[0] == (condition.op in (">", "!="))
    if asked is not None:
        said = (_said_number(match.group()) for match in _ANY_NUMBER.finditer(plain))
        return any(_is_equal(number, asked) for number in said)
    if as_date(condition.value):
        return True  # `_dates` has looked
    if condition.op not in ("=", "!="):
        return False
    said = {word for *_, word in question.words()} - {w for w in own if len(w) > 1}
    if says_state(condition.field) and (state := state_of(condition.value)) != "unknown":
        return any(_SAYS_STATE[state].fullmatch(word) for word in said) or bool(
            _SAYS_STATE[state].search(plain) and state == "running"
        )
    if condition.value.casefold() in ("true", "false"):
        return any(_is_among(word, _parts(condition.field)) for word in said - _SMALL)
    words = tokens(condition.value)
    others = [shown(value) for value in values if shown(value) != condition.value]
    only_its = words - tokens(" ".join(others))  # "the small model", of small and large-encoder
    return bool(words) and (
        all(any(_is_value(one, word) for one in said) for word in words)
        or any(_is_value(one, word) for one in said - _SMALL for word in only_its)
    )


def _state_field(runs: Runs) -> str | None:
    return next((name for name in runs.fields if says_state(name)), None)


def _date_field(runs: Runs) -> str | None:
    return next(
        (n for n in runs.measures if _last(n).casefold() in DATE_NAMES and _is_date(n, runs)), None
    )


def _is_date(measure: str | None, runs: Runs) -> bool:
    return any(as_date(value) for value in runs.fields.get(measure or "", []))


def _states(
    question: _Question, where: list[Condition], own: set[str], is_measured: bool
) -> list[Condition]:
    """ "Did not fail" and "did not finish" are read here: the model gives their opposite, or
    leaves out what the question says."""
    name = _state_field(question.runs)
    if name is None:
        return where
    others = [c for c in where if not says_state(c.field)]
    if question.use_all(_NOT_FAILED):
        if any(says_state(c.field) and state_of(c.value) == "complete" for c in where):
            question.use_all(_SAYS_STATE["complete"])
            return where  # "finished without errors"
        return [*others, Condition(field=name, op="!=", value="failed")]
    if question.use_all(_NOT_ENDED):
        return [*others, Condition(field=name, op="!=", value="complete")]
    for c in where:
        if says_state(c.field) and (state := state_of(c.value)) != "unknown":
            question.use_all(_SAYS_STATE[state])
    if where != others:
        return where
    for state, words in _ASKS_STATE.items():
        # What is measured is of finished runs anyway; "failed grasps" are a measure.
        said = [m for m in words.finditer(question.plain) if not _is_among(m.group(), own)]
        if said and not (state == "complete" and is_measured):
            question.use_all(words)
            return [*where, Condition(field=name, op="=", value=state)]
    return where


def _limit_field(
    question: _Question, start: int, end: int, number: Fraction, measure: str | None,
    where: list[Condition],
) -> tuple[str | None, Fraction]:  # fmt: skip
    """What a limit is on, and the number in its unit: what stands after it ("more than 15
    epochs"), before it ("a learning rate below 2e-4"), what the model has it on, or the measure."""
    measures = question.runs.measures
    if or_more := re.match(
        rf"\s+(?:or|and|ou|e)\s+{_MORE_LESS}\b(?!\s*[-\d])", question.plain[end:], re.I
    ):
        end += or_more.end()  # "15 or more epochs"
    after, before = question.after(end, 3), question.before(start, 4)
    unit = _UNITS.get(after[0]) if after else None
    if unit:
        question.use(end, end + question.plain[end:].casefold().index(after[0]) + len(after[0]))
    after = list(takewhile(lambda word: word not in _JOINS, after))
    # "Less than 2 hours" can be 7200 for the model.
    same = {number * unit / other for other in _UNITS.values()} if unit else set()
    given = {c.field: as_number(c.value) for c in where if as_number(c.value) in same}
    has_it = [*given, *(c.field for c in where if _is_equal(number, as_number(c.value)))]
    # The nearest of those named; of two as near, the measure.
    counted = {
        name: (place, name != measure)
        for name in measures
        for place, word in reversed(list(enumerate(after)))
        if word not in _SMALL and _is_among(word, _parts(_last(name)))
    }
    led = {
        name: (-place, name != measure)
        for name in measures
        for place, word in enumerate(before)
        if _is_among(word, _name(name)) and all(_is_among(part, before) for part in _name(name))
    }
    timed = {name: (0, name != measure) for name in measures if TIME.search(name) and unit}
    is_plain = not after or after[0] in _SMALL or unit or not question.is_free(end, end + 2)
    found = [name for name in has_it if not timed or name in timed]
    for names in (counted, led, timed):
        found += sorted(names, key=lambda name: names[name])[:1]
    if measure and not unit and (is_plain or measure in counted):
        found.append(measure)
    if not found:
        return None, number
    if unit:
        own = next((_UNITS[p] for p in reversed(re.split(r"[\W_]+", found[0].casefold()))
                    if p in _UNITS), None)  # fmt: skip
        number = number * unit / own if own else given.get(found[0], number)
    return found[0], number


_MOST = 10**100  # a number that nobody asks for


def _limits(question: _Question, measure: str | None, where: list[Condition]) -> list[Condition]:
    """The conditions with those the question gives as limits, in place of the model's."""
    plain, found = question.plain, []
    said: list[tuple[re.Match[str], list[tuple[Op, str]]]] = []
    for match in _BETWEEN.finditer(plain):
        said.append((match, [(">=", "number"), ("<=", "other")]))
    said += [(m, [(">=" if m.group("up") else "<=", "number")]) for m in _OR_MORE.finditer(plain)]
    for match in _LIMIT.finditer(plain):
        op = next(op for place, (op, _) in enumerate(_LIMITS) if match.group(f"op{place}"))
        said.append((match, [(op, "number")]))
    for match, ends in said:
        if not question.is_free(*match.span()):
            continue
        if re.match(rf"\s*(?:{MONTH})|-\d\d", plain[match.end() :], re.IGNORECASE):
            continue  # "up to 3 March"
        words = match.group().casefold()
        limits = []
        for op, group in ends:
            text = question.text[slice(*match.span(group))].strip()
            number = _said_number(text)
            if number is None or abs(number) > _MOST:
                break
            # From the number on: in "0.1 s or less" the unit stands inside.
            name, number = _limit_field(
                question, match.start(), match.end(ends[-1][1]), number, measure, where
            )
            if name is None:
                break
            if words.startswith("over") and name != measure and _AVERAGE.search(plain):
                break  # "the average over 3 seeds"
            if words.startswith("better") and better(name) == "lowest":
                op = _OPPOSITE[op] if op in (">=", "<=") else "<"
            if re.match(r"faster|quicker|slower|mais\s+(?:rapid|lent)", words):
                if (end := _direction("fast", name, None, question.runs)) is None:
                    break
                op = "<" if op == "<" else ">"
                op = op if end == "lowest" else {"<": ">", ">": "<"}[op]
            is_not = question.negation(match.start(), _parts(name)) if len(ends) == 1 else None
            is_share = re.search(_PERCENT, text, re.IGNORECASE)
            value = f"{float(number):.12g}{'%' if is_share else ''}"
            limits.append(Condition(field=name, op=_OPPOSITE[op] if is_not else op, value=value))
        if len(limits) < len(ends):
            continue
        question.use(*match.span())
        if is_not:
            question.use(*is_not)
        found += limits
        numbers = [_said_number(match.group(group)) for _, group in ends]
        where = [c for c in where if not any(_is_equal(n, as_number(c.value)) for n in numbers)]
        where = [
            c for c in where if not (c.field == limits[0].field and as_number(c.value) is not None)
        ]
    return where + found


def _runs_apart(
    question: _Question, measure: str | None
) -> tuple[list[Condition], list[Run], str | None]:
    """The runs a question leaves out ("except Kite") or takes as a limit ("better than Falcon") as
    conditions, the others it names, and what the limit is on."""
    where: list[Condition] = []
    apart: list[tuple[int, int]] = []
    for match in _NOT_RUN.finditer(question.plain):
        if match.group("next") and not _ENDS.search(question.plain):
            continue  # "the best after Kite", but not "what did I do after Kite?"
        span = match.span("names") if match.group("names") else match.span("named")
        where += [Condition(field="name", op="!=", value=r.title) for r in question.named(*span)]
        question.use(*match.span())
        apart.append(span)

    limits = [match.span("names") for match in _THAN_RUN.finditer(question.plain)]

    def others(spans: list[tuple[int, int]]) -> list[Run]:
        inside = {title for a, _, title in question.names if any(s <= a < e for s, e in spans)}
        return [run for run in question.named() if run.title not in inside]

    for match in _THAN_RUN.finditer(question.plain):
        span = match.span("names")
        beaten = question.named(*span)
        if [
            run for run in others([*apart, *limits]) if run not in beaten
        ]:  # "Is Falcon better than Swift?"
            question.use(*match.span())
            question.used -= set(range(*match.span("of"))) | set(range(*match.span("that")))
            continue
        said = match.group("of") or match.group("that") or ""
        between = [word for word in tokens(said) if word not in _SMALL_NAMES]
        if between and not any(_is_among(w, _parts(n)) for w in between
                               for n in question.runs.measures):  # fmt: skip
            between = [word for word in between if word not in _SMALL]
        before = question.before(match.start(), 3)
        led = [n for n in question.runs.measures if all(_is_among(w, before) for w in _name(n))]
        on = measure if measure in led or not led else led[0]
        if between and not (on and all(_is_among(w, _parts(on)) for w in between)):
            on = next(
                (
                    n
                    for n in question.runs.measures
                    if all(_is_among(w, _parts(n)) for w in between)
                ),
                None,
            )
        is_speed = match.group("quick") or match.group("late")
        if is_speed and not (on and TIME.search(on)):
            on = next((name for name in question.runs.measures if TIME.search(name)), None)
        if on is None or any(run.number(on) is None for run in beaten):
            continue
        good = better(on) or "highest"
        if match.group("up") or match.group("over") or match.group("late"):
            op: Op = ">"
        elif match.group("down") or match.group("under") or match.group("quick"):
            op = "<"
        else:
            op = "<" if (good == "highest") == bool(match.group("bad")) else ">"
        if is_not := question.negation(match.start(), _parts(on)):
            op = _OPPOSITE[op]
            question.use(*is_not)
        where += [Condition(field=on, op=op, value=shown(run.values[on])) for run in beaten]
        question.use(*match.span())
        apart.append(span)
        measure = measure or on
    return where, others(apart), measure


def _direction(end: str, measure: str, said: Any, runs: Runs) -> str | None:
    """Which value comes first for "best", "fastest" or "last"; None when that says nothing of
    this measure."""
    if _is_date(measure, runs):
        return {"new": "highest", "last": "highest", "old": "lowest", "first": "lowest"}.get(
            end, {"low": "lowest", "high": "highest"}.get(end)
        )
    good = better(measure)
    if end in ("fast", "slow"):
        if TIME.search(measure) and good != "highest":
            return "lowest" if end == "fast" else "highest"
        is_speed = re.search(r"fps|speed|throughput|per_?(?:s|m|h)", measure, re.IGNORECASE)
        return ("highest" if end == "fast" else "lowest") if is_speed else None
    if end in ("best", "worst"):
        if good is None:  # as the model has it
            return said if said in ("highest", "lowest") else "highest"
        return good if end == "best" else "lowest" if good == "highest" else "highest"
    return {"low": "lowest", "high": "highest"}.get(end)


def _end(
    question: _Question, measure: str | None, said: Any
) -> tuple[re.Match[str], str, str] | None:
    """The end of an order that the question asks for: its words, the measure and the direction.
    Of two ("the best score with the lowest latency") the one of the measure; the other stays."""
    found = []
    date = _date_field(question.runs)
    for match in _ENDS.finditer(question.plain):
        if not question.is_free(*match.span()):
            continue
        end = match.lastgroup or ""
        by_date = end in ("new", "old", "last", "first")
        of = date if by_date else measure
        if of is None or (direction := _direction(end, of, said, question.runs)) is None:
            continue
        after = question.after(match.end(), 3)
        near = any(word not in _SMALL and _is_among(word, _parts(of)) for word in after)
        found.append((by_date and measure != of, not near, end not in ("best", "worst"),
                      match.start(), match, of, direction))  # fmt: skip
    return min(found, key=lambda one: one[:4])[4:] if found else None


def _negated(question: _Question, condition: Condition) -> Condition:
    """The condition as the question has it: "without sgd" is not "sgd"."""
    if condition.op not in ("=", "!=") or says_state(condition.field):
        return condition
    is_flag = condition.value.casefold() in ("true", "false")
    own = _parts(condition.field) if is_flag else tokens(condition.value)
    number = as_number(condition.value)
    for start, end, word in list(question.words()):
        if number is None:
            is_own = any(_is_among(word, [o]) if is_flag else _is_value(word, o) for o in own)
        else:
            is_own = _is_equal(_said_number(word), number)
        if not is_own or word in _SMALL:
            continue
        found = question.negation(
            start, {*_parts(condition.field), "with", "com", "train", "trein"}
        )
        question.use(start, end)
        if found:
            question.use(*found)
        if is_flag:
            return condition.model_copy(update={"op": "=", "value": "false" if found else "true"})
        return condition.model_copy(update={"op": "!=" if found else "="})
    return condition


_NEXT = re.compile(rf"\s+(?!(?:{'|'.join(sorted(_SMALL - {'to', 'a', 'and'}))})\b)")
_BEFORE_NUMBER = re.compile(r"[^\s?.,]+\s+(?:or|and|to|ou|e|a|ate)\s+$", re.IGNORECASE)


def _is_of_run(question: _Question, end: re.Match[str], own: set[str]) -> bool:
    """ "Kite's best score" and "the best score of Kite" are what that run has."""
    if re.search(r"\0(?:['’]s)?\s+$", question.plain[: end.start()]):
        return True
    of = re.match(r"([^.,?\0]{0,40}?)\s(?:of|for|by|d[eoa])\s+(?:my\s+|the\s+|run\s+)*\0",
                  question.plain[end.end() :], re.IGNORECASE)  # fmt: skip
    return bool(of) and all(w in _SMALL or _is_among(w, own) for w in tokens(of.group(1)))


def _is_condition(question: _Question, name: str) -> bool:
    has = question.has(name)
    values = question.runs.fields[name]
    can_be_without = any(isinstance(value, bool) or as_number(value) == 0 for value in values)
    return has is not None and (not has[0] or can_be_without)


def _use_or(question: _Question, where: list[Condition]) -> None:
    """ "Seed 1 or 2" is held: the conditions on one value stand beside each other, those on two
    ("adam or batch size 64") must both be met."""
    where = [c for c in where if c.field not in NAMES]

    def fields_of(words: list[str]) -> set[str]:
        return {
            c.field
            for c in where
            if c.op == "="
            for word in words
            if _is_equal(_said_number(word), as_number(c.value))
            or any(_is_value(word, own) for own in tokens(c.value))
        }

    for match in _words("or|ou").finditer(question.plain):
        sides = question.before(match.start(), 1), question.after(match.end(), 3)
        is_one = len(where) < 2 or all(c.op == "!=" for c in where)
        if is_one or fields_of(sides[0]) & fields_of(sides[1]):
            question.use(*match.span())


def _left_out(
    question: _Question, own: set[str], values: set[str], numbers: list[Fraction], small: set[str]
) -> list[str]:
    """The words of the question that nothing in the filter is from, as it has them."""
    left: list[tuple[int, int, str]] = []
    for start, end, word in question.words():
        if word in small or _is_among(word, own) or any(_is_value(word, v) for v in values):
            continue
        if any(_is_equal(_said_number(word), number) for number in numbers):
            continue
        left.append((start, end, word))
    phrases: list[list[int]] = []
    last = ""
    for start, end, word in left:
        if phrases and not question.plain[phrases[-1][1] : start].strip():
            phrases[-1][1] = end
        else:
            phrases.append([start, end])
        last = word
        if _NEEDS_NEXT.fullmatch(last):
            more = (
                None
                if word[0].isdigit() and not _NEXT.match(question.plain, end)
                else re.match(
                    r"\s+(?:(?:the|my|a|o|as?|os)\s+)?[^\s?.,!;]+", question.plain[end:], re.I
                )
            )
            phrases[-1][1] = end + (more.end() if more else 0)
        if more := re.search(
            r"\b(?:this|est[ae]|nest[ae])\s+$", question.plain[: phrases[-1][0]], re.I
        ):
            phrases[-1][0] = more.start()  # "this month"
        elif word[0].isdigit() and (more := _BEFORE_NUMBER.search(question.plain[:start])):
            phrases[-1][0] = more.start()  # "1 or 2"
        if len(phrases) > 1 and phrases[-1][0] <= phrases[-2][1]:
            phrases[-2:] = [[phrases[-2][0], phrases[-1][1]]]
    said = [" ".join(question.text[start:end].split()) for start, end in phrases]
    return list(dict.fromkeys(said))[:4]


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
    except (ValueError, KeyError, TypeError, ValidationError, RecursionError):
        return None
    fields = runs.fields
    measure = measure if measure in runs.measures else None
    asked = _Question(question, runs)
    asked.use_all(_SMALL_TALK)
    for start, end, _ in asked.names:
        asked.use(start, end)

    apart, named, measure = _runs_apart(asked, measure)
    own = _parts(measure or "")
    counts = asked.use_all(_HOW_MANY_RUNS)
    where = _dates(asked, [c for c in where if c.field in fields])
    where = [c for c in where if _is_said(c, asked, own)]
    where = _states(asked, where, own, bool(measure) and not counts)
    where = _limits(asked, measure, where)
    where = [c for place, c in enumerate(where) if c not in where[:place]]
    if measure and not counts:
        for pattern in _spelled(measure):
            asked.use_all(_words(pattern))
    where = [_negated(asked, c) for c in where]
    where += apart

    is_average = bool(measure and _AVERAGE.search(asked.plain)) and not counts
    is_ordered = bool(_ORDERED.search(asked.plain) or _FROM_TO.search(asked.plain))
    end = None if counts or is_average else _end(asked, measure, order)
    if end and is_ordered and measure not in (None, end[1]):
        end = None  # "sort my latest runs by score"
    if end and len(named) == 1 and _is_of_run(asked, end[0], own):
        end = None  # "Kite's best score"
        asked.use_all(_ENDS)
    if end:
        match, by, order = end
        if by != measure:  # "the score of my last run"
            show, measure = [*([measure] if measure else []), *show], by
        asked.use(*match.span())
        if is_ordered:  # "from best to worst"
            asked.use_all(_ENDS)
    elif measure and not counts:
        good = better(measure) if is_ordered or len(named) > 1 else None
        order = order if order in ("highest", "lowest") else good
    if any(TIME.search(name) for name in (measure or "", *(c.field for c in where))):  # "How long?"
        asked.use_all(_ASKS_TIME)
    if counts:
        kind = "count"
    elif is_average:
        kind = "average"
        asked.use_all(_AVERAGE)
    elif measure and len(named) > 1:
        kind = "compare"
        asked.use_all(_words(rf"{_strip_groups(_MORE_LESS)}|than|que|ahead|behind|wins?"))
    elif end and not is_ordered:
        kind = "best"
        if named and _IS_IT.match(asked.plain):  # "Is Falcon my best run?" is about all of them
            named = []
    elif not (measure or named) and any(
        asked.is_free(*match.span())
        for words in (_ENDS, _AVERAGE)
        for match in words.finditer(asked.plain)
    ):
        kind = "best"  # of a value that no run has
        asked.use_all(_ENDS)
    else:
        kind = "list"

    if len(named) > 1:
        asked.use_all(_words("between|entre|or|ou"))
        asked.use_all(_words("both|two|dois|duas") if len(named) == 2 else _words("all"))
    _use_or(asked, where)
    small = set(_SMALL)
    if not _PORTUGUESE.search(asked.plain):
        small.discard("no")
    if len(named) == 1:  # "What rank is Falcon?"
        small -= {"rank", "ranked", "place", "position"}
    elif is_ordered:
        asked.use_all(_ORDERED)
    if counts and measure and not any(c.field == measure for c in where):
        own = set()  # "How many runs have a score?" is not looked at
        small -= {"score", "scores"} & {word for word in small if _is_among(word, _parts(measure))}

    asks_failed = any(
        says_state(c.field) and c.op == "=" and state_of(c.value) == "failed" for c in where
    )
    free = {word for *_, word in asked.words()} - _SMALL_NAMES
    settled = {_last(c.field).casefold() for c in where if c.op == "="}
    named_values = [  # "Which batch size gave the best score?" asks for it
        name
        for name in fields
        if name not in (*NAMES, measure)
        and _last(name).casefold() not in settled
        and all(_is_among(part, free) for part in _name(name))
        # "Training" alone is not `train_hours`.
        and (_name(name) == tokens(_last(name)) or TIME.search("_".join(_name(name)))
             or _SPEED.search(asked.plain))
    ]  # fmt: skip
    asks_time = bool(_ASKS_TIME.search(asked.plain))
    show = [
        name
        for name in dict.fromkeys([*show, *named_values])
        if name in fields
        and name not in (measure, *NAMES)
        and (
            name in named_values
            or any(_is_among(word, _parts(name)) and not _IS_RUN.fullmatch(word) for word in free)
            or (asks_failed and REASON.search(name))
            or (asks_time and TIME.search(name))
            or (end is not None and name == said["measure"])
        )
    ][:8]
    if any(TIME.search(name) for name in show):  # "How long did my best run take?"
        asked.use_all(_ASKS_TIME)
    if named and len({run.title for run in named}) == len(named):
        # What is said of a named run is shown, true or not: "Is the score of Falcon above 0.9?"
        show += [c.field for c in where if c.field not in (*NAMES, measure)]
        numbers = [n for c in where if (n := as_number(c.value)) is not None]
        own |= {word for c in where for word in tokens(f"{c.field} {c.value}")}
        where = []
    else:
        numbers = [n for c in where if (n := as_number(c.value)) is not None]

    own |= {part for c in where if c.field != "name" for part in _parts(c.field)}
    values = {part for c in where if c.op in ("=", "!=") for part in tokens(c.value)}
    if kind not in ("average", "count"):  # of all of them together: no "by optimizer"
        # "The best with dropout" is a condition that the model left out.
        own |= {part for name in show if not _is_condition(asked, name) for part in _parts(name)}
    if measure and any(c.field == measure or not says_state(c.field) for c in where) or measure:
        asked.use_all(_SAYS_STATE["complete"])  # the others are left out of any comparison
    if asks_failed:
        asked.use_all(_words(r"why|because|reason\w*|cause\w*|porque|razao|motivo"))
    asked.use_all(_words(rf"(?:each|every|cada)(?=\s+(?:\w+\s+)?{_RUN})|by(?=\s+how)"))
    for match in _words("by|por|on|in").finditer(asked.plain):
        after = asked.after(match.end(), 3)
        if measure and (is_ordered or any(_is_among(word, _parts(measure)) for word in after[:3])):
            asked.use(*match.span())
    asked.use_all(_IS_RUN)

    query = RunQuery(
        kind=kind,
        measure=None if counts else measure,
        order=order if measure and not counts and order in ("highest", "lowest") else None,
        where=where[:20],
        runs=[run.id for run in named][:500],
        show=list(dict.fromkeys(show))[:8],
    )
    query.left_out = _left_out(asked, own, values, numbers, small)
    if kind == "best" and named:
        query.runs, query.kind = [], "list"  # "How far is Falcon from my best run?"
    if kind == "best" and not measure:  # no run has it, which is the answer
        query.left_out = []
    if not query.left_out:
        return query
    if kind == "list" and not (measure or where or named or show):
        return None  # "What did my supervisor say about the experiments?"
    if (query.measure or counts) and kind != "compare":  # which tells of the named runs only
        # Not one run as the answer to another question, but all of them, in order.
        query.kind = "list"
        query.measure = measure
        query.order = query.order or (better(measure) or "highest" if measure else None)
    return query


def _strip_groups(pattern: str) -> str:
    return re.sub(r"\?P<\w+>", "?:", pattern)
