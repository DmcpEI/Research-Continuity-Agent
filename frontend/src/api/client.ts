// A passage the answer cited, as the library stored it (step 29). Saved with the answer, so it
// still shows after the paper is read again or removed.
export type ApiCitedPassage = {
  node_id: string;
  text: string;
  text_sha256: string;
  page_start?: number | null;
  page_end?: number | null;
  revision_id?: string | null;
  // Of the user's own passages: the week or topic it is under, and their note on a highlight, whose
  // words are `text`.
  under?: string | null;
  note?: string | null;
};

/** Where a question looks: only in papers, or only in what the user wrote. Without one, in both. */
export type Scope = 'papers' | 'notes';

export type ApiCitation = {
  source_id: string;
  title: string;
  excerpt: string;
  passages?: ApiCitedPassage[]; // absent from answers saved before step 29
};

export type PassageStatus = 'same' | 'changed' | 'removed';

// Mirrors AnswerOutcome in rca/flows/generate_flow.py.
export type AnswerOutcome =
  | 'answered'
  | 'partial'
  | 'unverified'
  | 'not_found'
  | 'conversational';

// A description in the question ("the VLM survey") and the title of the stored paper it matched.
export type NamedPaper = { description: string; title: string };

/** What is asked of the experiment runs. Names of values are those of the files. */
export type RunsQuery = {
  kind: 'best' | 'list' | 'compare' | 'average' | 'count';
  measure: string | null;
  order: 'highest' | 'lowest' | null;
  where: { field: string; op: '=' | '!=' | '>' | '>=' | '<' | '<='; value: string }[];
  runs: string[]; // source IDs; none: all
  show: string[];
  unfinished: boolean; // also runs that failed or are still going
};

export type ApiRuns = {
  /** `measures`: what was measured, as it is shown. */
  runs: { id: string; name: string; measures?: Record<string, string> }[];
  fields: { name: string; values: string[]; is_measure: boolean }[];
};

export type ApiChatResponse = {
  answer: string;
  citations: ApiCitation[];
  outcome?: AnswerOutcome; // absent from servers older than the outcome field
  grounded: boolean;
  failure_labels?: string[];
  cut_off?: boolean; // the model stopped at the token limit (absent from older servers)
  named_paper?: NamedPaper | null; // how a description in the question was read (step 54)
  missing_papers?: string[]; // papers the question names that no stored title matches (step 55)
  runs_query?: RunsQuery | null; // what was asked of the user's runs, when code answered (step 68)
  model?: string;
  trace: Record<string, unknown> | null;
};

export type ApiChatMessage = {
  role: 'user' | 'assistant';
  content: string;
  read_as?: string; // how the server read this question (trace.read_as of its answer)
};

export type ApiAgentToolCall = {
  tool_name: string;
  input: Record<string, unknown>;
  output: string;
  status: string;
  duration_ms: number;
};

export type ApiAgentTrace = {
  query: string;
  iterations: number;
  tool_calls: ApiAgentToolCall[];
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  total_latency_ms: number;
  stopped_reason: string | null;
  warnings: string[];
};

export type ApiAgentResponse = {
  answer: string;
  trace: ApiAgentTrace;
  error: string | null;
  model?: string;
};

export type ApiAgentModelsResponse = {
  models: string[];
  current: string;
  // null: Ollama could not be asked whether the current model can call tools.
  current_capable?: boolean | null;
};

export type ApiSourceSummary = {
  id: string;
  title: string;
  kind: string;
  chunk_count: number;
  latest_path: string | null;
  content_sha256: string | null;
  latest_revision_created_at: string | null;
  // Absent from older servers: when the source was first added, and a paper whose PDF is gone.
  added_at?: string;
  file_missing?: boolean;
  // An ingest wrote the graph but did not finish; absent from older servers.
  incomplete?: boolean;
  // PDFs only: pages with no text layer (scanned), which RCA cannot search.
  page_count?: number | null;
  pages_without_text?: number | null;
  // Read by another version of the PDF reader, with its PDF still there (step 62).
  outdated?: boolean;
  // What the user keeps about a paper (step 66); absent from older servers.
  reading_status?: string;
  has_notes?: boolean;
  highlight_count?: number;
  // What a reference to a paper needs (step 74a); null when nothing is kept, absent from older servers.
  reference?: ApiReference | null;
  // A note whose file is RCA's own: it can be written in here (step 72d).
  can_be_edited?: boolean;
};

/** The details of a paper; "" for what is not known. */
export type ApiReference = {
  type: 'article' | 'inproceedings' | 'book' | 'incollection' | 'thesis' | 'report' | 'misc';
  title: string;
  /** "Family, Given"; without a comma or in braces, the name of an institution. */
  authors: string[];
  year: string;
  venue: string;
  volume: string;
  number: string;
  pages: string;
  publisher: string;
  doi: string;
  arxiv: string;
  url: string;
  /** What BibTeX and \cite name it by. */
  key: string;
};

