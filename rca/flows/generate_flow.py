"""Generation flow — grounded answers with citation enforcement."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Collection, Sequence
from enum import StrEnum
from time import perf_counter
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, computed_field

from rca.config.settings import Settings, get_settings
from rca.contracts.ids import canonical_citation_markers
from rca.contracts.trace import QueryTrace, StageTrace
from rca.extractors.pdf_pages import parts_holding
from rca.flows.citation_check import (
    better_passage,
    holds_its_numbers,
    is_in_another_language,
    statement_before,
)
from rca.flows.facts_check import (
    FACTS_SCHEMA,
    FactsStatus,
    facts_messages,
    is_hedged,
    opens_with_gap,
    parse_facts,
)
from rca.flows.follow_up import (
    FOLLOW_UP_SCHEMA,
    conversation_turns,
    follow_up_messages,
    invents,
    keeps_meaning,
    may_lean_on_conversation,
    parse_follow_up,
    with_last_questions,
)
from rca.flows.retrieve_flow import (
    NamedPaper,
    RetrievalBundle,
    RetrievalHit,
    RetrieveFlow,
)
from rca.flows.runs_flow import (
    ask_filter,
    asks_for_runs_of_a_paper,
    is_answered,
    may_be_about_runs,
    write_answer,
)
from rca.llm.client import (
    ChatMessage,
    ChatResponse,
    EchoLLMClient,
    LLMClient,
    stopped_at_length,
)
from rca.llm.factory import get_llm_client
from rca.retrieval.entries import (
    HOLDS,
    asked_list,
    asks_how_it_stands,
    entry_passages,
    how_they_stand,
    is_entry,
    told_of,
    what_was_not_read,
    write_list,
)
from rca.retrieval.own_notes import (
    Scope,
    asks_about_me,
    asks_for_papers,
    is_own,
    paper_of,
    source_of,
    weeks_of,
    written_in,
)
from rca.retrieval.query_classifier import QueryType, classify_query
from rca.retrieval.runs import RunQuery, Runs, runs_of
from rca.retrieval.table_rows import with_column_names

logger = logging.getLogger(__name__)


def text_sha256(text: str) -> str:
    """The fingerprint a cited passage is compared by later (POST /passages/check)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class CitedPassage(BaseModel):
    """A passage the reply cited, as the library stored it (the model may have read its table rows
    with column names, RetrievalHit.named_text). Kept with the answer: passage ids are
    positions, reused when a file is read again, so the id alone can later name other text."""

    node_id: str
    text: str
    text_sha256: str
    # Of the user's own passages (step 66b): the week or topic it is under, and their note on the
    # words of a highlight, which are `text`.
    under: str | None = None
    note: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    revision_id: str | None = None


class Citation(BaseModel):
    source_id: str
    title: str
    excerpt: str
    passages: list[CitedPassage] = Field(default_factory=list)


class SelectedText(BaseModel):
    """Words a reader selected in a paper and asks about (step 66a)."""

    # About a column of a page: more would take the place of the passages in the prompt.
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    page: int = Field(ge=1)
    # The same words with some before and after them: a few words alone can stand in many places.
    around: str = Field(default="", max_length=8000)


class AnswerOutcome(StrEnum):
    """What kind of reply this is. Exactly one holds; failure_labels say why."""

    answered = "answered"  # cites retrieved context and the citation check passed
    # as answered, but the reply itself says part of what was asked is not in the papers (a
    # hedged reply the facts check kept as partial, or one that opens with the gap); says what
    # the reply says, not that it is incomplete
    partial = "partial"
    unverified = "unverified"  # shown to the user, but no citation that checks out
    not_found = "not_found"  # RCA declined: no usable evidence for the question
    conversational = "conversational"  # a question about the chat itself; retrieval skipped


class GeneratedAnswer(BaseModel):
    query: str
    answer: str
    outcome: AnswerOutcome
    citations: list[Citation] = Field(default_factory=list)
    failure_labels: list[str] = Field(default_factory=list)
    trace: QueryTrace | None = None
    # The model's reply was stopped by the token limit, so the shown text may be incomplete; the
    # outcome still says how what it does say is supported.
    cut_off: bool = False
    # How a description in the question was read (RetrievalBundle.named_paper).
    named_paper: NamedPaper | None = None
    missing_papers: list[str] = Field(default_factory=list)  # RetrievalBundle.missing_papers
    # What was asked of the user's runs, when code answered from them (step 68).
    runs_query: RunQuery | None = None

    # Derived from outcome so the two flags can never contradict it or each other.
    @computed_field
    @property
    def grounded(self) -> bool:
        return self.outcome in (AnswerOutcome.answered, AnswerOutcome.partial)

    @computed_field
    @property
    def abstained(self) -> bool:
        return self.outcome is AnswerOutcome.not_found


class GroundingCheck(BaseModel):
    valid: bool = False
    failure_labels: list[str] = Field(default_factory=list)


class AbstentionDecision(BaseModel):
    abstain: bool = False
    answer: str | None = None
    failure_labels: list[str] = Field(default_factory=list)


def rerank_gate_threshold(reranker_input: str) -> float:
    """The rerank score at or below which RCA declines before writing an answer."""
    return GenerateFlow._RERANK_ABSTENTION_THRESHOLDS[reranker_input]


