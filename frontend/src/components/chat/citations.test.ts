import type { ApiCitation } from '../../api/client';
import { citeText, closestPart, MARKER_TOKEN, sentences, stripCitationMarkers, toSourceId, withReferences } from './citations';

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
  it('counts a highlight to its paper, and drops a saved one with a broken note', () => {
    const mark = 'src:pdf/a#highlight-1';
    const cite = (note: unknown) => [{ ...paper('a'), passages: [{ ...passage(mark), note }] }] as ApiCitation[];
    expect(read(`Yes [[${mark}]].`, cite('Try')).notes).toEqual([[1, 'src:pdf/a', mark]]);
    expect(read(`Yes [[${mark}]].`, cite({ bad: 1 })).notes).toEqual([[1, 'src:pdf/a', null]]);
    expect(['chk:pdf/a:0001', mark, 'src:note/b', 'chk:note/b'].map(toSourceId)).toEqual([
      'src:pdf/a', 'src:pdf/a', 'src:note/b', 'src:note/b',
    ]);
  });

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

  it('takes a table, or lines of numbers, as one statement', () => {
    const lines = 'GripNet reached these rates:\nSim: 0.85, 0.83, 0.84\nReal: 0.71, 0.73, 0.72';
    expect(read(`${lines} [[chk:pdf/a:0001]]`, [paper('a', 1)]).claims).toEqual([lines]);
  });

  it('copies with numbers and what they stand for', () => {
    expect(withReferences(citeText('B packs [[chk:pdf/b:0002]].', [paper('b', 2)]))).toBe(
      'B packs[1].\n\nReferences\n[1] Paper b, p. 2\n',
    );
    const reference = { type: 'misc', title: '', authors: ['Berg, Ann'], year: '2024', venue: '', volume: '', number: '', pages: '', publisher: '', doi: '', arxiv: '2401.00001', url: '', key: 'k' } as const;
    expect(withReferences(citeText('B packs [[chk:pdf/b:0002]].', [paper('b', 2)]), (id) => (id === 'src:pdf/b' ? { ...reference, authors: [...reference.authors] } : null))).toBe(
      'B packs[1].\n\nReferences\n[1] Berg, A. (2024). Paper b. arXiv:2401.00001. https://arxiv.org/abs/2401.00001, p. 2\n',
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

  const marked = (claim: string, passage = text) => {
    const part = closestPart(claim, passage);
    return part && passage.slice(...part);
  };

  it('finds the one with the same numbers and words', () => {
    expect(marked('768 of 971 plans were executed successfully')).toMatch(/^In the 10 item/);
    expect(marked('constraints lead to smaller displacement of items')).toMatch(/^Items packed/);
  });

  it('chooses none when no sentence is close', () => {
    expect(marked('Suction cups fail on porous cardboard')).toBeNull();
    expect(marked('')).toBeNull();
    expect(marked('Anything at all', '')).toBeNull();
  });

  const results = `Tab. I shows that our method GripNet achieves an average grasp success rate (GSR) of 0.85 in simulation, ahead of PickNet.

TABLE III
RESULTS OF THE METHODS IN REAL-WORLD EXPERIMENTS.
Methods Bottle Mug Pan Average GSR
PickNet [28] 8/10 6/10 7/10 0.73
GripNet (Ours) 8/10 8/10 9/10 0.83
OldNet [3] 1/10 2/10 1/10 0.14`;

  it('takes the place with the value of the statement over one that shares more words', () => {
    expect(marked('GripNet achieved an average grasp success rate of 0.83 in real-world experiments', results)).toBe(
      'GripNet (Ours) 8/10 8/10 9/10 0.83',
    );
    expect(marked('PickNet achieved an average grasp success rate of 73%', results)).toBe('PickNet [28] 8/10 6/10 7/10 0.73');
  });

  it.each([
    // [the statement, the right words, words that only share a number with it]
    ['GripNet improves the success rate by 5% on unseen objects', 'GripNet improves success on unseen objects by five points.', 'The setup is in Fig. 5.'],
    ['GripNet improves the success rate by 5% on unseen objects', 'GripNet improves success on unseen objects by five points.', 'We build on ResNet [5].'],
    ['Depth input improves grasp success by 12% on novel objects', 'Depth input improves grasp success on novel objects.', 'Training ran for 12 epochs of success.'],
    ['The method of [128] reached high accuracy on grasping', 'The method reached high accuracy on grasping novel objects.', 'We follow [128].'],
    ['The set has 1.6 million images of objects', 'The set has 1,600,000 images of objects.', 'Its loss on objects was 1.6 at the end.'],
    ['It runs on Python 3.10 with CUDA support enabled', 'It runs with CUDA support enabled on Python.', 'The error was 3.10 mm.'],
    ['Success rose to 0.9 on novel objects', 'The success rate rose to 0.90 on novel objects.', 'We set momentum 0.9.'],
    ['GripNet reached 90% accuracy', 'GripNet reached 0.90 accuracy there.', 'We used 90 objects for GripNet.'],
    ['GripNet reached 83 percent success in real experiments', 'GripNet reached 83% success there.', 'GripNet had 83 real objects in experiments.'],
    ['GripNet reached 100% success there', 'GripNet reached success each time there.', 'See part 1 on GripNet.'],
    ['The similarity of GripNet objects is 0.0', 'The similarity of GripNet objects is 0.00.', 'GripNet objects range from 0 to 4 here.'],
    ['GripNet uses 20,000 images per object', 'In Section 6.2, 20 thousand images per object are used.', 'GripNet and 20 people met.'],
    ['The set has 1.6 million images of objects', 'The set has 1.6M images of objects.', 'Its loss on objects was 1.6 at the end.'],
    ['GripNet needs 125ms and stays under 100 grams, though 100 is a lot', 'GripNet needs 125.5 or 125 ms.', 'GripNet needs 7 tries.'],
    ['In Table 5, 83% of the grasps succeed', 'Overall 83% of the grasps succeed.', 'The other grasps in Table 5 succeed later.'],
  ])('takes a number only where it means the same: %s', (claim, right, chance) => {
    expect(marked(claim, `${right} ${chance}`)).toBe(right);
    expect(marked(claim, `${chance} ${right}`)).toBe(right);
  });

  it.each(['83.0%', '0.83', '83.4%', '83 percent'])('knows 83%% written as %s', (written) => {
    const sentence = `GripNet reached a success rate of ${written} in real experiments.`;
    expect(marked('GripNet reached a success rate of 83% in real experiments', `We tested it. ${sentence}`)).toBe(sentence);
  });

  it.each([
    ['GripNet reached 0.91 over 3 trials', 'GripNet reached 0.85 over 3 trials.'],
    ['GripNet reached 91% success on 5 objects', 'GripNet reached 85% success on 5 household objects.'],
  ])('another number in common does not make another score right: %s', (claim, passage) => {
    expect(marked(claim, passage)).toBeNull();
  });

  it('does not take the number of a heading for a score', () => {
    const section = '4.2 Results\nGripNet grasps novel objects in clutter with high success.';
    expect(marked('GripNet grasps novel objects with 0.83 success in clutter', section)).toContain('GripNet grasps novel');
  });

  it('reads the unit of a table from its header', () => {
    const table = 'Corpus Lines Words Tokens\nWMT 29.47M 1 003M 883.5M\nUGC 51.39M 1 125M 1 041M';
    expect(marked('The WMT corpus has 29.47 million lines', table)).toBe('WMT 29.47M 1 003M 883.5M');
    expect(marked('The WMT corpus has 29.47 million lines', table.replace(/M/g, ''))).toContain('29.47');
  });

  it('counts a number of the statement once, however often it is repeated', () => {
    const right = 'The score returns L minus 1.0 there.';
    const chance = 'The score counts below 100 stars.';
    expect(marked('With 100 stars or fewer than 100 stars, so not 100, the score returns 1.0', `${chance} ${right}`)).toBe(right);
  });

  it('joins rows the statement names, and not across a long table', () => {
    const near = 'Method A B C\nOldNet 0.61 0.50 0.73\nGripNet 0.80 0.81 0.83\nPickNet 0.70 0.71 0.73';
    expect(marked('GripNet reached 0.83 while PickNet had 0.73', near)).toBe(
      'GripNet 0.80 0.81 0.83\nPickNet 0.70 0.71 0.73',
    );
    const far = ['GripNet 0.80 0.81 0.83', ...Array(40).fill('OtherNet 0.50 0.51 0.52'), 'PickNet 0.08 0.09 0.10'].join('\n');
    expect(marked('GripNet reached 0.83 and PickNet 0.10', far)).toBe('GripNet 0.80 0.81 0.83');
  });

  it('marks from the first to the last row when the values are in several', () => {
    expect(marked('GripNet reached 0.83, against 0.73 for PickNet', results)).toBe(
      'PickNet [28] 8/10 6/10 7/10 0.73\nGripNet (Ours) 8/10 8/10 9/10 0.83',
    );
  });

  it('marks nothing when the closest sentence states another value', () => {
    expect(marked('GripNet achieves an average grasp success rate of 0.91 in simulation', results)).toBeNull();
  });

  it('marks nothing when a value is in several places and no word tells them apart', () => {
    const twice = 'Method A B C\nFastPack 0.70 0.81 0.66\nSlowPack 0.70 0.55 0.61';
    expect(marked('The precision was 0.70', twice)).toBeNull();
    expect(marked('The precision of SlowPack was 0.70', twice)).toBe('SlowPack 0.70 0.55 0.61');
  });

  it('reads thousands with a comma as one number', () => {
    const counts = 'Language commits edits\nHindi 197 158 277\nEnglish 197,019 255,056 339,430\nTamil 114, 243 90 12';
    expect(marked('The dataset has 197,019 commits', counts)).toBe('English 197,019 255,056 339,430');
    expect(marked('The dataset has 114243 commits', counts)).toBe('Tamil 114, 243 90 12');
  });

  it('does not take the number of a table, a year or a number in a name for a value', () => {
    const caption = 'We compare with GPT-3.5 as of 2019. Table 3.1 lists the accuracy of all planners on boxes. GPT-3.5 fails 4.2 times in 9.';
    expect(marked('Table 3.1 gives the accuracy of the planners on boxes', caption)).toMatch(/^Table 3\.1 lists/);
    expect(marked('The accuracy of all planners on boxes, GPT-3.5 among them', caption)).toMatch(/^Table 3\.1 lists/);
    expect(marked('In 2019 the accuracy of all planners on boxes was listed', caption)).toMatch(/^Table 3\.1 lists/);
  });

  it('marks a sentence that runs over a line end, as it stands in the passage', () => {
    const broken = 'We use WikiSmall (Zhu et al.\n2010), which has aligned pairs. The dataset has 88,837 pairs for training.';
    expect(marked('WikiSmall has aligned sentence pairs', broken)).toBe('We use WikiSmall (Zhu et al.\n2010), which has aligned pairs.');
  });

  it('stays quick on long passages', () => {
    const started = performance.now();
    marked('It scored 0.83 on Table 1, 2, 3', `${'Table 1, 2 and 3, '.repeat(4000)}\n${'1,234 0.5 7\n'.repeat(4000)}`);
    expect(performance.now() - started).toBeLessThan(1500);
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
