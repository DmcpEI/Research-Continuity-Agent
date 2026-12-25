"""A follow-up question, made clear on its own before anything is searched (step 63c).

"What are its limits?" finds nothing: search, reranker and rerank gate see the question, not the
conversation. The model writes it out ("What are the limits of SayPlan?") and the code checks the
result, because a small model sometimes changes or invents the name.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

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

_LAST_TURNS = 4  # two questions with their answers: "it" can be named one turn further back
_TURN_CHARS = 800
_LONG_QUESTION = 12  # words
_LEANS = re.compile(
    r"\b(it|its|they|their|theirs|them|this|that|these|those|there|he|his|she|her|one|ones|same"
    r"|above|former|latter|the (authors?|paper|survey|study|work|method|approach|system|model))\b"
    r"|^\W*(and|but|so|or|also|then|(what|how) about)\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[^\W_]+")
_SENTENCE_START = re.compile(r"(?:^|[.!?:]\s+)\W*$")

Turn = tuple[str, str]  # "user" or "assistant", and what was said


def conversation_turns(messages: Sequence[dict[str, str]] | None) -> list[Turn]:
    """The turns a client sent, without empty ones and unknown roles."""
    turns = []
    for item in messages or []:
        role = str(item.get("role", "")).strip().lower()
        content = str(item.get("content", "")).strip()
        if role in {"user", "assistant"} and content:
            turns.append((role, content))
    return turns


def may_lean_on_conversation(question: str) -> bool:
    """False only for a long question without a word that points back: it is clear on its own, and
    sending it could only change it."""
    return len(question.split()) < _LONG_QUESTION or _LEANS.search(question) is not None


def follow_up_messages(question: str, turns: list[Turn]) -> list[ChatMessage]:
    lines = [
        f"{'User' if role == 'user' else 'Assistant'}: {' '.join(content.split())[:_TURN_CHARS]}"
        for role, content in turns[-_LAST_TURNS:]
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
    try:
        question = json.loads(reply)["question"]
    except (ValueError, TypeError, KeyError):
        return None
    return " ".join(question.split()) or None if isinstance(question, str) else None


def _plain(word: str) -> str:
    return word.casefold().removesuffix("s")  # "VLMs" is no other name than "VLM"


def _names(text: str) -> set[str]:
    """Words written like a name: a digit, a capital after the first letter (GPT, ViLaIn), or a
    capital that does not start a sentence."""
    names = set()
    for match in _WORD.finditer(text):
        word = match.group()
        capital = word[0].isupper() and not _SENTENCE_START.search(text[: match.start()])
        if capital or any(c.isdigit() or c.isupper() for c in word[1:]) or word[0].isdigit():
            names.add(_plain(word))
    return names - {"i"}


def _words(text: str) -> set[str]:
    return {_plain(word) for word in _WORD.findall(text)}


def keeps_names(question: str, clear: str) -> bool:
    """Whether every name the user typed is still there: the paper asked about is never swapped."""
    return _names(question) <= _words(clear)


def invents(question: str, clear: str, turns: list[Turn]) -> bool:
    """Whether the clear question holds a name, or a word of the prompt's examples, that nobody
    used."""
    said = _words(question).union(*(_words(content) for _, content in turns))
    return not _names(clear) | (_words(clear) & EXAMPLE_WORDS) <= said


def with_last_questions(question: str, turns: list[Turn]) -> str:
    """What to search with when the model gave no usable question: the user's last ones and this
    one. One that names something itself is searched alone, or the last paper would win."""
    if _names(question):
        return question
    asked = [content[:_TURN_CHARS] for role, content in turns[-_LAST_TURNS:] if role == "user"]
    return " ".join([*asked, question])