export type LabelList = 'highlight' | 'reading' | 'question' | 'idea' | 'decision' | 'template';
export type LabelColour = 'orange' | 'purple' | 'green' | 'pink' | 'teal' | 'indigo' | 'brown' | 'grey';

/** A highlight category, a status or a template that can be chosen; its name is the user's (step 66a-3). */
export type ApiLabel = {
  id: string;
  name: string;
  /** How many highlights, papers or entries have it. */
  used: number;
  /** Of a highlight category. */
  colour?: LabelColour;
  /** Of a question, an idea or a decision: what the status counts as. */
  means?: EntryStatus;
  /** Of a template: what a note starts with; {date} stands for the day. */
  text?: string;
};

/** Each list in the user's order. */
export type ApiLabels = Record<LabelList, ApiLabel[]>;

export async function getLabels(): Promise<ApiLabels> {
  return parseJson<ApiLabels>(await fetch('/api/labels'));
}

export async function addLabel(of: LabelList, label: { name: string; colour?: LabelColour; means?: EntryStatus; text?: string }): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson(`/api/labels/${of}`, 'POST', label));
}

/** `place`: in its list, from 0. */
export async function changeLabel(
  of: LabelList,
  id: string,
  change: { name?: string; colour?: LabelColour; place?: number; text?: string; text_before?: string },
): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson(`/api/labels/${of}/${id}`, 'PATCH', change));
}

/** `to`: what everything that has it gets instead; '' for a paper without a status. */
export async function removeLabel(of: LabelList, id: string, to?: string): Promise<{ id: string }> {
  const query = to === undefined ? '' : `?${new URLSearchParams({ to })}`;
  return parseJson<{ id: string }>(await fetch(`/api/labels/${of}/${id}${query}`, { method: 'DELETE' }));
}

/** Words marked in a paper (step 66a-2). */
export type ApiHighlight = {
  id: string;
  /** The ID of its category. */
  kind: string;
  note: string;
  text: string;
  /** Where they are now, or were when they are not found any more. */
  page: number;
  /** Pages from 1, words from 0 as in getPageWords; null when they are not found in the PDF. */
  place: { first_page: number; first_word: number; last_page: number; last_word: number } | null;
  created_at: string;
};

/** Without its PDF nobody can say whether the words are still in it. */
export type ApiHighlights = {
  highlights: ApiHighlight[];
  is_pdf_read: boolean;
  /** Places go only with the words of the same file (see getPageWords). */
  file_version?: string | null;
};

export type ApiStatement = { text: string; passages: ApiCitedPassage[] };

export type ApiPaperSummary = {
  // problem, approach, evaluation, results, limitations; an empty one is not stated.
  fields: Record<string, ApiStatement[]>;
  model: string;
  created_at: string;
};

/** `reading_status`: the ID of one; '' is none. */
export type ApiPaperWork = { reading_status: string; notes: string; summary: ApiPaperSummary | null; is_being_summarised: boolean };

export type ApiRevision = {
  revision_id: string;
  source_id: string;
  revision_number: number;
  ingest_status: string;
  path: string;
  ingest_name: string;
  title: string;
  file_sha256: string | null;
  content_sha256: string;
  metadata: Record<string, unknown>;
  created_at: string;
};

export type ApiSourceDetail = {
  id: string;
  title: string;
  kind: string;
  text: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
  chunk_count: number;
  revisions: ApiRevision[];
};

export type ApiStatus = {
  papers: number;
  chunks: number;
  backend: string;
  model: string;
  ollama_connected: boolean;
  // Optional so the UI keeps working against an older API without these fields.
  vector_backend?: string;
  warnings?: string[];
  answer_length?: AnswerLength;
};

export type ApiModelsResponse = {
  models: string[];
  current: string;
  recommended: ApiModelOption[];
  other: ApiModelOption[];
};

export type ApiModelOption = {
  name: string;
  recommended: boolean;
  score: number;
  reasons: string[];
};

export type ApiIngestResult = {
  source_id: string;
  chunk_ids: string[];
  node_count: number;
  edge_count: number;
  revision_id: string | null;
  ingest_status: string;
  metadata: Record<string, unknown>;
};

// A failed API call: `detail` is the server's own message (FastAPI's `detail`), for showing to people.
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
    body: string,
  ) {
    super(`API ${status}: ${body}`);
    this.name = 'ApiError';
  }
}

