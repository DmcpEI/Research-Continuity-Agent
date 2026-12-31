"""Retrieval workflow built on graph and vector stores."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Sequence
from itertools import pairwise, takewhile
from pathlib import Path
from time import perf_counter
from typing import Any

from pydantic import BaseModel, Field

from rca.config.settings import Settings, get_settings
from rca.contracts.ids import is_chunk_id, is_source_id, make_chunk_id
from rca.contracts.nodes import Edge, EdgeKind, Node
from rca.contracts.trace import HitProvenance, QueryTrace, StageTrace
from rca.extractors.marks import paper_words, place_now
from rca.extractors.pdf_extractor import UnreadablePDFError
from rca.flows.citation_check import language_of, telling_words
from rca.retrieval.entries import entry_passages, is_asked_again, is_entry, kinds_asked
from rca.retrieval.own_notes import (
    Scope,
    asks_about_me,
    highlighted,
    is_own,
    kept_passages,
    nearest_by_words,
    paper_of,
    weeks_of,
)
from rca.retrieval.query_classifier import QueryType
from rca.retrieval.reranker import CrossEncoderReranker
from rca.retrieval.table_rows import with_column_names
from rca.retrieval.terms import name_terms, query_terms, term_in_text
from rca.store.graph_store import GraphStore
from rca.store.notebook import NotebookStore
from rca.store.vector_store import VectorQueryResult, VectorStore

# For a question about the user: passages of their notes, which are short, and of papers that rank
# above all of those (step 66b).
OWN_PASSAGES = 7
PAPERS_BESIDE = 2
OWN_POOL = 10
# Of the kind a question names, before the notes; they are short, so the notes lose only three
# places to them.
ENTRIES_FIRST = 7
_PLACES_OF_ENTRIES = 3
# By the reranker: related entries had 0 to 9, others under -4 or far below the best one.
_UNRELATED, _FAR_BELOW = -3.5, 6.0
# Read by the reranker for one question, which takes 0.2 s for 60 entries. With very many of them,
# looking through them takes as long, so fewer are read.
# ponytail: beyond this, one that shares no word with the question is missed; an index by meaning
# would find it.
_MOST_ENTRIES, _MOST_OF_MANY, _MANY_ENTRIES = 60, 30, 500
# Words of the two languages' questions that only English has; language_of knows few of them.
_IN_PT = re.compile(
    r"\b(?:decidi|decidimos|escolhi|qual|quais|quant[oa]s?|onde|como|porque|tenho|temos|meus?"
    r"|minhas?|usei|uso|fiz|vou|devo|ainda)\b",
    re.IGNORECASE,
)
# "Usar", "Manter", "Medir": how a decision begins, unless it is one of the English words.
_INFINITIVE = re.compile(
    r"(?!(?:order|enter|clear|consider|offer|answer|deliver|repair|near|gather|filter|water"
    r"|transfer|remember|discover|prefer|refer|under|over|after|per|never|bear|wear|hear|lower"
    r"|stir|pair|air|paper|number|other|whether|cover|alter|register|render|layer|cluster)\b)"
    r"[a-z]{2,}(?:ar|er|ir)\b"
)
_ASKS_IN_ENGLISH = re.compile(
    r"\b(?:what|which|who|how|when|where|why|did|does|have|has|was|were|should|can|my|we)\b",
    re.IGNORECASE,
)
TITLE_WORD_PATTERN = re.compile(r"[a-z0-9]+")
LEXICAL_BASE_SCORE = 0.45
LEXICAL_TITLE_WEIGHT = 0.12
LEXICAL_TEXT_WEIGHT = 0.05
STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "does",
    "for",
    "from",
    "how",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "to",
    "what",
    "which",
    "with",
    "easy",
    "error",
    "most",
    "observed",
    "scene",
    "specific",
}


def lexical_overlaps(query_tokens: set[str], title: str, text: str) -> tuple[int, int]:
    """How many query terms the title and the text contain. Step 35: matched as written in the
    passage (YOLO+VLM, "YOLO + VLM", glued PDF words), not against its words split on every
    symbol, where "yolo+vlm" never matched. eval/run_coefficient_sweep.py scores with this too."""
    return (
        sum(1 for token in query_tokens if term_in_text(token, title)),
        sum(1 for token in query_tokens if term_in_text(token, text)),
    )


def _source_of(node_id: str) -> str:
    """Logical paper for a hit: chunk IDs, and what the user kept about a paper, resolve to its
    src: ID."""
    node_id = paper_of(node_id)
    if node_id.startswith("chk:"):
        return "src:" + node_id[len("chk:") :].rsplit(":", 1)[0]
    return node_id


# Passages that match a question's words without answering it (step 37): a bibliography lists the
# papers a question names, a contents page its topics.
_BACK_MATTER = frozenset({"references", "contents"})
# Not a bare "reference": robotics questions ask about reference frames and trajectories.
_ASKS_FOR_REFERENCES = re.compile(
    r"\b(?:cit(?:e[sd]?|ing|ations?)|references|referenced|bibliograph\w*"
    r"|reference (?:list|section|entry|entries))\b",
    re.I,
)


def asks_for_references(query: str) -> bool:
    return bool(_ASKS_FOR_REFERENCES.search(query))


def demote_back_matter(hits: list[RetrievalHit], query: str) -> list[RetrievalHit]:
    """Hits from a references list or a contents page after every other hit, in their order;
    unchanged when the question asks about references or citations."""
    if asks_for_references(query):
        return hits
    return sorted(hits, key=lambda hit: hit.metadata.get("section") in _BACK_MATTER)


def reserve_new_source(
    hits: list[RetrievalHit],
    n: int,
    min_rerank_score: float | None = None,
    skip_back_matter: bool = False,
) -> list[RetrievalHit]:
    """Top n hits, where the last slot goes to the best-ranked paper not in the first n-1.

    Applies whenever hit n would repeat a paper already in the first n-1, even if those
    already span several papers. Candidates whose rerank_score is at or below
    min_rerank_score are skipped (hits without a rerank score are not filtered), and so are
    references and contents passages with skip_back_matter (step 37). Falls
    back to plain truncation when hit n is already a new paper or no candidate qualifies.
    """
    if n <= 1 or len(hits) <= n:
        return hits[:n]
    head = hits[: n - 1]
    seen = {_source_of(hit.node_id) for hit in head}
    if _source_of(hits[n - 1].node_id) not in seen:
        return hits[:n]

    def qualifies(hit: RetrievalHit) -> bool:
        if _source_of(hit.node_id) in seen:
            return False
        if skip_back_matter and hit.metadata.get("section") in _BACK_MATTER:
            return False
        score = hit.metadata.get("rerank_score")
        return min_rerank_score is None or score is None or score > min_rerank_score

    fresh = next((hit for hit in hits[n - 1 :] if qualifies(hit)), None)
    return [*head, hits[n - 1] if fresh is None else fresh]


def merged(own: list[RetrievalHit], hits: list[RetrievalHit]) -> list[RetrievalHit]:
    """The user's passages among the others, best first: by the reranker's score, or by the
    search's when there is none. One that both found is taken once, as scored for the user."""
    ids = {hit.node_id for hit in own}
    together = [*own, *(hit for hit in hits if hit.node_id not in ids)]
    is_reranked = all("rerank_score" in hit.metadata for hit in together)
    return sorted(
        together,
        key=lambda hit: hit.metadata["rerank_score"] if is_reranked else hit.score,
        reverse=True,
    )


