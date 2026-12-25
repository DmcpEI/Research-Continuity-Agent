import type { ApiCitation } from '../../api/client';
import { citeText, closestSentence, MARKER_TOKEN, sentences, stripCitationMarkers, withReferences } from './citations';

const passage = (id: string, text = 'Text.', page: number | null = null) => ({
  node_id: id,
  text,
  text_sha256: 'a'.repeat(64),
  page_start: page,
  page_end: page,
  revision_id: null,
});
const paper = (name: string, ...chunks: number[]): ApiCitation => ({
  source_id: `src:pdf/${name}`,
  title: `Paper_${name}`,
  excerpt: '',
  passages: chunks.map((n) => passage(`chk:pdf/${name}:000${n}`, 'Text.', n)),
});

/** The text with its markers written as [n], and the claims behind them. */
const read = (content: string, citations: ApiCitation[]) => {
  const cited = citeText(content, citations);
  return {
    text: cited.text.replace(MARKER_TOKEN, (_, i) => `[${cited.markers[Number(i)].note.number}]`),
    claims: cited.markers.map(({ claim }) => claim.trim()),
    notes: cited.notes.map(({ number, sourceId, passage: p }) => [number, sourceId, p?.node_id ?? null]),
  };
};

describe('Citations as numbers (step 59)', () => {
  it('numbers passages in reading order and gives one passage one number', () => {
    const { text, notes } = read(
      'B packs [[chk:pdf/b:0002]]. A plans [[chk:pdf/a:0001]][[chk:pdf/b:0002]].',
      [paper('a', 1), paper('b', 2)],
    );
    expect(text).toBe('B packs[1]. A plans[2][1].');
    expect(notes).toEqual([
      [1, 'src:pdf/b', 'chk:pdf/b:0002'],
      [2, 'src:pdf/a', 'chk:pdf/a:0001'],
    ]);
  });

  it('drops a marker for a source that is not saved with the answer', () => {
    expect(read('Fact [[chk:pdf/other:0009]]. More [src:pdf/other].', [paper('a', 1)]).text).toBe('Fact. More.');
  });

  it('points to the paper alone when a marker names it as a whole, or a passage that was not kept', () => {
    const { text, notes } = read('One [[chk:pdf/a:0001]]. Two [[src:pdf/a]]. Three [[chk:pdf/a:0009]].', [paper('a', 1)]);
    expect(text).toBe('One[1]. Two[2]. Three[2].');
    expect(notes).toEqual([
      [1, 'src:pdf/a', 'chk:pdf/a:0001'],
      [2, 'src:pdf/a', null],
    ]);
  });

  it('points to the source for answers saved without passages', () => {
    const old = { source_id: 'src:pdf/a', title: 'A', excerpt: 'x' };
    const { text, notes } = read('Fact [[chk:pdf/a:0004]]. More [src:pdf/a].', [old]);
    expect(text).toBe('Fact[1]. More[1].');
    expect(notes).toEqual([[1, 'src:pdf/a', null]]);
  });

  it('lists a source no marker points to', () => {
    expect(read('Fact.', [paper('a', 1)]).notes).toEqual([[1, 'src:pdf/a', 'chk:pdf/a:0001']]);
  });

  it.each([
    ['a list', '- [[chk:pdf/a:0001]] First\n- Second [[chk:pdf/a:0001]]', '- [1] First\n- Second[1]'],
    ['a paragraph that opens with one', 'One.\n\n[[chk:pdf/a:0001]] Two.', 'One.\n\n[1] Two.'],
    ['a marker on its own line', 'One.\n\n[[chk:pdf/a:0001]]\n\nTwo.', 'One.[1]\n\nTwo.'],
    ['a table', '| a | b |\n|---|---|\n| x [[chk:pdf/a:0001]] | y |', '| a | b |\n|---|---|\n| x[1] | y |'],
  ])('keeps the shape of %s', (_, content, shown) => {
    expect(read(content, [paper('a', 1)]).text).toBe(shown);
  });

  it('survives a saved list that is not one, or holds nothing', () => {
    for (const saved of [null, {}, [null], [{ source_id: 3 }]]) {
      expect(read('Fact [[chk:pdf/a:0001]].', saved as never)).toEqual({ text: 'Fact.', claims: [], notes: [] });
    }
  });

  it('survives saved citations of the wrong shape', () => {
    const bad = [
      { source_id: 7 },
      { source_id: 'paper' },
      { source_id: 'src:pdf/a', title: null, passages: [null, { node_id: 3 }, { ...passage('x'), text_sha256: 'bad' }] },
    ] as unknown as ApiCitation[];
    expect(read('Fact [[chk:pdf/a:0001]].', bad).notes).toEqual([[1, 'src:pdf/a', null]]);
  });

  it('takes as the statement what stands before the marker, not the one before that', () => {
    const { claims } = read(
      'Intro words here. The robot packs heavy boxes first [[chk:pdf/a:0001]] and the planner checks stability after [[chk:pdf/a:0002]].',
      [paper('a', 1, 2)],
    );
    expect(claims).toEqual(['The robot packs heavy boxes first', 'and the planner checks stability after']);
  });

  it('copies with numbers and what they stand for', () => {
    expect(withReferences(citeText('B packs [[chk:pdf/b:0002]].', [paper('b', 2)]))).toBe(
      'B packs[1].\n\nReferences\n[1] Paper b, p. 2\n',
    );
    expect(withReferences(citeText('No source.', []))).toBe('No source.');
  });

  it('reads long runs of spaces and of markers in linear time', () => {
    const started = performance.now();
    citeText(`${' '.repeat(50_000)}x ${'[[chk:pdf/a:0001]] '.repeat(5_000)}`, [paper('a', 1)]);
    expect(performance.now() - started).toBeLessThan(1500);
  });
});

