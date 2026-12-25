import { render } from '@testing-library/react';
import { drawFormula } from './formula';
import { Markdown } from './Markdown';

const show = (text: string) => render(<Markdown>{text}</Markdown>).container;
const drawn = (tex: string) => show(`$${tex}$`).querySelector('math')?.innerHTML;

describe('drawFormula', () => {
  it.each([
    ['A_{CH}', '<msub><mi>A</mi><mi>CH</mi></msub>'],
    ["H'_c", '<msubsup><mi>H</mi><mi>c</mi><mo>′</mo></msubsup>'],
    ['x^2_i', '<msubsup><mi>x</mi><mi>i</mi><mn>2</mn></msubsup>'],
    ['x_10', '<msub><mi>x</mi><mn>1</mn></msub><mn>0</mn>'],
    ['M_{\\phi_\\mu}', '<msub><mi>M</mi><msub><mi>ϕ</mi><mi>μ</mi></msub></msub>'],
    ['\\mathbb{R}^{100}', '<msup><mi>ℝ</mi><mn>100</mn></msup>'],
    ['\\mathbb{E}', '<mi>𝔼</mi>'],
    ['\\mathbf{x}\\mathcal{L}\\bm{Az}', '<mi>𝐱</mi><mi>𝓛</mi><mi>𝐀𝐳</mi>'],
    ['\\frac{a+b}{2}', '<mfrac><mrow><mi>a</mi><mo>+</mo><mi>b</mi></mrow><mn>2</mn></mfrac>'],
    ['\\sqrt{x}', '<msqrt><mi>x</mi></msqrt>'],
    ['\\hat{y}', '<mover accent="true"><mi>y</mi><mo>^</mo></mover>'],
    ['\\left( x \\right.', '<mo stretchy="true">(</mo><mi>x</mi>'],
    ['|x|^2', '<mo stretchy="false">|</mo><mi>x</mi><msup><mo stretchy="false">|</mo><mn>2</mn></msup>'],
    ['5~\\mathrm{ms}', '<mn>5</mn><mspace width="0.3em"></mspace><mtext>ms</mtext>'],
    ['\\sum\\limits_{i=1}^n i', '<msubsup><mo>∑</mo><mrow><mi>i</mi><mo>=</mo><mn>1</mn></mrow><mi>n</mi></msubsup><mi>i</mi>'],
    ['x = 95\\%', '<mi>x</mi><mo>=</mo><mn>95</mn><mo>%</mo>'],
    ['\\text{if } x', '<mtext>if&nbsp;</mtext><mi>x</mi>'],
  ])('%s', (tex, expected) => {
    expect(drawn(tex)).toBe(expected);
  });

  it.each(['a_b_c', '{a', 'a}', '\\frac{a}', 'x^', '\\foo', '\\constructor', '\\__proto__', 'a & b', '\\sqrt[3]{x}', '\\left x', ''])(
    'leaves what it cannot read: %s',
    (tex) => {
      expect(drawFormula(tex)).toBeNull();
    },
  );

  it('does not hang on a long run of braces', () => {
    expect(drawFormula('{'.repeat(100_000))).toBeNull();
  });
});

/** Texts with a dollar that are no formula, or stand where Markdown has none: shown as written. */
const PLAIN = [
  'It costs $5 and $10.',
  'A $5 fee and 3$ more.',
  'Around $12K USD and $3K.',
  '$5-$7, or $8',
  'It pays $5 (net of fees) and 3$.',
  'It is $5/h or 4$ now',
  'from $5+ to 3$',
  'costs $0.50 (input) / 1$ (output)',
  'Cost ($/h) or ($/day)',
  'It is $0.50/1$ now',
  'Use $a/b or c$ here',
  'Add $HOME/bin:$PATH to it.',
  'Saved to ${run_dir}/${seed}.json',
  'Set $src/$dst first',
  'Use $project-$version here',
  "$('a').$('b')",
  '^$|^[a-z]+$',
  'Between $ x_1 $ and',
  'awk {print $1} a | awk {print $2}',
];