def _may_be_portuguese(text: str) -> bool:
    """Also a few words that language_of cannot tell: "Usar garra mole"."""
    is_infinitive = _INFINITIVE.match(text.casefold())
    return (
        language_of(text) == "pt"
        or not text.isascii()
        or bool(is_infinitive or _IN_PT.search(text))
    )


def related_entries(asked: str, own: list[RetrievalHit]) -> list[RetrievalHit]:
    """The user's passages without the decisions, ideas and questions that are about something else:
    a small model tells of every one it is given, and takes the state of one for that of another.
    The reranker reads English only, so a low score says nothing where the question or the entry is
    in another language: then one stays that shares a word with the question, or is of the kind it
    asks for. A few words ("Use 512 px") can be of any language; those stay in that way only when
    nothing else was found."""
    language = language_of(asked)
    is_english = language == "en" or bool(_ASKS_IN_ENGLISH.search(asked))
    is_english = is_english or (language == "" and not _may_be_portuguese(asked))
    kinds, words = kinds_asked(asked), telling_words(asked)

    def may_be_meant(hit: RetrievalHit) -> bool:
        score, said = hit.metadata.get("rerank_score"), hit.metadata["said"]
        if is_english and score is not None:
            if score >= least:
                return True
            if language_of(said) == "en" or (best >= 0 and not _may_be_portuguese(said)):
                return False
        return hit.metadata["kind"] in kinds or bool(words & telling_words(said))

    entries = [hit for hit in own if is_entry(hit.node_id)]
    best = max((h.metadata.get("rerank_score", _UNRELATED) for h in entries), default=_UNRELATED)
    least = max(best - _FAR_BELOW, _UNRELATED)
    return [hit for hit in own if not is_entry(hit.node_id) or may_be_meant(hit)]


def own_first(
    ranked: list[RetrievalHit], named: Sequence[RetrievalHit] = (), asked: str = ""
) -> list[RetrievalHit]:
    """For a question about the user: their passages, those of a week it names before the others;
    then those of a paper it names, or else the papers that rank above all of the user's. Not a
    note as a source, whose text is its opening again. "What did I decide" is answered by the
    decisions before the notes: the best of them come first (step 72b-3)."""
    weeks = weeks_of(asked)
    kinds = kinds_asked(asked)
    own = [hit for hit in ranked if is_own(hit.node_id) and not is_source_id(hit.node_id)]
    own.sort(key=lambda hit: not weeks & weeks_of(hit.title))  # keeps the order within each
    meant = [h for h in own if is_entry(h.node_id) and h.metadata.get("kind") in kinds]
    first = {hit.node_id for hit in meant[:ENTRIES_FIRST]}
    own.sort(key=lambda hit: hit.node_id not in first)
    places = OWN_PASSAGES + max(0, len(first) - _PLACES_OF_ENTRIES)
    papers = [hit for hit in named if not is_own(hit.node_id)] or [
        *takewhile(lambda hit: not is_own(hit.node_id), ranked)
    ]
    return [*own[:places], *papers[:PAPERS_BESIDE]]


# "the VLM survey", "the freight packing review": 1 to 5 words (no "the") before a document kind.
_DOCUMENT_REFERENCE = re.compile(
    r"\bthe\s+((?:(?!the\b)[a-z0-9][\w'’-]*\s+){1,5}?)"
    r"(surveys?|reviews?|papers?|benchmarks?|study|studies)\b",
    re.IGNORECASE,
)
_TITLE_FILLER = frozenset(
    {"a", "an", "and", "as", "by", "for", "in", "into", "of", "on", "the", "to", "using", "with"}
)
# Words that point at a paper without naming it ("the other paper", "the new review"): dropped
# from a reference, so one made only of them names nothing.
_NOT_A_NAME = frozenset(
    "above aforementioned again all another cited current earlier final first following former "
    "given its key landmark last later latter main more new next original other our present "
    "previous prior proposed recent related relevant same second seminal such that their these "
    "third this those whole one two three four five six seven eight nine ten".split()
)


def _content_words(text: str) -> list[str]:
    words = TITLE_WORD_PATTERN.findall(text.lower())
    # Fold a plural so "graph" matches "Graphs" and "RPC" matches "RPCs".
    return [
        w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in _TITLE_FILLER
    ]


def _names_word(word: str, title_words: list[str]) -> bool:
    """A title word, or the initials of 3 to 5 consecutive title words (VLM = Vision Language Models)."""
    if word in title_words:
        return True
    n = len(word)  # 3 letters at least: two-letter initials (RL, AI) fit too many titles
    return 3 <= n <= 5 and any(
        "".join(w[0] for w in title_words[i : i + n]) == word
        for i in range(len(title_words) - n + 1)
    )


# A quoted title, optionally after "the paper": 'In the paper "<title>": ...'.
_QUOTED_TITLE = re.compile(
    r"(?:\bthe\s+(?:paper|survey|review|benchmark|study)\s+)?[\"\u201c]([^\"\u201d]{3,300})[\"\u201d]",
    re.IGNORECASE,
)


# A PDF's title is its file name, which often starts or ends with the paper's arXiv number
# ("Video_Action_Differencing_2503.07860v1"): nobody quotes that part of a title.
_ARXIV_NUMBER = re.compile(r"^\d{4}\.\d{4,5}(?:v\d+)?[\s_-]+|[\s_-]+\d{4}\.\d{4,5}(?:v\d+)?$")


def _naming_words(match: re.Match[str]) -> list[str]:
    """What the description of a _DOCUMENT_REFERENCE says ("freight", "packing"), without the
    words that only point ("the other paper")."""
    return [
        w
        for w in _content_words(match.group(1))
        if len(w) > 1 and w not in _NOT_A_NAME and not w.isdigit()
    ]


def _is_other_version(description: str, title: str) -> bool:
    """Whether the description numbers a name and the title does not hold that number: "GPT-3" for
    a paper on GPT-2 (step 51). Not a year, nor a count ("the last 2 packing papers")."""
    title_words = set(TITLE_WORD_PATTERN.findall(title.lower()))
    return any(
        number.isdigit()
        and len(number) < 4
        and not name.isdigit()
        and name not in _NOT_A_NAME
        and title_words.isdisjoint({number, f"v{number}"})
        for name, number in pairwise(TITLE_WORD_PATTERN.findall(description.lower()))
    )


def _without(query: str, match: re.Match[str]) -> str:
    return " ".join((query[: match.start()] + query[match.end() :]).split())


def _descriptions(query: str) -> list[re.Match[str]]:
    return list(_DOCUMENT_REFERENCE.finditer(query))[:3]  # each scans every title


def _naming_description(query: str, reference: tuple[str, str]) -> str | None:
    """The description named_reference found its paper by; None for a quoted title."""
    return next(
        (
            " ".join(m.group().split())
            for m in _descriptions(query)
            if _without(query, m) == reference[1]
        ),
        None,
    )


