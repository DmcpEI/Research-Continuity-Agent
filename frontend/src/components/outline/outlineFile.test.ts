import type { ApiLinked, ApiNotebookItem, ApiOutline, ApiReference } from '../../api/client';
import { DEFAULT_LABELS } from '../../hooks/useLabels';
import { readMarkdown, together } from '../notebook/readMarkdown';
import { fileNameOf, type OutlineTexts, toOutlineFile, withoutHeadings } from './outlineFile';

const BAGS = { sources: ['src:pdf/bags'], titles: ['Bags & boxes'] };
const HIGHLIGHT = { id: 'highlight:h1', kind: 'highlight', ...BAGS, text: 'It opened 16 of 30 bags.', page: 6, note: 'Only *dry* ones.', at: null, tags: [] } as ApiNotebookItem;
const NOTE = { id: 'file:src:note/w1', kind: 'note', sources: ['src:note/w1'], titles: ['Week 1'], text: 'a part', at: null, tags: [] } as ApiNotebookItem;
const DECISION = { id: 'entry:d', kind: 'decision', ...BAGS, title: 'Use 512 px', text: 'Why.', status: 'done', at: null, tags: [], rests_on: [] } as unknown as ApiNotebookItem;
const linked = (item: ApiNotebookItem, extra: Partial<ApiLinked> = {}): ApiLinked => ({ ...(item as unknown as ApiLinked), text: item.title ?? item.text, ...extra });
const REFERENCE: ApiReference = { type: 'misc', title: '', authors: [], year: '', venue: '', volume: '', number: '', pages: '', publisher: '', doi: '', arxiv: '', url: '', key: '' };
const RUN = { id: 'source:src:experiment/r', kind: 'experiment', text: '', sources: ['src:experiment/r'], titles: ['Run 1'] } as ApiLinked;
const PAPER = { id: 'source:src:pdf/arms', kind: 'paper', text: '', sources: ['src:pdf/arms'], titles: ['Arms'] } as ApiLinked;

const outline = (...items: ApiLinked[]): ApiOutline => ({
  id: 'o',
  title: 'Thesis',
  sections: [
    { id: 'o', title: 'Thesis', depth: 0, parent: null, text: '', items: [] },
    { id: 'a', title: 'Method #1', depth: 1, parent: 'o', text: '# Say why\nThen how.', items },
    { id: 'b', title: 'Data', depth: 2, parent: 'a', text: '', items: [] },
  ],
});
const texts: OutlineTexts = {
  items: new Map([HIGHLIGHT, NOTE, DECISION].map((item) => [item.id, item])),
  texts: { 'src:note/w1': '# Week 1\n\nIt slipped.\n\n## Next\nRubber[^1].\n\n[^1]: Soft.', 'src:experiment/r': 'seed: 1\n# lr' },
  labels: DEFAULT_LABELS,
  referenceOf: () => null,
};

