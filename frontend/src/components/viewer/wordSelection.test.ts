import type { PageWord } from '../../api/client';
import { aroundWords, asQuote, nearestWord, selectedBoxes, selectedText, stepFrom, type WordSelection } from './wordSelection';

const SIZE = { width: 600, height: 800 };
const word = (text: string, x: number, y: number, width = 0.08): PageWord => ({
  text,
  boxes: [{ x, y, width, height: 0.0125 }],
});
// Two columns of two lines, read down the left one first, as the server gives them.
const PAGE = [
  word('Bags', 0.1, 0.1),
  word('open', 0.19, 0.1),
  word('here.', 0.1, 0.12),
  word('Arms', 0.19, 0.12),
  word('close', 0.55, 0.1),
  word('them', 0.64, 0.1),
  word('again', 0.55, 0.12),
];
const at = (from: number, to: number, page = 1, toPage = page): WordSelection => ({
  from: { page, word: from },
  to: { page: toPage, word: to },
});
const near = (x: number, y: number) => PAGE[nearestWord(PAGE, x, y, SIZE)?.word ?? -1]?.text;

describe('nearestWord (step 66a)', () => {
  it('takes the word under the pointer, and the nearest one between words, lines and columns', () => {
    expect(near(0.2, 0.105)).toBe('open');
    expect(near(0.182, 0.105)).toBe('Bags');
    expect(near(0.2, 0.1135)).toBe('open');
    expect(near(0.2, 0.119)).toBe('Arms');
    expect(near(0.3, 0.125)).toBe('Arms');
    expect(near(0.5, 0.125)).toBe('again');
  });

  it('gives the empty rest of a short line to its last word', () => {
    // The end of a paragraph, and the first line of the other column at the same height.
    const lines = [word('long', 0.1, 0.1, 0.4), word('short.', 0.1, 0.12), word('other', 0.55, 0.12)];
    const nearestTo = (x: number, y: number) => nearestWord(lines, x, y, SIZE)?.word;
    expect(nearestTo(0.4, 0.126)).toBe(1);
    expect(nearestTo(0.19, 0.126)).toBe(1);
    expect(nearestTo(0.4, 0.111)).toBe(0);
    expect(nearestTo(0.56, 0.126)).toBe(2);
  });

  it('ends the rest of a line where another word stands', () => {
    // The stamp at the margin, or a superscript, ends its own line; the gap is beside two others.
    const line = [word('2024', 0.05, 0.1, 0.02), word('few', 0.2, 0.1), word('years,', 0.3, 0.1), word('next', 0.2, 0.12)];
    expect([1, 2]).toContain(nearestWord(line, 0.29, 0.105, SIZE)?.word);
    expect(nearestWord(line, 0.1, 0.105, SIZE)?.word).toBe(0);
  });

  it('takes the word over the pointer, not one before it whose comma reaches lower', () => {
    const line = [word('tasks,', 0.1, 0.1), word('our', 0.19, 0.1), word('method', 0.28, 0.1)];
    line[0].boxes[0].height = 0.016;
    expect(nearestWord(line, 0.3, 0.1145, SIZE)?.word).toBe(2);
  });

  it('measures in points, and finds nothing on a page without words', () => {
    expect(nearestWord(PAGE, 0.05, 0.105, SIZE)?.distance).toBeCloseTo(30);
    expect(nearestWord([], 0.5, 0.5, SIZE)).toBeNull();
  });

  it('knows both parts of a word cut at a line end', () => {
    const cut = { text: 'grippers', boxes: [word('', 0.4, 0.1).boxes[0], word('', 0.1, 0.12).boxes[0]] };
    expect(nearestWord([PAGE[0], cut], 0.11, 0.126, SIZE)?.word).toBe(1);
  });
});