async function parseJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const text = await response.text();
    let detail = text;
    try {
      const parsed: unknown = JSON.parse(text);
      if (parsed && typeof parsed === 'object' && typeof (parsed as { detail?: unknown }).detail === 'string') {
        detail = (parsed as { detail: string }).detail;
      } else {
        // What the server says of a field that it does not take.
        const wrong = (parsed as { detail?: { loc?: unknown[]; msg?: unknown }[] } | null)?.detail;
        if (Array.isArray(wrong) && wrong.every((one) => typeof one?.msg === 'string')) {
          detail = wrong.map(({ loc = [], msg }) => `${loc.slice(1).filter((part) => typeof part === 'string').pop() ?? 'request'}: ${msg}`).join('. ');
        }
      }
    } catch {
      // Not JSON: keep the raw text.
    }
    throw new ApiError(response.status, detail, text);
  }
  return (await response.json()) as T;
}

export async function getStatus(): Promise<ApiStatus> {
  const response = await fetch('/api/status');
  return parseJson<ApiStatus>(response);
}

export async function getSources(): Promise<ApiSourceSummary[]> {
  const response = await fetch('/api/sources');
  return parseJson<ApiSourceSummary[]>(response);
}

export async function getSource(id: string): Promise<ApiSourceDetail> {
  const response = await fetch(`/api/sources/${id}`);
  return parseJson<ApiSourceDetail>(response);
}

export async function deleteSource(id: string): Promise<{ deleted: string; file_deleted?: boolean }> {
  const response = await fetch(`/api/sources/${id}`, {
    method: 'DELETE',
  });
  return parseJson<{ deleted: string }>(response);
}

export type ChatStage = 'retrieving' | 'generating' | 'checking';

export type AnswerLength = 'concise' | 'balanced' | 'detailed';

/** Words selected in a paper that a question is about; `around`: with some before and after them. */
export type SelectedWords = { text: string; page: number; around: string };
export type AboutWords = SelectedWords & { sourceId: string };
/** The most a question can hold; the server refuses more. */

export type ChatStreamOptions = {
  selection?: SelectedWords; // only with the one source it was made in
  // Step 34: added to the prompt by the server; left out, the server's default applies.
  answerLength?: AnswerLength;
  onStage?: (stage: ChatStage) => void;
  // Answer from these sources only; none means the whole library.
  sourceIds?: string[];
  scope?: Scope;
  // Pieces of the draft answer while the model writes it; the final payload can still differ.
  onToken?: (text: string) => void;
  signal?: AbortSignal;
};

/**
 * Asks a question over `/api/chat/stream`: `onStage` hears each step as the server starts it,
 * `onToken` each piece of the draft answer, and
 * the promise resolves with the same payload `/api/chat` returns. Aborting `signal` stops the
 * request; the server then stops at its next step.
 */
export async function getRuns(): Promise<ApiRuns> {
  return parseJson<ApiRuns>(await fetch('/api/runs'));
}

export async function compareRuns(query: RunsQuery, sourceIds?: string[]): Promise<ApiChatResponse> {
  return parseJson<ApiChatResponse>(
    await fetch('/api/runs/compare', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, ...(sourceIds ? { source_ids: sourceIds } : {}) }),
    }),
  );
}

export async function sendChat(
  query: string,
  conversationId?: string,
  model?: string,
  messages: ApiChatMessage[] = [],
  options: ChatStreamOptions = {},
): Promise<ApiChatResponse> {
  const response = await fetch('/api/chat/stream', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      query,
      conversation_id: conversationId ?? null,
      model: model ?? null,
      messages,
      ...(options.answerLength ? { answer_length: options.answerLength } : {}),
      ...(options.sourceIds ? { source_ids: options.sourceIds } : {}),
      ...(options.scope ? { scope: options.scope } : {}),
      ...(options.selection ? { selection: options.selection } : {}),
    }),
    signal: options.signal,
  });
  if (!response.ok || !response.body) {
    return parseJson<ApiChatResponse>(response); // throws ApiError with the server's detail
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    // A proxy may rewrite line endings to CRLF; events are separated by a blank line either way.
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n?/g, '\n');
    let boundary = buffer.indexOf('\n\n');
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      boundary = buffer.indexOf('\n\n');
      const fields: Record<string, string> = {};
      for (const line of block.split('\n')) {
        const colon = line.indexOf(': ');
        if (colon > 0) {
          fields[line.slice(0, colon)] = line.slice(colon + 2);
        }
      }
      const data: unknown = fields.data ? JSON.parse(fields.data) : {};
      if (fields.event === 'stage') {
        options.onStage?.((data as { stage: ChatStage }).stage);
      } else if (fields.event === 'token') {
        const text = (data as { text?: unknown }).text;
        if (typeof text === 'string') {
          options.onToken?.(text);
        }
      } else if (fields.event === 'final') {
        return data as ApiChatResponse;
      } else if (fields.event === 'error') {
        const detail = String((data as { detail?: unknown }).detail ?? 'Request failed');
        throw new ApiError(502, detail, fields.data);
      }
    }
  }
  throw new Error('The connection closed before an answer arrived.');
}

