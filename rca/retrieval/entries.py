"""The user's questions, ideas and decisions as evidence for an answer (step 72b-3): what each is,
how it stands, and what it rests on."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

# How each stands, in words that say whether it holds.
STANDS = {
    "decision": {"open": "still to decide", "done": "decided", "dropped": "taken back"},
    "idea": {"open": "still to try", "done": "tried, and it worked", "dropped": "dropped"},
    "question": {"open": "still open", "done": "answered", "dropped": "dropped"},
}
HOLDS = {"open": " (nothing came of it yet)", "dropped": " (it no longer holds)"}
_PLURALS = {"decision": "decisions", "idea": "ideas", "question": "questions"}
_IN_LIST = {  # "2 decisions still to decide" would say it twice
    "decision": {"open": "still to make", "done": "made", "dropped": "taken back"},
    "idea": {"open": "still to try", "done": "that worked", "dropped": "dropped"},
    "question": {"open": "still open", "done": "answered", "dropped": "dropped"},
}
MOST_LISTED = 30
_DETAILS = 2000  # characters of one's details in a passage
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


def _linked(linked: dict[str, Any]) -> str:
    """One thing at the other end of a link, in a line."""
    kind = linked["kind"]
    words = _cut(linked["text"], _WORDS)
    said = _cut(linked.get("said") or "", _WORDS)
    of = "; ".join(linked["titles"][:3])
    if kind in STANDS:
        what = f"{kind}, {STANDS[kind][linked['status']]}: {words}"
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
        under = f"{kind}, {STANDS[kind][status]}{_day(entry['at'])}"
        own = "\n".join(filter(None, [entry["title"], details[:_DETAILS]]))
        parts = [own]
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
                # What the user changes in the entry itself: the rest is of other things.
                "own": f"{under}\n{own}",
                "said": own,
                "kind": kind,
                "status": status,
            }
        )
    return found


def escaped(text: str) -> str:
    """The user's words inside an answer: no Markdown, and no citation of their own."""
    return re.sub(r"([\\`*_~$<>\[\]|#])", r"\\\1", " ".join(text.split()))


def how_they_stand(cited: Iterable[dict[str, Any]]) -> str:
    """A sentence on the cited entries that do not hold, or do not hold yet; the model may have
    given one as if it did. '' when there is none."""
    said = [
        f"“{escaped(_cut(entry['title'], 200))}” {'was' if entry['status'] == 'dropped' else 'is'}"
        f" {STANDS[entry['kind']][entry['status']]}"
        for entry in cited
        if entry["status"] == "dropped"
        or (entry["status"] == "open" and entry["kind"] != "question")
    ]
    return f"In your Notebook: {'; '.join(said)}." if said else ""


def _folded(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.replace("’", "'"))
    return re.sub("[\u0300-\u036f]", "", text).casefold()


_KIND_WORDS = {
    "decision": re.compile(r"\b(?:decisions?|deciso?es|decisao)\b"),
    "idea": re.compile(r"\bidei?as?\b"),
    "question": re.compile(r"\b(?:questions?|perguntas?|duvidas?|questo?es|questao)\b"),
}
_DECIDE = re.compile(r"\b(?:decid(?:e|ed|i|ido|ida|ir|imos)|undecided)\b")


def kinds_asked(question: str) -> set[str]:
    """The kinds of entries that a question names: "What did I decide" is of decisions."""
    text = _folded(question)
    kinds = {kind for kind, words in _KIND_WORDS.items() if words.search(text)}
    return kinds | ({"decision"} if _DECIDE.search(text) else set())


