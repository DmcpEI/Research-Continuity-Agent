"""The user's questions, ideas and decisions as evidence for an answer (step 72b-3): what each is,
how it stands, and what it rests on."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from typing import Any

from rca.flows.citation_check import telling_words

# How each stands, in words that say whether it holds.
STANDS = {
    "decision": {"open": "still to decide", "done": "decided", "dropped": "taken back"},
    "idea": {"open": "still to try", "done": "tried, and it worked", "dropped": "dropped"},
    "question": {"open": "still open", "done": "answered", "dropped": "dropped"},
}


def _stands(entry: dict[str, Any]) -> str:
    """How it stands, and what the user calls that when it is a name of theirs."""
    name = entry.get("status_name")
    return STANDS[entry["kind"]][entry["status"]] + (f" (“{name}”)" if name else "")


HOLDS = {"open": " (nothing came of it yet)", "dropped": " (it no longer holds)"}
_PLURALS = {"decision": "decisions", "idea": "ideas", "question": "questions"}
_IN_LIST = {  # "2 decisions still to decide" would say it twice
    "decision": {"open": "still to make", "done": "made", "dropped": "taken back"},
    "idea": {"open": "still to try", "done": "that worked", "dropped": "dropped"},
    "question": {"open": "still open", "done": "answered", "dropped": "dropped"},
}
MOST_LISTED = 30
_DETAILS = 2000  # characters of one's details in a passage
_ENDING = 700  # of them from the end, where people add what changed
_WORDS = 300  # and of each thing it rests on
_LINKS = 12
_ID = re.compile(r"(?:src|chk):entry/([a-z0-9-]+)(?::\d+)?")


def is_entry(node_id: str) -> bool:
    return node_id.startswith(("chk:entry/", "src:entry/"))


def entry_of(node_id: str) -> str | None:
    """The notebook's ID of an entry that an answer cites."""
    found = _ID.fullmatch(node_id)
    return f"entry:{found.group(1)}" if found else None


def _cut(text: str, length: int) -> str:
    line = " ".join(text.split())
    return line if len(line) <= length else f"{line[:length].rstrip()}…"


def _shortened(details: str) -> str:
    """Long details without their middle, which says so."""
    if len(details) <= _DETAILS:
        return details
    start, end = details[: _DETAILS - _ENDING].rstrip(), details[-_ENDING:].lstrip()
    return f"{start}\n[… part of these details is left out here …]\n{end}"


def _linked(linked: dict[str, Any]) -> str:
    """One thing at the other end of a link, in a line."""
    kind = linked["kind"]
    words = _cut(linked["text"], _WORDS)
    said = _cut(linked.get("said") or "", _WORDS)
    of = "; ".join(linked["titles"][:3])
    if kind in STANDS:
        what = f"{kind}, {_stands(linked)}: {words}"
    elif kind == "highlight":
        what = f"words highlighted in the paper “{of}”: “{words}”"
        what += f" The user's note on them: {said}" if said else ""
    elif kind == "answer":
        what = f"saved answer to “{words}”: {said}" if words else f"saved answer: {said}"
    elif kind == "note":
        what = f"note “{of}”" + (f": {words}" if words else "")
    else:
        what = f"{kind} “{of}”"
    return f"- {what}" + (" (no longer in the library)" if linked.get("gone") else "")


def _day(at: str | None) -> str:
    try:
        day = datetime.fromisoformat(at or "").astimezone()  # the day where the user is
    except ValueError:
        return ""
    return f", written down on {day.day} {day:%B %Y}"


