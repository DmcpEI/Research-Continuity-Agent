// A word that is cut at the end of a line, as a PDF prints it: "manipu- lation".
const CUT = /(?<=[\p{L}\p{N}_])[-\u00ad\u2010]\s+(?=[\p{L}\p{N}_])/gu;

type Folded = { folded: string; starts: number[]; ends: number[] };

/** A text without accents and capitals, as the server searches it. */
const simple = (text: string): string =>
  text
    .normalize('NFKD')
    .replace(/[\u0300-\u036f\u00ad]/g, '')
    .replace(/\u2010/g, '-')
    .toLowerCase()
    .replace(/ß/g, 'ss')
    .replace(/ς/g, 'σ');

/** What to look for the words of a search in: the text, and again with the words whole that are
 * cut at the end of a line. */
export const toSearched = (text: string): string => {
  const joined = text.replace(CUT, '');
  return simple(joined === text ? text : `${text}\n${joined}`);
};

export const toWords = (search: string): string[] => simple(search).split(/\s+/).filter(Boolean);

/** The same, and where each letter of it
 * was. `isJoined`: with the words whole that are cut at the end of a line. */
function fold(text: string, isJoined = false): Folded {
  const cuts = new Map(isJoined ? [...text.matchAll(CUT)].map((cut) => [cut.index, cut[0].length]) : []);
  const [starts, ends]: number[][] = [[], []];
  let folded = '';
  for (let at = 0; at < text.length; ) {
    const char = String.fromCodePoint(text.codePointAt(at) as number);
    const cut = cuts.get(at);
    if (cut === undefined) {
      const plain = simple(char);
      for (let unit = 0; unit < plain.length; unit += 1) {
        starts.push(at);
        ends.push(at + char.length);
      }
      if (!plain && ends.length > 0) {
        ends[ends.length - 1] = at + char.length; // an accent of its own goes with its letter
      }
      folded += plain;
    }
    at += cut ?? char.length;
  }
  return { folded, starts, ends };
}

/** An answer or notes without their Markdown marks. In code they are part of it: `__init__`. */
export const withoutMarks = (text: string): string =>
  text
    .replace(/^---\n[\s\S]*?\n---\n/, '') // what other programs keep about a note
    .replace(/^\s*(?:#+|>|[-*])\s+/gm, '')
    .replace(/^[ \t]*\|(?:\s*:?-+:?\s*\|)+\s*$/gm, '') // a table: its line under the names, then its rows
    .replace(/^[ \t]*\|\s*(.*?)\s*\|\s*$/gm, (_, row: string) => `${row.replace(/\s*(?<!\\)\|\s*/g, ', ')};`)
    .replace(/(`+)([\s\S]*?)\1|\*\*|__|`/g, (_, _ticks, code?: string) => code ?? '')
    .replace(/\s+/g, ' ')
    .trim();

export type Part = { text: string; isMatch: boolean };

/** What to show of a text: at most `length` letters around the first word searched for, `before` of
 * them in front of it, with every such word apart. */
export function excerpt(text: string, words: string, length: number, before = 80): Part[] {
  const wanted = toWords(words);
  const spans: [number, number][] = [];
  for (const { folded, starts, ends } of [fold(text), fold(text, true)]) {
    for (const word of wanted) {
      for (let from = folded.indexOf(word); from >= 0; from = folded.indexOf(word, from + word.length)) {
        spans.push([starts[from], ends[from + word.length - 1]]);
      }
    }
  }
  spans.sort((a, b) => a[0] - b[0]);

  // Cut between words, and only when that leaves something out.
  const first = spans[0]?.[0] ?? 0;
  let start = text.length > length && first > before ? first - before : 0;
  if (start > 0) {
    start = Math.min(first, start + Math.max(0, text.slice(start, first).search(/\s/) + 1));
  }
  let end = Math.min(text.length, start + length);
  if (end < text.length) {
    const space = text.slice(start, end).search(/\s\S*$/);
    end = space > 0 ? start + space : end;
  }

  const parts: Part[] = [];
  const add = (from: number, to: number, isMatch: boolean) => {
    const part = text.slice(Math.max(from, start), Math.min(to, end));
    if (from < end && to > start && part) {
      parts.push({ text: part, isMatch });
    }
  };
  let at = start;
  for (const [from, to] of spans) {
    if (to > at) {
      add(at, from, false);
      add(Math.max(at, from), to, true);
      at = to;
    }
  }
  add(at, end, false);
  if (start > 0) {
    parts.unshift({ text: '… ', isMatch: false });
  }
  if (end < text.length) {
    parts.push({ text: ' …', isMatch: false });
  }
  return parts;
}
