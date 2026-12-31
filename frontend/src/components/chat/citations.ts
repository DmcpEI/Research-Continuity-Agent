import type { ApiCitation, ApiCitedPassage } from '../../api/client';
import { fullText, type ReferenceOf } from '../references/reference';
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
  // "#": what the user kept about a paper, a highlight or notes, is of that paper.
  return id.replace(/#.*$/, '').replace(/^chk:(.*?)(:\d+)?$/, 'src:$1');
}

/** What a passage is when the user wrote it: "Your highlight"; '' for one of a paper. */
export function ownLabel({ node_id: id, under }: ApiCitedPassage): string {
  if (id.includes('#')) {
    return id.includes('#highlight') ? 'Your highlight' : 'Your notes on this paper';
  }
  if (/^(?:src|chk):pdf\//.test(id)) {
    return '';
  }
  if (/^(?:src|chk):entry\//.test(id)) {
    return `Your ${under || 'notebook entry'}`; // "decision, taken back, written down on 3 October 2026"
  }
  const what = /^(?:src|chk):experiment\//.test(id) ? 'Your experiment' : 'Your note';
  return under ? `${what}, ${under}` : what;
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
    [passage.under, passage.note].every((text) => text == null || typeof text === 'string') &&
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

const NUMBER = /\d{1,3}(?:,\d{3})+(?![\d,])(?:\.\d+)?|\d+(?:\.\d+)?/g;
/** A row of a table: three numbers or more, and not many more words than numbers. */
const isRow = (line: string) => {
  const numbers = (line.match(NUMBER) ?? []).length;
  return numbers >= 3 && line.trim().split(/\s+/).length <= 3 * numbers;
};

/** Where the sentences of a passage are; `byRow` also takes the rows of a short table one by one. */
function sentenceSpans(text: string, byRow: boolean): Span[] {
  const found: Span[] = [];
  let open = false;
  const add = (start: number, end: number) => {
    const part = text.slice(start, end);
    if (open) {
      found[found.length - 1][1] = end;
    } else if (part.trim()) {
      found.push([start, end]);
    }
    // Of all that is joined so far: the "5." of "Fig. 5." is not a list number.
    open = found.length > 0 && ABBREVIATION.test(text.slice(found[found.length - 1][0], end));
  };
  let from = 0;
  for (const gap of text.matchAll(SENTENCE_END)) {
    add(from, gap.index);
    from = gap.index + gap[0].length;
  }
  add(from, text.length);
  return found.flatMap(([start, end]) => {
    const lines = text.slice(start, end).split('\n');
    const rows = byRow ? lines.filter(isRow).length : 0;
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
export const sentences = (text: string) => sentenceSpans(text, false).map(([start, end]) => text.slice(start, end));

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

// Numbers that say nothing about the subject: "Table 5", "block [4]", "[28]", a list item, "4.2 Results".
const REFERENCE =
  /\b(?:tables?|tab|figures?|figs?|sections?|sec|equations?|eqs?|blocks?|appendix)\.?\s*[[(]?\d+(?:\.\d+)*[\])]?(?:\s*(?:and|,|-|–)\s*\[?\d+(?![\d.]|\s?%|\s\p{Ll}))*|\[\d+(?:\s*[,–-]\s*\d+)*\]|^\s*\d+[.)]\s|^\s*[1-9]\d?(?:\.\d{1,2})+\.?\s+(?=\p{Lu}\p{L})/gimu;
const withoutReferences = (text: string) => text.replace(REFERENCE, ' ');

/** A number in a text: `value` with its "million", `written` without it. */
type Amount = { value: number; written: number; decimals: number; isPercent: boolean };

const SCALES: Record<string, number> = { thousand: 1e3, k: 1e3, K: 1e3, million: 1e6, M: 1e6, billion: 1e9, B: 1e9 };

function amountOf(number: string, after: string): Amount {
  const scale = SCALES[/^(?:\s(thousand|million|billion)|([kKMB]))\b/.exec(after)?.slice(1).find(Boolean) ?? ''];
  const written = Number(number.replace(/[, ]/g, ''));
  return {
    value: written * (scale ?? 1),
    written,
    decimals: scale ? 0 : (number.split('.')[1]?.length ?? 0),
    isPercent: /^\s?(?:%|per\s?cent\b)/.test(after),
  };
}
const amounts = (text: string, pattern: RegExp) =>
  [...text.matchAll(pattern)].map((match) => {
    const end = match.index + match[0].length;
    return amountOf(match[0], text.slice(end, end + 12));
  });

// Decimals, percentages and numbers of three digits or more, also with a unit, but no years and no
// part of a name (GPT-3.5, PCK@0.05, 360°).
const EXACT =
  /(?<![\p{L}\d.,_@>]|\p{L}-)(?:\d+(?:,\d{3})*\.\d+|\d+(?=\s?(?:%|per\s?cent\b))|\d{1,3}(?:,\d{3})+(?!\d)|(?!(?:19|20)\d\d(?!\d))\d{3,}(?!,\d))(?![\d°]|(?!(?:[kKMBsmx]|ms|[cmk]m|k?Hz)\b)\p{L})/gu;
// "114, 243", as some PDFs give it.
const SPACED = /\d{1,3}(?:, \d{3})+(?!\d)/g;

const isScore = ({ decimals, isPercent }: Amount) => decimals > 0 || isPercent;
const isEqual = (a: number, b: number) => Math.abs(a - b) < 1e-9 * Math.max(1, Math.abs(a));

/** Whether a part gives an amount of the statement, also as "83%" for "0.83". */
const gives = (part: Amount[], inTable: boolean) => (amount: Amount) =>
  part.some((other) => {
    if (inTable && isEqual(other.written, amount.written)) {
      return true; // the unit is in the header
    }
    if (other.isPercent === amount.isPercent) {
      // "0.0" is not the 0 of "from 0 to 4".
      return isEqual(other.value, amount.value) && (amount.isPercent || amount.decimals === 0 || other.decimals > 0);
    }
    const [percent, fraction] = amount.isPercent ? [amount, other] : [other, amount];
    return fraction.decimals > 0 && (isEqual(percent.value, fraction.value) || isEqual(percent.value / 100, fraction.value));
  });

/** "17.11%" and "17%", or "0.834" and "0.83": one is the other, rounded. */
const isRounded = (a: Amount, b: Amount) => {
  const decimals = Math.min(a.decimals, b.decimals);
  const short = a.value.toFixed(decimals);
  return short.replace(/^0\.|\D/g, '').length >= 2 && short === b.value.toFixed(decimals);
};

/**
 * The part of a passage closest to a statement: the sentence or table row that holds most of its
 * exact numbers, and of those the one that shares most words. Null when none is clearly closest, or
 * when the closest gives other scores than the statement. A reading aid: it proves nothing.
 */
export function closestPart(claim: string, text: string): Span | null {
  const wanted = words(claim);
  // The numbers of a statement that only the words it rests on would share.
  const exact = amounts(withoutReferences(claim), EXACT).filter(
    (amount, index, all) => all.findIndex(({ value, isPercent }) => value === amount.value && isPercent === amount.isPercent) === index,
  );
  const exactWords = new Set((claim.match(NUMBER) ?? []).filter((word) => exact.some(({ written }) => isEqual(written, Number(word.replace(/,/g, ''))))));
  const parts = sentenceSpans(text, true).map((span) => {
    const part = text.slice(...span);
    const own = withoutReferences(part);
    const have = words(part);
    const shared = [...wanted].filter((word) => have.has(word));
    const names = shared.filter((word) => !/^\d/.test(word)).length;
    const row = isRow(part);
    // Without a word in common, or a table around it, the same number is chance.
    const held = row || names > 0 ? exact.filter(gives([...amounts(own, NUMBER), ...amounts(own, SPACED)], row)) : [];
    return { span, row, names, held, shared, size: have.size, scores: amounts(own, EXACT).filter(isScore) };
  });

  // A score says more than how many there were: "85.9 with 288 tokens".
  const weigh = (held: Amount[]) => held.reduce((sum, { decimals }) => sum + (decimals > 0 ? 2 : 1), 0);
  const most = Math.max(0, ...parts.map(({ held }) => weigh(held)));
  let best = -1;
  let bestScore = -1;
  parts.forEach(({ held, shared, size }, index) => {
    // Parts with the same exact numbers differ by their other words.
    const telling = most > 0 ? shared.filter((word) => !exactWords.has(word)) : shared;
    const sum = telling.reduce((total, word) => total + (/^\d/.test(word) ? 2 : 1), 0);
    // Long sentences share more words by chance.
    const score = sum / Math.sqrt(size + 5);
    if (weigh(held) === most && (most > 0 || shared.length >= 3) && score > bestScore) {
      best = index;
      bestScore = score;
    }
  });
  if (best < 0) {
    return null;
  }
  // One value in several places, and no word to tell them apart.
  const isUnclear = most > 0 && bestScore === 0 && parts.filter(({ held }) => weigh(held) === most).length > 1;
  const stated = exact.filter(isScore);
  const { scores } = parts[best];
  const saysOther =
    most === 0 && stated.length > 0 && scores.length > 0 && !stated.some((a) => scores.some((b) => isRounded(a, b)));
  if (isUnclear || saysOther) {
    return null;
  }

  // Values of one statement in several rows of a table: all of them, when they are near each other.
  let [first, last] = [best, best];
  const missing = new Set(exact.filter((amount) => !parts[best].held.includes(amount)));
  const near: number[] = [];
  for (const step of [-1, 1]) {
    for (let row = best + step; Math.abs(row - best) <= 10 && parts[row]?.row && parts[best].row; row += step) {
      near.push(row);
    }
  }
  // A row the statement names comes before one that has the value by chance.
  near.sort((a, b) => Number(parts[b].names > 0) - Number(parts[a].names > 0) || Math.abs(a - best) - Math.abs(b - best));
  for (const row of near) {
    if (parts[row].held.filter((amount) => missing.delete(amount)).length > 0) {
      first = Math.min(first, row);
      last = Math.max(last, row);
    }
  }
  return [parts[first].span[0], parts[last].span[1]];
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
export function withReferences({ text, markers, notes }: CitedText, referenceOf: ReferenceOf = () => null): string {
  const body = text.replace(MARKER_TOKEN, (_, index: string) => `[${markers[Number(index)].note.number}]`);
  if (notes.length === 0) {
    return body;
  }
  const list = notes.map(({ number, sourceId, title, passage }) => {
    const own = passage ? ownLabel(passage) : ''; // not to be read as the paper's words
    return [`[${number}] ${own ? `${own}: ` : ''}${fullText(referenceOf(sourceId), title)}`, pagesLabel(passage)].filter(Boolean).join(', ');
  });
  return `${body}\n\nReferences\n${list.join('\n')}\n`;
}