def entry_passages(entries: Iterable[dict[str, Any]], with_open: bool) -> list[dict[str, Any]]:
    """Each entry as a passage. An open question that is nothing but its title is no evidence, and
    would be found by itself when it is asked again: only `with_open`, when the user asks about
    their questions."""
    found = []
    for entry in entries:
        kind, status, details = entry["kind"], entry["status"], entry["text"].strip()
        if kind == "question" and status == "open" and not details and not with_open:
            continue
        under = f"{kind}, {_stands(entry)}{_day(entry['at'])}"
        said = "\n".join(filter(None, [entry["title"], details]))
        parts = ["\n".join(filter(None, [entry["title"], _shortened(details)]))]
        for heading, links in (
            ("It rests on:", entry["rests_on"]),
            ("It is used in:", entry["used_in"]),
        ):
            if links:
                parts.append("\n".join([heading, *map(_linked, links[:_LINKS])]))
        found.append(
            {
                "id": f"chk:entry/{entry['id'].removeprefix('entry:').lower()}:0000",
                "title": entry["title"],
                "under": under,
                "text": "\n".join(parts),
                # What the user changes in the entry itself: the rest is of other things, and the
                # day is another one in another time zone, and a status is only called something else.
                "own": f"{kind}, {STANDS[kind][status]}\n{said}",
                "said": said,
                "details": details,
                "kind": kind,
                "status": status,
                "status_name": entry.get("status_name"),
            }
        )
    return found


def is_asked_again(passage: dict[str, Any], question: str) -> bool:
    """Whether it is an open question with nothing but what is asked now, give or take a "so"."""
    if (passage["kind"], passage["status"]) != ("question", "open"):
        return False
    title, asked = (telling_words(text) - _CHOOSING for text in (passage["said"], question))
    return title == asked


def escaped(text: str) -> str:
    """The user's words inside an answer: no Markdown, and no citation of their own."""
    text = re.sub(r"([\\`*_~$<>\[\]|#])", r"\\\1", " ".join(text.split()))
    return re.sub(r"\b(src|chk):", r"\1\\:", text)


# What one does with an open decision or an idea: a question with these words and those of its title
# asks how it stands, and any other word asks for something else ("cost").
_CHOOSING = telling_words(
    "choose chose chosen choice choices decide decided decision decisions make made pick picked "
    "select selected settle settled use used using try tried plan planned want buy take final finally "
    "already yet still now then again really go going keep kept what which "
    "escolher escolhi escolhida escolhido decidi decidir decidido usar uso usei tentar tentei "
    "experimentar experimentei ainda agora qual que"
)
_ASKS_FOR_MORE = re.compile(
    r"\b(?:why|when|who|where|how|reasons?|porque|porqu|quando|quem|onde|como|quant[oa]s?)\b"
)


def asks_how_it_stands(question: str, entry: dict[str, Any]) -> bool:
    """Whether "not chosen yet" of this decision or idea answers the question."""
    rest = telling_words(question) - telling_words(entry["title"]) - _CHOOSING
    is_more = _ASKS_FOR_MORE.search(_folded(question))
    return entry["kind"] != "question" and not rest and not is_more


def is_told_of(entry: dict[str, Any], answer: str) -> bool:
    """Whether an answer holds most words of a decision or an idea; a number alone is chance."""
    words = telling_words(entry["title"]) - _CHOOSING
    held = words & telling_words(answer)
    is_named = any(not word[0].isdigit() for word in held)
    return entry["kind"] != "question" and is_named and len(held) >= len(words) * 2 / 3


def told_of(
    entries: Sequence[dict[str, Any]], cited: Collection[str], answer: str
) -> list[dict[str, Any]]:
    """Those an answer cites, and those it tells of while it cites something else, an old note.
    Not the latter when it cites a decision that holds: then it is of that one that it tells, and
    not one that was written down again since."""
    holding = [e for e in entries if e["id"] in cited and e["status"] == "done"]
    titles = {_folded(entry["title"]) for entry in holding}
    return [
        entry
        for entry in entries
        if (entry["id"] in cited and (entry in holding or _folded(entry["title"]) not in titles))
        or (not holding and is_told_of(entry, answer))
    ]