describe('The sentence closest to a statement', () => {
  const text =
    'e. The method follows Li et al. (2021) closely. Items packed with all constraints undergo smaller displacements. In the 10 item case, 768 out of 971\nplans are executed successfully. We thank the reviewers.';

  it('splits sentences without breaking on abbreviations', () => {
    expect(sentences(text)).toHaveLength(5);
    expect(sentences(text)[1]).toBe('The method follows Li et al. (2021) closely.');
  });

  it('finds the one with the same numbers and words', () => {
    const parts = sentences(text);
    expect(parts[closestSentence('768 of 971 plans were executed successfully', parts)]).toMatch(/^In the 10 item/);
    expect(parts[closestSentence('constraints lead to smaller displacement of items', parts)]).toMatch(/^Items packed/);
  });

  it('chooses none when no sentence is close', () => {
    expect(closestSentence('Suction cups fail on porous cardboard', sentences(text))).toBe(-1);
    expect(closestSentence('', sentences(text))).toBe(-1);
  });
});

describe('Text without markers', () => {
  it.each([
    ['Packing works [[1, 3]] well.', 'Packing works well.'],
    ['Packing works [[2]][[1,2]].', 'Packing works.'],
    ['Packing works [[1', 'Packing works'],
    ['Packing works [[1, ', 'Packing works'],
    ['Packing works [[12]', 'Packing works'],
    ['Result [[src:pdf/a]] with details [chk:pdf/a:0009]', 'Result with details'],
    ['Bags fail. [[chk:pdf/bag:0002]] Another failure\n[[chk:pdf/bag_a_gen', 'Bags fail. Another failure'],
  ])('hides the markers in %j', (draft, shown) => {
    expect(stripCitationMarkers(draft)).toBe(shown);
  });

  it.each(['As shown in [1', 'See [12] and [3', 'Index it as arr[i', 'See the footnote [^1', 'Options: [a, b'])(
    'keeps ordinary brackets in %j',
    (draft) => {
      expect(stripCitationMarkers(draft)).toBe(draft);
    },
  );

  it('is cleaned in linear time and still drops its real marker', () => {
    // Each "[src:" used to scan to the end of the text: 20,000 of them took seconds.
    const started = performance.now();
    const shown = stripCitationMarkers(`Packing works. ${'[src:'.repeat(20_000)} done [src:pdf/a_b]`);
    expect(performance.now() - started).toBeLessThan(500);
    expect(shown).not.toContain('[src:pdf/a_b]');
  });
});
