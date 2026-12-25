import { render } from '@testing-library/react';
import { renderToStaticMarkup } from 'react-dom/server';
import { drawFormula, takeFormulas } from './formula';
import { Markdown } from './Markdown';

const drawn = (tex: string) => {
  const formula = drawFormula(tex);
  return formula && renderToStaticMarkup(formula).replace(/^<math>|<\/math>$/g, '');
};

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
    ['\\left( x \\right.', '<mo>(</mo><mi>x</mi>'],
    ['95\\%', '<mn>95</mn><mo>%</mo>'],
    ['\\text{if } x', '<mtext>if\u00a0</mtext><mi>x</mi>'],
  ])('%s', (tex, expected) => {
    expect(drawn(tex)).toBe(expected);
  });

  it.each(['a_b_c', '{a', 'a}', '\\frac{a}', 'x^', '\\foo', '\\constructor', '\\__proto__', 'a & b', 'a ‹\uE0000›', ''])(
    'leaves what it cannot read: %s',
    (tex) => {
      expect(drawFormula(tex)).toBeNull();
    },
  );

  it('does not hang on a long run of braces', () => {
    expect(drawFormula('{'.repeat(100_000))).toBeNull();
  });
});

describe('takeFormulas', () => {
  it.each([
    'It costs $5 and $10.',
    'A $5 fee and 3$ more.',
    'Around $12K USD and $3K.',
    '$5-$7, or $8',
    'It pays $5 (net of fees) and 3$.',
    'Add $HOME/bin:$PATH to it.',
    'Between $ x_1 $ and',
    'Escaped \\$x_1\\$ stays.',
    '`$a_1$` and ```$b_1$```',
    '```\n$a_1$\n```',
    'one ` stray $y_1$',
    '$a_1\n\nb_1$',
  ])('leaves %j as it is', (text) => {
    expect(takeFormulas(text)).toEqual({ text, formulas: [] });
  });

  it('keeps the length of the text, so that places in it stay right', () => {
    const text = 'x $$a\n= b$$ and $y_1$, \\(c_1\\)';
    const taken = takeFormulas(text);
    expect(taken.formulas).toHaveLength(3);
    expect(taken.text).toHaveLength(text.length);
  });
});

describe('Markdown', () => {
  const show = (text: string) => render(<Markdown>{text}</Markdown>).container;

  it('draws formulas in text, bold, lists and tables, with their stars and lines left alone', () => {
    const container = show('The **set $a_1*b_1*c$** is\n\n- $n$ items\n\n| m |\n| - |\n| $x_2$ |');
    expect(container.querySelectorAll('math')).toHaveLength(3);
    expect(container.querySelector('strong math')?.textContent).toBe('a1∗b1∗c');
    expect(container.querySelector('li')?.textContent).toBe('n items');
    expect(container.querySelector('td math')).not.toBeNull();
    expect(container.querySelector('code, em')).toBeNull();
  });

  it('shows code and addresses as written', () => {
    const container = show('Text $a_1$.\n\n    echo $a_1$\n\n[here](https://example.org/?q=$a_1$) and `a_1`');
    expect(container.querySelector('pre')?.textContent).toBe('echo $a_1$\n');
    expect(container.querySelector('a')?.getAttribute('href')).toBe('https://example.org/?q=$a_1$');
    expect(container.querySelectorAll('math')).toHaveLength(1);
    expect(container.querySelector('p code')?.textContent).toBe('a_1');
  });

  it('loads no image', () => {
    const container = show('![a chart](https://example.org/x.png)');
    expect(container.querySelector('img')).toBeNull();
    expect(container.textContent).toBe('a chart');
  });
});
