import type { ApiLinked, ApiOutline, ApiSection } from '../../api/client';
import { numbersOf, stepOfItem, stepsOf, toLines, withItem, withSection } from './sections';

const item = (id: string) => ({ id, kind: 'idea', text: id, sources: [], titles: [] }) as ApiLinked;

/** "A", "> B: x y" is B in A, with two things in it. */
function outline(...lines: string[]): ApiOutline {
  const parents: string[] = ['T'];
  const sections = lines.map((line): ApiSection => {
    const [, marks, title, items = ''] = /^((?:> )*)(\w+)(?:: (.*))?$/.exec(line) as RegExpExecArray;
    const depth = marks.length / 2 + 1;
    parents[depth] = title;
    return { id: title, title, depth, parent: parents[depth - 1], text: '', items: items.split(' ').filter(Boolean).map(item) };
  });
  return { id: 'T', title: 'T', sections: [{ id: 'T', title: 'T', depth: 0, parent: null, text: '', items: [] }, ...sections] };
}
const seen = ({ sections }: ApiOutline) =>
  sections.slice(1).map(({ title, depth, items }) => `${'> '.repeat(depth - 1)}${title}${items.length > 0 ? `: ${items.map(({ id }) => id).join(' ')}` : ''}`);

describe('Sections of an outline (step 72c)', () => {
  it.each([
    ['one on each line', 'Intro\n\nMethod \r\nEnd', ['1 Intro', '1 Method', '1 End']],
    ['further in', 'Intro\nMethod\n    Data\n        Boxes\n    Model\nEnd', ['1 Intro', '1 Method', '2 Data', '3 Boxes', '2 Model', '1 End']],
    ['with tabs', 'A\n\tB\n\t\tC\nD', ['1 A', '2 B', '3 C', '1 D']],
    ['all of it further in', '  A\n    B\n  C', ['1 A', '2 B', '1 C']],
    ['out by half', 'A\n    B\n  C\nD', ['1 A', '2 B', '2 C', '1 D']],
    ['as Markdown', '# A\n## B\n### C\n# D #1', ['1 A', '2 B', '3 C', '1 D #1']],
    ['as Markdown under a title', '## A\n### B', ['1 A', '2 B']],
    ['with numbers', '1. A\n1.1 B\n1.1.2. C\n2) D', ['1 A', '2 B', '3 C', '1 D']],
    ['as a list', '- A\n  - B\n  * C\n- D', ['1 A', '2 B', '2 C', '1 D']],
    ['what only looks like a mark', '3 experiments\n#1 idea\n2026 in review', ['1 3 experiments', '1 #1 idea', '1 2026 in review']],
    ['nothing', ' \n\n', []],
  ])('reads lines: %s', (_, text, expected) => {
    expect(toLines(text).map(({ title, depth }) => `${depth} ${title}`)).toEqual(expected);
  });

  it('numbers them as the text will', () => {
    expect(numbersOf(outline('A', '> B', '> C', '> > D', 'E', '> F').sections)).toEqual(['', '1', '1.1', '1.2', '1.2.1', '2', '2.1']);
  });

  it('moves a thing past the one beside it, then into the next section, and back', () => {
    let now = outline('A: x y', '> B', 'C: z');
    const go = (id: string, by: -1 | 1) => {
      const from = now.sections.find(({ items }) => items.some((one) => one.id === id))!.id;
      now = withItem(now, item(id), from, stepOfItem(now.sections, from, id, by));
      return seen(now);
    };
    expect(go('x', 1)).toEqual(['A: y x', '> B', 'C: z']);
    expect(go('x', 1)).toEqual(['A: y', '> B: x', 'C: z']);
    expect(go('x', 1)).toEqual(['A: y', '> B', 'C: x z']);
    expect(go('x', 1)).toEqual(['A: y', '> B', 'C: z x']);
    expect(stepOfItem(now.sections, 'C', 'x', 1)).toBeUndefined();
    expect(go('x', -1)).toEqual(['A: y', '> B', 'C: x z']);
    expect(go('x', -1)).toEqual(['A: y', '> B: x', 'C: z']);
    expect(go('x', -1)).toEqual(['A: y x', '> B', 'C: z']);
  });

  it('keeps one of a thing that is in both sections, and takes it out of one', () => {
    const now = outline('A: x y', 'B: y x');
    expect(seen(withItem(now, item('x'), 'A', { into: 'B', before: 'y' }))).toEqual(['A: y', 'B: x y']);
    expect(seen(withItem(now, item('x'), 'A'))).toEqual(['A: y', 'B: y x']);
  });

  it('moves a section with those in it', () => {
    let now = outline('A', '> B: x', '> > C', 'D', '> E');
    const go = (id: string, step: 'up' | 'down' | 'in' | 'out') => {
      now = withSection(now, id, stepsOf(now.sections, id)[step]!);
      return seen(now);
    };
    expect(go('D', 'up')).toEqual(['D', '> E', 'A', '> B: x', '> > C']);
    expect(go('A', 'in')).toEqual(['D', '> E', '> A', '> > B: x', '> > > C']);
    expect(go('B', 'out')).toEqual(['D', '> E', '> A', '> B: x', '> > C']);
    expect(go('E', 'down')).toEqual(['D', '> A', '> E', '> B: x', '> > C']);
    expect(go('B', 'out')).toEqual(['D', '> A', '> E', 'B: x', '> C']);
    expect(go('D', 'down')).toEqual(['B: x', '> C', 'D', '> A', '> E']);
    expect(now.sections.find(({ id }) => id === 'C')?.parent).toBe('B');
  });

  it('offers no step that cannot be done', () => {
    const { sections } = outline('A', '> B', '> > C', '> > > D', 'E', '> F');
    expect(Object.keys(stepsOf(sections, 'T'))).toEqual([]);
    expect(Object.keys(stepsOf(sections, 'A'))).toEqual(['down']);
    expect(Object.keys(stepsOf(sections, 'B'))).toEqual(['out']);
    expect(Object.keys(stepsOf(sections, 'E'))).toEqual(['up', 'in']);
    const deep = outline('A', 'B', '> C', '> > D', '> > > E');
    expect(Object.keys(stepsOf(deep.sections, 'B'))).toEqual(['up']); // the fifth level would be too deep
  });
});
