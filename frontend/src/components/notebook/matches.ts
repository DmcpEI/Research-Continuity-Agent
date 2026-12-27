/** A text without accents and capitals, as the server searches it, and where each letter was. */
function fold(text: string): { folded: string; places: number[] } {
  let folded = '';
  const places: number[] = [];
  let at = 0;
  for (const char of text) {
    const plain = char.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    for (let unit = 0; unit < plain.length; unit += 1) {
      places.push(at);
    }
    folded += plain;
    at += char.length;
  }
  places.push(at);
  return { folded, places };
}

export type Part = { text: string; isMatch: boolean };

const BEFORE = 80; // letters kept before the first word found

/** What to show of a text: at most `length` letters around the first word searched for, with every
 * such word apart. */
export function excerpt(text: string, words: string, length: number): Part[] {
  const wanted = fold(words).folded.split(/\s+/).filter(Boolean);
  const { folded, places } = fold(text);
  const spans: [number, number][] = [];
  for (const word of wanted) {
    for (let from = folded.indexOf(word); from >= 0; from = folded.indexOf(word, from + word.length)) {
      spans.push([places[from], places[from + word.length]]);
    }
  }
  spans.sort((a, b) => a[0] - b[0]);

  // Cut between words, and only when that leaves something out.
  const first = spans[0]?.[0] ?? 0;
  let start = text.length > length && first > BEFORE ? first - BEFORE : 0;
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