export async function sendAgent(query: string): Promise<ApiAgentResponse> {
  const response = await fetch('/api/agent', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ query }),
  });

  return parseJson<ApiAgentResponse>(response);
}

export async function getAgentModels(): Promise<ApiAgentModelsResponse> {
  const response = await fetch('/api/agent/models');
  return parseJson<ApiAgentModelsResponse>(response);
}

export async function selectAgentModel(model: string): Promise<{ model: string }> {
  const response = await fetch('/api/agent/models/select', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ model }),
  });
  return parseJson<{ model: string }>(response);
}

// What the Settings page changes; the server keeps it for the next start (step 62).
export type ApiSettings = {
  answer_length: AnswerLength;
  facts_check_enabled: boolean;
  llm_keep_alive: number | string; // seconds, or a duration such as "5m"; negative: no end
  enable_filesystem_tools: boolean;
  enable_downloads: boolean;
  backend: string;
  files_folder: string;
  data_folder: string;
};

export type ApiSettingsChange = Partial<Omit<ApiSettings, 'backend' | 'files_folder' | 'data_folder'>>;

export async function getSettings(): Promise<ApiSettings> {
  return parseJson<ApiSettings>(await fetch('/api/settings'));
}

export async function changeSettings(change: ApiSettingsChange): Promise<ApiSettings> {
  const response = await fetch('/api/settings', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(change),
  });
  return parseJson<ApiSettings>(response);
}

/** The model for answers in new conversations. */
export async function selectModel(model: string): Promise<{ model: string }> {
  const response = await fetch('/api/models/select', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model }),
  });
  return parseJson<{ model: string }>(response);
}

/** Reads a paper's PDF again with this version of the reader. */
export async function rereadSource(sourceId: string): Promise<ApiIngestResult> {
  const response = await fetch('/api/sources/reread', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source_id: sourceId }),
  });
  return parseJson<ApiIngestResult>(response);
}

/** The reading status, notes and summary of a paper. */
export async function getPaperWork(sourceId: string): Promise<ApiPaperWork> {
  return parseJson<ApiPaperWork>(await fetch(`/api/paper-work/${sourceId}`));
}

export async function changePaperWork(
  sourceId: string,
  /** With `notes_before`, notes that are not that any more are left alone (409). */
  change: { reading_status?: string; notes?: string; notes_before?: string },
): Promise<ApiPaperWork> {
  const body = JSON.stringify(change);
  const response = await fetch(`/api/paper-work/${sourceId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body,
    // So the last words are still sent when the page closes; browsers refuse it for long texts.
    keepalive: body.length < 20_000,
  });
  return parseJson<ApiPaperWork>(response);
}

/** A conversation of the library, as it was sent there: outside data, to be checked before use. */
export type KeptConversation = { id: string; about: Record<string, unknown>; messages: unknown[] };

export type ConversationChange = {
  about?: Record<string, unknown>;
  messages?: unknown[];
  removed?: string[];
  /** All its messages: it can be new, or come back after it was deleted. */
  is_whole?: boolean;
  /** A copy this browser kept: it adds what is missing and changes nothing else. */
  is_old?: boolean;
};

/** Every conversation of the library, or null when none changed since `etag`. */
export async function getConversations(
  etag: string | null,
): Promise<{ etag: string | null; conversations: KeptConversation[] } | null> {
  const response = await fetch('/api/conversations', { headers: etag ? { 'If-None-Match': etag } : {} });
  if (response.status === 304) {
    return null;
  }
  const { conversations } = await parseJson<{ conversations?: KeptConversation[] }>(response);
  if (!Array.isArray(conversations)) {
    throw new Error('The library sent no conversations');
  }
  return { etag: response.headers.get('etag'), conversations };
}

/** The ETag before and after: when `before` is the one last seen, this window saw all but its own. */
export type ConversationStates = { before: string; after: string };

export async function keepConversation(id: string, change: ConversationChange): Promise<ConversationStates> {
  const body = JSON.stringify(change);
  const response = await fetch(`/api/conversations/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body,
    keepalive: body.length < 20_000, // as in changePaperWork
  });
  return parseJson<ConversationStates>(response);
}

