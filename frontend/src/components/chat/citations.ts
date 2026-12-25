import type { ApiCitation, ApiCitedPassage } from '../../api/client';
import { displayTitle } from './suggestions';

/** One numbered entry beside an answer: a passage it cites, or only the source for older answers. */
export type Note = {
  number: number;
  sourceId: string;
  title: string;
  passage: ApiCitedPassage | null;
};

/** One marker in the text: which note it points to and the statement it stands behind. */
export type Marker = { note: Note; claim: string };

export type CitedText = {
  // Markdown with each marker as `‹<MARK>k›`, k being its place in `markers`.
  text: string;
  markers: Marker[];
  notes: Note[];
};

// A private-use character, which cannot be typed, between marks Markdown gives no meaning. (Square
// brackets made `- [0]: 45%` a link definition and `[0](x)` a link. The marks are punctuation, so
// that `**Fig. 3.**` followed by one still ends its bold.)
const MARK = '\uE000';
export const MARKER_TOKEN = /‹\uE000(\d+)›/g;

const ANY_MARKER = String.raw`\[\[(?:(?:src|chk):[^[\]]+|[\w:/.-]+|\d+(?:\s*,\s*\d+)*)\]\]|\[(?:src|chk):[^[\]\s]+\]`;
// Markers in a row, with the space before them (the lookbehind keeps a long run of spaces linear).
const MARKER_RUN = new RegExp(String.raw`(?<!\s)(\s*)((?:${ANY_MARKER})(?:\s*(?:${ANY_MARKER}))*)`, 'g');
// What may stand before the first word of a line: a list bullet, a heading, a quote, a table cell.
const LINE_START = /^[\s>#*+|\-\d.)]*$/;

// A marker left unfinished at the end: a draft mid-write, or a reply cut off by the length
// limit. Only a marker's start counts, so ordinary text such as `arr[i` stays.
function dropUnfinishedMarker(content: string): string {
  // A numbered citation (step 25) mid-write: "[[1", "[[1, ", "[[12]". A single "[1" is a
  // paper's own reference and stays.
  const numbered = /\[\[[\d,\s]*\]?$/.exec(content);
  if (numbered) {
    return content.slice(0, numbered.index);
  }
  const tail = /\[\[?([^[\]\s]*)$/.exec(content);
  if (!tail) {
    return content;
  }
  const start = tail[1];
  const isMarker = /^(?:src|chk):/.test(start) || 'src:'.startsWith(start) || 'chk:'.startsWith(start);
  return isMarker ? content.slice(0, tail.index) : content;
}

function replaceMarkers(content: string, replace: (ids: string[], before: string) => string): string {
  const source = dropUnfinishedMarker(content.split(MARK).join(''));
  return source
    .replace(MARKER_RUN, (run: string, space: string, markers: string, offset: number) => {
      const lineStart = source.slice(source.lastIndexOf('\n', offset - 1) + 1, offset);
      const next = source.slice(offset + run.length, offset + run.length + 1);
      // "fact [[1]]." becomes "fact¹."; a marker that opens a line or a paragraph keeps its place.
      const attach = !LINE_START.test(lineStart) && (!space.includes('\n') || next === '' || next === '\n');
      const ids = [...markers.matchAll(/\[\[?([^[\]]+)\]\]?/g)].map((match) => match[1].trim());
      return (attach ? '' : space) + replace(ids, source.slice(0, offset));
    })
    .split('\n')
    .map((line) => line.trimEnd())
    .join('\n')
    .trim();
}

/** The text without its citation markers: a draft, and earlier answers sent back to the model. */
export function stripCitationMarkers(content: string): string {
  return replaceMarkers(content, () => '');
}

export function toSourceId(id: string): string {
  return id.startsWith('chk:') ? id.replace(/^chk:/, 'src:').replace(/:\d+$/, '') : id;
}

// Saved answers come back from browser storage, so check the shape before trusting it. The
// limits match POST /passages/check: one passage it refuses would fail the check for all.
function isPassage(value: unknown): value is ApiCitedPassage {
  const passage = value as ApiCitedPassage | null;
  return (
    typeof passage?.node_id === 'string' &&
    passage.node_id.length <= 300 &&
    typeof passage.text === 'string' &&
    typeof passage.text_sha256 === 'string' &&
    /^[0-9a-f]{64}$/.test(passage.text_sha256)
  );
}

/** Every citation marker of an answer, numbered in reading order, and the notes they point to. */
export function citeText(content: string, citations: ApiCitation[]): CitedText {
  // Saved answers come back from browser storage: anything may be in the list, or no list at all.
  const sources = (Array.isArray(citations) ? citations : []).filter(
    (citation) => typeof citation?.source_id === 'string' && /^(?:src|chk):./.test(citation.source_id.trim()),
  );
  // What a marker can point to: a passage by its own id, else the source it belongs to.
  const targets = new Map<string, Omit<Note, 'number'>>();
  const cited = new Map<string, Omit<Note, 'number'>>();
  for (const { source_id: id, title, passages } of sources) {
    const source = { sourceId: toSourceId(id), title: displayTitle(String(title || id)) };
    cited.set(source.sourceId, { ...source, passage: null });
    const kept = (Array.isArray(passages) ? passages : []).filter(isPassage);
    for (const passage of kept) {
      targets.set(passage.node_id, { ...source, passage });
    }
    if (kept.length === 0 && !targets.has(source.sourceId)) {
      targets.set(source.sourceId, { ...source, passage: null });
    }
  }

  const notes = new Map<string, Note>();
  const noteFor = (id: string): Note | undefined => {
    const key = targets.has(id) ? id : toSourceId(id);
    // A marker for a source as a whole, or for a passage that was not kept: the source alone.
    const target = targets.get(key) ?? cited.get(key);
    if (target && !notes.has(key)) {
      notes.set(key, { number: notes.size + 1, ...target });
    }
    return notes.get(key);
  };

  const markers: Marker[] = [];
  const text = replaceMarkers(content, (ids, before) => {
    const found = new Set(ids.map((id) => noteFor(id.toLowerCase())).filter((note) => note !== undefined));
    const claim = found.size > 0 ? lastStatement(before) : '';
    return [...found].map((note) => `‹${MARK}${markers.push({ note, claim }) - 1}›`).join('');
  });
  // A source no marker points to is still listed.
  for (const key of targets.keys()) {
    noteFor(key);
  }
  return { text, markers, notes: [...notes.values()] };
}

// ponytail: rules for English sentences; abbreviations not listed split one sentence in two.
const SENTENCE_END = /(?<=[.!?][”")\]]?)\s+(?=[A-Z0-9“"([])|(?<=[a-z]{2}[.!?])(?=[A-Z][a-z])|\n\s*\n|\n(?=\s*[•▪–-]\s)/;
const ABBREVIATION = /(?:\b(?:al|cf|e\.g|i\.e|etc|vs|resp|approx|no|Fig|Figs|Eq|Eqs|Sec|Tab|Ref|Dr|Prof)|\b[A-Z]|^\s*\d+)\.$/;

/** The sentences of a passage; joined, they are the passage again, apart from the space between them. */
export function sentences(text: string): string[] {
  const found: string[] = [];
  let open = false;
  for (const part of text.split(SENTENCE_END)) {
    if (open) {
      found[found.length - 1] += ` ${part}`;
    } else if (part.trim()) {
      found.push(part);
    }
    open = found.length > 0 && ABBREVIATION.test(part);
  }
  // Rows of a table have no full stops: take them one by one.
  return found.flatMap((part) => (part.length > 500 && part.includes('\n') ? part.split('\n') : [part]));
}

/** The statement a marker follows: what comes after the marker before it, in the same sentence. */
function lastStatement(before: string): string {
  const paragraph = before.slice(Math.max(0, before.length - 1500)).split(/\n\s*\n|\n(?=\s*(?:[-*+]|\d+\.)\s)/).pop() ?? '';
  const sentence = sentences(paragraph).pop() ?? '';
  const parts = sentence.split(new RegExp(ANY_MARKER)).filter((part) => words(part).size > 2);
  return parts.pop() ?? sentence;
}

const COMMON = new Set(
  'a an and are as at be been but by can do does for from had has have how in into is it its may more not of on or our paper such than that the their them then there these they this to under used uses using was we were what when which while with'.split(
    ' ',
  ),
);

// Words cut to five letters, so "planning" and "plans" agree; numbers stay whole.
function words(text: string): Set<string> {
  const found = text
    .replace(/-\s*\n\s*/g, '')
    .toLowerCase()
    .match(/\d+(?:[.,]\d+)*|\p{L}+/gu);
  return new Set((found ?? []).filter((word) => !COMMON.has(word)).map((word) => (/^\d/.test(word) ? word : word.slice(0, 5))));
}

/**
 * The sentence of a passage closest to a statement, by shared words (numbers count double), or -1
 * when none is clearly closest. A reading aid: it does not say that the sentence proves anything.
 */
export function closestSentence(claim: string, parts: string[]): number {
  const wanted = words(claim);
  const weight = (word: string) => (/^\d/.test(word) ? 2 : 1);
  let best = -1;
  let bestScore = 0;
  parts.forEach((part, index) => {
    const have = words(part);
    let shared = 0;
    let count = 0;
    for (const word of wanted) {
      if (have.has(word)) {
        shared += weight(word);
        count += 1;
      }
    }
    // Long sentences share more words by chance.
    const score = shared / Math.sqrt(have.size + 5);
    if (count >= 3 && score > bestScore) {
      best = index;
      bestScore = score;
    }
  });
  return best;
}

export function pagesLabel(passage: ApiCitedPassage | null): string | null {
  const start = passage?.page_start;
  const end = passage?.page_end;
  if (typeof start !== 'number') {
    return null;
  }
  return typeof end === 'number' && end !== start ? `pp. ${start}–${end}` : `p. ${start}`;
}

/** The answer as text to paste elsewhere: numbers in square brackets, and what they stand for. */
export function withReferences({ text, markers, notes }: CitedText): string {
  const body = text.replace(MARKER_TOKEN, (_, index: string) => `[${markers[Number(index)].note.number}]`);
  if (notes.length === 0) {
    return body;
  }
  const list = notes.map(({ number, title, passage }) =>
    [`[${number}] ${title}`, pagesLabel(passage)].filter(Boolean).join(', '),
  );
  return `${body}\n\nReferences\n${list.join('\n')}\n`;
}