class GenerateFlow:
    """Generate grounded answers from retrieved context."""

    SYSTEM_PROMPT = """You are a research assistant with access to a personal knowledge base.
Your job is to answer questions using ONLY the context provided below.
Rules:
- If the context contains enough information to answer, every factual claim MUST be followed immediately by [[n]] where n is the number shown in square brackets at the start of the relevant context block
- Cite each block by its own number, e.g. [[1]] or [[3]]; for two blocks write [[1]][[3]]
- If the context does not contain enough information, say so clearly and do not include any [[...]] citations
- Never invent facts, authors, or results not present in the context
- Use clean markdown formatting with readable structure.
- Default style: concise prose paragraph(s), not a list.
- Use bullet points only when:
    1) the user explicitly asks for points/list/steps, or
    2) the answer naturally contains multiple distinct items that are clearer as a list.
- If the user asks for more detail, expand with specific evidence from context and keep structure readable.
- Use blank lines between sections when formatting longer answers.
- Keep tone precise and informative — this is a research tool, not a chatbot
- If no retrieved chunks directly support your answer with specific facts, you must abstain
- Do not generate answers that only restate the question without adding factual content from the sources"""
    # Repeated after the question: small models (qwen3.5:4b) follow the system-prompt
    # citation rule far better when it is the last thing they read (docs/EVAL.md).
    CITATION_REMINDER = (
        "Answer using only the context above. End every sentence that states a fact "
        "with the [[n]] of the block it came from. If the context does not "
        "answer the question, say so and use no [[...]]."
    )
    # Only when a passage of the user's own is among them (step 66b).
    OWN_NOTES = (
        'The user wrote the blocks marked "The user\'s own note". In them and in the question, '
        '"I", "my" and "we" are the user: write "you noted" or "you did" for what they give, and '
        "name the paper for what a paper gives: words the user highlighted in it are the paper's. "
        "The headings after the title say when a note was written; where two of them differ, the "
        "later one holds.\n"
    )
    # Step 72b-3: only when one of them is among the blocks.
    OWN_ENTRIES = (
        'Blocks marked "The user\'s own decision", "idea" or "question" are from their Notebook, '
        "each with how it stands. Begin with that when it does not hold (any more): something "
        "taken back is not what the user does now, so never answer it with yes. For what the user "
        "decided, a decision that holds comes before a note. Tell only of the blocks that are "
        "about what is asked.\n"
    )
    # Step 34: one more line after the reminder (the last thing the model reads) for a short or a
    # thorough answer; "balanced" adds nothing, so it is the prompt as it was. Detailed has a word
    # bound: without it 17 of 57 dev answers (median 330 words) hit the 512-token limit.
    ANSWER_LENGTHS = ("concise", "balanced", "detailed")
    LENGTH_INSTRUCTIONS = {
        "concise": "Keep the answer short: at most three sentences, with the direct answer first.",
        "detailed": (
            "Give a thorough answer: include every relevant detail the context gives (names, "
            "numbers, conditions, comparisons), in several paragraphs or a list when that is "
            "clearer, using at most about 250 words."
        ),
    }
    # No "[" inside (here and in the loose pattern): an unclosed "[[src:" ends at the next marker,
    # so it cannot swallow that marker's citation, and each scan stops there (linear time).
    _CITATION_PATTERN = re.compile(r"\[\[((?:src|chk):[^[\]]+)\]\]")
    # The model cites a context block by its number (step 25): copying full ids was a third of
    # what it wrote. Single brackets are left alone: paper text is full of "[12]" references.
    # The lookbehind starts a match only at the first space of a run, so a long run is scanned once.
    _NUMBERED_CITATION = re.compile(r"(?<!\s)(\s*)\[\[\s*(\d+(?:\s*,\s*\d+)*)\s*\]\]")
    # A reply cut off by the length limit inside a marker ("... It [[1").
    _UNFINISHED_NUMBERED = re.compile(r"(?<!\s)\s*\[\[[\d\s,]*\]?\s*$")
    # A number with no block stands in as an id that matches nothing, so the grounding check
    # refuses a reply citing only such numbers, as it refuses a made-up id.
    _NO_BLOCK = "chk:no-such-block/"
    _SPACED_CITATION = re.compile(r"(?<![ \t])[ \t]*\[\[(?:src|chk):[^[\]]+\]\]")
    # Markers that follow one another support the same statement.
    _CITATION_RUN = re.compile(
        r"(?<!\s)\s*\[\[(?:src|chk):[^[\]]+\]\]"
        r"(?:[ \t]{0,3}(?:[,;&]|,?[ \t]{0,3}(?:and|or)\b)?[ \t]{0,3}\[\[(?:src|chk):[^[\]]+\]\])*"
    )
    _ABSTENTION_SCORE_THRESHOLD = 0.50
    # A floor for "retrieval found nothing related" on cross-encoder/ms-marco-MiniLM-L-6-v2
    # logits, not an unanswerable detector: the facts check refuses those end to end, and the
    # old -3.618 (calibrated on retrieval alone, before the facts check) cost answerable dev
    # questions at 25 and 2,500 papers. -7.0 sits 0.78 below the lowest correctly answered dev
    # question (step 19, docs/EVAL.md). Recalibrate if the reranker model changes.
    # Per input (step 36): a window chosen for the question scores higher than a chunk's opening;
    # -3.47 sits 0.78 below the lowest correctly answered dev question read that way (480
    # characters). "text" was never calibrated and keeps the excerpt's floor.
    _RERANK_ABSTENTION_THRESHOLDS = {"excerpt": -7.0, "text": -7.0, "window": -3.47}
    # Short notes score lower than papers: the right one down to -4.4 (step 66b).
    _OWN_NOTES_FLOOR = -7.0
    NO_EVIDENCE_ANSWER = "I couldn't find evidence for this in your knowledge base."
    UNSUPPORTED_ANSWER = (
        "The passages I found don't support an answer, so I'm not showing the one I drafted. "
        "Try asking more specifically."
    )
    _CONTENT_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+_.-]*")
    _LOOSE_CITATION_PATTERN = re.compile(r"(?<!\[)\[((?:src|chk):[^[\]\s]+)\](?!\])")
    _REWRITE_PROMPT_TEMPLATE = (
        "Return 1 to 3 short additional search keywords or phrases that would improve retrieval "
        "for this research question. Keep exact method names or acronyms only if helpful. "
        "Do not invent terms. Do not concatenate words. Output only keywords, separated by spaces.\n\n"
        "Question: {question}\n\nKeywords:"
    )

    def __init__(
        self,
        settings: Settings | None = None,
        retrieve_flow: RetrieveFlow | None = None,
        llm_client: LLMClient | None = None,
        rewrite_llm: LLMClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.retrieve_flow = retrieve_flow or RetrieveFlow(settings=self.settings)

        if llm_client is not None:
            self.llm = llm_client
        elif self.settings.generation_model:
            self.llm = get_llm_client(self.settings)
        else:
            self.llm = EchoLLMClient()

        # Optional dedicated model/client for query rewriting.
        # If omitted, rewriting uses the same client as generation.
        self.rewrite_llm = rewrite_llm or self.llm

    def generate_answer(
        self,
        query: str,
        limit: int = 5,
        trace: QueryTrace | None = None,
        conversation_messages: Sequence[dict[str, str]] | None = None,
        on_stage: Callable[[str], None] | None = None,
        on_token: Callable[[str], None] | None = None,
        answer_length: str | None = None,
        source_ids: Collection[str] | None = None,
        selection: SelectedText | None = None,
        scope: Scope | None = None,
    ) -> GeneratedAnswer:
        # scope: only papers, or only what the user wrote (step 66b); None means both.
        # source_ids: answer from these sources only (step 64); None means the whole library.
        # selection: words of the one source in source_ids that the question is about (step 66a).
        if selection is not None and (source_ids is None or len(source_ids) != 1):
            raise ValueError("a selection needs the one source it was made in")
        # Reports "retrieving", "generating" and "checking" as they start. It may raise to stop
        # the request; the exception propagates before the next stage begins.
        # on_token gets the answer as the model writes it (a draft: the checks below can still
        # replace it); raising from it ends the model call.
        stage = on_stage or (lambda _name: None)
        length_line = self._length_line(
            self.settings.answer_length if answer_length is None else answer_length
        )
        trace = trace or QueryTrace(query=query)
        trace.model = getattr(self.llm, "model", self.llm.__class__.__name__)
        query_type = classify_query(query)
        if selection is not None and query_type is QueryType.conversational:
            query_type = QueryType.conceptual  # "Can you be more specific?" is about the words
        trace.query_type = query_type.value

        if query_type is QueryType.conversational:
            messages = [
                ChatMessage(role="system", content=self.SYSTEM_PROMPT),
                ChatMessage(
                    role="user",
                    content=(
                        f"{self._build_conversation_history_block(conversation_messages)}"
                        f"Question: {query}{length_line}"
                    ),
                ),
            ]
            stage("generating")
            llm_started = perf_counter()
            response = self._answer_call(messages, on_token)
            trace.stages.append(
                StageTrace(
                    name="llm_generate",
                    duration_ms=(perf_counter() - llm_started) * 1000.0,
                    hit_count=0,
                )
            )
            self._accumulate_usage(trace, response.raw)
            trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)
            return GeneratedAnswer(
                query=query,
                answer=response.text.strip() or "I don't have prior context to answer that yet.",
                outcome=AnswerOutcome.conversational,
                citations=[],
                trace=trace,
                cut_off=bool(response.text.strip()) and stopped_at_length(response.raw),
            )

        # Step 1: retrieve grounded context
        stage("retrieving")
        # A follow-up is searched, answered and checked as it is written out.
        if selection is None:
            clear, search = self._clear_question(query, conversation_messages, trace)
        else:  # "this" is the selection, whatever was said before; its words extend the search
            quoted = " ".join(selection.text.split())
            clear, search = query, f"{query} {quoted[:300]}"
        if trace.stages:  # a model call was made: a Stop during it ends the request here
            stage("retrieving")
        if selection is None and search != query:
            query_type = classify_query(search)
            if query_type is QueryType.conversational:  # only the user's own words can be that
                query_type = QueryType.conceptual
            trace.query_type = query_type.value
        runs = self.runs(source_ids) if selection is None and scope != "papers" else None
        if runs is not None and may_be_about_runs(clear, runs):
            about_runs = self._answer_from_runs(query, clear, runs, trace)
            if about_runs is not None:
                return about_runs
        if selection is None and source_ids is None and scope != "papers":
            listed = self._list_entries(query, clear, trace)
            if listed is not None:
                return listed
        # The keywords a model adds are those of papers: they lead away from the user's own words.
        about_me = scope == "notes" or (scope is None and asks_about_me(search))
        is_scoped = scope is not None
        is_a_papers_run = (
            scope is None
            and source_ids is None
            and runs is not None
            and asks_for_runs_of_a_paper(clear, runs)
        )
        if scope is None and source_ids is None and asks_for_papers(search):
            scope = "papers"
        if selection is not None or about_me:
            rewritten = search
        elif query_type is QueryType.proper_noun:
            rewritten = search
            self._append_warning(trace, "rewrite skipped: proper_noun query")
        else:
            rewritten = self._rewrite_query(search, trace=trace)
        if rewritten != query:
            trace.rewritten_query = rewritten

        titles = {} if source_ids is None else self._titles_of(source_ids)
        chosen = {} if source_ids is None else {"within": frozenset(titles)}
        if selection is None:
            chosen |= {"asked": search, "scope": scope}
        no_runs = {"with_runs": False} if is_a_papers_run else {}  # their notes on it stay
        chosen |= no_runs
        bundle = self.retrieve_flow.retrieve(
            rewritten,
            limit=limit,
            trace=trace,
            query_type=query_type,
            **chosen,
        )
        if selection is not None:
            own = self._passages_of(selection, titles)
            ids = {hit.node_id for hit in own}
            bundle.hits = [*own, *(hit for hit in bundle.hits if hit.node_id not in ids)][:limit]
            # A paper the selected words name is no paper the user asked for.
            bundle.missing_papers = [
                name for name in bundle.missing_papers if name.casefold() in query.casefold()
            ]

        if not bundle.hits:
            self._append_warning(trace, "empty retrieval")
            trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)
            return GeneratedAnswer(
                query=query,
                answer="No relevant context found in your knowledge base.",
                outcome=AnswerOutcome.not_found,
                failure_labels=["empty_retrieval", "low_retrieval_confidence"]
                + self._rerank_labels(bundle),
                trace=trace,
                missing_papers=bundle.missing_papers,
            )

        # Step 2: build context block for prompt
        # The score limits here and at 2d tell whether the library holds an answer at all. The user
        # who chose sources has said where to look: general questions ("What are the main
        # ideas?") score below both, so the model decides.
        context_hits = (
            self._select_context_hits(bundle, about_me) if source_ids is None else bundle.hits
        )
        context = self._build_context(context_hits)
        trace.context_node_ids = [hit.node_id for hit in context_hits]

        # Step 2b: fallback — if rewritten query yielded no usable context, retry with raw query
        if not context.strip() and rewritten != search:
            self._append_warning(
                trace, "rewritten retrieval produced empty context; retrying raw query"
            )
            bundle = self.retrieve_flow.retrieve(
                search, limit=limit, trace=trace, query_type=query_type, **chosen
            )
            context_hits = (
                self._select_context_hits(bundle, about_me) if source_ids is None else bundle.hits
            )
            context = self._build_context(context_hits)
            trace.context_node_ids = [hit.node_id for hit in context_hits]

        # Step 2c: the reranker reads English only, and what it scores too low is refused below
        # without asking the model. A note may be in another language, so before that the user's
        # own notes are read, as for a question about the user (step 66c).
        # Not when the question names a paper, or when nothing was scored.
        may_read_notes = (
            (scope is None and source_ids is None and not about_me)
            and not (bundle.named_paper or bundle.missing_papers)
            and not bundle.rerank_error
        )
        is_refused = not context.strip() or self._scored_too_low(bundle, about_me)
        if may_read_notes and is_refused and self._has_own_notes():
            notes = self.retrieve_flow.retrieve(
                search,
                limit=limit,
                trace=trace,
                query_type=query_type,
                asked=search,
                scope="notes",
                by_meaning=True,
                **no_runs,
            )
            if notes.hits:
                self._append_warning(trace, "nothing scored high enough; reading the user's notes")
                bundle, context_hits, about_me = notes, notes.hits, True
                context = self._build_context(context_hits)
                trace.context_node_ids = [hit.node_id for hit in context_hits]

        if not context.strip():
            self._append_warning(trace, "empty retrieval context")
            trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)
            return GeneratedAnswer(
                query=query,
                answer="No relevant context found in your knowledge base.",
                outcome=AnswerOutcome.not_found,
                failure_labels=["empty_context", "low_retrieval_confidence"]
                + self._rerank_labels(bundle),
                trace=trace,
                named_paper=bundle.named_paper,
                missing_papers=bundle.missing_papers,
            )

        # Step 2d: retrieval gate — skip generation when the reranker finds no strong match. Not
        # for a question about one named paper that was found: rows of a table score as low as
        # unrelated text, so the model decides, as for any question above the gate (step 48).
        if source_ids is None and self._scored_too_low(bundle, about_me):
            top_rerank = bundle.top_rerank_score()
            self._append_warning(trace, f"rerank gate: max rerank score {top_rerank:.3f}")
            trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)
            return GeneratedAnswer(
                query=query,
                answer=self.NO_EVIDENCE_ANSWER,
                outcome=AnswerOutcome.not_found,
                failure_labels=["low_rerank_score", "low_retrieval_confidence"],
                trace=trace,
                named_paper=bundle.named_paper,
                missing_papers=bundle.missing_papers,
            )

        # Step 3: call LLM with strict grounding instructions
        # "Shorter please" is written out as the question before it: only the user's own words say
        # how to answer.
        asked = clear if clear == query else f"{clear}\nIn the user's own words: {query}"
        # Earlier turns can hold facts of papers or notes that are not chosen now; what a follow-up
        # needs of them is in the written-out question.
        history = conversation_messages if source_ids is None and not is_scoped else None
        asked_of = ""  # what "these two" or "the paper" is; a long list would say little
        if 0 < len(titles) <= limit:
            names = "; ".join(f'"{" ".join(title.split())}"' for title in titles.values())
            asked_of = f"The question is asked of these sources only: {names}\n"
        checked = clear
        if selection is not None:
            asked_of += (
                f'The user selected these words on page {selection.page}: "{quoted}"\n'
                "The question is about them: they are what it calls this, these, it or here.\n"
            )
            checked = f'{clear}\n(asked about these words of a paper: "{quoted}")'
        if any(is_own(hit.node_id) for hit in context_hits):
            asked_of += self.OWN_NOTES
            if any(is_entry(hit.node_id) for hit in context_hits):
                asked_of += self.OWN_ENTRIES
            # Else the notes of another week are given as those of the one asked for.
            weeks = weeks_of(search) if about_me else set()
            if weeks and not any(weeks & weeks_of(f"{h.title}\n{h.text}") for h in context_hits):
                named = " or ".join(str(week) for week in sorted(weeks)[:5])
                asked_of += (
                    f"No block is of week {named}: if it asks about that week, say that the "
                    "context does not contain a note of it, and use no [[...]].\n"
                )
        messages = [
            ChatMessage(role="system", content=self.SYSTEM_PROMPT),
            ChatMessage(
                role="user",
                content=(
                    f"{self._build_conversation_history_block(history)}"
                    f"Context:\n{context}\n\n{asked_of}Question: {asked}\n\n{self.CITATION_REMINDER}"
                    f"{length_line}"
                ),
            ),
        ]
        stage("generating")
        llm_started = perf_counter()
        response = self._answer_call(messages, on_token)
        trace.stages.append(
            StageTrace(
                name="llm_generate",
                duration_ms=(perf_counter() - llm_started) * 1000.0,
                hit_count=len(trace.context_node_ids),
            )
        )
        self._accumulate_usage(trace, response.raw)
        cut_off = stopped_at_length(response.raw)

        # Step 4: extract citations from response
        answer_text = canonical_citation_markers(
            self._normalize_loose_citation_markers(
                self._expand_numbered_citations(response.text, context_hits), bundle
            )
        )
        # Before the checks: a right answer is not refused for the number of the next passage.
        answer_text = self._cite_right_passages(answer_text, context_hits, trace)
        answer_text, lost_source = self._drop_unshown_citations(answer_text, context_hits)
        citations = self._attach_passages(
            self._extract_citations(answer_text, bundle), answer_text, context_hits
        )
        grounding = self._verify_grounding(answer_text, citations, bundle)
        # "You have not chosen a gripper yet", of a decision still to make, is no gap but the answer.
        first = self._CITATION_PATTERN.search(answer_text)
        is_about_open = any(
            is_entry(hit.node_id)
            and hit.metadata["status"] != "done"
            and asks_how_it_stands(clear, {"title": hit.title, **hit.metadata})
            for hit in context_hits
            if first and hit.node_id == first.group(1)
        )
        hedged = is_hedged(answer_text) and not is_about_open
        check_facts = hedged and self.settings.facts_check_enabled
        if check_facts:
            stage("checking")
        facts_status = self._check_facts(checked, answer_text, trace) if check_facts else None
        facts_failed = check_facts and facts_status is None
        abstention = self._decide_abstention(
            answer_text, bundle, grounding, hedged, facts_status, facts_failed
        )
        self._append_failure_warnings(trace, abstention.failure_labels)

        if abstention.abstain:
            trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)
            return GeneratedAnswer(
                query=query,
                # An empty or citation-only reply still declines, so say so instead of nothing.
                answer=abstention.answer or self.NO_EVIDENCE_ANSWER,
                outcome=AnswerOutcome.not_found,
                citations=[],
                failure_labels=abstention.failure_labels + self._rerank_labels(bundle),
                trace=trace,
                # Only the model's own words can be cut off, not RCA's refusal text.
                cut_off=cut_off and abstention.answer not in (None, self.UNSUPPORTED_ANSWER),
                named_paper=bundle.named_paper,
                missing_papers=bundle.missing_papers,
            )

        # One statement with a made-up source is enough: the reader cannot tell which it was.
        if not grounding.valid or lost_source:
            outcome = AnswerOutcome.unverified
        elif hedged and (facts_status != "answered" or opens_with_gap(answer_text)):
            # The hedge rule also matches plain descriptions ("documents that do not contain a
            # label"), so a facts check that found what was asked and no stated gap overrules it,
            # unless the reply opens with the gap: the check often misses that one (step 42a).
            # With the check off or failed, the hedge alone decides.
            outcome = AnswerOutcome.partial
        else:
            outcome = AnswerOutcome.answered
        trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)

        if not self._strip_citation_markers(answer_text) and bundle.hits:
            cut_off = False  # RCA's own message replaces the empty reply below
            logger.warning("Empty model answer for query %r (raw=%r)", query, answer_text)
            top = citations[0] if citations else None
            title = top.title if top else bundle.hits[0].title
            source_id = top.source_id if top else self._resolve_source_id(bundle.hits[0].node_id)
            if query_type is QueryType.proper_noun:
                if title:
                    answer_text = (
                        f"I found **{title}** (`{source_id}`) in your knowledge base, "
                        "but couldn't generate a summary. "
                        "Try asking a more specific question about it."
                    )
                else:
                    answer_text = (
                        f"I found a source (`{source_id}`) in your knowledge base, "
                        "but couldn't generate a summary. "
                        "Try asking a more specific question about it."
                    )
            else:
                answer_text = (
                    "I found relevant sources but the response was empty. "
                    "Please try rephrasing your question."
                )

        # By code, because the model can give one that was taken back as if it held (step 72b-3).
        cited_ids = {passage.node_id for citation in citations for passage in citation.passages}
        entries = [
            {"id": hit.node_id, "title": hit.title, **hit.metadata}
            for hit in context_hits
            if is_entry(hit.node_id)
        ]
        stand = how_they_stand(told_of(entries, cited_ids, answer_text))
        unread = what_was_not_read(entry for entry in entries if entry["id"] in cited_ids)
        answer_text = "\n\n".join(filter(None, [answer_text.rstrip(), stand, unread]))

        return GeneratedAnswer(
            query=query,
            answer=answer_text,
            outcome=outcome,
            citations=citations,
            failure_labels=grounding.failure_labels
            + (["unresolved_citation"] if lost_source else [])
            + (["facts_check_failed"] if facts_failed else [])
            + self._rerank_labels(bundle),
            trace=trace,
            cut_off=cut_off,
            named_paper=bundle.named_paper,
            missing_papers=bundle.missing_papers,
        )

    def _list_entries(self, query: str, clear: str, trace: QueryTrace) -> GeneratedAnswer | None:
        """Code's answer when the question asks for the user's decisions, ideas or questions as a
        list; None when it asks for anything else, or there are none of that kind."""
        started = perf_counter()
        asked = asked_list(clear)
        read = getattr(self.retrieve_flow, "entries", None)
        entries = read() if asked and read is not None else []
        if asked is None or not any(entry["kind"] in asked[0] for entry in entries):
            return None
        text, shown = write_list(entries, *asked)
        passages = entry_passages(shown, with_open=True)
        duration = (perf_counter() - started) * 1000.0
        trace.stages.append(StageTrace(name="notebook", duration_ms=duration, hit_count=len(shown)))
        trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)
        trace.context_node_ids = [passage["id"] for passage in passages]
        return GeneratedAnswer(
            query=query,
            answer=text,
            outcome=AnswerOutcome.answered if shown else AnswerOutcome.not_found,
            citations=[
                Citation(
                    source_id=source_of(passage["id"]),
                    title=passage["title"],
                    excerpt=passage["text"][:150],
                    passages=[
                        CitedPassage(
                            node_id=passage["id"],
                            text=passage["text"],
                            text_sha256=text_sha256(passage["own"]),
                            under=passage["under"],
                        )
                    ],
                )
                for passage in passages
            ],
            trace=trace,
        )

    def _answer_from_runs(
        self, query: str, clear: str, runs: Runs, trace: QueryTrace
    ) -> GeneratedAnswer | None:
        """The answer when the question is about the user's experiment runs; else None."""
        started = perf_counter()
        asked, notes = None, "about something else"
        try:
            asked, raw = ask_filter(self.rewrite_llm, clear, runs)
        except Exception as exc:  # the model call failed: the runs are read as text, as before
            logger.warning("Reading %r as a question about runs failed", clear, exc_info=True)
            notes = f"failed: {type(exc).__name__}"
        else:
            self._accumulate_usage(trace, raw)
        trace.stages.append(
            StageTrace(
                name="runs",
                duration_ms=(perf_counter() - started) * 1000.0,
                hit_count=0,
                notes=asked.model_dump_json(exclude_defaults=True) if asked else notes,
            )
        )
        if asked is None:
            return None
        trace.total_latency_ms = sum(stage.duration_ms for stage in trace.stages)
        answer = self.compare_runs(asked, runs, query, read_from=clear)
        answer.trace = trace
        trace.context_node_ids = [p.node_id for c in answer.citations for p in c.passages]
        return answer

    def runs(self, source_ids: Sequence[str] | None = None) -> Runs | None:
        """The experiment runs of the library, or of the chosen sources; None without any."""
        store = getattr(self.retrieve_flow, "graph_store", None)
        return (
            runs_of(store, self.settings.chunk_overlap, source_ids) if store is not None else None
        )

    @staticmethod
    def compare_runs(
        asked: RunQuery, runs: Runs, query: str = "", read_from: str = ""
    ) -> GeneratedAnswer:
        """Code's answer to what is asked of the runs, by the user or by the model, which read it
        from the question `read_from`."""
        found = runs.compare(asked)
        text, cited = write_answer(found, runs, read_from)
        return GeneratedAnswer(
            query=query,
            answer=text,
            outcome=AnswerOutcome.answered if is_answered(found) else AnswerOutcome.not_found,
            citations=[
                Citation(
                    source_id=run.id,
                    title=run.name,
                    excerpt=passage[:150],
                    passages=[
                        CitedPassage(
                            node_id=passage_id, text=passage, text_sha256=text_sha256(passage)
                        )
                    ],
                )
                for run, passage_id, passage in cited
            ],
            runs_query=found.query,
        )

    def _has_own_notes(self) -> bool:
        """Whether the library holds anything the user wrote."""
        store = getattr(self.retrieve_flow, "graph_store", None)
        if store is None:
            return False
        if any(map(is_own, store.list_source_titles())) or any(store.kept_about_papers(None)):
            return True
        read = getattr(self.retrieve_flow, "entries", None)
        return bool(read and read())

    def _scored_too_low(self, bundle: RetrievalBundle, about_me: bool) -> bool:
        """Whether nothing found is related to the question, by the reranker."""
        gate = rerank_gate_threshold(self.settings.reranker_input)
        has_own = is_own(bundle.hits[0].node_id)
        if has_own:
            gate = min(gate, self._OWN_NOTES_FLOOR)
        top_rerank = bundle.top_rerank_score()
        is_placed = bundle.about_named_paper or (about_me and has_own)
        return top_rerank is not None and top_rerank <= gate and not is_placed

    @classmethod
    def _length_line(cls, length: str) -> str:
        if length not in cls.ANSWER_LENGTHS:
            raise ValueError(f"answer_length must be one of {cls.ANSWER_LENGTHS}, not {length!r}")
        instruction = cls.LENGTH_INSTRUCTIONS.get(length)
        return f"\n\n{instruction}" if instruction else ""

    def _answer_call(
        self, messages: list[ChatMessage], on_token: Callable[[str], None] | None
    ) -> ChatResponse:
        if on_token is None:
            return self.llm.chat(messages)
        return self.llm.chat_stream(messages, on_token)

    @staticmethod
    def _rerank_labels(bundle: RetrievalBundle) -> list[str]:
        # Without rerank scores the no-match gate above cannot fire, so the answer says so.
        return ["rerank_unavailable"] if bundle.rerank_error else []

    def _check_facts(self, query: str, answer_text: str, trace: QueryTrace) -> FactsStatus | None:
        """Ask the chat model what the hedged reply gives; None when the check fails."""
        started = perf_counter()
        status: FactsStatus | None = None
        try:
            reply = self.llm.chat_json(facts_messages(query, answer_text), FACTS_SCHEMA)
        except Exception:  # the model call failed: keep the answer, the hedge rule decides
            logger.warning("Facts check call failed for query %r", query, exc_info=True)
        else:
            self._accumulate_usage(trace, reply.raw)
            status = parse_facts(reply.text)
            if status is None:
                logger.warning("Facts check reply not usable for query %r: %r", query, reply.text)
        trace.stages.append(
            StageTrace(
                name="facts_check",
                duration_ms=(perf_counter() - started) * 1000.0,
                # Same as llm_generate: the UI reads the last stage's count as "N hits".
                hit_count=len(trace.context_node_ids),
                notes=status or "failed",
            )
        )
        return status

    def _build_context(self, hits: list) -> str:
        """Format retrieved hits into a context block for the prompt.

        Each header gives the block a number and spells out its citation tag, so the model cites
        instead of writing uncited prose; the number is mapped back to the hit's id afterwards. The
        body is the full node text (table rows with their column names when the header is clear),
        not the 240-character excerpt: answers often sit past that cut.

        With notes of the user among them the tag stands after the passage: what a note says last
        was cited as the next block, whose tag was nearer (step 66c). With papers only the prompt
        stays the one every number in docs/EVAL.md was measured with.
        """
        lines = []
        has_own = any(is_own(hit.node_id) for hit in hits)
        for number, hit in enumerate(hits, start=1):
            if has_own:
                lines.append(f"[{number}] {self._whose(hit)}")
                lines.append(hit.shown_text())
                lines.append(f"(end of block {number}, cite it as [[{number}]])")
            else:
                lines.append(f"[{number}] {hit.title} (cite as [[{number}]])")
                lines.append(hit.shown_text())
            lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _whose(hit: RetrievalHit) -> str:
        """The title of a block when papers and the user's own notes can stand side by side."""
        if not is_own(hit.node_id):
            return f"Paper: {hit.title}"
        if is_entry(hit.node_id):
            holds = HOLDS.get(hit.metadata["status"], "")
            return f"The user's own {hit.metadata['under']}{holds}: {hit.title}"
        if paper_of(hit.node_id) == hit.node_id:
            return f"The user's own note: {hit.title}"
        if "words" in hit.metadata:
            return f"Paper: {hit.title}. {hit.metadata['under']} by the user"
        return f'The user\'s own note on the paper "{hit.title}"'

    @classmethod
    def _expand_numbered_citations(cls, answer_text: str, hits: list) -> str:
        """[[n]] (or [[n, m]]) becomes the id of context block n; a number with no block becomes
        a placeholder id (_NO_BLOCK) that matches nothing and is never shown."""

        def replace(match: re.Match[str]) -> str:
            numbers = [int(part) for part in match.group(2).split(",")]
            ids = [
                hits[n - 1].node_id if 1 <= n <= len(hits) else f"{cls._NO_BLOCK}{n}"
                for n in numbers
            ]
            return match.group(1) + "".join(f"[[{node_id}]]" for node_id in ids)

        expanded = cls._NUMBERED_CITATION.sub(replace, answer_text)
        return cls._UNFINISHED_NUMBERED.sub("", expanded)

    @classmethod
    def _drop_unshown_citations(cls, answer_text: str, context_hits: list) -> tuple[str, bool]:
        """The reply without markers for passages the model was not shown, and whether a statement
        lost its only source that way. A reply with no other source keeps one marker that matches
        nothing, so the grounding check refuses it."""
        shown = {hit.node_id for hit in context_hits}
        shown |= {cls._resolve_source_id(hit.node_id) for hit in context_hits}
        lost_source = False

        def replace(match: re.Match[str]) -> str:
            nonlocal lost_source
            ids = cls._CITATION_PATTERN.findall(match.group(0))
            kept = [cited_id for cited_id in ids if cited_id in shown]
            if len(kept) == len(ids):
                return match.group(0)
            space = match.group(0)[: match.group(0).index("[")]
            if not kept:
                lost_source = True
                return space if "\n" in space else ""  # paragraphs stay apart
            return space + "".join(f"[[{cited_id}]]" for cited_id in kept)

        checked = cls._CITATION_RUN.sub(replace, answer_text)
        if lost_source and not cls._CITATION_PATTERN.search(checked):
            return f"{checked} [[{cls._NO_BLOCK}0]]", False
        return checked, lost_source

    @classmethod
    def _cite_right_passages(cls, answer_text: str, context_hits: list, trace: QueryTrace) -> str:
        """The reply with each citation that holds next to nothing of its statement moved to the
        passage of the same source that holds most of it (step 66c, rca/flows/citation_check.py).
        Those beside it of another source stay.
        Never to another source, nor from the user's note on a paper to the paper: that would
        credit one with what the other says."""
        ids = [hit.node_id for hit in context_hits]
        texts = [f"{hit.title}\n{hit.shown_text()}" for hit in context_hits]
        parts, end = [], 0
        after_last = f"{cls._NO_BLOCK}{len(ids) + 1}"  # one too high, as for the others
        for run in cls._CITATION_RUN.finditer(answer_text):
            before = answer_text[end : run.start()]
            cited_ids = cls._CITATION_PATTERN.findall(run.group(0))
            cited = {
                place
                for cited_id in cited_ids
                for place, node_id in enumerate(ids)
                if cited_id in (node_id, cls._resolve_source_id(node_id))
            }
            better = None
            if cited or after_last in cited_ids:
                statement = statement_before(before, answer_text[run.end() :])
                better = better_passage(statement, sorted(cited), texts)
            if better is not None:
                sources = {written_in(ids[place]) for place in cited}
                if (
                    written_in(ids[better]) not in sources
                    if cited
                    else not holds_its_numbers(statement, texts[better])
                ):
                    better = None
            if better is None:
                parts.append(before + run.group(0))
            else:
                space = run.group(0)[: run.group(0).index("[")]
                author = written_in(ids[better])
                known = {name for place in cited for name in (ids[place], source_of(ids[place]))}
                kept = [one for one in cited_ids if one in known and written_in(one) != author]
                moved = "".join(f"[[{one}]]" for one in dict.fromkeys([ids[better], *kept]))
                parts.append(f"{before}{space}{moved}")
                named = ", ".join(ids[place] for place in sorted(cited)) or "no passage"
                cls._append_warning(trace, f"citation moved: {named} -> {ids[better]}")
            end = run.end()
        return "".join(parts) + answer_text[end:]

    @staticmethod
    def _hit_text(hit) -> str:
        """The passage as stored; hits built without full text fall back."""
        return hit.text or hit.excerpt

    @staticmethod
    def _build_conversation_history_block(
        conversation_messages: Sequence[dict[str, str]] | None,
    ) -> str:
        turns = conversation_turns(conversation_messages)
        if not turns:
            return ""

        lines = ["Conversation history:"]
        lines += [f"- {'User' if role == 'user' else 'Assistant'}: {text}" for role, text in turns]
        return "\n".join(lines) + "\n\n"

    def _titles_of(self, source_ids: Collection[str]) -> dict[str, str]:
        """The chosen sources that are in the library, once each, in the order they were chosen."""
        graph = getattr(self.retrieve_flow, "graph_store", None)
        titles = graph.list_source_titles() if graph else dict.fromkeys(source_ids, "")
        return {source_id: titles[source_id] for source_id in source_ids if source_id in titles}

    def _passages_of(
        self, selection: SelectedText, source_ids: Collection[str]
    ) -> list[RetrievalHit]:
        """The passages the selected words stand in: up to three, as they can cross a border."""
        graph = getattr(self.retrieve_flow, "graph_store", None)
        nodes = [
            node
            for source_id in (source_ids if graph else ())
            for chunk_id in graph.list_source_chunk_ids(source_id)
            if (node := graph.get_node(chunk_id)) is not None and node.text
        ]
        held = parts_holding(selection.around or selection.text, [node.text for node in nodes], 3)
        return [
            RetrievalHit(
                node_id=nodes[index].id,
                score=1.0,
                title=nodes[index].title,
                excerpt=nodes[index].text[:240],
                text=nodes[index].text,
                # As the search gives them: the rows of a table with their columns (step 6g).
                named_text=with_column_names(
                    nodes[index].text, (node.text for node in reversed(nodes[:index]))
                ),
                metadata=nodes[index].metadata,
            )
            for index in held
        ]

    def _select_context_hits(self, bundle: RetrievalBundle, about_me: bool = False) -> list:
        # A note earns its place by the reranker: its fused score is of a search of its own.
        gate = rerank_gate_threshold(self.settings.reranker_input)
        return [
            hit
            for hit in bundle.hits
            if hit.score > 0.55
            or hit.metadata.get("named_paper")
            or (
                about_me or hit.metadata.get("rerank_score", gate) > gate
                if is_own(hit.node_id)
                else hit.node_id.startswith("src:")
            )
        ]

    # Matches the numeric chunk suffix, e.g. ":0009" at the end of an ID
    _CHUNK_SUFFIX = re.compile(r":\d+$")
    _REWRITE_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+_.-]*")
    _REWRITE_STOPWORDS = {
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
        "s",
        "the",
        "to",
        "what",
        "which",
        "with",
    }

    def _extract_citations(self, answer_text: str, bundle: RetrievalBundle) -> list[Citation]:
        """Find [[src:...]] or [[chk:...]] references in the answer.

        Chunk IDs (ending in :NNNN) are resolved to their parent src: node
        whenever possible. If the source node is not part of the returned hit
        bundle, fall back to the graph store so chunk-heavy bundles still
        produce source-level citations.
        """
        found_ids = self._CITATION_PATTERN.findall(answer_text)

        hit_map = {hit.node_id: hit for hit in bundle.hits}
        citations = []
        seen: set[str] = set()

        for cited_id in found_ids:
            if cited_id in seen:
                continue
            seen.add(cited_id)

            hit = hit_map.get(cited_id)

            # Always resolve chunk IDs to their parent source node.
            if self._CHUNK_SUFFIX.search(cited_id):
                parent_id = self._resolve_source_id(cited_id)
                parent_hit = hit_map.get(parent_id)
                if parent_hit is not None:
                    hit = parent_hit
                else:
                    graph_store = getattr(self.retrieve_flow, "graph_store", None)
                    parent_node = graph_store.get_node(parent_id) if graph_store else None
                    if parent_node is not None:
                        citations.append(
                            Citation(
                                source_id=parent_id,
                                title=parent_node.title,
                                excerpt=(parent_node.text or "")[:150],
                            )
                        )
                        continue

            if hit:
                citations.append(
                    Citation(
                        source_id=source_of(hit.node_id)
                        if is_entry(hit.node_id)
                        else paper_of(hit.node_id),
                        title=hit.title,
                        excerpt=hit.excerpt[:150],
                    )
                )

        # Several chunks of one paper resolve to the same source: list the paper once, first
        # citation kept (it sets the order and the proper-noun fallback's top source).
        unique: dict[str, Citation] = {}
        for citation in citations:
            unique.setdefault(citation.source_id, citation)
        return list(unique.values())

    def _attach_passages(
        self, citations: list[Citation], answer_text: str, context_hits: list
    ) -> list[Citation]:
        """Give each paper citation the passages the reply cited from it, in citation order.

        Only context blocks count: a hit the model was not shown cannot have supported the reply.
        """
        by_id = {hit.node_id: hit for hit in context_hits}
        for cited_id in dict.fromkeys(self._CITATION_PATTERN.findall(answer_text)):
            hit = by_id.get(cited_id)
            if hit is None:
                continue
            owners = {cited_id, self._resolve_source_id(cited_id)}
            citation = next((c for c in citations if c.source_id in owners), None)
            if citation is None:
                continue
            metadata = hit.metadata
            text = self._hit_text(hit)
            citation.passages.append(
                CitedPassage(
                    node_id=cited_id,
                    text=metadata.get("words") or text,
                    text_sha256=text_sha256(metadata.get("own") or text),
                    under=metadata.get("under"),
                    note=metadata.get("note"),
                    page_start=metadata.get("page_start"),
                    page_end=metadata.get("page_end"),
                    revision_id=metadata.get("revision_id") or metadata.get("current_revision_id"),
                )
            )
        return citations

    def _normalize_loose_citation_markers(self, answer_text: str, bundle: RetrievalBundle) -> str:
        """Normalize model-emitted [src:...] markers when they point at retrieved evidence."""

        hit_ids = {hit.node_id for hit in bundle.hits}
        hit_source_ids = {self._resolve_source_id(hit.node_id) for hit in bundle.hits}

        def replace(match: re.Match[str]) -> str:
            cited_id = match.group(1).strip().lower()  # IDs are lower case by contract
            cited_source_id = self._resolve_source_id(cited_id)
            if cited_id in hit_ids or cited_source_id in hit_source_ids:
                return f"[[{cited_id}]]"
            return match.group(0)

        return self._LOOSE_CITATION_PATTERN.sub(replace, answer_text)

    def _verify_grounding(
        self,
        answer_text: str,
        citations: list[Citation],
        bundle: RetrievalBundle,
    ) -> GroundingCheck:
        labels: list[str] = []
        raw_citation_ids = self._CITATION_PATTERN.findall(answer_text)
        hit_ids = {hit.node_id for hit in bundle.hits}
        hit_source_ids = {self._resolve_source_id(hit.node_id) for hit in bundle.hits}

        if not raw_citation_ids:
            return GroundingCheck(valid=False, failure_labels=["missing_citation"])
        if not citations:
            return GroundingCheck(valid=False, failure_labels=["invalid_citation"])

        for citation in citations:
            if citation.source_id not in hit_ids and citation.source_id not in hit_source_ids:
                labels.append("invalid_citation")
                break

        if not labels and not self._answer_supported_by_cited_evidence(
            answer_text, citations, bundle
        ):
            labels.append("unsupported_claim")

        return GroundingCheck(valid=not labels, failure_labels=self._dedupe_labels(labels))

    def _decide_abstention(
        self,
        answer_text: str,
        bundle: RetrievalBundle,
        grounding: GroundingCheck,
        hedged: bool,
        facts_status: FactsStatus | None,
        facts_failed: bool,
    ) -> AbstentionDecision:
        labels = list(grounding.failure_labels)
        max_retrieval_score = max((hit.score for hit in bundle.hits), default=0.0)
        low_confidence = max_retrieval_score < self._ABSTENTION_SCORE_THRESHOLD

        if hedged:
            labels.append("llm_abstained")
        if low_confidence:
            labels.append("low_retrieval_confidence")
        if facts_failed:
            labels.append("facts_check_failed")
        if facts_status == "not_found":
            labels.append("facts_check_no_answer")

        labels = self._dedupe_labels(labels)
        should_abstain = False
        if facts_status is not None:
            # The facts check read the hedged reply: it declines only if nothing asked is given.
            should_abstain = facts_status == "not_found"
        elif hedged and (not grounding.valid or low_confidence):
            # Check off or failed: a hedge declines when the citation or retrieval is weak.
            should_abstain = True
        rejected = "invalid_citation" in labels or "unsupported_claim" in labels
        if rejected:
            should_abstain = True
        if "missing_citation" in labels and "low_retrieval_confidence" in labels:
            should_abstain = True

        # A refusal shows the model's own words only when the model declined and they passed the
        # citation check: refusals often add what the papers do say, and uncited or rejected text
        # would appear unchecked under "No evidence found". A hedge that failed ("The context
        # does not say ...", whose wording alone can fail the support check) gets the plain
        # refusal, since saying an answer was drafted would be wrong.
        answer = None
        if should_abstain:
            if hedged and grounding.valid:
                answer = self._strip_citation_markers(answer_text)
            elif rejected and not hedged and self._strip_citation_markers(answer_text):
                answer = self.UNSUPPORTED_ANSWER
        return AbstentionDecision(abstain=should_abstain, answer=answer, failure_labels=labels)

    def _answer_supported_by_cited_evidence(
        self,
        answer_text: str,
        citations: list[Citation],
        bundle: RetrievalBundle,
    ) -> bool:
        answer_tokens = self._content_tokens(self._strip_citation_markers(answer_text))
        if not answer_tokens:
            return False
        # A note may be in another language than the answer, and then they share no words: the
        # check refused "due on March 14" from "a 14 de março" (step 66c).
        said = self._strip_citation_markers(answer_text)
        if any(
            is_own(passage.node_id) and is_in_another_language(said, passage.text)
            for citation in citations
            for passage in citation.passages
        ):
            return True

        evidence_by_source: dict[str, list[str]] = {}
        for hit in bundle.hits:
            source_id = self._resolve_source_id(hit.node_id)
            evidence = [hit.title, hit.shown_text()]
            evidence_by_source.setdefault(source_id, []).extend(evidence)
            evidence_by_source.setdefault(hit.node_id, []).extend(evidence)

        for citation in citations:
            evidence_text = " ".join(evidence_by_source.get(citation.source_id, []))
            if not evidence_text:
                continue
            if self._has_basic_support(answer_tokens, evidence_text):
                return True
        return False

    @classmethod
    def _has_basic_support(cls, answer_tokens: set[str], evidence_text: str) -> bool:
        evidence_tokens = cls._content_tokens(evidence_text)
        shared = answer_tokens & evidence_tokens
        if len(shared) >= 2:
            return True
        if len(answer_tokens) <= 4 and any(len(token) >= 4 for token in shared):
            return True
        return False

    @classmethod
    def _content_tokens(cls, text: str) -> set[str]:
        stopwords = cls._REWRITE_STOPWORDS | {
            "about",
            "above",
            "below",
            "but",
            "context",
            "describe",
            "describes",
            "did",
            "do",
            "given",
            "into",
            "not",
            "provided",
            "requested",
            "that",
            "this",
            "was",
            "were",
        }
        return {
            cleaned
            for token in cls._CONTENT_TOKEN.findall(text)
            if len(cleaned := token.strip("._-+").casefold()) >= 3 and cleaned not in stopwords
        }

    @classmethod
    def _strip_citation_markers(cls, answer_text: str) -> str:
        # With the space before it: "fact [[id]]." is "fact.", not "fact .".
        cleaned = cls._SPACED_CITATION.sub("", answer_text)
        return cleaned.strip()

    def _clear_question(
        self, query: str, messages: Sequence[dict[str, str]] | None, trace: QueryTrace
    ) -> tuple[str, str]:
        """The question as it is clear without the conversation, and what to search with. Both are
        the user's words when there is no conversation or the question does not lean on it."""
        turns = conversation_turns(messages, written_out=True)
        if not turns or not may_lean_on_conversation(query):
            return query, query
        started = perf_counter()
        clear, notes = None, ""
        try:
            reply = self.rewrite_llm.chat_json(follow_up_messages(query, turns), FOLLOW_UP_SCHEMA)
        except Exception as exc:  # the model call failed: search with both questions
            logger.warning("Writing out follow-up %r failed", query, exc_info=True)
            notes = f"failed: {type(exc).__name__}"
        else:
            self._accumulate_usage(trace, reply.raw)
            clear = parse_follow_up(reply.text)
            if clear is None:
                notes = "no usable reply"
            elif not keeps_meaning(query, clear, turns):
                clear, notes = None, "left out a name, a number or a 'not'"
            elif invents(query, clear, turns):
                clear, notes = None, "used a name or word nobody mentioned"
        trace.stages.append(
            StageTrace(
                name="follow_up",
                duration_ms=(perf_counter() - started) * 1000.0,
                hit_count=0,
                notes=notes,
            )
        )
        if clear is None:
            self._append_warning(trace, f"follow-up not written out: {notes}")
            return query, with_last_questions(query, turns)
        if clear != query:
            trace.read_as = clear
        return clear, clear

    def _rewrite_query(self, query: str, trace: QueryTrace | None = None) -> str:
        """Use the LLM to suggest a few additional retrieval terms."""
        started_at = perf_counter() if trace is not None else None
        try:
            messages = [
                ChatMessage(
                    role="user",
                    content=self.build_rewrite_prompt(query),
                )
            ]
            response = self.rewrite_llm.chat(messages)
            if trace is not None and started_at is not None:
                trace.stages.append(
                    StageTrace(
                        name="llm_rewrite",
                        duration_ms=(perf_counter() - started_at) * 1000.0,
                        hit_count=0,
                    )
                )
                self._accumulate_usage(trace, response.raw)
            return self.sanitize_rewritten_query(query, response.text)
        except Exception as exc:
            if trace is not None and started_at is not None:
                trace.stages.append(
                    StageTrace(
                        name="llm_rewrite",
                        duration_ms=(perf_counter() - started_at) * 1000.0,
                        hit_count=0,
                        notes="fallback_to_original_query",
                    )
                )
                self._append_warning(trace, f"query rewrite failed: {type(exc).__name__}: {exc}")
            print(f"[_rewrite_query] LLM call failed: {exc!r} — falling back to original query")
            return query

    @classmethod
    def sanitize_rewritten_query(cls, original_query: str, rewritten_query: str) -> str:
        """Append a small number of safe retrieval terms to the original query."""

        llm_tokens = cls._extract_rewrite_tokens(rewritten_query)
        if not llm_tokens:
            return original_query

        extra_tokens: list[str] = []
        for token in llm_tokens:
            normalized = token.casefold()
            if normalized in cls._REWRITE_STOPWORDS:
                continue
            if cls._is_suspicious_rewrite_token(token):
                return original_query
            extra_tokens.append(token)
            if len(extra_tokens) >= 8:
                break

        if not extra_tokens:
            return original_query
        return f"{original_query} {' '.join(extra_tokens)}"

    @classmethod
    def build_rewrite_prompt(cls, query: str) -> str:
        return cls._REWRITE_PROMPT_TEMPLATE.format(question=query)

    @classmethod
    def _resolve_source_id(cls, node_id: str) -> str:
        node_id = paper_of(node_id)
        if node_id.startswith("src:"):
            return node_id
        if cls._CHUNK_SUFFIX.search(node_id):
            base = cls._CHUNK_SUFFIX.sub("", node_id)
            return "src:" + base.split(":", 1)[1]
        return node_id

    @classmethod
    def _extract_rewrite_tokens(cls, rewritten_query: str) -> list[str]:
        return cls._REWRITE_TOKEN.findall(rewritten_query)

    @classmethod
    def _is_suspicious_rewrite_token(cls, token: str) -> bool:
        uppercase_after_first = sum(1 for char in token[1:] if char.isupper())
        return len(token) > 24 or uppercase_after_first > 4

    @staticmethod
    def _accumulate_usage(trace: QueryTrace, raw: dict) -> None:
        prompt_tokens = 0
        completion_tokens = 0

        usage = raw.get("usage")
        if isinstance(usage, dict):
            prompt_tokens += int(usage.get("prompt_tokens", 0) or 0)
            completion_tokens += int(
                usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
            )

        prompt_tokens += int(raw.get("prompt_tokens", raw.get("prompt_eval_count", 0)) or 0)
        completion_tokens += int(raw.get("completion_tokens", raw.get("eval_count", 0)) or 0)

        trace.prompt_tokens += prompt_tokens
        trace.completion_tokens += completion_tokens

    @staticmethod
    def _append_warning(trace: QueryTrace, warning: str) -> None:
        if warning not in trace.warnings:
            trace.warnings.append(warning)

    @classmethod
    def _append_failure_warnings(cls, trace: QueryTrace, labels: list[str]) -> None:
        for label in labels:
            cls._append_warning(trace, f"failure:{label}")

    @staticmethod
    def _dedupe_labels(labels: list[str]) -> list[str]:
        deduped: list[str] = []
        for label in labels:
            if label not in deduped:
                deduped.append(label)
        return deduped
