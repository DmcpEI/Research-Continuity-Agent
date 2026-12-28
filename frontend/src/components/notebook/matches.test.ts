import { excerpt, withoutMarks } from './matches';

const shown = (text: string, words: string, length = 1000) =>
  excerpt(text, words, length)
    .map((part) => (part.isMatch ? `[${part.text}]` : part.text))
    .join('');

describe('What is shown of an entry', () => {
  it.each([
    ['It slips once.', '', 'It slips once.'],
    ['It slips once.', 'SLIP on', 'It [slip]s [on]ce.'],
    ['A decisão e a Decisao.', 'decisão', 'A [decisão] e a [Decisao].'],
    ['Decisa\u0303o final', 'decisao fi', '[Decisa\u0303o] [fi]nal'], // the accent is a letter of its own
    ['The \ufb01nal 😀 grip', 'final grip', 'The [\ufb01nal] 😀 [grip]'], // one sign for "fi"
    ['gripper', 'grip ripper', '[grip][per]'], // two words that overlap
    ['', 'x', ''],
    ['On manipu- lation of', 'manipulation', 'On [manipu- lation] of'],
    ['On manipu- lation of', 'manipu', 'On [manipu]- lation of'],
    ['mani\u00adpulation', 'manipulation', '[mani\u00adpulation]'],
    ['co\u2011operate - no', 'co-operate', '[co\u2011operate] - no'],
    ['Straße', 'STRASSE', '[Straße]'],
    ['ΛΟΓΟΣ λόγος', 'λόγος', '[ΛΟΓΟΣ] [λόγος]'],
    ['a (b) .*', '.* (', 'a [(]b) [.*]'],
  ])('%j with %j', (text, words, expected) => {
    expect(shown(text, words)).toBe(expected);
  });

  it('has the rows of a table as words, without its lines (step 68)', () => {
    const answer = '**Kite** leads: **0.9**.\n\n| Run | score |\n| --- | --- |\n| Kite | 0.9 |\n| a \\| b | – |\n\nLeft out: Wren.';
    expect(withoutMarks(answer)).toBe('Kite leads: 0.9. Run, score; Kite, 0.9; a \\| b, –; Left out: Wren.');
    expect(withoutMarks('p(a | b) is | here')).toBe('p(a | b) is | here');
  });

  it('is cut between words, around the first word found', () => {
    const text = `${'long before '.repeat(40)}needle ${'and after '.repeat(40)}`;
    const cut = shown(text, 'needle', 200);
    expect(cut).toMatch(/^… (?:long |before )+\[needle\] (?:and |after )*(?:and|after) …$/);
    expect(cut.length).toBeLessThan(215);
    expect(shown(text, '', 50)).toBe('long before long before long before long before …');
    expect(shown(`${'x'.repeat(300)}needle`, 'needle', 100)).toContain('needle'); // no space to cut at
  });
});
