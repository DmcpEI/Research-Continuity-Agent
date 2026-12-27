# Architecture

## Overview

RCA is a local-first research knowledge system. Given a corpus of technical PDFs, it ingests documents into a dual-store, rewrites queries before retrieval, performs hybrid search, and generates grounded answers with source citations. The same application can now run against local Ollama or an OpenAI-compatible backend for both generation and embeddings.

```
PDF / Notes
    │
    ▼
IngestFlow
    ├── chunking (size=1200 chars, overlap=150)
    ├── metadata extraction (title, source ID, pages)
    ├── VectorStore  ← dense embeddings (via configurable client-backed embedding function)
    └── GraphStore   ← document registry + lexical indices (SQLite)
    │
    ▼
RetrieveFlow
    ├── vector search  ← approximate nearest-neighbour (ChromaDB)
    ├── graph keyword  ← FTS5 / BM25 over title/text (production)
    ├── like fallback  ← token-wise LIKE kept for reference/testing
    ├── term-match lexical rerank + dedup → ranked RetrievalBundle
    └── source expansion ← chunk → parent src: nodes
    ├── cross-encoder rerank ← reorder full merged candidate pool
    ├── reserve new-source slot ← last of top-k goes to an unseen paper
    └── named paper ← "the VLM survey" or a quoted title: its slots get its own passages (the last one by the names in the question), and all the other slots too when the question is about it alone;
                      a short name (AutoBag) brings a missing paper into the last free slot
    │
    ▼
GenerateFlow
    ├── query rewrite (inside GenerateFlow, optional)
    ├── retrieval via RetrieveFlow
    ├── prompt assembly (system + context chunks + query)
    ├── LLM generation (qwen3.5:4b locally or OpenAI-compatible in deployment)
    ├── citation extraction (_extract_citations)
    ├── source-ID resolution (chunk ID → parent src: node)
    ├── rerank gate (max rerank_score <= -3.47 → abstain before LLM call; not for a question about one named paper, of chosen sources, or about the user's own notes)
    ├── facts check (hedged replies only: a second LLM call lists what the reply gives)
    ├── abstention check (facts check or hedge rule + citation validity + retrieval confidence)
    └── grounding check → GeneratedAnswer(answer, citations, outcome, failure_labels)
    │
    ▼
Direct flow orchestration  (stateless per query)
```

Grounded chat is handled directly via `RetrieveFlow` and `GenerateFlow`. Multi-turn tool use is a separate agent loop (see "Agent loop" below).

---

## Layers

### IngestFlow (`rca/flows/ingest_flow.py`)

Entry point for adding documents to the knowledge base. Accepts a PDF path or folder.

1. **Parse** — extracts text and metadata from PDF with PDFium (`pypdfium2`, `rca/extractors/pdf_extractor.py`), from the file's bytes (given a path, PDFium kept a file it failed to load open), one page at a time under a process-wide lock (PDFium serves one thread at a time); a file PDFium cannot load raises `UnreadablePDFError` ("password-protected" when the file has an `/Encrypt` entry), which upload and `rca-ingest` report like a PDF with no text; a single page it cannot load counts as a page without text. Line ends, line-end hyphens (kept before a capital or digit, otherwise joined) and layout control characters are cleaned per page (`clean_page_text`). A table header spread over several lines, which PDF text breaks into pieces, is first replaced by one `Columns: a | b | ...` line rebuilt from word positions and drawn lines (`rca/extractors/table_headers.py`, step 41t); when the layout is unclear the text stays as it was. Each revision records its `text_extractor`; a PDF whose current text came from another extractor is re-read when it, or a copy of it, is added again. pypdf was replaced in step 24: it dropped the spaces between words when a subset font had a wide glyph at code 32 (docs/EVAL.md, "Words run together in PDF text") A paper's title is the printed one when a line of the first page matches the file name, and the file name otherwise (`rca/extractors/pdf_title.py`, step 61a).
2. **Chunk** — splits into overlapping text windows (`chunk_size`, `chunk_overlap` from settings). Each chunk records its pages (step 29) and, when it lies mostly in one, its `section` (step 37, `rca/extractors/sections.py`): `references` for a passage after a "References"/"Bibliography" heading line that reads like a bibliography (years and publication words such as "Proc.", "arXiv", "pp."), `appendix` after an appendix or supplementary heading that follows the references, `contents` for a page of dotted-leader lines. Body text records none. Sources added before step 37 have none until read again.
   A note's chunks also record what they are under (step 66b, `rca/extractors/note_sections.py`): "Dissertation › Week 7-8 › Work", from Markdown headings and, in a note without them, from lines that are a time ("Week 3", a date), stand over one, or stand over a list. No chunk goes over the start of a new week or day. The path is in the chunk's title, in what is embedded and in what the reranker reads; the stored text stays as it is. Notes added before step 66b get it when they are added again.
3. **Embed** — sends chunks through the configured embedding backend for dense vector embeddings
4. **Store (vector)** — writes embeddings to ChromaDB with chunk ID as document ID
5. **Store (graph)** — writes `paper` source node and `chunk` nodes to SQLite; registers edges

Node IDs follow the scheme defined in `rca/contracts/ids.py` — see [DATA_MODEL.md](DATA_MODEL.md).