def named_reference(
    query: str, titles: dict[str, str], initials: bool = True
) -> tuple[str, str] | None:
    """The paper a question names, and the question without the name: a quoted title whose words
    are exactly a stored title's, with or without the arXiv number of its file name (step 49), or
    a short description ("the VLM survey") that exactly one title matches (with several, those
    whose title also holds the kind word). Without initials, a description matches by whole words
    only ("the VLM survey" then names nothing)."""
    title_words = {source_id: _content_words(title) for source_id, title in titles.items()}
    quotes = [  # 3 at most: each scans every title
        (match, words)
        for match in list(_QUOTED_TITLE.finditer(query))[:3]
        if len(words := _content_words(match.group(1))) >= 2
    ]
    for match, words in quotes:
        exact = [s for s, tw in title_words.items() if tw == words]
        if len(exact) == 1:
            return exact[0], _without(query, match)
    for match, words in quotes:
        # Up to 3 words can be a quoted term ("cluster automata"), unless called a paper.
        if len(words) <= 3 and match.group(0)[0] in '"\u201c':
            continue
        exact = [s for s, t in titles.items() if _content_words(_ARXIV_NUMBER.sub("", t)) == words]
        if len(exact) == 1:
            return exact[0], _without(query, match)
    for match in _descriptions(query):
        kind = match.group(2)
        words = _naming_words(match)
        named = _names_word if initials else lambda word, title: word in title
        matches = [s for s, tw in title_words.items() if all(named(w, tw) for w in words)]
        if len(matches) > 1:
            kind_word = "study" if kind.lower().startswith("stud") else kind.lower().rstrip("s")
            matches = [s for s in matches if kind_word in title_words[s]]
        # Checked last, so a number only ever takes a match away: the one title left that holds
        # "GPT-4" may just use it.
        if (
            words
            and len(matches) == 1
            and not _is_other_version(match.group(1), titles[matches[0]])
        ):
            return matches[0], _without(query, match)
    return None


# Capitals that say where a paper is from or what it is about, not what it is called.
_NOT_A_PAPERS_NAME = frozenset(
    "pdf arxiv ieee acm mdpi deepmind openai bytedance icra iros rss corl ral tro neurips nips icml "
    "iclr cvpr iccv eccv acl emnlp naacl aaai ijcai kdd ai ml rl il nlp cv hri llm vlm vla mllm rag "
    "cot sota pddl usa uk eu".split()
)


# GPT-4, BERT, SayCan, T5: a capital right after a letter, or a digit after a capital. Not an author
# or an ordinary word: Geng, Pantoja-Benavides, D'Antoni, 2023, 1st, Bin.
_LOOKS_COINED = re.compile(r"[^\W\d_][A-Z]|[A-Z][\w-]*\d")


def _is_title_word(name: str, title_words: list[str]) -> bool:
    """Whether the name is one or a few title words however it is spaced (GPT2, GPT-2; LLMPack)."""
    joined = "".join(TITLE_WORD_PATTERN.findall(name.lower()))
    return any(
        "".join(title_words[i:j]) == joined
        for i in range(len(title_words))
        for j in range(i + 1, min(i + 4, len(title_words)) + 1)
    )


def missing_papers(
    query: str, titles: dict[str, str], is_introduced: Callable[[str], bool]
) -> list[str]:
    """The papers a question names ("the GPT-4 paper") that no stored title matches (step 55).
    Only coined names: an author or a paraphrase ("the Geng paper", "the bin picking paper") can be
    right although the title says neither. A title need not hold the paper's own name either, so a
    name that a stored paper introduces is left out."""
    if query.isupper():  # every word looks coined
        return []
    title_words = {source_id: _content_words(title) for source_id, title in titles.items()}
    missing: list[str] = []
    for match in _descriptions(query):
        names = [w for w in match.group(1).split() if w.lower() not in _NOT_A_NAME]
        if (
            not match.group(2).lower().startswith("paper")
            or not names
            or not all(_LOOKS_COINED.search(name) for name in names)
            or any(name.lower().replace("-", "") in _NOT_A_PAPERS_NAME for name in names)
        ):
            continue
        name, words = " ".join(names), _naming_words(match)
        in_a_title = any(
            (all(_names_word(word, held) for word in words) or _is_title_word(name, held))
            and not _is_other_version(name, titles[source_id])
            for source_id, held in title_words.items()
        )
        description = " ".join(match.group().split())
        if not in_a_title and description not in missing and not is_introduced(name):
            missing.append(description)
    return missing


# A coined name in camel case (AutoBag, JamPacker, RoboFlamingo): a lower-case letter followed by a
# capital. Not hyphenated words (Open-World, AI-powered), which start ordinary titles too.
_CAMEL_NAME = re.compile(r"(?<![\w-])[A-Za-z0-9]*[a-z][A-Z][A-Za-z0-9]*(?![\w-])")


# A word chunks of more papers than this use is a term (LiDAR: 180 of 2,492 papers, NeurIPS: 468),
# not one paper's name (SayPlan: 10, AutoBag: 4).
MAX_NAME_MENTIONS = 20


def short_named_sources(
    query: str, titles: dict[str, str], is_common: Callable[[str], bool] | None = None
) -> list[tuple[str, str]]:
    """Papers a question names by a camel-case short name equal (in any case) to the first word
    of exactly one title ("AutoBag: Learning to Open Plastic Bags"), each with the question
    without that name, in question order (step 38a). is_common rules out a word used as a term."""
    names = list(dict.fromkeys(_CAMEL_NAME.findall(query)))
    if not names:
        return []
    starts: dict[str, list[str]] = {}
    for source_id, title in titles.items():
        first = re.split(r"[\s_:,;.]+", _ARXIV_NUMBER.sub("", title.strip()), maxsplit=1)[0].lower()
        starts.setdefault(first, []).append(source_id)
    found: list[tuple[str, str]] = []
    for name in names:
        sources = starts.get(name.lower(), [])
        if (
            len(sources) == 1
            and sources[0] not in {s for s, _ in found}
            and not (is_common and is_common(name))
        ):
            rest = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", "", query)
            found.append((sources[0], " ".join(rest.split())))
    return found


def named_source(query: str, titles: dict[str, str]) -> str | None:
    """The paper a question names (see named_reference), without the rest of the question."""
    reference = named_reference(query, titles)
    return reference[0] if reference else None


# "What do other papers say about ...": the answer is not in the named paper alone. Not a bare
# "studies" (a review is about them), "any user studies" or "which works better". The last line
# is "besides the freight packing review, ..." once the name is taken out.
_SEVERAL_PAPERS = re.compile(
    r"\b(?:(?:other|another|any|every|both|which|what|these|those|all|across|between)\s+"
    r"(?:(?!(?:the|this|user|ablation|case|pilot|human|field)\b)[\w-]+\s+)?"
    r"(?:papers?|surveys?|studies|reviews?|articles?|publications?)"
    r"|(?:other|related)\s+(?:works?|research|authors)\b(?!\s+section)"
    r"|(?:my|our)\s+(?:library|documents|collection|notes|sources)"
    r"|(?:besides|apart\s+from|other\s+than)\s*(?:[,.?]|$))",
    re.IGNORECASE,
)
# "the contribution of this paper" points back at the named paper.
_POINTS_BACK = re.compile(r"\b(?:this|their|its|same)\b", re.IGNORECASE)
# A name as papers coin them: two capitals or more (SGVL, RoboFlamingo, MoMa-LLM).
_COINED_NAME = re.compile(r"(?<![\w-])(?=[\w-]*[A-Z][\w-]*[A-Z])[A-Za-z0-9][\w-]*")
# A title word, or two in a row, held by at most this many titles says which paper is meant.
_RARE_IN_TITLES = 2