/** Only the messages `seen`: what another window asked since was not deleted by anyone. */
export async function deleteConversation(
  id: string,
  /** `key`: the same one when it is sent again, so that it is done once. */
  deletion: { seen: string[]; key: string },
): Promise<ConversationStates> {
  const body = JSON.stringify(deletion);
  const response = await fetch(`/api/conversations/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
    body,
    keepalive: body.length < 20_000, // as in changePaperWork
  });
  return parseJson<ConversationStates>(response);
}

export async function getHighlights(sourceId: string): Promise<ApiHighlights> {
  return parseJson<ApiHighlights>(await fetch(`/api/highlights/${sourceId}`));
}

/** `text`: the words as they were shown; refused (409) when the PDF has others there. */
export async function addHighlight(
  highlight: { source_id: string } & Pick<ApiHighlight, 'kind' | 'place' | 'text'>,
): Promise<ApiHighlight> {
  const response = await fetch('/api/highlights', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(highlight),
  });
  return parseJson<ApiHighlight>(response);
}

export async function changeHighlight(
  id: string,
  /** With `note_before`, a note that is not that any more is left alone (409). */
  change: { kind?: string; note?: string; note_before?: string },
): Promise<Pick<ApiHighlight, 'id' | 'kind' | 'note'>> {
  const body = JSON.stringify(change);
  const response = await fetch(`/api/highlight/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body,
    keepalive: body.length < 20_000, // as in changePaperWork
  });
  return parseJson<Pick<ApiHighlight, 'id' | 'kind' | 'note'>>(response);
}

export async function removeHighlight(id: string): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await fetch(`/api/highlight/${id}`, { method: 'DELETE' }));
}

/** Has the default model write the summary of a paper; the server keeps it. */
export async function writeSummary(sourceId: string): Promise<ApiPaperSummary> {
  const response = await fetch('/api/paper-summary', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source_id: sourceId }),
  });
  return parseJson<ApiPaperSummary>(response);
}

export type EntryKind = 'question' | 'idea' | 'decision';
export type EntryStatus = 'open' | 'done' | 'dropped';
export type NotebookKind = 'highlight' | 'note' | 'answer' | 'entry' | EntryKind;

/** The other end of a link: what an entry rests on, or an entry that rests on it. */
export type ApiLinked = {
  /** As in the notebook, or "source:" and the ID of a paper or an experiment. */
  id: string;
  kind: 'highlight' | 'note' | 'answer' | 'paper' | 'experiment' | EntryKind;
  /** Empty when the title of its source says it. */
  text: string;
  sources: string[];
  titles: string[];
  page?: number;
  highlight_kind?: string;
  status?: EntryStatus;
  /** Which status: the ID of one in the list of its kind. */
  label?: string;
  /** It was removed; this is what it was when it was linked. */
  gone?: boolean;
};

/** Something the user keeps: a highlight, notes on a paper, a note added as a file, a saved answer, or
 * a question, an idea or a decision ("entry:"). */
export type ApiNotebookItem = {
  /** "highlight:", "note:" (on a paper), "file:", "answer:" or "entry:", and its own ID. */
  id: string;
  kind: 'highlight' | 'note' | 'answer' | EntryKind;
  /** Null for notes from before their date was kept. */
  at: string | null;
  sources: string[];
  titles: string[];
  tags: string[];
  /** The words marked, the notes, the answer without its markers; of a file, the passage found. */
  text: string;
  highlight_kind?: string;
  note?: string;
  page?: number;
  question?: string;
  /** The words of a paper that were selected for the question. */
  about?: string;
  conversation_id?: string;
  /** The messages as they were saved, by this version of the app or another. */
  saved?: { question: unknown; answer: unknown };
  /** Of a question, an idea or a decision; `updated_at`: when its words were last changed. */
  title?: string;
  /** What its status counts as; `label`: which one it is. */
  status?: EntryStatus;
  label?: string;
  updated_at?: string;
  rests_on?: ApiLinked[];
  used_in?: ApiLinked[];
  /** Of outlines, in which it stands. */
  sections?: { id: string; title: string; outline: string; outline_title: string }[];
  /** Not asked for itself: something that was asked for rests on it. */
  is_evidence?: boolean;
};

export type NotebookFilters = { q: string; kind: NotebookKind | ''; status: EntryStatus | 'offered' | ''; label: string; source_id: string; tag: string };

export type ApiNotebook = {
  items: ApiNotebookItem[];
  /** How many match, and how many are kept in all. */
  total: number;
  kept: number;
  papers: { id: string; title: string; count: number }[];
  tags: { name: string; count: number }[];
};

export async function getNotebook(filters: Partial<NotebookFilters> & { item?: string; section?: string; evidence?: 'true' }, limit: number): Promise<ApiNotebook> {
  const asked = Object.entries({ ...filters, limit: String(limit) }).filter(([, value]) => value);
  return parseJson<ApiNotebook>(await fetch(`/api/notebook?${new URLSearchParams(asked)}`));
}

