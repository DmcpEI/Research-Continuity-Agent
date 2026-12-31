import type { CSSProperties } from 'react';
import type { PageBox, PageWord } from '../../api/client';

/** A word of a paper: the page from 1, the word from 0, in reading order. */
export type Place = { page: number; word: number };
/** From the word it began at to the word that moves, which can come before it. */
export type WordSelection = {
  from: Place;
  to: Place;
  /** The highlight that was opened; not there when the words were selected. */
  opened?: string;
};
export type WordsByPage = Readonly<Record<number, readonly PageWord[]>>;
/** A page's size in points, so that near is as near across as down. */
type Size = { width: number; height: number };

/** Over the picture of a page. */
export const toStyle = (box: PageBox): CSSProperties => ({
  left: `${box.x * 100}%`,
  top: `${box.y * 100}%`,
  width: `${box.width * 100}%`,
  height: `${box.height * 100}%`,
});

const isBefore = (a: Place, b: Place) => a.page < b.page || (a.page === b.page && a.word < b.word);

export const isSamePlace = (a: Place, b: Place) => a.page === b.page && a.word === b.word;

/** First and last word, whichever way it was drawn. */
export const inOrder = ({ from, to }: WordSelection): [Place, Place] => (isBefore(to, from) ? [to, from] : [from, to]);

const outside = (at: number, start: number, length: number) => Math.max(start - at, 0, at - start - length);

/** The right edge of the column a word is in: how far the lines around it go. In reading order the
 * lines of a column follow one another downwards; where the place jumps up, another column begins. */
function columnEdge(words: readonly PageWord[], word: number): number {
  const own = words[word].boxes[0];
  let edge = 0;
  for (const step of [-1, 1]) {
    let last = own;
    for (let at = word; words[at]; at += step) {
      const box = words[at].boxes[0];
      const down = (box.y - last.y) * step;
      if (down < -box.height || Math.abs(box.y - own.y) > 6 * own.height) {
        break;
      }
      edge = Math.max(edge, box.x + box.width);
      last = box;
    }
  }
  return edge;
}

/** Another word stands between the end of this one and the point: the rest of its line ends there. */
const isWordBetween = (words: readonly PageWord[], from: PageBox, x: number, y: number) =>
  words.some(({ boxes }) =>
    boxes.some((box) => box.x >= from.x + from.width && box.x <= x && 2 * outside(y, box.y, box.height) <= 0.6 * box.height),
  );

/** The word nearest to a point of the page (fractions of it), and how far it is, in points. Down
 * counts twice, so beside a column the line is the one at that height. The empty rest of a short
 * line belongs to its last word, not to the longer line above. */
export function nearestWord(
  words: readonly PageWord[],
  x: number,
  y: number,
  size: Size,
): { word: number; distance: number } | null {
  let nearest: { word: number; distance: number } | null = null;
  words.forEach(({ boxes }, word) => {
    for (const box of boxes) {
      const across = outside(x, box.x, box.width) * size.width;
      const down = 2 * outside(y, box.y, box.height) * size.height;
      const next = words[word + 1]?.boxes[0];
      const gap = next ? (next.x - box.x - box.width) * size.width : Infinity;
      const isLineEnd = gap < 0 || gap > 2.5 * box.height * size.height || (next?.y ?? 0) > box.y + box.height;
      const isAtHeight = down <= 0.6 * box.height * size.height; // letters without tails end higher
      const isInRest =
        isAtHeight &&
        x > box.x + box.width &&
        isLineEnd &&
        x <= columnEdge(words, word) &&
        !isWordBetween(words, box, x, y);
      const distance = isInRest ? down + across / 1000 : Math.hypot(across, down);
      if (!nearest || distance < nearest.distance) {
        nearest = { word, distance };
      }
    }
  });
  return nearest;
}

/** The selected words of one page. */
function wordsOn(page: number, words: WordsByPage, selection: WordSelection): readonly PageWord[] {
  const [first, last] = inOrder(selection);
  if (page < first.page || page > last.page) {
    return [];
  }
  const from = page === first.page ? first.word : 0;
  return (words[page] ?? []).slice(from, page === last.page ? last.word + 1 : undefined);
}