def how_they_stand(told: Iterable[dict[str, Any]]) -> str:
    """A sentence on those of the entries an answer tells of that do not hold, or do not hold yet;
    the model may have given one as if it did. '' when there is none."""
    said = [
        f"“{escaped(_cut(entry['title'], 200))}” {'was' if entry['status'] == 'dropped' else 'is'}"
        f" {escaped(_stands(entry))}"
        for entry in told
        if entry["status"] == "dropped"
        or (entry["status"] == "open" and entry["kind"] != "question")
    ]
    return f"In your Notebook: {'; '.join(said)}." if said else ""


def what_was_not_read(cited: Iterable[dict[str, Any]]) -> str:
    """A sentence on those with details too long to be read whole; '' when there is none."""
    names = [f"“{escaped(_cut(e['title'], 200))}”" for e in cited if len(e["details"]) > _DETAILS]
    return f"Only the beginning and the end of {', '.join(names)} were read." if names else ""


def _folded(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("’", "'"))
    return re.sub("[\u0300-\u036f]", "", text).casefold()


_KIND_WORDS = {
    "decision": re.compile(  # not "decision tree"
        r"\b(?:decisions|decision(?!\s+(?:tree|transformer|boundar|mak|forest|rule|thresh|func|support))"
        r"|deciso?es|decisao)\b"
    ),
    "idea": re.compile(r"\bidei?as?\b"),
    "question": re.compile(
        r"\b(?:questions?(?![\s-]+answer)|perguntas?|duvidas?|questo?es|questao)\b"
    ),
}
_DECIDE = re.compile(r"\b(?:decid(?:e|ed|i|ido|ida|ir|imos)|undecided)\b")


def kinds_asked(question: str) -> set[str]:
    """The kinds of entries that a question names: "What did I decide" is of decisions."""
    text = _folded(question)
    kinds = {kind for kind, words in _KIND_WORDS.items() if words.search(text)}
    return kinds | ({"decision"} if _DECIDE.search(text) else set())