**Sharing the machine with answers (step 33).** In the API, ingests (upload and fetch) run one at a time, and each waits until no answer is being written (`rca/api/scheduler.py`). The wait is at most 120 s once per stuck answer: after it times out, later ingests do not wait again until no answer is in progress. At most 4 ingests wait for their turn; another gets 429 ("busy, try again"), since each waiting request holds one of the server's worker threads. Ingesting a PDF reads it and calls the same Ollama for embeddings; six at once slowed every answer by 2 to 3 s. Answers are only counted, never queued: Ollama already writes one at a time. The Library sends files (PDFs, notes, experiments) one at a time with progress and Stop (which lets the file in flight finish, then sends no more); a file RCA refuses does not stop the others, an unreachable server does. `rca-ingest` (the CLI) does not go through the API and is not scheduled.

**Revisions and idempotent re-ingest.** Before writing, `IngestFlow` computes `file_sha256` and `content_sha256` (normalized extracted text; for a PDF, the text before table headers are rebuilt, `identity_text`, so a step that rewrites the text does not make a known paper look new; the hash of the rebuilt text, which step 41t stored, is looked up too) and resolves the logical source in this order (step 63f): the file's own path → a source whose current text is this one → for a PDF, an older version of a paper → the one source of its name and kind whose files are all gone (moved and changed) → new source. The result is one of three `IngestStatus` values:

- `unchanged` — the same content as the source's current revision; no chunk or vector writes. A renamed file (the old one is gone) or a second copy of a paper still records a revision row so alias lookups keep working. A copy of a paper's older text elsewhere (a backup) is also `unchanged` and records nothing, so the library keeps the current text (step 28). If the library holds another paper's text there by now, the older one is a paper of its own (step 63f).
- `updated` — same logical `source_id`, new content; `GraphStore.replace_source_chunks_atomic()` swaps the chunk set in one transaction, then stale vectors are deleted and new ones upserted. The same file (the path the current text was read from, or the name of the latest revision when that file is no longer there) going back to an older revision's text (A -> B -> A) is `updated`, as is a hash match whose source was removed (step 28), and a file or a copy of it whose current text came from another PDF extractor, which is read again (steps 24 and 41u).
- `created` — new logical source. A source keeps the files it was read from: while one of them is still there, another file of its name is another source (`run1/metrics.json` and `run2/metrics.json`, step 63f). Names are compared as written (accents and capitals aside). A file without a title is listed by its name, after as many folders as tell it from the others (`run2/metrics`). An upload has no folder, so a note or a run of its name is a newer version, either way round, unless two sources have that name; two PDFs are versions of one paper only if they share half of their text (`_is_version_of`: runs of 8 letters, those in both over those in either; versions had 0.92 and 0.98, and none of 3.1 million pairs of different papers more than 0.38), so another paper saved under the old name or path is a paper of its own, and so is one that was mostly rewritten. (Two short PDFs on one form can share more than half; saved at one path, the second counts as the first's new version.) Until the moved paper is added again its pages are not shown, because the file at its path is the other paper's. If a file's folder is not there (moved, or on a drive that is not connected), only the same name and text make it the same file: a second entry can be removed, a replaced text cannot be brought back. A path of the source's own always finds it, unless its text has since come from another file that is still there (files an older version merged come apart when they are added again). A source is never found by the id its name gives: when that id is taken by another file, the new source's id ends in a short hash of its name (step 61 review). A note or a run under another name is a source of its own even with the same text, unless the file the source was last seen at is gone, which was then renamed (step 62 review; a file whose folder is not there, such as one on a drive that is not connected, does not count as gone): as a mere copy, its text was lost when the first file changed or was removed.

Every non-`unchanged` ingest appends a row to `source_revisions`. Retrieval and eval operate on logical `src:` IDs and the latest active chunks; a citation also keeps the passages it cited, as stored (step 29, see GenerateFlow). Vector deletes fail closed on Chroma errors. The graph is the library and the vector store only ranks (step 28): a vector hit counts only if its graph node exists, and its title, text and metadata come from the graph, so a vector left behind by a failed delete or update is never served (skipped hits are counted in a trace warning). Removing a source flags it as not fully indexed, deletes its vectors, then its graph entry, so a failure part-way leaves it listed and flagged; removing it again or re-adding the file completes the job.

**Library care (step 62).** `/sources` marks a paper `outdated` when the revision that wrote its text names another `text_extractor` than this version's (or none) and its PDF is still there; `POST /sources/reread` ingests that PDF again, in an ingest's turn, and tells the ingest which source it is: a paper added before revisions existed has no path or hash to be found by, and was added a second time. In that turn it also checks that the paper is still there and that its file has the bytes it was read from (409 otherwise). `GET /library/backup` (`rca/store/backup.py`) zips the graph, the vectors, the experiments, the uploads and `settings.json`. The databases are copied with SQLite's backup call, so one that is being written is copied whole. The vector store is held still meanwhile: chunks waiting for Chroma stay where they are, and questions go on. The zip says where each part belongs, because the folders can be set apart.

**Settings changed in the app (step 62).** `rca/config/saved.py` keeps them in `settings.json` in the data directory and lays them over the environment's when the API starts. Only the API reads the file, so the command line and evals run on the environment that provenance records. A value takes effect at once: flows read the shared `Settings` at each use, clients get a new `keep_alive`, and the agent's tool list is rebuilt when file access changes.

### RetrieveFlow (`rca/flows/retrieve_flow.py`)

Hybrid retrieval over the dual-store. Called with a query string, returns a `RetrievalBundle`.

1. **Vector search** — top-k approximate nearest-neighbour over embeddings
2. **Graph keyword** — SQLite FTS5/BM25 query over node title and text to fetch lexical candidates on the production path
3. **Lexical rerank** — how many question terms the title and text contain, before merge (`rca/retrieval/terms.py`, step 35; the FTS query uses the same terms). Words match whole words only. Identifiers (a term with a digit or `+ - . _ /`) match as written in many ways: `YOLO+VLM` = `YOLO + VLM` = `YOLO–VLM`; 2-character ones (`V4`, `F1`, `3D`) and references (`Table 3`, `Fig. 2`) count; one of 8+ characters with letters and digits is found glued to the word before it (PDF text: "InSelfCheckoutEasy2"); numbers and `C++` only as written. In FTS, identifiers are prefixes (`"v4"*`), because the index keeps `._-+` inside tokens (`V4+DMA`, a sentence-final `V4.`). FTS cannot find glued words
4. **Merge** — deduplicates by node ID, scores merged by max, sorted descending
5. **Source expansion** — follows chunk → source edges and appends parent `src:` nodes
6. **Cross-encoder rerank** — reranks the merged candidate set with `cross-encoder/ms-marco-MiniLM-L-6-v2`. For each passage it reads the 480 characters that hold the most distinct question terms (`terms.query_window`, the identifier-aware matcher of step 35), starting at a sentence end just before them; a passage with none of the terms is read from its start (setting `reranker_input`: `window`, the default since step 36; `excerpt` reads the first 240 characters, `text` the whole passage). The rerank gate and the reserve floor have a threshold for each, because a window scores higher than an opening. It preserves the original retrieval score scale for downstream context selection. On a Mac the model runs on the CPU, not the GPU, whose memory grew with every new input size until reranking failed (step 47); elsewhere the library picks the device. The API loads the model at startup. If it cannot load or score, retrieval returns the hits unranked, `RetrievalBundle.rerank_error` is set, the answer carries the label `rerank_unavailable`, and `/status` warns that results are not reranked and the no-match gate is off; a failed load is retried at most once a minute, and the next successful rerank clears the warning
6a. **Back matter last** (step 37) — before truncation, hits whose `section` is `references` or `contents` go below every other hit, in their order, unless the question asks about references or citations ("cited", "references", "bibliography"; not a bare "reference", as in "reference frame"); the reserved slot (6b) skips them too, and so does 6d when it places a named paper's passages. Scores and the rerank gate are untouched.
6b. **Reserved new-source slot** — truncation to `limit` keeps the top `limit-1` hits as ranked and, when hit `limit` would repeat a paper already shown, gives the last slot to the best-ranked unseen paper with rerank score above the reserve floor (`RetrieveFlow.RESERVE_FLOORS`: `-2.0` on windows, `-6.0` on excerpts; `retrieval_reserve_min_rerank_score` overrides it); otherwise plain truncation (`reserve_new_source()`, setting `retrieval_reserve_new_source`). The top hit is never replaced by this slot, so the rerank gate's maximum is unchanged; the post-generation fused-score check can move up or down if the swapped-in or swapped-out hit holds the fused-score maximum (rare). With the reranker off or failing, hits carry no rerank score, so the floor does not apply, and the candidate pool is small enough that the slot rarely changes anything.
6c. **Named paper** — when the question names one paper by a short description ("the VLM survey", "the freight packing review": `the <1-5 words> survey|review|paper|benchmark|study`), and exactly one title holds every word of it or spells it with the initials of 3 to 5 consecutive title words, that paper's best-ranked hit takes the last slot if the top `limit` has none of it (`named_source()`, `keep_named_source()`). Generic words ("the other paper", "the new review") name nothing, and so does a number of up to three digits after a name when the title does not hold it ("the GPT-3 paper" for a paper on GPT-2; step 51); ties keep titles that hold the kind word; the slot skips the reserve floor (the question asked for that paper); it never replaces the only hit. Since step 21 the slot is filled by 6d, which also reaches a paper outside the reranked pool; this pooled hit is the fallback when the search inside the paper finds nothing.
6d. **Passages of a named paper** (step 21) — a question that names one paper, by a quoted title whose words are exactly a stored title's (`In the paper "<title>": ...`), with or without the arXiv number at the start or end of its file name (step 49; without it, a title of up to 3 words counts only when called a paper), or by 6c's description, gets that paper's own passages: the paper's slots in the top `limit` (the positions its hits hold, else the last one; never when `limit` is 1) are filled, in order, from a vector search restricted to the paper (`VectorStore.query(..., within=...)`), asked with the question minus the name (the whole question if nothing else is left). The last of two or more slots goes to the paper's best keyword match for the names in the question instead (steps 45 and 46: `name_terms()`, words with a digit or a capital that starts no sentence; `GraphStore.search_nodes(..., within=...)`), because rows of a table are mostly numbers, which the vector search ranks low. Everyday words are left out, as they find prose. Nothing changes when there are no such names, when the only ones are other papers the question names, or when that passage already has a slot. Other papers keep their slots, unless the question is about the named paper alone (6f). The search reads the paper's 20 nearest passages (`NAMED_PAPER_FETCH`), enough to get past a reference list that matches the question's words. The title in a question pulls a paper's title block and opening chunk to the top, while the passage that answers rarely holds the title; the search inside the paper also reaches a paper the candidate pool missed. A placed passage keeps its slot's fused score, is marked `named_paper` so `GenerateFlow`'s context filter keeps it, and gets a cross-encoder score on the full question. The cross-encoder does not choose within the paper: it ranked the answering passage lower than the vector search on QASPER (docs/EVAL.md, "Passages of a named paper").
6e. **Papers named by their short name** (step 38a) — a camel-case word in the question (a lower-case letter followed by a capital: AutoBag, SayPlan, JamPacker; not Open-World or GPT-2) that equals, in any case, the first word of exactly one title (after an arXiv number, if it starts with one) names that paper, unless chunks of more than 20 papers contain the word (`GraphStore.count_sources_mentioning`; a term such as LiDAR, not a name). Such a paper only comes in when it is missing from the top `limit`: its passage nearest the question minus the name (6d's search) takes the last slot that no other named paper holds, else the last slot of a paper holding several (never the first slot). A paper already in the top keeps its ranked passages: a search inside it read worse (step 38a). The placed passage gets no cross-encoder score, so it never moves the abstention gate. 6d's paper is placed first; named papers already in the top keep their slots whatever their order in the question.
6f. **A question about one paper alone** (steps 42 and 50) — then 6d's paper gets every slot (the last one by names, as in 6d) and hits of other papers are left out, so fewer than `limit` can come back. Until step 50 another paper kept the first slot when it ranked first, and its facts ended up in the answer. `asks_only_about()` says no, and the slots stay as in 6d, when the description matched by initials only or has a single word before "benchmark", "study" or "review" ("the user study"); when the question asks about several papers ("other recent papers", "related work", "my documents", "besides ..."); when it names another one (a short name, a second title or description); or when it holds a word, or two in a row, of another top-`limit` paper's title that at most two titles hold and the named paper's does not ("autobag", "dense packing"). `names_another_paper()` adds coined names (two capitals or more, such as RoboFlamingo) found in another paper's passage and in none of the named paper's. It is not asked when the question opens with the paper ("In the paper X: ...", "According to the X paper, ...", and since step 53 "Based on the X paper, ..." and "In the X paper's experiments, ..."), because the other names are then things in that paper, unless the question holds a comparison word ("compared", "than", "versus", "same", ...). References and contents passages only fill as many slots as the paper already held (one if it held none), unless the question asks about references. The same answer decides whether the rerank gate applies (step 8). It is a heuristic: a second paper called only "the one on ..." or by its authors is missed, and then that paper is left out. A description that matches the wrong title ("the Llama paper") now costs the whole context, where it left one passage before.
6g. **Column names for tables** (steps 43, 44 and 46) — a returned passage with rows of a table whose header is in the same passage or in one of the three before it gets `named_text`: its text with each number of those rows named ("ModelA: PSNR = 21.1, SSIM = 0.81"; `with_column_names()` in `rca/retrieval/table_rows.py`). Only when the header has exactly one distinct name per number column plus one for the rows, which in a one-line header must be a word such as Method or Dataset; it never crosses a caption, and past 3,600 characters the last tables of the passage stay as stored. `RetrievalHit.shown_text()` is what models read; `text` stays as stored, and ranking runs before this step.
6h. **Only chosen sources** (step 64) — `retrieve(..., within=<source IDs>)`, from `source_ids` of `POST /chat` and `/chat/stream`. No passage of any other source is returned. The searches themselves are limited (Chroma, its JSON fallback and the keyword search), so a chosen paper does not lose its place to others; the titles a question can name, and what makes a paper "missing" (6c to 6f), are those of the choice; a last check drops anything else. When up to `limit` are chosen, one that got no passage adds its nearest (or its opening one, when the search by meaning does not see it) on top of the others, for questions such as "How do they differ?", unless the question names the one it is about (6f), so up to `2 × limit - 1` can come back; the answer prompt then also holds their titles. The two score limits of `GenerateFlow` (a passage above 0.55, the rerank gate) do not apply to a choice: they tell whether a library holds an answer at all, and general questions about a chosen paper score below both. In Chroma, up to 10 sources are compared chunk by chunk, more go through its filter, and above 300 an unfiltered search ten times as long is tried first: the filter alone took 150 ms for one paper of 2,492 and 440 ms for 2,000. The answer prompt then holds nothing of the conversation, whose turns can hold facts and names of other papers. A follow-up is still written out from the turns in `messages`, so a client should send only those asked of the chosen sources, as the app does (`toApiHistory`). IDs that are not in the library find nothing and do not count, and an empty list is refused (422), so a client that lost its choice does not search everything.
6i. **Words selected in a paper** (step 66a) — `selection: {text, page, around}` of `POST /chat` and `/chat/stream`, with exactly one `source_ids`. The passages the words stand in (up to three, found by their letters and digits in the stored text, `parts_holding`, with the words around them because a few words can stand in many places) come first in the context; the search inside the paper, with the question and the words, fills the rest. No follow-up is written out and no rewrite is asked for: "this" is the selection. The prompt and the facts check get the words too. A paper that only the selected words name is not reported as missing.
6j. **The user's own notes** (step 66b, `rca/retrieval/own_notes.py`) — own is everything that is not a passage of a PDF: notes, experiments, repositories, and what is kept about a paper (highlights and "My notes", read from their tables for each question, with IDs such as `src:pdf/x#highlight-<id>`; no copy in the index). Given `asked`, the question in the user's own words, they are searched apart (10 passages, 20 for a question about the user) and then ranked together with the others: a few short notes do not get past the passages of many papers, and the keywords added to the query are those of papers. A question about the user ("did I", "my results"; not "how do I" or "my papers") reads up to seven own passages, those of a week it names first, and at most two of papers: of the paper it names, or the ones that rank above all notes. A highlight without a note counts only then. `scope` (`papers` or `notes`, of `POST /chat` and `/chat/stream`, not together with `source_ids`) leaves the others out; only a question that asks what papers *say* ("what does the literature report") is read as `papers`: "which papers are on the reading list" may be answered by a note. Without `asked` (agent, summaries, benchmarks) none of this runs. A note found by its own text, which can go over several weeks, is returned as its best passage.
7. **Edge collection** — gathers related edges for the returned nodes

**Ablation results** (hit@5 / hit@10, n=90 answerable pairs):

| Config | hit@5 | hit@10 |
|---|---|---|
| fts5-only (BM25 baseline) | 95.6% | 98.9% |
| vector-only (dense baseline) | 84.4% | 91.1% |
| vector + keyword (FTS5) | 84.4% | 91.1% |
| vector + keyword + expansion | 95.6% | 96.7% |
| full + query rewrite | 95.6% | 98.9% |
| production path (query-type aware) | 98.9% | 98.9% |

The important current result is that FTS5/BM25 outperformed the original production `LIKE` lexical path strongly enough that the lexical backbone was migrated. On the 2026-10-02 run, the production path (rewrite skipped for proper nouns, query type passed to retrieval) is the best configuration; expansion still provides most of the hybrid lift over dense retrieval alone.

### GenerateFlow (`rca/flows/generate_flow.py`)

Grounded answer generation with citation enforcement.

0. **Write a follow-up out** (step 63c, `rca/flows/follow_up.py`) — only with a conversation, and not for a long question without a word that points back: one call to the rewrite model turns "What are its limits?" into "What are the limits of SayPlan?", from the last exchange, and the one before it when the last question does not say what it is about or the new one compares ("How do the two differ?", `recent_turns`). The app sends with each earlier question how it was read (`messages[].read_as`), so "Shorter please" stands for the question it repeated. Everything after it uses that question; the answer prompt also gets the user's own words, because "Shorter please" is written out as the question before it. The reply is checked in code. It is not used if a name, a number or a "not" the user typed is gone, if it names something nobody mentioned, if it uses one of the telling words of the prompt's own examples (`EXAMPLE_WORDS`), or if the call fails; the user's last questions and this one are then searched together (this one alone when it holds a name or says what it asks about, "what about moo?"), with a warning in the trace. A name is known by its capitals or digits; one typed in small letters is known when the conversation writes it like a name, or by its place ("what about moo?"). A changed question is in `trace.read_as`, and the chat shows it as "Read as: ..."
1. **Classify + rewrite query** — a lightweight classifier can skip rewrite for proper-noun queries; conceptual and hybrid queries still derive a dense keyword query before retrieval
2. **Retrieve** — calls `RetrieveFlow.retrieve()`
3. **Assemble context** — formats retrieved hits into the prompt context block. Each block carries the hit's full node text (`RetrievalHit.shown_text()`: up to one chunk, with column names on table rows whose header is clear, 6g); the 240-character `excerpt` is for display (and for the cross-encoder only with `reranker_input=excerpt`). The post-generation support check reads the same full text.
4. **Prompt** — context blocks are numbered (`[n] Title (cite as [[n]])`) and the system prompt asks for `[[n]]` after every factual claim; copying full ids was about a third of the tokens the model wrote (step 25). For a concise or detailed answer one more line follows the reminder (`GenerateFlow.LENGTH_INSTRUCTIONS`, step 34): at most three sentences, or every relevant detail in at most about 250 words. The length comes from `ChatRequest.answer_length`, else `RCA_ANSWER_LENGTH` (default balanced, which adds nothing); `/status` reports the default so the chat's picker can show it
5. **Generate** — calls the configured generation backend
6. **Extract citations** — `[[n]]` becomes the id of block n (a number with no block becomes an id that matches nothing), then parses inline citation markers from the text. Only passages the model was shown count (step 59): every other marker is removed, and when a statement loses its only source that way the answer is `unverified` with the label `unresolved_citation`; a reply with no valid citation left is refused (`invalid_citation`)
7. **Resolve source IDs** — strips `:NNNN` suffix and resolves chunk IDs to parent `src:` nodes unconditionally
6k. **Whose words** (step 66b) — when an own passage is in the context, every block is headed "The user's own note: ..." or "Paper: ...", and the prompt says that "I" is the user, to write "you noted", and that the later of two notes holds; without one the prompt is what it was. When the question names a week and no block is of it, the prompt says so. An own passage at the top lowers the rerank gate to -7. A highlight or note on a paper is cited as that paper, with its page, `under` and `note`.
7b. **Keep the cited passages** (step 29) — each paper citation gets `passages`: for every context block the reply cited, its id, its text as stored (without 6g's column names, which the model may have read), that text's SHA-256, its page range (PDFs read since step 29) and its revision id. A cited id that was not a context block is not kept. The chat saves them with the answer; `POST /passages/check` later says whether each passage is `same`, `changed` (the id now holds other text: ids are positions and are reused when a file is read again) or `removed`, comparing text hashes, not revisions.
7c. **Show a cited passage on its page** (step 60) — `POST /passages/locate` looks for the passage's own letters and digits in the PDF (`rca/extractors/pdf_pages.py`), so spacing, hyphens and page numbers do not matter, and returns the page sizes and boxes as fractions of the page. With a `quote` only that sentence is boxed; if it is not found, the whole passage is. `found` is empty when less than half of the passage is in the PDF. Text cropped out of sight inside a figure is left out, as it is when a paper is read (`rca/extractors/pdf_visible.py`, step 60a): some papers hold a whole earlier draft of the page there. `GET /source-pages/{id}` gives the page sizes alone, for a paper opened from the Library (step 63d). `GET /source-words/{id}?page=n` gives the words of a page in reading order with their boxes, two for a word cut at a line end (step 66a): the reader selects with them (`frontend/src/components/viewer/wordSelection.ts`), because the browser's own selection over an invisible text layer went more than 10 words wrong in a quarter of the drags that ended between lines or beside a column. `GET /sources/{id}/pages/{n}` draws a page as PNG, sharper with `scale` (1 to 4), and `GET /source-text/{id}` returns the stored text of a note, an experiment, or a paper whose file is gone, with `is_markdown` for a note the page can format (step 63e). A PDF is served when it is under the filesystem root or is a file RCA read that source from.
8. **Abstention gates** — before generation, a cross-encoder score floor abstains when retrieval found nothing related (`RetrievalBundle.top_rerank_score()`, the best rerank score of the reranked pool and the returned hits, <= -3.47 on windows or -7.0 on excerpts, `GenerateFlow._RERANK_ABSTENTION_THRESHOLDS`; a named paper's passages can replace the hit that held the pool's best, label `low_rerank_score`; since step 19 it is not an unanswerable detector, the model and, for hedged replies, the facts check are). Since step 48 it does not apply when the question is about one named paper (6f) whose passages were found (`RetrievalBundle.about_named_paper`): something related is there, and rows of a table score as low as unrelated text; after generation, a reply that hedges ("the context does not contain ...", `rca/flows/facts_check.is_hedged`) goes to the facts check: a second call with the chat model lists the statements in it that give what the question asks for, and none means RCA declines (`facts_check_no_answer`). If the check is off (`RCA_FACTS_CHECK_ENABLED=false`) or fails (`facts_check_failed`), a hedged reply declines only when its citation fails or retrieval is weak. Independently, an invalid or unsupported citation, or a missing citation with weak retrieval, also declines. Prompt and measurements: docs/EVAL.md, "Answer classifiers"
9. **Outcome** — every reply carries exactly one `AnswerOutcome`; `failure_labels` say why:
   - `answered`: the answer cites retrieved context and passes the citation check (the cited ID resolves to a retrieved hit and the answer shares content words with the cited text). This is a citation check, not proof that each claim is supported.
   - `partial` (step 22): as `answered`, but the reply hedges (`is_hedged`) and the facts check found a stated gap (status `partial`), or, with the check off or failed, the hedge rule alone kept it: the reply itself says part of what was asked is not in the papers. The chat's line above the answer says so in words. A hedged reply the facts check finds complete (facts, no stated gap) stays `answered`, because the hedge rule also matches plain descriptions ("documents that do not contain a label"), unless it opens with the gap (step 42a, `opens_with_gap`): the reply starts with "[Based on] the [provided] context/text" and says there that something is missing, without answering in the same sentence ("but", "however") or missing only one form of the answer ("a single figure"). The check's small model often calls such replies complete. That line states what the reply says, not that it is incomplete (docs/EVAL.md, "A reply that says part is missing").
   - `unverified`: an answer is shown without a citation (`missing_citation`) on strong enough retrieval, or one of its statements cites something the model was not shown (`unresolved_citation`, step 59). A reply whose citations fail the check (`invalid_citation`, `unsupported_claim`) is refused, not shown.
   - `not_found`: RCA declined, either at a gate before generation (`empty_retrieval`, `empty_context`, `low_rerank_score`) or after it (step 8). After generation the model's own words are shown only when it declined itself (a hedged reply) and its citations passed the check; otherwise the reply is replaced (step 27): a rejected reply by "The passages I found don't support an answer, so I'm not showing the one I drafted.", anything else (uncited on weak retrieval, an uncited or failed hedge, an empty reply) by "I couldn't find evidence for this in your knowledge base." The rejected text is not kept in the answer, the conversation history or the trace.
   - `conversational`: the question was about the chat itself, so retrieval was skipped.

   `grounded` and `abstained` are derived from the outcome (`answered` or `partial`, and `not_found`) and are still present in API payloads and eval artifacts. `/chat` returns `outcome`; the chat turns it into one line above the answer ("Cites 3 passages from 1 paper.", "Your library does not answer this."), which says what was checked and no more. A client that does not know an outcome falls back to `grounded`. A failed request is marked `error` by the client only.

   **Cut off (step 31).** `cut_off` sits next to the outcome: the answer call stopped at the token limit (`num_predict` 512; Ollama `done_reason: "length"`, OpenAI-style `finish_reason: "length"`), so the shown text may end mid-sentence. It is set only when the model's own words are shown, never on RCA's refusal or fallback text, and does not change the outcome: what the reply does say is still checked and cited. `/chat` and the stream's final event return it, the answer shows "This answer was cut off at the length limit, so it may be incomplete.", and the agent adds the trace warning "final answer cut off at the token limit".

   **Read as (step 54).** `named_paper` holds the description in the question that named a paper ("the VLM survey") and the title of the paper it was matched to, when that paper is in the hits; otherwise it is null. A description can match a paper that was not meant, and no rule tried so far tells the two apart (step 52), so the answer shows `"the VLM survey" read as: <title>`, refusals included. A quoted title and a short name (AutoBag) match exactly and are not shown. The words are those of the question as searched, after the rewrite. Only one description per question is used, so only one is shown. Agent mode does not return it.

   **Missing papers (step 55).** `missing_papers` lists the papers a question names ("the GPT-4 paper") that no stored title matches, or only as another version ("GPT-2"); the answer shows `No paper title in your library matches "the GPT-4 paper".` Only names that look coined count (GPT-4, BERT, SayCan); an author ("the Geng paper") or a paraphrase may be right although the title says neither, and venues and field acronyms are skipped. A title often omits the paper's own name (MoMa-LLM), so a name is left out when a stored paper has it in 15 chunks, or in 3 with one of them among its first two (`GraphStore.is_introduced`). The line speaks of titles and does not claim that the paper is absent.

**QueryTrace observability.** Each query builds a single in-memory `QueryTrace` that records the seven pipeline stages: `llm_rewrite`, `vector_search`, `graph_search`, `score_merge`, `expand_sources`, `cross_encoder_rerank`, and `llm_generate`, plus `facts_check` when a hedged reply is checked. The trace is attached to the returned `GeneratedAnswer` (and nested `RetrievalBundle` during retrieval), while persistence stays outside the core flows; the evaluation harness writes per-query trace files under `eval/results/traces/`.

### SummaryFlow (`rca/flows/summary_flow.py`)

Writes the summary of one paper, when asked (step 66). `POST /paper-summary` takes a `source_id` and uses the default model for answers; it answers 409 while a summary is being written and 502 with the reason when the model gave nothing usable.

1. **Passages** — the first three and the last two of the body (no references or appendix), and three found in this paper for each of the five fields (`RetrieveFlow.retrieve(within=...)`), in reading order.
2. **One call**, constrained to JSON: problem, approach, evaluation, results, limitations, each a list of at most two statements with the passages they come from.
3. **Check** — the code decides which passages a statement stands on, not the model, which often names the passage before or after the right one. They must hold every number of the statement, in any of its forms (85% and 0.85, 800K and 800,000, 5 and five), and at least half its content words; otherwise the statement is left out. The numbers of tables, figures and references do not count. A sentence saying that nothing is stated is left out too. This does not catch a wrong unit, a lost "not", or a right number given to the wrong thing: see [EVAL.md](EVAL.md), "Summary of a paper".

An empty field means that the passages that were read do not state it. The summary is kept with its passages, their pages and hashes, so the page can say when the paper was read again since.

**What the user keeps about a paper.** `GET` and `PATCH /paper-work/{source_id}`: reading status (none, to read, reading, read) and notes (at most 100,000 characters). They are kept by source ID in `paper_work`, so they survive a new version of the paper, are in the backup, and go when the paper is removed. Answers use the notes too (6j).

**Highlights (step 66a-2).** `GET /highlights/{source_id}`, `POST /highlights`, `PATCH` and `DELETE /highlight/{id}`. The app sends the place (first and last word, counted as `/source-words` counts them) and the words it saw; the server reads the words from the PDF itself and refuses (409) when they differ. Where a highlight is now is worked out on every look and never written over the place first kept (`rca/extractors/marks.py`): the kept place while the text of the PDF is unchanged; otherwise the one place that has the words with at least 45% of the 60 words around them (75% for a mark under 40 letters) and is clearly the likest. When none is, or when a passage printed twice has lost a copy, `place` is null and the reader says that the words are not found any more. `is_pdf_read` is false when the PDF is gone: then nobody can say. `/source-words` and `/highlights` both give `file_version`; when they differ, the PDF was replaced while it was open, and the reader draws no highlights and says so. Answers use highlights too (6j); the page they give is worked out in the same way, and a highlight whose words are gone is said to be of an earlier version.

**Conversations (step 67a).** `GET /conversations` (all of them, with an `ETag`), `PUT` and `DELETE /conversations/{id}`; kept in `conversations` and `messages` (`rca/store/conversations.py`), so they are in the backup. One row a message, as the app sent it: windows that ask in one conversation at the same time add to it. A message sent again goes to the end, and the app sends an answer with its question, so each answer stands under its own. The app (`frontend/src/hooks/useLibrary.ts`) compares what it shows with what the library confirmed and sends the difference; it reads the list at the start and when its window gets the focus. The browser keeps only what is not confirmed yet, so what earlier versions kept there is taken over like any other unsent conversation, and leaves the browser when the library has it. Of a deleted conversation only the ID stays: a copy that a browser kept from before is refused (410), a window that asks on in it sends it whole again. What was asked in Tasks is not kept.

### GraphStore (`rca/store/graph_store.py`)

SQLite-backed structured store. Three responsibilities:

- **Document registry** — tracks all ingested sources with metadata and provenance
- **Keyword search** — BM25 over an SQLite FTS5 virtual table (`nodes_fts`) for the production lexical path, over the library or inside one source
- **Historical baseline** — token-wise `LIKE` search retained as `search_nodes_like()` for reference/testing and comparison against the earlier implementation
- **Entity graph** — nodes (papers, chunks, notes, experiments) and typed edges (contains, references, cites, related_to)

See [DATA_MODEL.md](DATA_MODEL.md) for node kinds, edge kinds, and ID patterns.

### VectorStore (`rca/store/vector_store.py`)

ChromaDB-backed dense retrieval index. Stores chunk embeddings with chunk IDs as document keys. Queried by the RetrieveFlow for approximate nearest-neighbour search. Embeddings now flow through a small configurable wrapper, so the same store boundary can use the default local Ollama models or an OpenAI-compatible embedding endpoint.

Failure and recovery: every call tries Chroma. If a call fails (usually the embedding server is down), that call is served from a JSON bag-of-words store and the store reports `json` with a warning in `/status` and the UI; the next successful call clears it, with no restart. Chunks written while degraded go to the JSON file, which is on disk and survives a restart, and are copied into Chroma 64 per successful call (`/status` reports how many are waiting); a chunk Chroma rejects as invalid (`ValueError`/`TypeError`) is moved to `<collection>.rejected.json`, while any other error keeps it pending. Deletes drop pending copies first and then go to Chroma (failing closed), under the same lock as the copy. Without `chromadb` installed, the JSON file is the whole index. `fallback_events` counts degraded calls; eval provenance uses it to flag runs that degraded and recovered.

---

### Agent loop (`rca/agent/loop.py`, `rca/agent/tools.py`)

`AgentLoop` runs a multi-turn tool-calling conversation (up to 10 LLM turns). `ToolRegistry` exposes a native `search_knowledge_base` adapter, which shares chat's `RetrieveFlow` and vector store, plus read-only MCP tools: filesystem (`list_directory`, `read_text_file`, `search_text`) sandboxed to `RCA_FILESYSTEM_ROOT`, and experiments (`list_runs`, `get_run`).

Path guards in `ToolRegistry.call` redirect filesystem calls that cannot work without touching the MCP server: a knowledge-base source ID used as a path (`src:...`/`chk:...`, also in `[[...]]` form) gets guidance to answer from the search excerpts and cite the source, and a `.pdf` path is pointed at `search_knowledge_base`. Both report status `error`, so the agent benchmark counts them as invalid calls; the model only sees the guidance text. Stop reasons: `final_answer`, `empty_final_answer`, `unparsed_tool_call`, `clarification_needed`, `max_iterations`, `fallback_no_tools`, `error`.

### Model picker

Models are read live from the backend (`/api/tags` for Ollama), so each machine sees its own list. Embedding-only names (`embed`, `bge`, `e5`, `gte`, `nomic-embed`) are excluded, the rest are ranked for text retrieval and synthesis (instruction-tuned and text families first; multimodal models stay as compatible candidates), and `RCA_MODEL_RECOMMEND_INCLUDE`, `RCA_MODEL_RECOMMEND_EXCLUDE` and `RCA_MODEL_RECOMMEND_PREFERRED` override the ranking. A model measured to write its thinking into the answer (`qwen3:4b`, 75 of 89 saved answers; no other) is never recommended by its name alone, also not when it is in use; its tooltip says why (step 63f). The picker groups them into "Recommended for RCA" and "Other compatible".

## Why two stores?

| Store | Role | Why not the other |
|---|---|---|
| ChromaDB | Semantic retrieval — approximate nearest-neighbour over dense embeddings | SQLite lexical indices can't do semantic similarity |
| SQLite | Document registry, keyword search, graph traversal, provenance | ChromaDB has no structured query, no graph, no foreign keys |

Each store has a distinct function. The graph is not decorative — it enables chunk-to-source resolution, structured traversal for related content, and provenance tracking that vector search cannot provide.

---

## Data flow for a query

```
User query
    │
    ├─ GenerateFlow._rewrite_query(query) → rewritten_query
    │
    ├─ VectorStore.query(rewritten_query, limit=10)        → vector_hits
    ├─ GraphStore.search_nodes(rewritten_query, limit=10)  → keyword_hits (FTS5 production)
    ├─ GraphStore.search_nodes_like(query, limit=10)       → like_hits (reference only)
    ├─ term-match lexical rerank over title/text           → rescored_hits
    ├─ RetrieveFlow._expand_to_sources(...)                → source_hits
    │
    ├─ merge(vector_hits, rescored_hits, source_hits) → RetrievalBundle
    │
    ├─ GenerateFlow.generate_answer(query)
    │       ├─ format context from bundle.hits
    │       ├─ LLM(system_prompt + numbered context + query) → raw_answer
    │       ├─ _expand_numbered_citations(raw_answer, context_hits) → answer with ids
    │       ├─ _extract_citations(answer, bundle) → citations
    │       ├─ abstention gate → optional no-answer result
    │       └─ GeneratedAnswer(answer, citations, outcome)
    │
    └─ UI / API response with inline citations
```

---

## Settings

All configuration via environment variables with `RCA_` prefix. See `.env.example` for full list.

Key settings:

| Variable | Default | Description |
|---|---|---|
| `RCA_CHUNK_SIZE` | 1200 | Characters per chunk |
| `RCA_CHUNK_OVERLAP` | 150 | Overlap between chunks in characters |
| `RCA_LLM_BACKEND` | ollama | Backend selector for chat, tool use, and embeddings |
| `RCA_ENABLE_FILESYSTEM_TOOLS` | true | Enable or disable filesystem MCP tools in the agent loop |
| `RCA_ENABLE_DOWNLOADS` | true | Allow `POST /sources/fetch`; off, it answers 403 and looks nothing up |
| `RCA_EMBEDDING_MODEL` | nomic-embed-text | Ollama embedding model |
| `RCA_GENERATION_MODEL` | qwen3.5:4b | Ollama generation model |
| `RCA_AGENT_MODEL` | qwen3.5:4b | Ollama model for the tool-using agent loop |
| `RCA_EMBEDDING_BASE_URL` | http://localhost:11434 | Ollama embedding base URL |
| `RCA_LLM_BASE_URL` | http://localhost:11434 | Ollama chat base URL |
| `RCA_OPENAI_BASE_URL` | https://api.openai.com/v1 | OpenAI-compatible base URL |
| `RCA_FILESYSTEM_ROOT` | current directory | Root exposed to filesystem MCP tools when enabled |
| `RCA_GRAPH_DB_PATH` | .rca/graph.sqlite3 | SQLite graph store path |
| `RCA_VECTOR_DIR` | .rca/vectors | ChromaDB persist directory |