_DROPPED = re.compile(
    r"\b(?:take|took|taken|taking)\s+(?:them\s+)?back\b|\b(?:dropped|drop|abandon(?:ed)?"
    r"|give\s+up(?:\s+on)?|gave\s+up(?:\s+on)?|given\s+up(?:\s+on)?|revers(?:e|ed)"
    r"|withdr(?:ew|awn|aw)|cancel(?:l?ed)?"
    r"|volt(?:ei|amos)\s+atras|abandon(?:ei|amos|adas?)|desisti(?:mos)?|retir(?:ei|amos|adas?))\b"
)
_NOT = re.compile(r"\b(?:not|never|nao|nunca)\b|n't\b")
_OPEN = re.compile(
    r"\b(?:still|open|undecided|pending|unanswered|unresolved|untried|untested|yet|left|remain(?:s|ing)?"
    r"|no\s+answers?|sem\s+resposta|ainda|falta(?:m)?|pendentes?|em\s+aberto|abert[ao]s?)\b"
    r"|\b(?:to|por)\s+(?:be\s+)?(?:decid(?:e|ed|ir)|make|made|tomar|try|tried|test(?:ed)?|testar"
    r"|experimentar|answer(?:ed)?|responder)\b"
)
_DONE = {
    "decision": re.compile(r"\b(?:decid(?:e|ed|i|imos|idas?|ido)|ma[dk]e|tom(?:ei|amos|adas?))\b"),
    "idea": re.compile(r"\b(?:work(?:ed)?|funcion(?:ou|aram|am))\b"),
    "question": re.compile(r"\b(?:answer(?:ed)?|respond(?:i|idas?|emos)|resolved)\b"),
}
# "What did I decide to drop?" is about what was dropped, not about decisions taken back.
_DECIDED_TO = re.compile(r"\bdecid(?:e|ed|i|imos)\s+(?:to|not|nao|\w+[aei]r)\b")
_VERBS = re.compile(
    r"\b(?:decid(?:e|ed|i|imos|ir|idas?|ido)|ma[dk]e|tom(?:ei|amos|ar|adas?)|try|tried|test(?:ed)?"
    r"|testar|experimentar|testei|experimentei|answer(?:ed)?|respond(?:er|i|idas?|emos)"
    r"|work(?:ed)?|funcion(?:ou|aram|am)|resolved)\b"
)
_ME = re.compile(
    r"\b(?:i|i'(?:ve|m|d)|my|we|our|me|mine|notebook|caderno|eu|meus?|minhas?|noss[ao]s?|tenho|temos"
    r"|decidi(?:mos)?|tomei|tomamos|deixei|voltei|testei|abandonei|desisti|respondi)\b"
)
_FILLERS = frozenset(
    "what which whats what's are is were was be been being the my mine our of all any do does did "
    "have has had need i i've i'm i'd we me us show list give tell see how many far so currently now "
    "right at moment that those these ones one there in on to and or please notebook a down write "
    "wrote written "
    "que quais qual quantas quantos sao estao esta foram foi as os o e ou das dos da do de no na "
    "nas nos minha minhas meu meus nossa nossas nosso nossos eu me se tenho temos ja ate agora "
    "momento por para mostra mostra-me lista diz diz-me ha existem caderno escrevi em a".split()
)


def asked_list(question: str) -> tuple[list[str], str | None] | None:
    """The kinds and the status when a question asks for the entries as a list and for nothing
    more: "Which ideas do I still have to try?". Every word has to be understood; else None, and
    it is searched like any other."""
    text = _folded(question)
    kinds = [kind for kind, words in _KIND_WORDS.items() if words.search(text)]
    if _DECIDED_TO.search(text) and not _KIND_WORDS["decision"].search(text):
        return None
    if not kinds and _DECIDE.search(text):
        kinds = ["decision"]
    if not kinds and re.search(r"\b(?:to\s+(?:try|test)|experimentar|testar)\b", text):
        kinds = ["idea"]
    rest = text
    for words in (*_KIND_WORDS.values(), _DROPPED, _OPEN, _VERBS, _NOT, _DECIDE):
        rest = words.sub(" ", rest)
    if not kinds or set(re.findall(r"[^\W_]+(?:['-][^\W_]+)*", rest)) - _FILLERS:
        return None
    status = _status_asked(text, kinds)
    if status == "unclear" or (len(kinds) > 1 and status):
        return None
    # "What are the open questions?" is of a field, and papers say it.
    if not _ME.search(text) and (status is None or "question" in kinds):
        return None
    return kinds, status


def _status_asked(text: str, kinds: Sequence[str]) -> str | None:
    is_not = bool(_NOT.search(text))
    if _DROPPED.search(text):
        return "unclear" if is_not or _OPEN.search(text) else "dropped"
    if _OPEN.search(text) or is_not:
        # "not open", "not still": the others, of which there are two kinds.
        is_double = is_not and re.search(
            r"\b(?:open|undecided|pending|un\w+ed|abert[ao]s?)\b", text
        )
        # Nor is what did not work still to try.
        has_failed = is_not and re.search(r"\b(?:work|funcion)", text)
        return "unclear" if is_double or has_failed else "open"
    if len(kinds) == 1 and _DONE[kinds[0]].search(text):
        return "done"
    return "unclear" if _VERBS.search(text) else None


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
        what = [] if status else [STANDS[entry["kind"]][entry["status"]]]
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