def _sentences() -> list[tuple[str, str | None, re.Pattern[str]]]:
    """Whole questions that ask for a list and nothing else: kind, status, pattern. What is not here
    is searched, which is never wrong; reading a list out of single words was ("Which open questions
    have I answered?", "Did all my ideas work?")."""
    me, my = "(?:i|we)", "(?:my|our)"
    which, of_my = "(?:what|which|how many)", f"(?: of {my})?"
    lead = "(?:(?:list|show|give|tell)(?: me)?|(?:what|which) are)(?: all)?(?: of)?"
    is_open = "(?:open|pending|unanswered|unresolved|undecided|untried|untested)"
    drop = (
        "(?:taken? back|drop(?:ped)?|abandon(?:ed)?|given? up(?: on)?|reversed?|withdraw(?:n)?"
        "|cancel(?:l?ed)?)"
    )
    lista = "(?:(?:lista|mostra|diz)(?:-me)?|quais sao|que|quais)(?: todas)?(?: as)?"
    quais = "(?:que|quais|quantas)(?: das (?:minhas|nossas))?"
    aberto = "(?:em aberto|abertas|pendentes|sem resposta)"
    deixei = "(?:abandonei|abandonamos|retirei|retiramos|anulei|anulamos|cancelei|cancelamos)"
    found = []
    for kind, (noun, to_do, did, works, nome, fazer, fiz, feitas) in {
        # what one does with it, what was done, and how one says that it came to something
        "decision": (
            *("decision", "(?:make|take)", "(?:made?|taken?)", ""),
            *("decis(?:oes|ao)", "tomar", "(?:tomei|tomamos)", "tomadas"),
        ),
        "idea": (
            *("idea", "(?:try|test)", "(?:tried|tested|try|test)", "work(?:ed)?"),
            *("ideias?", "(?:experimentar|testar)", "(?:experimentei|testei)", ""),
        ),
        "question": (
            *("question", "answer", "answer(?:ed)?", ""),
            *("(?:perguntas?|duvidas?|quest(?:oes|ao))", "responder", "respond(?:i|emos)", ""),
        ),
    }.items():
        one, many = f"{noun}s?", f"{noun}s"
        some = f"any(?: of {my})? {one}"
        a_open = [
            f"{lead} {my} (?:still )?{is_open} {one}",
            f"{my} {is_open} {many}",
            f"{which} {is_open} {one} do {me} (?:still )?have",
            f"do {me} (?:still )?have (?:any )?{is_open} {one}",
            f"{which}{of_my} {one} (?:are|is) (?:still )?(?:{is_open}|to be {did}|not (?:yet )?{did})",
            f"{which}{of_my} {one} do {me} (?:still )?(?:have|need) to {to_do}",
            f"{which}{of_my} {one} (?:have|did) (?:not {me}|{me} not)(?: yet)? {did}",
            f"{lista} (?:minhas |nossas )?{nome} (?:ainda )?(?:{aberto}|por {fazer})",
            f"(?:as )?(?:minhas|nossas) {nome} (?:ainda )?(?:{aberto}|por {fazer})",
            f"(?:{quais} )?{nome} (?:ainda )?(?:tenho|temos|estao) (?:ainda )?"
            f"(?:{aberto}|por {fazer})",
            f"(?:ainda )?(?:tenho|temos) {nome} (?:ainda )?(?:{aberto}|por {fazer})",
            f"{quais} {nome} (?:ainda )?(?:me )?faltam? {fazer}",
            f"(?:a )?{quais} {nome} (?:e que )?ainda nao {fiz}",
        ]
        a_done, a_dropped = (
            [],
            [
                f"{which}{of_my} {one} (?:did|have) {me} {drop}",
                f"{which}{of_my} {one} (?:are|is|were|was|have been) {drop}",
                f"(?:did|have) {me} {drop} {some}",
                f"did {me} take {some} back",
                f"{quais} {nome} (?:e que )?(?:ja )?{deixei}",
                f"de que {nome} (?:e que )?(?:ja )?(?:desisti|desistimos)",
                f"(?:em )?{quais} {nome} (?:e que )?(?:ja )?(?:voltei|voltamos) atras",
            ],
        )
        if works:
            a_done += [
                f"{which}{of_my} {one} (?:have )?{works}",
                f"(?:did|have) any of {my} {many} {works}",
                f"{quais} {nome} (?:ja )?(?:funcionaram|resultaram)",
            ]
        else:
            a_done += [
                f"{which}{of_my} {one} (?:did|have) {me} (?:already )?{did}",
                f"{which} of {my} {one} (?:are|were|have been) (?:already )?{did}",
                f"(?:did|have) {me} (?:already )?{did} {some}",
                f"(?:a )?{quais} {nome} (?:e que )?(?:ja )?{fiz}",
            ]
        a_list = [
            f"{which} {one} do {me} have",
            f"{quais} {nome} (?:e que )?(?:tenho|temos)",
        ]
        if kind == "decision":
            a_done += [
                f"what (?:did|have) {me} (?:already )?decided?",
                f"(?:did|have) {me} (?:already )?decided? anything",
                "o que (?:e que )?(?:ja )?(?:decidi|decidimos)",
            ]
            a_open += [
                f"what do {me} (?:still )?(?:have|need) to decide",
                f"what have (?:not {me}|{me} not)(?: yet)? decided",
                "what is (?:still |left )?to (?:decide|be decided)",
                "what is (?:still )?undecided",
                "o que (?:e que )?ainda nao (?:decidi|decidimos)",
                "o que (?:e que )?(?:ainda )?(?:me |nos )?falta decidir",
                "o que (?:e que )?(?:ainda )?(?:tenho|temos) (?:de|que|por|para) decidir",
            ]
        if kind == "idea":
            a_open += [
                f"what do {me} (?:still )?(?:have|need) to (?:try|test)",
                "what is (?:still|left) to (?:try|test|be tried|be tested)",
                "o que (?:e que )?(?:ainda )?(?:me |nos )?falta (?:experimentar|testar)",
            ]
        if kind == "question":
            a_open.append(f"{which} of {my} {one} have no answers?(?: yet)?")
        for status, sentences in (
            ("open", a_open),
            ("done", a_done),
            ("dropped", a_dropped),
            (None, a_list),
        ):
            found += [(kind, status, re.compile(sentence)) for sentence in sentences]
    return found


