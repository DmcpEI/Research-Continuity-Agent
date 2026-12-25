"""A follow-up question, made clear on its own before anything is searched (step 63c).

"What are its limits?" finds nothing: search, reranker and rerank gate see the question, not the
conversation. The model writes it out ("What are the limits of SayPlan?") and the code checks the
result, because a small model sometimes changes or invents the name.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from rca.flows.facts_check import json_object
from rca.llm.client import ChatMessage

# The examples are about a made-up paper on ice, so that a copied one can be told (EXAMPLE_WORDS).
FOLLOW_UP_SYSTEM = """You get a conversation about research papers and the user's new question. Write the new question so that someone who has not seen the conversation knows what is asked.
- Replace "it", "they", "that" or "there" with what they stand for. A question that leaves its subject out gets it: the paper or system the conversation is about.
- Change nothing else. Add no facts and do not answer it.
- A question that names its own paper or system keeps that name. One that is clear on its own stays word for word.

Examples, after a conversation about how FrostNet finds thin ice and why it misses ice under snow:
"What are its limits?" -> "What are the limits of FrostNet?"
"Why does that happen?" -> "Why does FrostNet miss ice under snow?"
"Which sensors do they use?" -> "Which sensors does FrostNet use?"
"What problems remain?" -> "What problems remain for FrostNet?"
"Can you explain that more simply?" -> "How does FrostNet find thin ice, explained more simply?"
"And how does IcePilot do it?" -> "How does IcePilot find thin ice?"
"How does the glacier survey measure depth?" -> "How does the glacier survey measure depth?\""""

FOLLOW_UP_SCHEMA = {
    "type": "object",
    "properties": {"question": {"type": "string"}},
    "required": ["question"],
}

# Seen: "And how does ViLaIn do it?" written out as "How does ViLaIn find thin ice?".
EXAMPLE_WORDS = {"frostnet", "icepilot", "ice", "snow", "glacier", "thin"}

_KINDS = "(papers?|methods?|systems?|models?|approach(es)?)"
# Questions about more than one paper; not "compare with X", "both a camera and an arm".
_SEVERAL = re.compile(
    r"\b(either|neither|former|latter|in common|both(?!( \w+){1,4} and\b)|compared?(?! (with|to)\b)"
    r"|differ(s|ent|ences?)?(?! from\b)|(between|of) (them|these|those|the two)"
    rf"|of the {_KINDS}|the (first|second|other) (one|{_KINDS})"
    rf"|(the|these|those) two(?= {_KINDS}\b|\W*$)"
    rf"|which (one |{_KINDS} )?(is|was|works|performs|does) (\w+er|best|more|less))\b",
    re.IGNORECASE,
)
# "what about moo?", "how does sgvl do it?": what is asked about, however it is typed.
_ASKED_ABOUT = re.compile(
    r"\b(?:about|does|did)\s+(?!(?:the|a|an|it|its|they|their|them|he|she|his|her|this|that|these"
    r"|those|there|one|you|we|i|my|your|our|each|both|all|such|same|either|neither|not|no|using"
    r"|how|why|when|if|others?|any\w*|every\w*|some\w*)\b)([^\W\d_][^\W_]+)",
    re.IGNORECASE,
)
_TURN_CHARS = 800
_LONG_QUESTION = 12  # words
_POINTS_BACK = re.compile(
    r"\b(it|its|they|their|theirs|them|this|that|these|those|there|he|his|she|her|one|ones|same"
    r"|above|former|latter|both|two|first|second|other|others"
    r"|the (author|paper|survey|study|work|method|approach|system|model)s?)\b",
    re.IGNORECASE,
)
_GOES_ON = re.compile(r"^\W*(and|but|so|or|also|then|(what|how) about)\b", re.IGNORECASE)
_WORD = re.compile(r"\d+(?:\.\d+)+|[^\W_]+")  # "4.5" is one number
_SENTENCE_END = re.compile(r"[.!?:]\s")
_NEGATION = re.compile(
    r"\b(not|no|never|without|cannot|(ca|wo|do|does|did|is|are|was|were|could|should|has|have)nt)\b"
    r"|n['’]t\b",
    re.IGNORECASE,
)
# "No, what are its limits?", "I don't get it": no "not" that the question needs.
_NO_NEGATION = re.compile(
    r"^\W*no\b(?=\W*[,.!;])|\bi (don['’]?t|do not) (get|understand)\b", re.IGNORECASE
)
_NUMBERS = "zero one two three four five six seven eight nine ten".split()
_NO_NAMES = {"i", "ok", "tldr", "tl", "dr", "eli5", "pdf"}

Turn = tuple[str, str]  # "user" or "assistant", and what was said


def conversation_turns(
    messages: Sequence[dict[str, str]] | None, written_out: bool = False
) -> list[Turn]:
    """The turns a client sent, without empty ones and unknown roles. Written out: a question the
    app showed as "Read as: ..." is that one, so "Shorter please" says what it was about."""
    turns = []
    for item in messages or []:
        role = str(item.get("role", "")).strip().lower()
        content = str(item.get("content", "")).strip()
        if written_out and role == "user" and content:
            content = str(item.get("read_as") or "").strip() or content
        if role in {"user", "assistant"} and content:
            turns.append((role, content))
    return turns


def may_lean_on_conversation(question: str) -> bool:
    """False only for a long question without a word that points back: it is clear on its own, and
    sending it could only change it."""
    return len(question.split()) < _LONG_QUESTION or bool(
        _POINTS_BACK.search(question) or _GOES_ON.search(question)
    )