def _single_words_and_pairs(text: str) -> set[tuple[str, ...]]:
    words = _content_words(text)
    return {(word,) for word in words if len(word) > 2} | set(zip(words, words[1:], strict=False))


def _named_by_a_common_word(query: str, rest: str) -> bool:
    """Whether the name taken out of query, which left rest, is one word that may name no paper."""
    return any(
        _without(query, match) == rest
        and match.group(2).lower().startswith(("benchmark", "stud", "review"))
        and len(_naming_words(match)) < 2
        for match in _descriptions(query)
    )


def named_for_sure(query: str, titles: dict[str, str]) -> list[str]:
    """The papers a question asks about by name, also when it compares them; none when the name may
    be an accident, or the question looks for others (step 75)."""
    named = []
    while len(named) < 3 and (reference := named_reference(query, titles, initials=False)):
        source_id, rest = reference
        if _named_by_a_common_word(query, rest):
            return []
        named.append(source_id)
        query = rest
    return [] if _SEVERAL_PAPERS.search(query) else named


def asks_only_about(
    query: str, reference: tuple[str, str], titles: dict[str, str], hits: list[RetrievalHit]
) -> bool:
    """Whether a question seems to be about the paper it names and no other (step 42), so that
    paper can take the slots of the others in hits. reference is what named_reference returned.
    When it says no, the slots stay as they were."""
    source_id, rest = reference
    # Initials can match a title by accident ("the OVMM benchmark"), and so can one common word
    # ("the user study", "the KITTI benchmark").
    if named_reference(query, titles, initials=False) != reference or _SEVERAL_PAPERS.search(rest):
        return False
    if _named_by_a_common_word(query, rest):
        return False
    other = named_reference(rest, titles)
    if other is not None:
        return other[0] == source_id
    if any(
        match.group(2).lower().startswith(("paper", "survey", "review"))
        and _naming_words(match)
        and not _POINTS_BACK.search(match.group(1))
        for match in _DOCUMENT_REFERENCE.finditer(rest)
    ):
        return False  # another paper, which no title or more than one matches
    # Another paper by words of its title: "autobag", "dense robotic packing".
    others = {_source_of(hit.node_id) for hit in hits} - {source_id}
    asked = _single_words_and_pairs(rest) - _single_words_and_pairs(titles.get(source_id, ""))
    shared = {
        words
        for paper in others
        for words in asked & _single_words_and_pairs(titles.get(paper, ""))
    }
    if not shared:
        return True
    held_by = Counter(
        words for title in titles.values() for words in shared & _single_words_and_pairs(title)
    )
    return all(count > _RARE_IN_TITLES for count in held_by.values())


# "In the paper X: ...", "Based on the X paper, ..." or "In the X paper's experiments, ..." with the
# name taken out: whatever else the question names is something in that paper (steps 50 and 53),
# unless it compares. Not "... in the X paper?": "can Y do the tasks in the X paper?" needs Y's too.
_OPENS_WITH_PAPER = re.compile(
    r"(?:in|based\s+on|according\s+to)\s*(?:['\u2019]s(?:\s+[\w-]+){1,4})?\s*[:,]", re.IGNORECASE
)
_COMPARES = re.compile(
    r"\b(?:compar\w+|differ\w*|than|versus|vs|unlike|same|against|better)\b", re.IGNORECASE
)


def names_another_paper(rest: str, own: list[RetrievalHit], others: list[RetrievalHit]) -> bool:
    """Whether a coined name in the question is in a passage of others and in none of own: a paper
    the question means although no title holds the name (RoboFlamingo, MoMa-LLM)."""
    names = {name.lower() for name in _COINED_NAME.findall(rest)}
    return any(
        any(term_in_text(name, hit.text) for hit in others)
        and not any(term_in_text(name, hit.text) for hit in own)
        for name in names
    )


# How many passages of a named paper are read to fill its slots: enough to get past a reference
# list, which matches a question's words better than the passage that answers it.
NAMED_PAPER_FETCH = 20
# How many of its passages the reranker reads, nearest first (step 76).
NAMED_PAPER_RANKED = 40


def _free_slot(hits: list[RetrievalHit], held: set[str]) -> int | None:
    """The last slot after the first whose paper is not in held (another named paper's); else
    the last one of a paper that holds several, so each named paper keeps at least one."""
    sources = [_source_of(hit.node_id) for hit in hits]
    free = (i for i in range(len(hits) - 1, 0, -1) if sources[i] not in held)
    shared = (i for i in range(len(hits) - 1, 0, -1) if sources.count(sources[i]) > 1)
    return next(free, next(shared, None))


def keep_named_source(
    hits: list[RetrievalHit],
    ranked: list[RetrievalHit],
    source_id: str | None,
    held: frozenset[str] = frozenset(),
) -> list[RetrievalHit]:
    """Give the last slot to the named paper's best-ranked hit when none of hits is from it.

    The named hit skips the reserve slot's rerank floor on purpose: the question asked for that
    paper, and its best chunk can score low (the survey in cross-004: -9.98).

    Since step 21 RetrieveFlow fills the slot with the paper's own passages first; this is the
    fallback when the search inside the paper finds nothing. Slots of the papers in held (named
    earlier in the question) are not taken (step 38a).
    """
    # One slot is the best hit (and the rerank gate's score): never trade it for the named paper.
    if source_id is None or len(hits) < 2 or any(_source_of(h.node_id) == source_id for h in hits):
        return hits
    named = next((hit for hit in ranked if _source_of(hit.node_id) == source_id), None)
    slot = _free_slot(hits, set(held))
    if named is None or slot is None:
        return hits
    return [*hits[:slot], named, *hits[slot + 1 :]]


class RetrievalHit(BaseModel):
    node_id: str
    score: float
    title: str
    # Short preview for display and reranking (the rerank-gate threshold was
    # calibrated on it); `text` is the full node text.
    excerpt: str
    text: str = ""
    # `text` with each number of a table's rows named, when the table's header is clear (steps 43
    # and 44). Beside the text, not in its place: `text` stays what the library stores.
    named_text: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def shown_text(self) -> str:
        """What a model reads for this hit; hits built without full text fall back."""
        return self.named_text or self.text or self.excerpt


def _named_paper_hit(node: Node) -> RetrievalHit:
    return RetrievalHit(
        node_id=node.id,
        score=0.0,  # _fill_named_slots sets its slot's fused score: the context filter reads it
        title=node.title,
        excerpt=(node.text or "")[:240],
        text=node.text or "",
        # GenerateFlow's context filter keeps these whatever the slot scored: the question asked
        # for this paper (a src: slot scores below a chunk's)
        metadata={**node.metadata, "named_paper": True},
    )


class NamedPaper(BaseModel):
    """A description in the question ("the VLM survey") and the title of the paper it was read as,
    for the reader to check: it can match a paper that was not meant (step 54)."""

    description: str
    title: str