/** Something on Home that can be opened: as the other end of a link, or an outline. */
export type ApiPlace = Omit<ApiLinked, 'kind'> & { kind: ApiLinked['kind'] | 'outline' };

/** Something that happened (step 73). `placed`: put in an outline; `saved`: an answer; `notes`: on a paper. */
export type ApiHomeEvent = { at: string; item: ApiPlace } & (
  | { what: 'added' | 'changed' | 'made' | 'placed' | 'saved' | 'highlight' | 'notes' }
  /** Of the `list` it was in then. `name`: what it is called now. `status`: what it means; '' of a paper. '' as `label`: none. */
  | { what: 'status'; list: EntryKind | 'reading'; before: string; label: string; status: EntryStatus | ''; name: string | null }
);

/** `events`: the newest first. `recent`: where the user worked last, whatever the date. */
export type ApiHome = { events: ApiHomeEvent[]; recent: { at: string; item: ApiPlace }[]; open: { at: string | null; item: ApiPlace }[] };

export async function getHome(since: Date): Promise<ApiHome> {
  const { events, recent, open } = await parseJson<Partial<ApiHome>>(await fetch(`/api/home?${new URLSearchParams({ since: since.toISOString() })}`));
  return { events: events ?? [], recent: recent ?? [], open: open ?? [] };
}

export type ApiSavedAnswer = { id: string; conversation_id: string; message_id: string; has_tags: boolean; is_used?: boolean };

/** `questions`: the open ones in the notebook, and all kept from a message that did not answer them, with which one that was. */
export type ApiKept = { answers: ApiSavedAnswer[]; questions: { id: string; title: string; conversation_id: string; message_id: string }[] };

export async function getSavedAnswers(): Promise<ApiKept> {
  const { answers, questions } = await parseJson<Partial<ApiKept>>(await fetch('/api/notebook/answers'));
  return { answers: answers ?? [], questions: questions ?? [] };
}

/** An open question, and what was added since that may answer it, the best first. */
export type ApiOffer = { id: string; question: string; sources: { id: string; title: string }[] };

/** `is_waiting`: the last search failed, and is tried again when this is asked later. */
export async function getOffers(): Promise<{ offers: ApiOffer[]; is_looking: boolean; is_waiting?: boolean }> {
  return parseJson(await fetch('/api/notebook/offers'));
}

export async function turnDownOffer(entry: string, sources: string[]): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson('/api/notebook/offers', 'PATCH', { entry, sources }));
}

const sendJson = (url: string, method: string, body: unknown) =>
  fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

export async function saveAnswer(answer: { conversation_id: string; question: unknown; answer: unknown }): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson('/api/notebook/answers', 'POST', answer));
}

export async function removeSavedAnswer(id: string): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await fetch(`/api/notebook/answers/${id}`, { method: 'DELETE' }));
}

type NewEntry = {
  /** The same one, however often it is sent. */
  id?: string;
  kind: EntryKind;
  title: string;
  text?: string;
  links?: string[];
  /** The message that did not answer it. */
  asked_in?: { conversation_id: string; message_id: string; asked_at?: string };
};

export async function addEntry(entry: NewEntry): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson('/api/notebook/entries', 'POST', entry));
}

/** `seen`: the `updated_at` with which its words were read; the server refuses to replace later ones. */
export async function changeEntry(
  id: string,
  change: { kind?: EntryKind; title?: string; text?: string; status?: string; seen?: string },
): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson(`/api/notebook/entries/${id}`, 'PATCH', change));
}

export async function removeEntry(id: string): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await fetch(`/api/notebook/entries/${id}`, { method: 'DELETE' }));
}

export async function changeLinks(entry: string, change: { add?: string[]; remove?: string[] }): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson('/api/notebook/links', 'PATCH', { entry, ...change }));
}

/** `depth`: 0 for the outline itself. */
type SectionPlace = { id: string; title: string; depth: number };

/** An outline and its sections, each after the one it is in; the outline itself is the first. `used_at`: when something was
 * put there last. */
export type ApiOutlineSummary = { id: string; title: string; sections: (SectionPlace & { count: number; used_at: string | null })[] };

/** `text`: what it is to say. `items`: what stands in it, by the IDs of the notebook, each as it is now. */
export type ApiSection = SectionPlace & { parent: string | null; text: string; items: ApiLinked[] };

export type ApiOutline = { id: string; title: string; sections: ApiSection[] };

export async function getOutlines(): Promise<ApiOutlineSummary[]> {
  return (await parseJson<{ outlines: ApiOutlineSummary[] }>(await fetch('/api/outlines'))).outlines;
}