def recent_turns(question: str, turns: list[Turn]) -> list[Turn]:
    """The last exchange; the one before it too when the last question does not say what it is
    about ("Shorter please"), or the new one asks about several things. Shown both, the model read
    "it" as the paper before the last one in 20 of 24 chats that had moved on to another."""
    asked = [i for i, (role, _) in enumerate(turns) if role == "user"]
    if not asked:
        return turns[-1:]
    last = turns[asked[-1]][1]
    clear_alone = _names_something(last, turns) or not (
        len(last.split()) <= 4 or _POINTS_BACK.search(last)
    )
    if len(asked) > 1 and (not clear_alone or _SEVERAL.search(question)):
        return turns[asked[-2] :]
    return turns[asked[-1] :]


def follow_up_messages(question: str, turns: list[Turn]) -> list[ChatMessage]:
    lines = [
        f"{'User' if role == 'user' else 'Assistant'}: {' '.join(content.split())[:_TURN_CHARS]}"
        for role, content in recent_turns(question, turns)
    ]
    conversation = "\n".join(lines)
    return [
        ChatMessage(role="system", content=FOLLOW_UP_SYSTEM),
        ChatMessage(
            role="user", content=f"Conversation:\n{conversation}\n\nNew question: {question}"
        ),
    ]


def parse_follow_up(reply: str) -> str | None:
    """The question in the model's reply, on one line; None when there is none."""
    question = (json_object(reply) or {}).get("question")
    return " ".join(question.split()) or None if isinstance(question, str) else None


def _plain(word: str) -> str:
    word = word.casefold()
    if word in _NUMBERS:
        return str(_NUMBERS.index(word))
    # "VLMs" is no other name than "VLM"; the "S" of ViT-S stays.
    return word.removesuffix("s") or word


def _is_coded(word: str) -> bool:
    """A digit or a capital after the first letter: GPT, ViLaIn, 40."""
    return word[0].isdigit() or any(c.isdigit() or c.isupper() for c in word[1:])


def _is_shouted(text: str) -> bool:
    """ "WHAT ARE ITS LIMITS?": more than two words, none in small letters."""
    return text.isupper() and len(_WORD.findall(text)) > 2


def _names(text: str) -> set[str]:
    """Words written like a name: a digit, a capital after the first letter (GPT, ViLaIn), or a
    capital that does not start a sentence."""
    names, end = set(), None
    # "What Are Its Limits?": capitals say nothing when every word has one.
    letters = [word for word in _WORD.findall(text) if word[0].isalpha()]
    titled = len(letters) > 2 and all(word[0].isupper() for word in letters)
    shouted = _is_shouted(text)
    for match in _WORD.finditer(text):
        word = match.group()
        starts = end is None or _SENTENCE_END.search(text, end, match.start())
        capital = word[0].isupper() and not starts and not titled
        if capital or (_is_coded(word) and not (shouted and word.isalpha())):
            names.add(_plain(word))
        end = match.end()
    return names - _NO_NAMES


def _words(text: str) -> set[str]:
    """Every word, and every two together: "LLM-Pack" is also "LLMPack"."""
    words = _WORD.findall(text)
    return {_plain(word) for word in [*words, *map("".join, zip(words, words[1:], strict=False))]}


def _asked_about(question: str) -> set[str]:
    return {_plain(word) for word in _ASKED_ABOUT.findall(question)}


def _coded_in_small_letters(question: str, turns: list[Turn]) -> set[str]:
    """The words of the question that the conversation writes like a name ("SayPlan"). A short one
    in capitals only when it is what is asked about: "MOO", but not "it" because of an "IT"."""
    asked_about = _asked_about(question)
    coded = {
        _plain(word)
        for _, content in turns
        if not _is_shouted(content)
        for word in _WORD.findall(content)
        if word[0].isalpha()  # "2" in an answer makes no number of "the two"
        and _is_coded(word)
        and (len(word) > 3 or not word.isupper() or _plain(word) in asked_about)
    }
    return _words(question) & coded


def _names_something(question: str, turns: list[Turn]) -> bool:
    typed = _names(question) | _coded_in_small_letters(question, turns)
    return any(not name[0].isdigit() for name in typed)


def keeps_meaning(question: str, clear: str, turns: list[Turn]) -> bool:
    """Whether every name and number the user typed is still there, and a "not" if there was one.
    ponytail: a name in small letters is known when the conversation writes it like one, or by its
    place in the question ("what about moo?"); in another place it can get lost."""
    typed, words = _names(question) | _coded_in_small_letters(question, turns), _words(clear)
    # "What about testing?" is kept by "How was it tested?".
    asked_about = all(any(w.startswith(a[:4]) for w in words) for a in _asked_about(question))
    negated = _NEGATION.search(_NO_NEGATION.sub("", question))
    return typed <= words and asked_about and (not negated or bool(_NEGATION.search(clear)))


def invents(question: str, clear: str, turns: list[Turn]) -> bool:
    """Whether the clear question holds a name, or a word of the prompt's examples, that nobody
    used."""
    said = _words(question).union(*(_words(content) for _, content in turns))
    return not _names(clear) | (_words(clear) & EXAMPLE_WORDS) <= said


def with_last_questions(question: str, turns: list[Turn]) -> str:
    """What to search with when the model gave no usable question: the user's last ones and this
    one. One that names something itself is searched alone, or the last paper would win."""
    if _names_something(question, turns) or _asked_about(question):
        return question
    recent = recent_turns(question, turns)
    asked = [content[:_TURN_CHARS] for role, content in recent if role == "user"]
    return " ".join([*asked, question])
