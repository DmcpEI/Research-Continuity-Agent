import { asLatex, heading, latexDocument, toLatex } from './latex';

describe('LaTeX from Markdown (step 72c)', () => {
  it.each([
    ['50% of $5 & #1 {a_b}', '50\\% of \\$5 \\& \\#1 \\{a\\_b\\}'],
    ['a\\b ~ ^ `', 'a\\textbackslash{}b \\textasciitilde{} \\textasciicircum{} \\textasciigrave{}'],
    ["--size --- '' << >> ,,", "-{}-size -{}-{}- '{}' <{}< >{}> ,{},"],
    ['θ ≤ 45° ∈ ℝ', '\\ensuremath{\\theta} \\ensuremath{\\le} 45\\ensuremath{{}^{\\circ}} \\ensuremath{\\in} R'],
    ['Ação é naïve, Łódź', 'Ação é naïve, Łódź'],
    ['x\u0304 e\u0301 \ufb01t 𝑘² ½', '\\={x} é fit k² ½'],
    ['\uf8f0a\ufffc\u200b b\u00a0c', 'a b~c'],
    ['漢字 Привет', '漢字 Привет'],
  ])('prints %s as it is', (text, expected) => {
    expect(asLatex(text)).toBe(expected);
  });

  it('keeps headings on the levels LaTeX has', () => {
    expect([1, 2, 3, 4, 5, 9].map((depth) => heading('A & B', depth).split('{')[0])).toEqual([
      '\\section', '\\subsection', '\\subsubsection', '\\paragraph', '\\subparagraph', '\\subparagraph',
    ]);
    expect(heading('A & B', 1)).toBe('\\section{A \\& B}');
  });

  it('turns blocks and marks into those of LaTeX', () => {
    const markdown = '> A *b* **c** `d_e`\n\n1. one\n2. two\n\n- [x] done\n- [ ] not\n\n~~old~~ line one  \nline two';
    expect(toLatex(markdown)).toBe(
      [
        '\\begin{quote}\nA \\emph{b} \\textbf{c} \\texttt{d\\_e}\n\\end{quote}',
        '\\begin{enumerate}\n\\item {}one\n\\item {}two\n\\end{enumerate}',
        '\\begin{itemize}\n\\item {}[x] done\n\\item {}[\\,] not\n\\end{itemize}',
        '[struck out: old] line one\\\\{}\nline two',
      ].join('\n\n'),
    );
  });

  it('writes code as lines that nothing in it can end', () => {
    const code = '\\end{flushleft}\n\n  x  = [1]';
    expect(toLatex(`\`\`\`\n${code}\n\`\`\``)).toBe(
      '\\begin{flushleft}\n\\ttfamily\\small\n\\mbox{}\\textbackslash{}end\\{flushleft\\}\\\\{}\n\\mbox{}\\\\{}\n\\mbox{}~ x~ = [1]\n\\end{flushleft}',
    );
  });

  it('nests no deeper than LaTeX can, and loses nothing', () => {
    const deep = toLatex(Array.from({ length: 7 }, (_, level) => `${'  '.repeat(level)}- level${level}`).join('\n'));
    expect(deep.match(/\\begin\{itemize\}/g)).toHaveLength(4);
    expect(deep).toContain('\\textendash{} level6');
    expect(toLatex(`${'> '.repeat(9)}deep`).match(/\\begin\{quote\}/g)).toHaveLength(4);
  });

  it('leads links to where they lead, and only web addresses', () => {
    expect(toLatex('[a_b](https://x.org/a_b%20c?d=1&e#f)')).toBe('\\href{https://x.org/a_b\\%20c?d=1\\&e\\#f}{a\\_b}');
    expect(toLatex('[a](https://x.org/{b}\\\\é)')).toBe('\\href{https://x.org/\\%7Bb\\%7D\\%5C\\%C3\\%A9}{a}');
    expect(toLatex('[a](file:///etc/x) ![a plot](p.png) [b][r]\n\n[r]: https://x.org')).toBe('a a plot \\href{https://x.org}{b}');
  });

  it.each([
    ['bold', '**a[^1] b[^2]**', '\\textbf{a\\footnotemark{} b\\footnotemark{}}\n\n\\addtocounter{footnote}{-1}\\footnotetext{One\n\nmore.}\n\n\\stepcounter{footnote}\\footnotetext{Two}'],
    ['a link', '[a[^1]](https://x.org)', '\\href{https://x.org}{a\\footnotemark{}}\n\n\\footnotetext{One\n\nmore.}'],
    ['a table', '| a[^1] |\n|---|', '\\noindent\\begin{tabular}{*{1}{p{0.920\\linewidth}}}\n\\textbf{a\\footnotemark{}} \\\\ \\hline\n\\end{tabular}\n\n\\footnotetext{One\n\nmore.}'],
    ['plain words', 'a[^1]', 'a\\footnote{One\n\nmore.}'],
    ['another footnote', 'a[^3]', 'a\\footnote{Three (Two)}'],
  ])('puts a footnote where LaTeX prints it: in %s', (_, markdown, expected) => {
    const notes = [['[^1]', '[^1]: One\n\n    more.'], ['[^2]', '[^2]: Two'], ['[^3]', '[^3]: Three[^2]\n\n[^2]: Two']];
    const cited = notes.filter(([name]) => markdown.includes(name)).map(([, note]) => note);
    expect(toLatex([markdown, ...cited].join('\n\n'))).toBe(expected);
  });

  it('puts no new line where none is begun, which LaTeX refuses', () => {
    expect(toLatex('\\\na')).toBe('\\leavevmode\\\\{}\na');
    expect(toLatex('*\\\na*')).toBe('\\emph{\\leavevmode\\\\{}\na}');
    expect(toLatex('a[^1]\n\n[^1]\\\nb\n\n[^1]: c')).toBe('a\\footnote{c}\n\n\\leavevmode\\\\{}\nb');
  });

  it('keeps the numbers of a list, and names that lead nowhere', () => {
    expect(toLatex('2019. A good year.\n2020. Not.')).toBe('\\begin{enumerate}\n\\item[2019.] {}A good year.\n\\item[2020.] {}Not.\n\\end{enumerate}');
    expect(toLatex('[TODO]: ask-them "Now"\n\n[a]\n\n[a]: https://x.org')).toBe('[TODO]: ask-them "Now"\n\n\\href{https://x.org}{a}');
    // Of two with one name the first counts, and the second is not lost.
    expect(toLatex('[a]\n\n[a]: https://x.org\n[a]: https://y.org')).toBe('\\href{https://x.org}{a}\n\n[a]: https://y.org');
    expect(toLatex('a[^1]\n\n[^1]: One\n\n[^1]: Two')).toBe('a\\footnote{One}\n\nTwo');
    expect(toLatex('```py title=x\n1\n```')).toContain('\\mbox{}py title=x\\\\{}\n\\mbox{}1');
  });

  it('keeps footnotes that nothing points at, each once', () => {
    expect(toLatex('a\n\n[^1]: **x[^2]** y\n\n[^2]: One\n\n    more')).toBe('a\n\n\\textbf{x\\footnotemark{}} y\n\n\\footnotetext{One\n\nmore}');
    expect(toLatex('[^1]: x\n\n[^2]: y')).toBe('x\n\ny');
    expect(toLatex('[^1]: x[^1]')).toBe('x');
  });

  it('divides in a cell what is longer than its column', () => {
    const cell = (text: string) => toLatex(`| a | b | c | d | e | f |\n|---|---|---|---|---|---|\n| ${text} | 2 | 3 | 4 | 5 | 6 |\n\nlr0.001_seed42_best`).split('\\hline\n')[1];
    const between = '\\hspace{0pt plus 4em}\\penalty0\\hspace{0pt plus -4em}';
    expect(cell('lr0.001_seed42_best').startsWith(`{}\\hspace{0pt}lr0.${between}001\\_${between}seed${between}42\\_b${between}est & {}2 &`)).toBe(true);
    expect(cell('configuration').startsWith('{}\\hspace{0pt}configuration & {}2 &')).toBe(true); // by syllables, as LaTeX does
    expect(cell('short').startsWith('{}short & {}2 &')).toBe(true);
    expect(cell('x')).toMatch(/\n\nlr0\.001\\_seed42\\_best$/); // not in the text after it
  });

  it('breaks a long table over the pages, and writes out one that no page can hold', () => {
    const table = (rows: string[]) => toLatex(['| a | b |', '|---|---|', ...rows].join('\n'));
    const long = table(Array.from({ length: 40 }, (_, n) => `| r${n} | x |`));
    expect(long.match(/\\begin\{tabular\}/g)).toHaveLength(3);
    expect(Array.from({ length: 40 }, (_, n) => `{}r${n} & {}x`).filter((row) => !long.includes(row))).toEqual([]);
    expect(table([`| ${'word '.repeat(600)}| y |`])).toMatch(/^\\textbf\{a\}: (word ?)+\n\n\\textbf\{b\}: y$/);
    expect(toLatex(`|${'a|'.repeat(9)}\n|${'-|'.repeat(9)}\n|${'b|'.repeat(9)}`)).not.toContain('tabular');
  });

  it('lets what has no spaces go on in the next line', () => {
    const [key, address] = ['0123456789ab'.repeat(6), `https://x.org/${'a_b'.repeat(20)}`];
    expect(toLatex(`\`${key}\``)).toBe(`\\texttt{${Array(6).fill('0123456789ab').join('\\hspace{0pt plus 4em}\\penalty0\\hspace{0pt plus -4em}')}}`);
    expect(toLatex(`<${address}>`).split('{')[1]).toBe(`${address}}`); // where it leads is as it was
  });

  it('puts footnotes where they are cited, also one that cites itself, and drops none', () => {
    expect(toLatex('One[^1] two[^1].\n\n[^1]: Note[^1].\n\n[^2]: Not cited.')).toBe('One\\footnote{Note.} two.\n\nNot cited.');
  });

  it('cites by a key, whatever stands beside it (step 74a)', () => {
    expect(toLatex('a [p. 3](cite:chen_2022:b) [](cite:k) [pp. 3–4 [a]](cite:k)')).toBe('a \\cite[p.~3]{chen_2022:b} \\cite{k} \\cite[{pp.~3\\textendash{}4 [a]}]{k}');
    expect(toLatex('[a](cite:k}x) [b](cite:)')).toBe('a b');
  });

  it('gives each row of a table the same cells', () => {
    expect(toLatex('| a | b |\n|---|---|\n| 1 |\n| [2] | 3 |')).toBe(
      '\\noindent\\begin{tabular}{*{2}{p{0.450\\linewidth}}}\n\\textbf{a} & \\textbf{b} \\\\ \\hline\n{}1 & {} \\\\\n{}[2] & {}3 \\\\\n\\end{tabular}',
    );
  });

  it('says which letters pdfLaTeX does not have, so that it goes on', () => {
    const document = latexDocument('A & 漢', 'é 😀');
    expect(document).toContain('\\title{A \\& 漢}');
    expect(document.match(/DeclareUnicodeCharacter\{(\w+)\}/g)).toEqual(['DeclareUnicodeCharacter{6F22}', 'DeclareUnicodeCharacter{1F600}']);
    expect(latexDocument('A', 'é')).not.toContain('DeclareUnicodeCharacter');
  });
});
