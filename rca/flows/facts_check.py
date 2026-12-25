"""Facts check (#6): does a hedged reply give anything the question asked for?

The prompt, schema and parser are the ones measured as `verifier_facts` in docs/EVAL.md
("Answer classifiers"); eval/compare_answer_classifiers.py imports them from here, so the
eval measures the check that ships (not `opens_with_gap`, which only picks the badge).
"""

from __future__ import annotations

import json
import re
from typing import Literal

from rca.llm.client import ChatMessage

# The one definition of a hedged reply ("the context does not contain ...", "cannot answer").
# It is also the eval sampler's weighting rule. It covers every phrase of the earlier list in
# GenerateFlow ("not provided in", "does not contain information", ...) plus the sampler's
# "<the context> does not <state>" form, which on the 211 labelled answers adds 41 replies.
# Step 40d: one of these adverbs may stand before the verb ("does not explicitly state"; "not
# only", "not manually" state no gap), the verbs are the ones saved replies use, and the subject may
# be 120 characters away: a quoted paper title often stands in between.
_ADVERB = r"(explicitly|fully|specifically|clearly|directly|definitively)\s+"
_HEDGE = re.compile(
    r"\b(context|text|sources?|documents?|papers?|passages?|excerpts?|chunks?|library"
    r"|knowledge base)\b[^.]{0,120}?\b"
    r"(does not|doesn't|do not|don't|did not|didn't)\s+"
    rf"({_ADVERB})?"
    r"(contain|state|report|mention|provide|specify|include|describe|discuss|answer|detail"
    r"|(name|list|define|identify|confirm|explain|enumerate|quantify|clarify|offer)\b)"
    r"|\bno (relevant )?information\b|\b(cannot|can't|could not|couldn't) (find|answer|be determined)\b"
    r"|\bnot (mentioned|provided)\b|\bdoes not contain information\b"
    rf"|\bnot {_ADVERB}"
    r"(mentioned|provided|stated|specified|named|listed|described|detailed|defined|identified"
    r"|enumerated)\b",
    re.IGNORECASE,
)

# Step 42a: a reply that opens by saying the papers do not give what was asked. The gap must be the
# context's own ("the context does not state ..."), not a passage's in some method the paper describes.
_CONTEXT = r"the\s+((provided|available|given|retrieved)\s+)?(context|text)"
_GAP_OPENING = re.compile(
    rf"\W*({_CONTEXT}\s+(does not|doesn't|do not|did not)\b"
    rf"|based on {_CONTEXT},(?=.*\b(not\s+{_ADVERB}|not (mentioned|provided)\b|cannot be determined)))",
    re.IGNORECASE,
)
# The same sentence goes on to answer, only one form of the answer is missing ("a single figure"),
# or it is the question that is unclear ("which dataset you are referring to").
_ANSWERS_TOO = re.compile(
    r"\b(but|though|although|however|yet)\b"
    r"|\b(a single|single, unified|unified|exhaustive|ambiguous|referring to|general sense)\b"
    r"|\b(the single(?!-)|which (single(?!-)|paper|specific paper))\b",
    re.IGNORECASE,
)
# A title's words are not the reply's; a full stop inside the quotes still ends the sentence.
_QUOTED = re.compile(r"[\"\u201c][^\"\u201c\u201d]*?(\.?)[\"\u201d]")
_SENTENCE_END = re.compile(r"(?<!\bal)(?<!\bvs)(?<!\bFig)[.!?](?=[\s*\[]|$)|\n")

FactsStatus = Literal["answered", "partial", "not_found"]

FACTS_SYSTEM = """You check an answer written by a research assistant that may only use the user's papers. Do not judge whether the answer is true.
- facts: copy each statement from the answer that gives information the question asks for, about the exact paper, method and setting named in the question. Include such statements even when the answer also says that other parts are missing. Leave out background: facts about other papers, other settings or other tasks, and general descriptions that do not answer what was asked. Use an empty list when there are none.
- gap_stated: does the answer say that some or all of what was asked is not in the papers?
- premise_corrected: does the answer state plainly that something the question assumes is wrong, and say what is true instead?
Reply with JSON."""

FACTS_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {"type": "array", "items": {"type": "string"}},
        "gap_stated": {"type": "boolean"},
        "premise_corrected": {"type": "boolean"},
    },
    "required": ["facts", "gap_stated", "premise_corrected"],
}


def is_hedged(answer: str) -> bool:
    return bool(_HEDGE.search(answer or ""))


def opens_with_gap(answer: str) -> bool:
    """Whether the first sentence says the papers do not give what was asked, and does not answer
    it as well ("The provided context does not state ...", step 42a)."""
    opening = _SENTENCE_END.split(_QUOTED.sub(r"\1", (answer or "").strip()), maxsplit=1)[0]
    return (
        bool(_GAP_OPENING.match(opening))
        and is_hedged(opening)
        and not _ANSWERS_TOO.search(opening)
    )


def facts_messages(question: str, answer: str) -> list[ChatMessage]:
    return [
        ChatMessage(role="system", content=FACTS_SYSTEM),
        ChatMessage(role="user", content=f"Question: {question}\n\nAnswer:\n{answer}"),
    ]


def parse_facts(content: str) -> FactsStatus | None:
    """Status derived in code from the facts reply; None when the reply is malformed.

    Facts that answer the question make it useful: partial when the answer also states
    a gap or corrects the premise, else answered. With no such facts, only a plain
    premise correction is partial.
    """
    payload = json_object(content)
    if not payload:
        return None
    facts, gap, premise = (
        payload.get("facts"),
        payload.get("gap_stated"),
        payload.get("premise_corrected"),
    )
    if not isinstance(facts, list) or not isinstance(gap, bool) or not isinstance(premise, bool):
        return None
    if any(isinstance(fact, str) and fact.strip() for fact in facts):
        return "partial" if gap or premise else "answered"
    return "partial" if premise else "not_found"


def json_object(content: str) -> dict | None:
    try:
        payload = json.loads(content)
    except (TypeError, ValueError, RecursionError):  # the last: thousands of nested brackets
        return None
    return payload if isinstance(payload, dict) else None