/** An outline, or one of its sections with those in it. */
export async function getOutline(id: string): Promise<ApiOutline> {
  return parseJson<ApiOutline>(await fetch(`/api/outlines/${encodeURIComponent(id)}`));
}

/** `parent`: an outline when there is none. `sections`: those to make in it, `depth` from 1. */
export async function addSection(section: {
  id: string;
  title: string;
  parent?: string;
  before?: string;
  sections?: { title: string; depth: number }[];
}): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson('/api/outlines/sections', 'POST', section));
}

export async function changeSection(id: string, change: { title?: string; text?: string; text_before?: string }): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson(`/api/outlines/sections/${id}`, 'PATCH', change));
}

/** `before`: the section it comes before; else it comes last. */
export async function moveSection(id: string, to: { parent: string; before?: string }): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson(`/api/outlines/sections/${id}/move`, 'POST', to));
}

export async function removeSection(id: string): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await fetch(`/api/outlines/sections/${id}`, { method: 'DELETE' }));
}

/** Puts things in a section, takes them out of one, or with both moves them. */
export async function placeItems(placing: { items: string[]; into?: string; out_of?: string; before?: string }): Promise<{ items: string[] }> {
  return parseJson<{ items: string[] }>(await sendJson('/api/outlines/items', 'PATCH', placing));
}

export async function changeTags(item: string, change: { add?: string[]; remove?: string[] }): Promise<{ tags: string[] }> {
  return parseJson<{ tags: string[] }>(await sendJson('/api/notebook/tags', 'PATCH', { item, ...change }));
}

/** The library and the settings as one zip file. */
export async function getBackup(): Promise<{ file: Blob; name: string }> {
  const response = await fetch('/api/library/backup');
  if (!response.ok) {
    return parseJson(response); // throws ApiError with the server's detail
  }
  const name = /filename="?([^";]+)/.exec(response.headers.get('Content-Disposition') ?? '')?.[1];
  return { file: await response.blob(), name: name ?? 'rca-backup.zip' };
}

export async function getModels(): Promise<ApiModelsResponse> {
  const response = await fetch('/api/models');
  return parseJson<ApiModelsResponse>(response);
}

export async function ingestFile(file: File): Promise<ApiIngestResult> {
  const formData = new FormData();
  formData.append('file', file);

  const response = await fetch('/api/sources/ingest', {
    method: 'POST',
    body: formData,
  });

  return parseJson<ApiIngestResult>(response);
}

export type ApiFetchResult = ApiIngestResult & {
  title: string;
  origin: { kind: string; identifier: string; url?: string; license?: string | null };
};

// Fetches an open-access paper by arXiv ID or DOI and ingests it like an upload.
/** What is kept, and the arXiv ID or DOI that stands on the paper, or "". */
export async function getReference(sourceId: string): Promise<{ reference: ApiReference | null; identifier: string }> {
  return parseJson(await fetch(`/api/references/${sourceId}`));
}

/** Asks arXiv or doi.org by the number alone. Kept when it `mayKeep` it, the title fits and nothing was kept yet. */
export async function lookUpReference(
  sourceId: string,
  identifier: string,
  mayKeep = true,
): Promise<{ found: ApiReference; fits: boolean; is_kept: boolean }> {
  return parseJson(
    await fetch('/api/references/lookup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_id: sourceId, identifier, may_keep: mayKeep }),
    }),
  );
}