class RetrievalBundle(BaseModel):
    query: str
    hits: list[RetrievalHit] = Field(default_factory=list)
    related_edges: list[Edge] = Field(default_factory=list)
    trace: QueryTrace | None = None
    # Set when the reranker was enabled but failed: hits are unranked and carry no rerank score.
    rerank_error: str | None = None
    # Best rerank score over the whole reranked pool. A named paper's passages can replace the
    # hit that held it (step 21), so the hits alone can understate what retrieval found.
    rerank_max: float | None = None
    # The question names one paper and no other (asks_only_about), and passages found inside that
    # paper are in the hits: there is something related, whatever the reranker says (step 48).
    about_named_paper: bool = False
    # Set when a description in the question named a paper and that paper is in the hits.
    named_paper: NamedPaper | None = None
    # Papers the question names that no stored title matches ("the GPT-4 paper", step 55).
    missing_papers: list[str] = Field(default_factory=list)

    def top_rerank_score(self) -> float | None:
        """What the rerank gate reads: the best score of the reranked pool and of the hits (a
        named paper's passage can come from outside the pool)."""
        scores = [
            hit.metadata["rerank_score"] for hit in self.hits if "rerank_score" in hit.metadata
        ]
        if self.rerank_max is not None:
            scores.append(self.rerank_max)
        return max(scores, default=None)


