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
const SENTENCE_END = /(?<=[.!?][”")\]]?)\s+(?=[A-Z0-9“"([])|(?<=[a-z]{2}[.!?])(?=[A-Z][a-z])|\n\s*\n|\n(?=\s*[•▪–-]\s)/g;
const ABBREVIATION = /(?:\b(?:al|cf|e\.g|i\.e|etc|vs|resp|approx|no|Fig|Figs|Eq|Eqs|Sec|Tab|Ref|Dr|Prof)|\b[A-Z]|^\s*\d+)\.$/;

/** A stretch of a text: where it starts and where it ends. */
type Span = [start: number, end: number];

const NUMBER = /\d+(?:[.,]\d+)*/g;
/** A row of a table: three numbers or more, and not many more words than numbers. */
const isRow = (line: string) => {
  const numbers = (line.match(NUMBER) ?? []).length;
  return numbers >= 3 && line.trim().split(/\s+/).length <= 3 * numbers;
};

/** Where the sentences of a passage are; the rows of a table, which have no full stops, one by one. */
function sentenceSpans(text: string): Span[] {
  const found: Span[] = [];
  let open = false;
  const add = (start: number, end: number) => {
    const part = text.slice(start, end);
    if (open) {
      found[found.length - 1][1] = end;
    } else if (part.trim()) {
      found.push([start, end]);
    }
    open = found.length > 0 && ABBREVIATION.test(part);
  };
  let from = 0;
  for (const gap of text.matchAll(SENTENCE_END)) {
    add(from, gap.index);
    from = gap.index + gap[0].length;
  }
  add(from, text.length);
  return found.flatMap(([start, end]) => {
    const lines = text.slice(start, end).split('\n');
    const rows = lines.filter(isRow).length;
    if (lines.length === 1 || (rows < 2 && end - start <= 500)) {
      return [[start, end] as Span];
    }
    const spans: Span[] = [];
    let at = start;
    let inText = false;
    for (const line of lines) {
      // Lines between the rows, such as a caption, belong together.
      const isText = rows >= 2 && !isRow(line);
      if (isText && inText) {
        spans[spans.length - 1][1] = at + line.length;
      } else if (line.trim()) {
        spans.push([at, at + line.length]);
      }
      inText = isText && (inText || line.trim() !== '');
      at += line.length + 1;
    }
    return spans;
  });
}

/** The sentences of a passage; joined, they are the passage again, apart from the space between them. */
export const sentences = (text: string) => sentenceSpans(text).map(([start, end]) => text.slice(start, end));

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

const plain = (number: string) => number.replace(/,(?=\d{3}(?!\d))/g, '');
/** The numbers of a text; "114, 243", as some PDFs give it, counts as 114243 too. */
const numbersIn = (text: string) =>
  new Set([
    ...(text.match(NUMBER) ?? []).map(plain),
    ...(text.match(/\d{1,3}(?:, \d{3})+(?!\d)/g) ?? []).map((number) => number.replace(/, /g, '')),
  ]);
// Not what a statement says about its subject: "Table 5", "block [4]", the number of a list item.
const REFERENCE =
  /\b(?:tables?|tab|figures?|figs?|sections?|sec|equations?|eqs?|blocks?|appendix)\.?\s*[[(]?\d+(?:\.\d+)*[\])]?(?:\s*(?:and|,|-|–)\s*\[?\d+(?![\d.]))*|^\s*\d+[.)]\s/gi;
// Decimals, percentages and numbers of three digits or more, but no years and no part of a name
// (GPT-3.5, PCK@0.05, 360°).
const EXACT = /(?<![\p{L}\d.,_@>]|\p{L}-)(?:\d+(?:,\d{3})*\.\d+|\d+(?=\s?%)|\d{1,3}(?:,\d{3})+(?!\d)|(?!(?:19|20)\d\d(?!\d))\d{3,}(?!,\d))(?![\d\p{L}°])/gu;

const exactMatches = (text: string) => {
  const own = text.replace(REFERENCE, ' ');
  return [...own.matchAll(EXACT)].map((match) => ({
    number: plain(match[0]),
    isValue: match[0].includes('.') || /^\s?%/.test(own.slice(match.index + match[0].length)),
  }));
};
const statesValue = (text: string) => exactMatches(text).some(({ isValue }) => isValue);

/**
 * The part of a passage closest to a statement: the sentence or table row that holds most of its
 * exact numbers, and of those the one that shares most words. Null when none is clearly closest, or
 * when the closest states other values than the statement. A reading aid: it proves nothing.
 */
export function closestPart(claim: string, text: string): Span | null {
  const spans = sentenceSpans(text);
  const parts = spans.map(([start, end]) => text.slice(start, end));
  const wanted = words(claim);
  // The numbers of a statement that only the words it rests on would share.
  const exact = [...new Set(exactMatches(claim).map(({ number }) => number))];
  const held = parts.map((part) => {
    const numbers = numbersIn(part);
    return exact.filter((number) => numbers.has(number));
  });
  // A score says more than how many there were: "85.9 with 288 tokens".
  const weight = held.map((numbers) => numbers.reduce((sum, number) => sum + (number.includes('.') ? 2 : 1), 0));
  const most = Math.max(0, ...weight);

  let best = -1;
  let bestScore = -1;
  parts.forEach((part, index) => {
    if (weight[index] < most) {
      return;
    }
    // Parts with the same exact numbers differ by their other words.
    const have = words(part);
    const shared = [...wanted].filter((word) => have.has(word) && !(most > 0 && exact.includes(plain(word))));
    const sum = shared.reduce((total, word) => total + (/^\d/.test(word) ? 2 : 1), 0);
    // Long sentences share more words by chance.
    const score = sum / Math.sqrt(have.size + 5);
    if ((most > 0 || shared.length >= 3) && score > bestScore) {
      best = index;
      bestScore = score;
    }
  });
  if (best < 0) {
    return null;
  }
  // One value in several places, and no word to tell them apart.
  const isUnclear = most > 0 && bestScore === 0 && weight.filter((sum) => sum === most).length > 1;
  const own = numbersIn(claim.replace(REFERENCE, ' '));
  const sharesNumber = [...numbersIn(parts[best])].some((number) => own.has(number));
  if (isUnclear || (!sharesNumber && statesValue(claim) && statesValue(parts[best]))) {
    return null;
  }

  // Values of one statement in several rows of a table: from the first of them to the last.
  let [first, last] = [best, best];
  const missing = new Set(exact.filter((number) => !held[best].includes(number)));
  for (const step of [-1, 1]) {
    for (let row = best; missing.size > 0 && parts[row] !== undefined && isRow(parts[row]); row += step) {
      if (held[row].some((number) => missing.delete(number))) {
        first = Math.min(first, row);
        last = Math.max(last, row);
      }
    }
  }
  return [spans[first][0], spans[last][1]];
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