describe('An outline as a file (step 72c)', () => {
  it('has the sections as its only headings, quotes with their page, and the sources', () => {
    const file = toOutlineFile(outline(linked(HIGHLIGHT), linked(NOTE), RUN, PAPER, linked(DECISION)), texts, 'markdown');
    expect(file.split('\n').filter((line) => /^#/.test(line))).toEqual(['# Thesis', '## Method #1', '### Data', '## Sources', '# lr']
      .sort((a, b) => file.indexOf(`\n${a}`) - file.indexOf(`\n${b}`)));
    expect(file).toContain('**Say why**\n\nThen how.');
    expect(file).toContain('> It opened 16 of 30 bags.\n\nBags & boxes, p. 6\n\nMy note:\n\nOnly *dry* ones.');
    expect(file).toContain('**Week 1**\n\nIt slipped.\n\n**Next**\n\nRubber[^1].');
    expect(file).toContain('Experiment: Run 1\n\n```\nseed: 1\n# lr\n```');
    expect(file).toContain('Paper: Arms');
    expect(file).toContain('**Use 512 px**\n\nDecided.\n\nWhy.');
    expect(file).toMatch(/## Sources\n\n- Arms\n- Bags & boxes\n$/);
  });

  it('is the same as LaTeX', () => {
    const file = toOutlineFile(outline(linked(HIGHLIGHT), linked(NOTE), RUN), texts, 'latex');
    expect(file).toContain('\\title{Thesis}');
    expect(file.match(/\\(sub)*section\{.*\}/g)).toEqual(['\\section{Method \\#1}', '\\subsection{Data}', '\\section{Sources}']);
    expect(file).toContain('\\begin{quote}\nIt opened 16 of 30 bags.\n\\end{quote}\n\nBags \\& boxes, p. 6');
    expect(file).toContain('Rubber\\footnote{Soft.}.');
    expect(file).toContain('\\mbox{}\\# lr');
  });

  it('cites by authors and year, and by the key in LaTeX (step 74a)', () => {
    const bags = { ...REFERENCE, authors: ['Chen, Ann', 'Li, Bo', 'Wu, Cy'], year: '2022', arxiv: '2210.17217', key: 'chen2022_bags' };
    const known: OutlineTexts = { ...texts, referenceOf: (id) => (id === 'src:pdf/bags' ? bags : null) };
    const answer = { id: 'answer:a', kind: 'answer', sources: ['src:pdf/bags'], titles: ['Bags & boxes'], question: 'How many?', text: 'Sixteen.', at: null, tags: [], saved: { question: { id: 'q', role: 'user', content: 'How many?' }, answer: { id: 'a', role: 'assistant', content: 'Sixteen [[chk:pdf/bags:0001]].', citations: [{ source_id: 'chk:pdf/bags:0001', title: 'Bags & boxes', passages: [{ node_id: 'chk:pdf/bags:0001', text: 'It opened 16.', text_sha256: 'a'.repeat(64), page_start: 6, page_end: 6 }] }] } } } as unknown as ApiNotebookItem;
    known.items = new Map([...texts.items, [answer.id, answer]]);
    const whole = outline(linked(HIGHLIGHT), linked(answer), PAPER, { ...PAPER, ...BAGS, id: 'source:src:pdf/bags' });
    const markdown = toOutlineFile(whole, known, 'markdown');
    expect(markdown).toContain('> It opened 16 of 30 bags.\n\nChen et al., 2022, p. 6\n\nMy note:');
    expect(markdown).toContain('\\[1\\] Chen et al., 2022, p. 6');
    expect(markdown).toContain('Paper: Bags & boxes (Chen et al., 2022)');
    expect(markdown).toContain('Paper: Arms\n');
    expect(markdown).toMatch(/## Sources\n\n- Arms\n- Chen, A\., Li, B\., & Wu, C\. \(2022\)\. Bags & boxes\. arXiv:2210\.17217\. <https:\/\/arxiv\.org\/abs\/2210\.17217>\n$/);

    const latex = toOutlineFile(whole, known, 'latex');
    expect(latex).toContain('\\end{quote}\n\n\\cite[p.~6]{chen2022_bags}');
    expect(latex).toContain('[1] \\cite[p.~6]{chen2022_bags}');
    expect(latex).toContain('Paper: Bags \\& boxes (\\cite{chen2022_bags})');
    expect(latex).toContain('\\section{Sources}\n\n\\begin{itemize}\n\\item {}Arms\n\\end{itemize}');
    expect(latex).toMatch(/\\bibitem\{chen2022_bags\} Chen, A\..*\\href\{https:\/\/arxiv\.org\/abs\/2210\.17217\}.*\n\\end\{thebibliography\}/);
  });

  it('cites what an entry rests on, and lists it (step 74a)', () => {
    const bags = { ...REFERENCE, authors: ['Chen, Ann'], year: '2022', key: 'chen2022bags' };
    const decision = { ...DECISION, sources: [], titles: [], rests_on: [linked(HIGHLIGHT)] } as unknown as ApiNotebookItem;
    const known: OutlineTexts = { ...texts, items: new Map([[decision.id, decision]]), referenceOf: (id) => (id === 'src:pdf/bags' ? bags : null) };
    const whole = outline({ id: decision.id, kind: 'decision', text: 'Use 512 px', sources: [], titles: [] });
    expect(toOutlineFile(whole, known, 'markdown')).toContain('“It opened 16 of 30 bags.” (Chen, 2022, p. 6)');
    const latex = toOutlineFile(whole, known, 'latex');
    expect(latex).toContain('(\\cite[p.~6]{chen2022bags})');
    expect(latex).toContain('\\bibitem{chen2022bags}');
  });

  it('tells two papers of the same authors and year apart', () => {
    const file = toOutlineFile(outline(linked(HIGHLIGHT), PAPER), { ...texts, referenceOf: (id) => ({ ...REFERENCE, authors: ['Chen, A.'], year: '2022', key: id }) }, 'markdown');
    expect(file).toContain('Chen, 2022, Bags & boxes, p. 6');
    expect(file).toContain('Paper: Arms (Chen, 2022, Arms)');
  });

  it('keeps the last words of what is gone, and says so', () => {
    const gone = linked(HIGHLIGHT, { gone: true });
    const file = toOutlineFile(outline(gone), { ...texts, items: new Map() }, 'markdown');
    expect(file).toContain('“It opened 16 of 30 bags.” (Bags & boxes, p. 6, no longer in RCA)');
  });

  it.each([
    ['# A\ntext', '**A**\n\ntext'],
    ['text\n# A', 'text\n\n**A**'],
    ['A\n===\n\nb', '**A**\n\nb'],
    ['> # A\n> b', '> **A**\n>\n> b'],
    ['- # A\n- b', '- **A**\n- b'],
    ['# **A** b', '**A b**'],
    ['#\nb', '\n\nb'],
    ['a\n\n# Setup [see www.a.org]\n\nb', 'a\n\n**Setup [see www.a.org]**\n\nb'],
    ['# v1.www.a.org #', '**v1.www.a.org**'],
    ['## 3. **Method**', '**3. Method**'],
    ['# A\n# B\n## C', '**A**\n\n**B**\n\n**C**'],
    ['# ***', '\\*\\*\\*'],
    ['# A \\', '**A \\\\**'],
    ['See [1].\n\n[1]: https://a.org\n[2]: https://b.org\nResults\n---\nc', 'See [1].\n\n[1]: https://a.org\n[2]: https://b.org\n\n**Results**\n\nc'],
    ['A\nb\n---\nc', '**A b**\n\nc'],
    ['```\n# no\n```', '```\n# no\n```'],
  ])('makes headings in a note bold lines: %j', (markdown, expected) => {
    expect(withoutHeadings(markdown)).toBe(expected);
  });

  it('makes the headings of a long note bold in no time', () => {
    const start = performance.now();
    expect(withoutHeadings(`${'word '.repeat(80_000)}\n\n# End`).endsWith('\n\n**End**')).toBe(true);
    expect(performance.now() - start).toBeLessThan(10_000); // it took minutes when each heading read all before it
  });

  it('lets no note lead to what another one names, or go on with its list', () => {
    const file = together(['See [1], [a][1], [1][] and ![p][1].\n\n[1]: https://a.org', 'See [1] [^1].\n\n[1]: https://b.org\n\n[^1]: B', '- x', 'Not cited: [1] [^1]', '[Own]\n\n[own]: https://own.org\n\n1. a', '1. b']);
    const seen: string[] = [];
    const look = (node: ReturnType<typeof readMarkdown> | ReturnType<typeof readMarkdown>['children'][number]) => {
      if (node.type === 'definition') {
        seen.push(`${node.identifier} is ${node.url}`);
      }
      if ('children' in node) {
        node.children.forEach((child) => look(child as Parameters<typeof look>[0]));
      }
    };
    const root = readMarkdown(file);
    look(root);
    expect(seen).toEqual(['1-0 is https://a.org', '1-1 is https://b.org', 'own is https://own.org']);
    expect(file).toContain('See [1][1-0], [a][1-0], [1][1-0] and ![p][1-0].');
    expect(file).toContain('See [1][1-1] [^1-1].\n\n[1-1]: https://b.org\n\n[^1-1]: B');
    expect(file).toContain('Not cited: [1] [^1]');
    expect(root.children.filter(({ type }) => type === 'list')).toHaveLength(3);
    // The new name is not one that is there.
    expect(together(['[1]\n\n[1]: https://a.org', '[1] [1-0]\n\n[1]: https://b.org\n[1-0]: https://c.org'])).toContain('[1][1-0-0]\n\n[1-0-0]: https://a.org');
  });

  it.each([
    ['Tese: ação/1', 'tese-acao-1'],
    ['  漢字 ', 'outline'],
    ['../x', 'x'],
  ])('names the file for any computer: %s', (title, expected) => {
    expect(fileNameOf(title)).toBe(expected);
  });
});