describe('what is selected (step 66a)', () => {
  it('gives some words before and after it, to tell where it stands', () => {
    const words = { 1: PAGE, 2: PAGE };
    const all = PAGE.map(({ text }) => text).join(' ');
    expect(aroundWords({ 1: PAGE }, at(1, 2), 1)).toBe('Bags open here. Arms');
    expect(aroundWords({ 1: PAGE }, at(1, 1), 2)).toBe('Bags open here. Arms'); // fewer before it than asked for
    expect(aroundWords({ 1: PAGE }, at(2, 1), 99)).toBe(all);
    expect(aroundWords(words, { from: { page: 1, word: 1 }, to: { page: 2, word: 0 } }, 1)).toBe(`${all} Bags open`);
    expect(aroundWords({ 1: PAGE }, { from: { page: 1, word: 1 }, to: { page: 3, word: 0 } }, 1)).toBeNull();
  });

  it('reads the words in order whichever way they were drawn', () => {
    expect(selectedText({ 1: PAGE }, at(1, 4))).toBe('open here. Arms close');
    expect(selectedText({ 1: PAGE }, at(4, 1))).toBe('open here. Arms close');
    expect(selectedText({ 1: PAGE }, at(2, 2))).toBe('here.');
  });

  it('goes on to the next page, and is not known before all its pages are read', () => {
    const selection = at(6, 0, 1, 3);
    expect(selectedText({ 1: PAGE, 2: [], 3: PAGE }, selection)).toBe('again Bags');
    expect(selectedText({ 1: PAGE, 3: PAGE }, selection)).toBeNull();
  });

  it('marks each line once, and not the gap between columns', () => {
    const boxes = selectedBoxes(1, { 1: PAGE }, at(0, 4), SIZE);
    expect(boxes.map(({ x, width }) => [x, Number(width.toFixed(3))])).toEqual([
      [0.1, 0.17],
      [0.1, 0.17],
      [0.55, 0.08],
    ]);
    expect(selectedBoxes(2, { 1: PAGE }, at(0, 4), SIZE)).toEqual([]);
    // Two words at one height in two columns, one after the other in reading order.
    expect(selectedBoxes(1, { 1: [PAGE[1], PAGE[4]] }, at(0, 1), SIZE)).toHaveLength(2);
  });

  it('is quoted with its paper and pages', () => {
    expect(asQuote('Bags open', 'A paper', at(0, 1, 3))).toBe('“Bags open” (A paper, p. 3)');
    expect(asQuote('again Bags', undefined, at(6, 0, 3, 4))).toBe('“again Bags” (pp. 3–4)');
    expect(asQuote('again Bags', 'A paper', { from: at(0, 0, 4).from, to: at(6, 6, 3).to })).toContain('pp. 3–4');
  });
});

describe('stepFrom (step 66a)', () => {
  const words = { 1: PAGE, 2: [], 3: PAGE };
  const sizes = [SIZE, SIZE, SIZE, SIZE];
  const go = (word: number, key: Parameters<typeof stepFrom>[1], page = 1) => stepFrom({ page, word }, key, words, sizes);

  it('goes by word, and by line within the column', () => {
    expect(go(1, 'ArrowRight')).toEqual({ page: 1, word: 2 });
    expect(go(1, 'ArrowLeft')).toEqual({ page: 1, word: 0 });
    expect(go(1, 'ArrowDown')).toEqual({ page: 1, word: 3 });
    expect(go(6, 'ArrowUp')).toEqual({ page: 1, word: 4 });
  });

  it('goes over a page without text, and stops at the ends', () => {
    expect(go(6, 'ArrowRight')).toEqual({ page: 3, word: 0 });
    expect(go(0, 'ArrowLeft', 3)).toEqual({ page: 1, word: 6 });
    expect(go(0, 'ArrowLeft')).toEqual({ page: 1, word: 0 });
    expect(go(6, 'ArrowDown', 3)).toEqual({ page: 3, word: 6 }); // page 4 is not read yet
  });
});