/** `before`: what was shown. When something else is kept by now, it stays (409). */
export async function keepReference(sourceId: string, reference: ApiReference, before: ApiReference | null): Promise<ApiReference | null> {
  const response = await fetch(`/api/references/${sourceId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reference, before }),
  });
  return (await parseJson<{ reference: ApiReference | null }>(response)).reference;
}

export async function fetchPaper(identifier: string): Promise<ApiFetchResult> {
  const response = await fetch('/api/sources/fetch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ identifier }),
  });
  return parseJson<ApiFetchResult>(response);
}

// The server's own message when there is one, not "API 404: {...}".
export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.detail || `RCA answered with error ${error.status}.`;
  }
  return 'RCA could not be reached.';
}

// Whether each saved passage still reads as it did when the answer cited it.
export async function checkPassages(
  passages: { node_id: string; text_sha256: string }[],
): Promise<{ node_id: string; status: PassageStatus }[]> {
  const response = await fetch('/api/passages/check', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ passages }),
  });
  return (await parseJson<{ results: { node_id: string; status: PassageStatus }[] }>(response)).results;
}

/** A place on a page, in fractions of it. */
export type PageBox = { x: number; y: number; width: number; height: number };

export type PassagePlace = {
  pages: { width: number; height: number }[];
  // Empty when the passage is not in the PDF.
  found: { page: number; boxes: PageBox[] }[];
};

/** Where a passage stands in its paper, looked for by its own words. */
export async function locatePassage(passage: {
  source_id: string;
  text: string;
  quote: string;
  page: number | null;
}): Promise<PassagePlace> {
  const response = await fetch('/api/passages/locate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(passage),
  });
  return parseJson<PassagePlace>(response);
}

/** The pages of a paper, with nothing looked for. */
export async function getPages(sourceId: string): Promise<PassagePlace> {
  return parseJson<PassagePlace>(await fetch(`/api/source-pages/${sourceId}`));
}

/** A word as it is printed; two boxes when it is cut at a line end. */
export type PageWord = { text: string; boxes: PageBox[] };

/** The words of a page (from 1) in reading order; none when the page is only a picture. */
export async function getPageWords(sourceId: string, page: number): Promise<{ words: PageWord[]; file_version?: string }> {
  return parseJson(await fetch(`/api/source-words/${sourceId}?page=${page}`));
}

/** A source as RCA read it: a note, an experiment, or a paper whose file is gone. */
export type ApiSourceText = { text: string; is_markdown?: boolean };

export async function getSourceText(sourceId: string): Promise<ApiSourceText> {
  return parseJson<ApiSourceText>(await fetch(`/api/source-text/${sourceId}`));
}

export type ApiNoteText = { id: string; title: string; text: string; is_markdown: boolean };

export async function getNoteText(id: string): Promise<ApiNoteText> {
  return parseJson<ApiNoteText>(await fetch(`/api/note-text/${id}`));
}

/** `before`: the text it replaces, refused when another one is there; empty for a new note. `keep`: that text becomes
 * an earlier version, which else happens now and then. */
export async function saveNoteText(id: string, note: { text: string; before: string; keep: boolean }): Promise<ApiNoteText> {
  return parseJson<ApiNoteText>(await sendJson(`/api/note-text/${id}`, 'PUT', note));
}

/** `at`: when that text was saved. */
export async function getNoteVersions(id: string): Promise<{ versions: { id: number; at: string; characters: number }[] }> {
  return parseJson(await fetch(`/api/note-versions/${id}`));
}

export async function getNoteVersion(id: string, version: number): Promise<{ text: string }> {
  return parseJson<{ text: string }>(await fetch(`/api/note-version/${version}/${id}`));
}

/** A page as a picture; the scale (2 to 4) is its picture points per point of the paper. */
export function getPageUrl(sourceId: string, page: number, scale = 2): string {
  return `/api/sources/${sourceId}/pages/${page}${scale === 2 ? '' : `?scale=${scale}`}`;
}

export function getPdfUrl(sourceId: string): string {
  return `/api/sources/${sourceId}/pdf`;
}

export type LineKind = 'result' | 'decision' | 'todo' | 'question';
/** A sentence of a note, as it is written, and what the model or the reader said it is. */
/** `at`: where on its line it starts. */
export type ApiNoteLine = { line: number; at: number; text: string; under: string; about: string; kind: LineKind | null; is_main: boolean; by_me: boolean };
/** `is_of_now`: whether the note is still as it was read. */
type Made = { model: string; created_at: string; is_of_now: boolean };
export type HelpKind = 'lines' | 'order';
export type ApiNoteHelp = {
  lines: (Made & { lines: ApiNoteLine[] }) | null;
  order: (Made & { text: string }) | null;
  under_way: { what: HelpKind; done: number; of: number; is_stopped: boolean } | null;
};

export async function getNoteHelp(id: string): Promise<ApiNoteHelp> {
  return parseJson<ApiNoteHelp>(await fetch(`/api/note-help/${id}`));
}

export async function askNoteHelp(id: string, what: HelpKind): Promise<ApiNoteHelp> {
  return parseJson<ApiNoteHelp>(await sendJson('/api/note-help', 'POST', { source_id: id, what }));
}

export async function stopNoteHelp(id: string): Promise<{ id: string }> {
  return parseJson<{ id: string }>(await sendJson('/api/note-help/stop', 'POST', { source_id: id }));
}

export async function sayLineKind(id: string, text: string, kind: LineKind | null): Promise<ApiNoteHelp> {
  return parseJson<ApiNoteHelp>(await sendJson(`/api/note-help/${id}`, 'PATCH', { text, kind }));
}

export type ApiNoteChange = { what: 'same' | 'added' | 'removed' | 'moved' | 'changed'; text: string; was?: string };

/** What changed in a note since an earlier version. */
export async function getNoteChanges(id: string, version: number): Promise<{ changes: ApiNoteChange[] }> {
  return parseJson(await fetch(`/api/note-changes/${version}/${id}`));
}