class RetrieveFlow:
    """Compose lexical and vector retrieval results into a single bundle."""

    # The reserve floor (docs/EVAL.md #9) per reranker input: about the median score of the
    # unrelated papers that took the reserved slot on single-paper golden questions with no
    # floor (excerpt -6.5, window -2.1; step 36). The window's related reserves scored -0.85, 0.43.
    RESERVE_FLOORS = {"excerpt": -6.0, "text": -6.0, "window": -2.0}

    def __init__(
        self,
        settings: Settings | None = None,
        graph_store: GraphStore | None = None,
        vector_store: VectorStore | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.graph_store = graph_store or GraphStore(self.settings.graph_db_path)
        self.vector_store = vector_store or VectorStore(
            self.settings.vector_dir, self.settings.default_collection
        )
        self._reranker: CrossEncoderReranker | None = (
            CrossEncoderReranker(
                self.settings.reranker_model,
                input_field=self.settings.reranker_input,
                stopwords=STOPWORDS,
            )
            if self.settings.enable_reranker
            else None
        )

    def retrieve(
        self,
        query: str,
        limit: int = 10,
        trace: QueryTrace | None = None,
        query_type: QueryType | None = None,
        within: Collection[str] | None = None,
        asked: str | None = None,
        scope: Scope | None = None,
        with_runs: bool = True,
        by_meaning: bool = False,
    ) -> RetrievalBundle:
        """The passages for a question; with `within`, only of these sources (step 64). The
        searches themselves are limited, so a chosen paper does not lose its place to others.

        `asked`, the question as the user put it: their own notes are then searched too, apart,
        because a few short notes do not get past the passages of many papers, and the keywords
        added to `query` are of papers (step 66b). `scope` leaves out the notes or the papers,
        `with_runs=False` only the experiments (step 68).

        `by_meaning` keeps the order of the searches: the reranker reads English only, and puts a
        note in another language last (step 66c)."""

        def fits(node_id: str) -> bool:
            if not with_runs and _source_of(node_id).startswith("src:experiment/"):
                return False
            return scope is None or is_own(node_id) == (scope == "notes")

        is_limited = scope is not None or not with_runs
        sources = self.graph_store.list_source_titles() if is_limited and within is None else {}
        looked_in = {source for source in sources if fits(source)} if sources else within
        # Passed on only when set, so a store without the option still answers.
        chosen = {} if looked_in is None else {"within": looked_in}
        hit_map: dict[str, RetrievalHit] = {}
        hit_stages: dict[str, str] = {}
        related_edges: list[Edge] = []
        query_tokens = self._tokenize(query)
        reranker = None if by_meaning else getattr(self, "_reranker", None)
        settings = getattr(self, "settings", None)
        fetch_limit = limit
        rerank_limit = limit
        if reranker is not None:
            fetch_limit = max(limit, getattr(settings, "retrieval_fetch_limit", limit))
            rerank_limit = min(limit, getattr(settings, "reranker_top_k", limit))

        if query_type is QueryType.proper_noun:
            lexical_base = 0.65
            vector_scale = 0.70
        elif query_type is QueryType.conceptual:
            lexical_base = 0.30
            vector_scale = 1.00
        else:
            lexical_base = LEXICAL_BASE_SCORE
            vector_scale = 1.00

        vector_started = perf_counter() if trace is not None else None
        vector_results = self.vector_store.query(query, limit=fetch_limit, **chosen)
        if trace is not None:
            self._append_stage(
                trace,
                name="vector_search",
                started_at=vector_started,
                hit_count=len(vector_results),
                query=query,
            )
            self._append_warning(trace, self.vector_store.backend_warning)

        graph_started = perf_counter() if trace is not None else None
        lexical_nodes = self.graph_store.search_nodes(query, limit=fetch_limit, **chosen)
        if trace is not None:
            self._append_stage(
                trace,
                name="graph_search",
                started_at=graph_started,
                hit_count=len(lexical_nodes),
                query=query,
            )

        merge_started = perf_counter() if trace is not None else None
        missing = 0
        for result in vector_results:
            if self._merge_vector_hit(hit_map, result, score_scale=vector_scale):
                hit_stages.setdefault(result.id, "vector")
            else:
                missing += 1
        if missing and trace is not None:
            # The vector store still holds passages the library removed (a vector delete that
            # failed): they rank nothing and are never returned.
            self._append_warning(
                trace, f"{missing} vector hits point at passages no longer in the library"
            )

        for node in lexical_nodes:
            lexical_score = self._lexical_score(
                query_tokens,
                node.title,
                node.text or "",
                base=lexical_base,
            )
            current = hit_map.get(node.id)
            score = current.score if current is not None else lexical_score
            hit_map[node.id] = RetrievalHit(
                node_id=node.id,
                score=max(score, lexical_score),
                title=node.title,
                excerpt=(node.text or "")[:240],
                text=node.text or "",
                metadata=node.metadata,
            )
            hit_stages.setdefault(node.id, "lexical")

        ordered_hits = sorted(hit_map.values(), key=lambda h: h.score, reverse=True)[:fetch_limit]
        if trace is not None:
            self._append_stage(
                trace,
                name="score_merge",
                started_at=merge_started,
                hit_count=len(ordered_hits),
                query=query,
            )

        expand_started = perf_counter() if trace is not None else None
        source_hits = self._expand_to_sources(ordered_hits)
        source_hits_new = [h for h in source_hits if h.node_id not in hit_map]
        if trace is not None:
            self._append_stage(
                trace,
                name="expand_sources",
                started_at=expand_started,
                hit_count=len(source_hits_new),
                query=query,
            )

        final_hits = ordered_hits + source_hits_new
        if getattr(settings, "retrieval_skip_duplicate_source", False):
            final_hits = self._as_passages(final_hits)
        for hit in source_hits_new:
            hit_stages[hit.node_id] = "expansion"

        own: list[RetrievalHit] = []
        own_come_first = False
        if asked is not None and scope != "papers":
            own_started = perf_counter()
            about_me = scope == "notes" or asks_about_me(asked)
            # Fewer when it is not about the user: each one ranked takes time from every question.
            most = fetch_limit if about_me else min(fetch_limit, OWN_POOL)
            own = self._own_hits(asked, most, within, about_me, fits)
            own_come_first = bool(own) and about_me and within is None
            hit_stages.update({hit.node_id: "own_notes" for hit in own})
            if trace is not None:
                self._append_stage(
                    trace, name="own_notes", started_at=own_started, hit_count=len(own), query=asked
                )
        rerank_started = perf_counter() if trace is not None else None
        reserve = getattr(settings, "retrieval_reserve_new_source", True)
        reserve_floor = getattr(settings, "retrieval_reserve_min_rerank_score", None)
        if reserve_floor is None:
            reranker_input = getattr(settings, "reranker_input", "excerpt")
            reserve_floor = self.RESERVE_FLOORS[reranker_input]

        list_titles = getattr(self.graph_store, "list_source_titles", None)
        # (paper, question without its name, only when missing), in question order
        named: list[tuple[str, str, bool]] = []
        titles: dict[str, str] = {}
        described: tuple[str, str] | None = None  # (paper, the description that named it)
        missing: list[str] = []
        # Not in the user's notes only: a paper named there is not one to bring in, or to miss.
        if (list_titles is not None and scope != "notes") and (
            _DOCUMENT_REFERENCE.search(query)
            or _QUOTED_TITLE.search(query)
            or _CAMEL_NAME.search(query)
        ):
            titles = {
                source_id: title
                for source_id, title in list_titles().items()
                if looked_in is None or source_id in looked_in
            }
            reference = named_reference(query, titles)
            named = [(*reference, False)] if reference else []
            if reference and (description := _naming_description(query, reference)):
                described = (reference[0], description)
            is_introduced = getattr(self.graph_store, "is_introduced", None)
            if titles and is_introduced is not None:
                missing = missing_papers(query, titles, lambda name: is_introduced(name, **chosen))
            # A short name only brings a missing paper in: when the paper already has slots, its
            # ranked passages beat a search inside it (autobag-001: keywords 0.67 -> 0.17).
            count = getattr(self.graph_store, "count_sources_mentioning", None)
            is_common = (
                (lambda name: count(name, MAX_NAME_MENTIONS + 1) > MAX_NAME_MENTIONS)
                if count is not None
                else None
            )
            named += [
                (source_id, rest, True)
                for source_id, rest in short_named_sources(query, titles, is_common)
                if source_id not in {n[0] for n in named}
            ]

        rerank_error: str | None = None  # read by truncate: set if the pool rerank fails
        rerank_max: float | None = None
        about: str | None = None  # set by truncate: the one paper the question is about

        def truncate(hits: list[RetrievalHit], n: int) -> list[RetrievalHit]:
            nonlocal about
            hits = demote_back_matter(hits, query)
            top = (
                reserve_new_source(hits, n, reserve_floor, not asks_for_references(query))
                if reserve
                else hits[:n]
            )
            # After a failed pool rerank no hit carries a score, so the gate cannot fire; scoring
            # the placed passages alone would hand it one.
            scorer = reranker if rerank_error is None else None
            # Named papers already in the top, and those placed, keep their slots.
            present = {_source_of(h.node_id) for h in top}
            held = frozenset(n[0] for n in named if n[0] in present)
            for source_id, rest, only_missing in named:
                if only_missing and source_id in present:
                    continue
                # A short name may still be a term: its passage is not scored, so the gate
                # never reads it (step 21's reference is).
                fill_scorer = None if only_missing else scorer
                alone = (
                    not only_missing
                    and len(named) == 1
                    and asks_only_about(query, (source_id, rest), titles, top)
                )
                if alone:
                    about = source_id
                names = name_terms(query, STOPWORDS)
                others = {
                    name
                    for other, without, _ in named
                    if other != source_id
                    for name in set(names) - set(name_terms(without, STOPWORDS))
                }
                top = self._fill_named_slots(
                    top,
                    source_id,
                    rest,
                    query,
                    fill_scorer,
                    hit_stages,
                    held - {source_id},
                    alone,
                    others,
                )
                top = keep_named_source(top, hits, source_id, held)
                held |= {source_id}
            return top

        if reranker is not None:
            try:
                # Rerank the whole pool so the reserved slot can come from below the cut.
                ranked = reranker.rerank(query, final_hits, top_k=None)
                own = (
                    related_entries(asked, reranker.rerank(asked, own, top_k=None)) if own else own
                )
                rerank_max = max(
                    (
                        h.metadata["rerank_score"]
                        for h in (*ranked, *own)
                        if "rerank_score" in h.metadata
                    ),
                    default=None,
                )
            except Exception as exc:
                ranked = final_hits
                rerank_error = f"{type(exc).__name__}: {exc}"
                if trace is not None:
                    self._append_warning(
                        trace,
                        f"cross-encoder reranker unavailable: {type(exc).__name__}: {exc}",
                    )
            ranked = merged(own, ranked) if own else ranked
            final_hits = truncate(ranked, rerank_limit)
            if trace is not None:
                self._append_stage(
                    trace,
                    name="cross_encoder_rerank",
                    started_at=rerank_started,
                    hit_count=len(final_hits),
                    query=query,
                )
        else:
            ranked = merged(own, final_hits) if own else final_hits
            final_hits = truncate(ranked, limit)
        if own_come_first and own:  # not when all were about something else
            ids = {source_id for source_id, *_ in named}
            placed = [hit for hit in final_hits if _source_of(hit.node_id) in ids]
            final_hits = own_first(ranked, placed, asked)

        if within is not None:
            # "How do they differ?" needs a passage of each, unless the question names the one it is
            # about (6f). On top, so no other one is lost.
            if about is None and 1 < len(within) <= limit:
                for source_id in sorted(set(within) - {_source_of(h.node_id) for h in final_hits}):
                    near = demote_back_matter(self._nearest_of(source_id, query, 5), query)
                    for hit in near[:1] or self._first_of(source_id):
                        hit_stages[hit.node_id] = "chosen_source"
                        final_hits.append(hit)
            # The promise, whatever a step above comes to do.
            final_hits = [hit for hit in final_hits if _source_of(hit.node_id) in within]
        if is_limited:
            final_hits = [hit for hit in final_hits if fits(hit.node_id)]
        final_hits = [self._where_now(hit) for hit in final_hits]

        for hit in final_hits:
            hit.named_text = with_column_names(hit.text, self._passages_before(hit.node_id))

        seen_edge_keys: set[tuple[str, str, str]] = set()
        for hit in final_hits:
            for edge in self.graph_store.list_edges(hit.node_id):
                edge_key = (edge.source, edge.target, edge.kind.value)
                if edge_key not in seen_edge_keys:
                    seen_edge_keys.add(edge_key)
                    related_edges.append(edge)

        if trace is not None:
            trace.provenance = [
                HitProvenance(
                    node_id=hit.node_id,
                    score=hit.score,
                    stage=hit_stages.get(hit.node_id, "expansion"),
                    rank=rank,
                )
                for rank, hit in enumerate(final_hits, start=1)
            ]
            trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)

        return RetrievalBundle(
            query=query,
            hits=final_hits,
            related_edges=related_edges,
            trace=trace,
            rerank_error=rerank_error,
            rerank_max=rerank_max,
            # Only placed passages: GenerateFlow keeps those in the context whatever they score.
            about_named_paper=any(
                hit.metadata.get("named_paper") and _source_of(hit.node_id) == about
                for hit in final_hits
            ),
            named_paper=NamedPaper(description=described[1], title=titles[described[0]])
            if described and any(_source_of(hit.node_id) == described[0] for hit in final_hits)
            else None,
            missing_papers=missing,
        )

    def _nearest_of(self, source_id: str, search: str, limit: int) -> list[RetrievalHit]:
        """One source's own passages, nearest first."""
        results = self.vector_store.query(search, limit=limit, within=[source_id])
        nodes = [self.graph_store.get_node(result.id) for result in results]
        return [_named_paper_hit(node) for node in nodes if node is not None]

    def _own_hits(
        self,
        asked: str,
        limit: int,
        within: Collection[str] | None,
        about_me: bool,
        fits: Callable[[str], bool] = is_own,
    ) -> list[RetrievalHit]:
        """The passages of the user's own notes nearest to the question, by meaning and by word,
        and what they kept about papers."""
        list_titles = getattr(self.graph_store, "list_source_titles", None)
        if list_titles is None:
            return []
        # Notes chosen by name are in the search of the chosen sources already.
        notes = {s for s in list_titles() if is_own(s) and fits(s)} if within is None else set()
        scores: dict[str, float] = {}
        nodes: dict[str, Node] = {}
        if notes:
            nodes = {n.id: n for n in self.graph_store.search_nodes(asked, limit, within=notes)}
            for result in self.vector_store.query(asked, limit=limit, within=notes):
                scores[result.id] = result.score
                if result.id not in nodes and (node := self.graph_store.get_node(result.id)):
                    nodes[node.id] = node
        kept = kept_passages(*self.graph_store.kept_about_papers(within), with_plain=about_me)
        near = nearest_by_words(kept, asked, STOPWORDS)
        if within is None:  # chosen sources are a promise about where an answer is from
            asks_questions = about_me and "question" in kinds_asked(asked)
            entries = [
                passage
                for passage in entry_passages(self.entries(), with_open=asks_questions)
                if not is_asked_again(passage, asked)
            ]
            kinds = kinds_asked(asked)
            entries.sort(key=lambda passage: passage["kind"] not in kinds)  # of equal ones, these
            most = _MOST_OF_MANY if len(entries) > _MANY_ENTRIES else _MOST_ENTRIES
            near = [*nearest_by_words(entries, asked, STOPWORDS, most), *near]
        words = self._tokenize(asked)
        return [
            RetrievalHit(
                node_id=node.id,
                score=max(
                    scores.get(node.id, 0.0),
                    self._lexical_score(words, node.title, node.text or ""),
                ),
                title=node.title,
                excerpt=(node.text or "")[:240],
                text=node.text or "",
                metadata=node.metadata,
            )
            for node in nodes.values()
        ] + [
            RetrievalHit(
                node_id=passage["id"],
                score=self._lexical_score(words, passage["title"], passage["text"]),
                title=passage["title"],
                excerpt=passage["text"][:240],
                text=passage["text"],
                metadata={k: v for k, v in passage.items() if k not in ("id", "title", "text")},
            )
            for passage in near
        ]

    def entries(self) -> list[dict[str, Any]]:
        """The questions, ideas and decisions in the user's Notebook."""
        connect = getattr(self.graph_store, "connect", None)
        return NotebookStore(connect).entries() if connect is not None else []

    def _where_now(self, hit: RetrievalHit) -> RetrievalHit:
        """A highlight with the page its words are on now: the PDF may have been replaced since
        it was made."""
        if "words" not in hit.metadata:
            return hit
        row = self.graph_store.highlight(hit.node_id.rsplit("#highlight-", 1)[1])
        paper = self.graph_store.get_node(paper_of(hit.node_id))
        if row is None or paper is None:  # removed while the question ran
            return hit
        path = paper.metadata.get("latest_path") or paper.metadata.get("path")
        try:
            words = paper_words(Path(path)) if path else None
        except (UnreadablePDFError, OSError):
            words = None
        if words is None:  # without the PDF nobody can say
            return hit
        now = place_now(row, words)
        pages = {"page_start": now.first_page, "page_end": now.last_page} if now else {}
        rest = {k: v for k, v in hit.metadata.items() if k not in ("page_start", "page_end")}
        under = highlighted(row["kind_name"], now.first_page if now else None)
        return hit.model_copy(update={"metadata": {**rest, "under": under, **pages}})

    def _first_of(self, source_id: str) -> list[RetrievalHit]:
        """Its opening passage, for a source the search by meaning does not see (written while
        Chroma was out)."""
        node = self.graph_store.get_node(f"chk:{source_id.removeprefix('src:')}:0000")
        return [_named_paper_hit(node)] if node is not None else []

    def _fill_named_slots(
        self,
        top: list[RetrievalHit],
        source_id: str,
        rest: str,
        query: str,
        reranker: CrossEncoderReranker | None,
        hit_stages: dict[str, str],
        held: frozenset[str] = frozenset(),
        alone: bool = False,
        other_papers: Collection[str] = (),
    ) -> list[RetrievalHit]:
        """The named paper's slots in top (the positions its hits hold, else the last one no paper
        in held holds) get its own chunks, nearest to the rest of the question: the title in the
        question pulls the paper's opening first, while the passage that answers rarely holds
        the title (step 21). When the question is about it alone, it gets every slot and other
        papers' hits are left out, or their facts end up in the answer (steps 42 and 50). With four
        slots or more, two go to its best passages by the reranker (_with_best_ranked). The last
        of several slots goes to the best passage by the names in the question (_with_names_last,
        step 45)."""
        if len(top) < 2:  # one slot is the best hit and the gate's score: leave it
            return top
        search = rest if re.search(r"\w", rest) else query  # the question was only the name
        nearest = self._nearest_of(source_id, search, max(NAMED_PAPER_RANKED, 2 * len(top)))
        found = demote_back_matter(nearest, query)[: max(NAMED_PAPER_FETCH, 2 * len(top))]
        slots = [i for i, hit in enumerate(top) if _source_of(hit.node_id) == source_id]
        others = [hit for hit in top if _source_of(hit.node_id) != source_id]
        alone = alone and (
            (_OPENS_WITH_PAPER.match(rest) and not _COMPARES.search(rest))
            or not names_another_paper(rest, found[: len(top)], others)
        )
        if alone:
            if not asks_for_references(query):
                # A reference list only takes the slots the paper already held.
                body = [hit for hit in found if hit.metadata.get("section") not in _BACK_MATTER]
                found = found[: max(len(slots), len(body), 1)]
            slots = list(range(len(top)))
        elif not slots:
            free = _free_slot(top, set(held))
            if free is None:
                return top
            slots = [free]
        found = self._with_best_ranked(found, nearest, len(slots), search, reranker)
        found = self._with_names_last(found, len(slots), search, source_id, other_papers)
        for hit in found:
            hit_stages[hit.node_id] = "named_paper"
        if not found:
            return top
        # Slots the search could not fill keep the paper's own hits, skipping any placed again.
        placed_ids = {hit.node_id for hit in found}
        leftovers = [
            top[i]
            for i in slots
            if top[i].node_id not in placed_ids
            and not (alone and _source_of(top[i].node_id) != source_id)
        ]
        fill = [*found, *leftovers]
        placed = {
            slot: (
                hit.model_copy(update={"score": top[slot].score})
                if hit.node_id in placed_ids
                else hit
            )
            for slot, hit in zip(slots, fill, strict=False)
        }
        if reranker is not None:
            try:
                new_hits = [hit for hit in placed.values() if hit.node_id in placed_ids]
                scored = {h.node_id: h for h in reranker.rerank(query, new_hits)}
                placed = {slot: scored.get(hit.node_id, hit) for slot, hit in placed.items()}
            except Exception:  # the pool's rerank already reported a failing reranker
                pass
        if alone:
            return list(placed.values())
        return [placed.get(i, hit) for i, hit in enumerate(top)]

    def _with_best_ranked(
        self,
        found: list[RetrievalHit],
        nearest: list[RetrievalHit],
        n: int,
        search: str,
        reranker: CrossEncoderReranker | None,
    ) -> list[RetrievalHit]:
        """found, with the paper's two best passages by the reranker before the last of n slots.

        Step 76: by meaning alone the passage that answers is often not among the five, and the
        reranker never saw it. It reads the question without the paper's name (search): with the
        name it picks the opening pages. Not with fewer slots, which was not measured."""
        if reranker is None or n < 4:
            return found
        skip = () if asks_for_references(search) else _BACK_MATTER
        body = {hit.node_id: hit for hit in nearest if hit.metadata.get("section") not in skip}
        head = found[: n - 3]
        held = {hit.node_id for hit in head}
        try:
            ranked = [hit.node_id for hit in reranker.rerank(search, list(body.values()))]
        except Exception:  # the pool's rerank already reported a failing reranker
            return found
        # As they were: a score for the question without the name is not one refusals go by.
        best = [body[node_id] for node_id in ranked if node_id not in held][:2]
        held |= {hit.node_id for hit in best}
        return [*head, *best, *(hit for hit in found if hit.node_id not in held)]

    def _with_names_last(
        self,
        found: list[RetrievalHit],
        n: int,
        search: str,
        source_id: str,
        other_papers: Collection[str] = (),
    ) -> list[RetrievalHit]:
        """The first n of found, the last of them traded for the paper's best passage by the names
        in the question ("the PSNR of ModelA") that is not among those before it.

        Step 45: rows of a table are mostly numbers, which the vector search ranks low. Names
        only: everyday words ("how much did they improve") find prose and push tables out.
        When the only names are other papers the question asks about (other_papers), this paper's
        passage about them does not answer; beside another name they may be a table's row."""
        names = name_terms(search, STOPWORDS)
        if n < 2 or not set(names) - set(other_papers):
            return found[:n]
        head = found[: n - 1]
        held = {hit.node_id for hit in head}
        skip = () if asks_for_references(search) else _BACK_MATTER
        for node in self.graph_store.search_nodes(
            " ".join(names), limit=NAMED_PAPER_FETCH, within=[source_id]
        ):
            if node.id not in held and node.metadata.get("section") not in skip:
                return [*head, _named_paper_hit(node)]
        return found[:n]

    def _merge_vector_hit(
        self,
        hit_map: dict[str, RetrievalHit],
        result: VectorQueryResult,
        score_scale: float = 1.0,
    ) -> bool:
        """Add a vector hit, read from the graph; False when the graph has no such passage.

        The graph is the library: the vector store only ranks. Its copy of the text can be older
        (an update whose vector write failed) or of a passage already removed."""
        node = self.graph_store.get_node(result.id)
        if node is None:
            return False
        score = result.score * score_scale

        current = hit_map.get(result.id)
        if current is None or score > current.score:
            hit_map[result.id] = RetrievalHit(
                node_id=result.id,
                score=score,
                title=node.title,
                excerpt=(node.text or "")[:240],
                text=node.text or "",
                metadata=node.metadata,
            )
        return True

    def _passages_before(self, node_id: str) -> Iterator[str]:
        """The texts of the passages before this one in its source, nearest first."""
        if not is_chunk_id(node_id):
            return
        source, number = node_id[4:].rsplit(":", 1)
        for index in range(int(number) - 1, -1, -1):
            node = self.graph_store.get_node(make_chunk_id(f"src:{source}", index))
            if node is None:
                return
            yield node.text or ""

    def _repeats_first_chunk(self, hit: RetrievalHit) -> bool:
        """A src: node whose text is its first chunk's text adds nothing a chunk cannot."""
        if not hit.node_id.startswith("src:") or not hit.text:
            return False
        try:
            first = self.graph_store.get_node(make_chunk_id(hit.node_id, 0))
        except ValueError:  # not a standard source ID: nothing to compare with
            return False
        return first is not None and first.text == hit.text

    def _as_passages(self, hits: list[RetrievalHit]) -> list[RetrievalHit]:
        """Without sources that only repeat their first passage. A note's text can go over several
        weeks and does not say which: its best passage takes the place it was found at."""
        found: dict[str, RetrievalHit] = {}
        for hit in hits:
            if self._repeats_first_chunk(hit):
                continue
            if hit.node_id.startswith("src:note/"):
                of_note = f"chk:{hit.node_id.removeprefix('src:')}:"
                passages = [h for h in hits if h.node_id.startswith(of_note)]
                if passages:
                    best = max(passages, key=lambda passage: passage.score)
                    hit = best.model_copy(update={"score": max(hit.score, best.score)})
                elif first := self.graph_store.get_node(f"{of_note}0000"):
                    hit = _named_paper_hit(first).model_copy(
                        update={"score": hit.score, "metadata": dict(first.metadata)}
                    )
            found.setdefault(hit.node_id, hit)
        return list(found.values())

    def _expand_to_sources(self, hits: list[RetrievalHit]) -> list[RetrievalHit]:
        """Follow chunk → source edges to surface parent paper nodes."""
        expanded: dict[str, RetrievalHit] = {}

        for hit in hits:
            if hit.node_id.startswith("src:"):
                if hit.node_id not in expanded:
                    expanded[hit.node_id] = hit
                continue

            edges = self.graph_store.list_edges(hit.node_id)
            for edge in edges:
                if edge.target == hit.node_id and edge.kind == EdgeKind.contains:
                    parent = self.graph_store.get_node(edge.source)
                    if parent and edge.source not in expanded:
                        expanded[edge.source] = RetrievalHit(
                            node_id=parent.id,
                            score=hit.score * 0.95,
                            title=parent.title,
                            excerpt=(parent.text or "")[:240],
                            text=parent.text or "",
                            metadata={**parent.metadata, "expanded_from": hit.node_id},
                        )
        return list(expanded.values())

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        return set(query_terms(text, STOPWORDS))

    def _lexical_score(
        self,
        query_tokens: set[str],
        title: str,
        text: str,
        base: float = LEXICAL_BASE_SCORE,
    ) -> float:
        if not query_tokens:
            return 0.5

        title_overlap, text_overlap = lexical_overlaps(query_tokens, title, text)

        if title_overlap == 0 and text_overlap == 0:
            return 0.0

        return min(
            0.95,
            base + (LEXICAL_TITLE_WEIGHT * title_overlap) + (LEXICAL_TEXT_WEIGHT * text_overlap),
        )

    @staticmethod
    def _append_stage(
        trace: QueryTrace,
        name: str,
        started_at: float | None,
        hit_count: int,
        query: str,
    ) -> None:
        if started_at is None:
            return
        notes = ""
        if query != trace.query:
            notes = f"query_variant={query}"
        trace.stages.append(
            StageTrace(
                name=name,
                duration_ms=(perf_counter() - started_at) * 1000.0,
                hit_count=hit_count,
                notes=notes,
            )
        )

    @staticmethod
    def _append_warning(trace: QueryTrace, warning: str | None) -> None:
        if warning and warning not in trace.warnings:
            trace.warnings.append(warning)