/** What to mark on a page: one box for the words that stand side by side on a line. */
export function selectedBoxes(page: number, words: WordsByPage, selection: WordSelection, size: Size): PageBox[] {
  const lines: PageBox[] = [];
  for (const box of wordsOn(page, words, selection).flatMap(({ boxes }) => boxes)) {
    const last = lines[lines.length - 1];
    if (last) {
      const top = Math.min(last.y, box.y);
      const bottom = Math.max(last.y + last.height, box.y + box.height);
      const isSameLine = last.height + box.height - (bottom - top) >= 0.5 * Math.min(last.height, box.height);
      const gap = (box.x - last.x - last.width) * size.width;
      // Not across the gap between two columns, or between the cells of a table.
      if (isSameLine && box.x >= last.x && gap < 1.5 * box.height * size.height) {
        const right = Math.max(last.x + last.width, box.x + box.width);
        lines[lines.length - 1] = { x: last.x, y: top, width: right - last.x, height: bottom - top };
        continue;
      }
    }
    lines.push(box);
  }
  return lines;
}

/** The selected words as text; null while a page of them is not read yet. */
export function selectedText(words: WordsByPage, selection: WordSelection): string | null {
  const [first, last] = inOrder(selection);
  const texts: string[] = [];
  for (let page = first.page; page <= last.page; page += 1) {
    if (!words[page]) {
      return null;
    }
    texts.push(...wordsOn(page, words, selection).map(({ text }) => text));
  }
  return texts.join(' ');
}

/** The selected words with up to `count` before and after them, on the same pages. */
export function aroundWords(words: WordsByPage, selection: WordSelection, count: number): string | null {
  const [first, last] = inOrder(selection);
  return selectedText(words, {
    from: { page: first.page, word: Math.max(0, first.word - count) },
    to: { page: last.page, word: last.word + count },
  });
}

export type Direction = 'ArrowLeft' | 'ArrowRight' | 'ArrowUp' | 'ArrowDown';

export const isDirection = (key: string): key is Direction => /^Arrow(?:Left|Right|Up|Down)$/.test(key);

/** The word before or after, or the one above or below; on the next page at the end of one. The same
 * place where there is nowhere to go. */
export function stepFrom(place: Place, key: Direction, words: WordsByPage, sizes: readonly Size[]): Place {
  const own = words[place.page] ?? [];
  const isForward = key === 'ArrowRight' || key === 'ArrowDown';
  if (key === 'ArrowLeft' || key === 'ArrowRight') {
    const word = place.word + (isForward ? 1 : -1);
    if (own[word]) {
      return { page: place.page, word };
    }
  } else {
    const size = sizes[place.page - 1] ?? { width: 1, height: 1 };
    const boxes = own[place.word]?.boxes ?? [];
    const here = boxes[isForward ? boxes.length - 1 : 0];
    const middle = here ? here.x + here.width / 2 : 0;
    let best: { word: number; cost: number } | null = null;
    own.forEach((other, word) => {
      for (const box of here && word !== place.word ? other.boxes : []) {
        const down = (box.y + box.height / 2 - here.y - here.height / 2) * (isForward ? 1 : -1);
        if (down > 0.5 * here.height) {
          const cost = down * size.height + 2 * outside(middle, box.x, box.width) * size.width;
          if (!best || cost < best.cost) {
            best = { word, cost };
          }
        }
      }
    });
    if (best) {
      return { page: place.page, word: (best as { word: number }).word };
    }
  }
  // Over pages that are only pictures; not onto one that is not read yet.
  for (let page = place.page + (isForward ? 1 : -1); words[page]; page += isForward ? 1 : -1) {
    if (words[page].length > 0) {
      return { page, word: isForward ? 0 : words[page].length - 1 };
    }
  }
  return place;
}

/** “the words” (Chen et al., 2022, p. 3). `source`: that, or the title when no author is known. */
export function asQuote(text: string, source: string | undefined, selection: WordSelection): string {
  const [first, last] = inOrder(selection);
  const pages = first.page === last.page ? `p. ${first.page}` : `pp. ${first.page}–${last.page}`;
  return `“${text}” (${source ? `${source}, ` : ''}${pages})`;
}