_SENTENCES = _sentences()
_NOUNS = "(?:decisions|ideas|questions|decisoes|ideias|perguntas|duvidas)"
_MINE = "(?:my|our|(?:as )?minhas|(?:as )?nossas)"
_ALL_OF_THEM = re.compile(
    r"(?:(?:(?:list|show|give|tell|lista|mostra|diz)(?:[ -]me)?|(?:what|which) are|quais sao)"
    rf"(?: all| todas)?(?: of)? )?{_MINE} {_NOUNS}(?:(?:,| and| e) (?:{_MINE} )?{_NOUNS})*"
)
_ENDINGS = re.compile(
    r"(?: (?:so far|(?:up to |until |right )?now|currently|at the moment|yet|please|in my notebook"
    r"|ate agora|agora|neste momento|por favor|no meu caderno))+$"
)
_LONGEST_LIST_QUESTION = 120
_OF_THE_USER = re.compile(
    r"\b(?:i|we|my|our|minhas|nossas|tenho|temos|\w+(?:ei|amos|emos)|respondi|desisti|falta[m]?)\b"
)


def asked_list(question: str) -> tuple[list[str], str | None] | None:
    """The kinds and the status when a question asks for the entries as a list and for nothing
    more: "Which ideas do I still have to try?". None for every other, which is searched."""
    if len(question) > _LONGEST_LIST_QUESTION:
        return None
    text = " ".join(_folded(question).split()).strip(" ?!.")
    text = re.sub(r"n't\b", " not", text)
    text = re.sub(r"\b(i|we)'ve\b", r"\1 have", text)
    text = _ENDINGS.sub("", re.sub(r"\bwhat's\b", "what is", text).removeprefix("please "))
    if _ALL_OF_THEM.fullmatch(text):
        return [kind for kind, words in _KIND_WORDS.items() if words.search(text)], None
    for kind, status, sentence in _SENTENCES:
        if sentence.fullmatch(text):
            # "Which questions are still open?" is of a field, and papers say it.
            is_mine = kind != "question" or _OF_THE_USER.search(text)
            return ([kind], status) if is_mine else None
    return None


def write_list(
    entries: Sequence[dict[str, Any]], kinds: Sequence[str], status: str | None
) -> tuple[str, list[dict[str, Any]]]:
    """The entries of these kinds and this status as an answer, newest first, and those cited."""
    found = [e for e in entries if e["kind"] in kinds and status in (None, e["status"])]
    names = " and ".join(_PLURALS[kind] for kind in kinds)
    how = f" {_IN_LIST[kinds[0]][status]}" if status else ""
    rest = f"Your Notebook lists only what you wrote down there as {_as_one(kinds)}; your notes can say more."
    if not found:
        return f"Your Notebook has no {names}{how}. {rest}", []
    shown = found[:MOST_LISTED]
    count = f"{len(found)} {names if len(found) > 1 or len(kinds) > 1 else kinds[0]}{how}"
    lines = []
    for entry in shown:
        name = entry.get("status_name")
        what = [f"“{escaped(name)}”"] if status and name else []
        what = what if status else [escaped(_stands(entry))]
        what = [entry["kind"], *what] if len(kinds) > 1 else what
        facts = f" ({', '.join(what)})" if what else ""
        details = f": {escaped(_cut(entry['text'], _WORDS))}" if entry["text"].strip() else ""
        [passage] = entry_passages([entry], with_open=True)
        lines.append(f"- **{escaped(entry['title'])}**{facts}{details} [[{passage['id']}]]")
    more = len(found) - len(shown)
    parts = [f"Your Notebook has {count}:", "\n".join(lines)]
    parts += [f"And {more} older, which the Notebook shows."] if more else []
    return "\n\n".join([*parts, rest]), shown


def _as_one(kinds: Sequence[str]) -> str:
    return " or ".join(f"{'an' if kind == 'idea' else 'a'} {kind}" for kind in kinds)