describe('Markdown', () => {
  it.each(PLAIN)('leaves %j as it is', (text) => {
    const container = show(text);
    expect(container.querySelector('math')).toBeNull();
    expect(container.textContent).toBe(text);
  });

  it('draws formulas in text, bold, lists and tables, with their stars and lines left alone', () => {
    const container = show('The **set $a_1*b_1*c$** is\n\n- $n$ items\n\n| m |\n| - |\n| $x_2$ |');
    expect(container.querySelectorAll('math')).toHaveLength(3);
    expect(container.querySelector('strong math')?.textContent).toBe('a1∗b1∗c');
    expect(container.querySelector('li')?.textContent).toBe('n items');
    expect(container.querySelector('td math')).not.toBeNull();
    expect(container.querySelector('code, em')).toBeNull();
  });

  it.each(['$loss = -\\frac{1}{n}$', '$f_{req}(*, word) = f_{req}(word, *)$', '$\\int f(x) dx$', '$n$-th', '$0.85 \\times 10$'])(
    'draws %s',
    (text) => {
      const container = show(text);
      expect(container.querySelectorAll('math')).toHaveLength(1);
      expect(container.textContent).not.toContain('$');
    },
  );

  it('draws a formula on lines of its own, also in a quote', () => {
    for (const text of ['$$\na = b\n$$', '> [!note]\n> $$\n> a = b\n> $$']) {
      const math = show(text).querySelector('.formula.is-block math');
      expect(math?.getAttribute('display')).toBe('block');
      expect(math?.textContent).toBe('a=b');
    }
  });

  it.each([
    ['a block', '```\n$a_1$ `k`\n```\n\nThe $k$ best.', 'pre', '$a_1$ `k`\n'],
    ['an indented block', 'Text $a_1$.\n\n    echo $a_1$', 'pre', 'echo $a_1$'],
    ['a line', 'Run `$a_1$` and $k$', 'code', '$a_1$'],
    ['an address', 'see https://example.org/?q=$a_1$', 'a', 'https://example.org/?q=$a_1$'],
    ['a clipped reference', 'as shown[\\[1\\]](https://example.org/#cite_note-1)', 'a', '[1]'],
    ['escaped brackets', 'as shown in \\[12\\] and \\(a\\)', 'p', 'as shown in [12] and (a)'],
    ['escaped dollars', 'It is \\$x_1\\$ now', 'p', 'It is $x_1$ now'],
    ['the cells of a table', '| $/hour | $/token |\n| - | - |\n| 1 | 2 |', 'tr', '$/hour$/token'],
    ['the description of an image', '![plot of $x_1$](https://example.org/a.png)', 'p', 'plot of $x_1$'],
    ['lone backticks', 'Press ` once.\n\nPress ` again', 'p', 'Press ` once.'],
  ])('leaves code and addresses as written: %s', (_, text, selector, shown) => {
    expect(show(text).querySelector(selector)?.textContent?.trimEnd()).toBe(shown.trimEnd());
  });

  it('draws a formula after a lone backtick in another paragraph', () => {
    expect(show('Press ` once.\n\n- Press ` again with $x_1$ here').querySelectorAll('math')).toHaveLength(1);
  });

  it('loads no image', () => {
    const container = show('![a chart](https://example.org/x.png)');
    expect(container.querySelector('img')).toBeNull();
    expect(container.textContent).toBe('a chart');
  });

  it('shows a text it cannot format as typed, and the next one formatted', () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    try {
      const deep = `${'>'.repeat(6000)} deep`;
      const { container, rerender } = render(<Markdown>{deep}</Markdown>);
      expect(container.textContent).toBe(deep);
      rerender(<Markdown>**fine**</Markdown>);
      expect(container.querySelector('strong')?.textContent).toBe('fine');
    } finally {
      vi.restoreAllMocks();
    }
  });
});
