import { render } from '@testing-library/react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ApiNotebookItem, ApiReference } from '../../api/client';
import { toDay } from '../paper/paperWork';
import { closed, experimentsOf, toMarkdown } from './markdown';

const REFERENCE = { type: 'misc', title: '', venue: '', volume: '', number: '', pages: '', publisher: '', doi: '', arxiv: '', url: '', key: 'a' } as const;
const highlight = (text: string, extra: Partial<ApiNotebookItem> = {}): ApiNotebookItem => ({
  id: `highlight:${text}`,
  kind: 'highlight',
  at: '2026-12-27T10:00:00+00:00',
  sources: ['src:pdf/a'],
  titles: ['Bag_All_You_Need'],
  tags: [],
  text,
  highlight_kind: 'method',
  note: '',
  page: 3,
  ...extra,
});
const PASSAGE = { node_id: 'chk:pdf/a:0001', text: 'We won 9 * 3 of _ten_.', text_sha256: 'a'.repeat(64), page_start: 4, page_end: 4 };
const ANSWER: ApiNotebookItem = {
  id: 'answer:1',
  kind: 'answer',
  at: '2026-12-27T10:00:00+00:00',
  sources: ['src:pdf/a'],
  titles: ['Bag_All_You_Need'],
  tags: ['Chapter 3'],
  text: 'It won often.',
  question: 'How often?',
  saved: {
    question: { id: 'q', role: 'user', content: 'How often?' },
    answer: {
      id: 'a',
      role: 'assistant',
      content: 'It won **often** [[chk:pdf/a:0001]].',
      model: 'default:4b',
      timestamp: '2026-12-20T10:00:00Z',
      citations: [{ source_id: 'chk:pdf/a:0001', title: 'Bag_All_You_Need', passages: [PASSAGE] }],
    },
  },
};

/** The file as another program reads it. */
const read = (markdown: string) => render(<Markdown remarkPlugins={[remarkGfm]}>{markdown}</Markdown>).container;
const quotes = (page: HTMLElement) => [...page.querySelectorAll('blockquote')].map((quote) => quote.textContent?.trim());

describe('The notebook as a Markdown file', () => {
  it('leads a footnote and a named link to what its own text says', () => {
    const entry = (name: string) => ({ ...ANSWER, id: `entry:${name}`, kind: 'decision' as const, title: name, status: 'done' as const, label: 'done', text: `Use ${name}[^1], as [there].\n\n[^1]: Because of ${name}.\n\n[there]: http://${name}.example`, question: undefined, saved: undefined });
    const page = read(toMarkdown([entry('red'), entry('blue')], {}, 'About.'));
    const said = [...page.querySelectorAll('p')].filter((line) => line.textContent?.startsWith('Use '));
    expect(said.map((line) => line.querySelector('a[href^="http"]')?.getAttribute('href'))).toEqual(['http://red.example', 'http://blue.example']);
    const notes = said.map((line) => page.querySelector(line.querySelector('sup a')!.getAttribute('href')!.replace(/^#(.*)$/, '[id="$1"]'))?.textContent?.trim());
    expect(notes).toEqual([expect.stringContaining('Because of red.'), expect.stringContaining('Because of blue.')]);
  });

  it('keeps every quote word for word, whatever signs are in it', () => {
    const texts = [
      'a * b * c and _under_ __two__ ~one~ ~~two~~',
      '# not a heading',
      '- not a list',
      '1. not a list',
      '12) nor this',
      '> not a quote',
      '+ 5% | 3 | 4',
      '<b>bold</b> x < y, a<b and &amp; &lt; R&D',
      '[text](http://x.example) ![i](j) [1]: here [^1] [[2]]',
      '`code` ``two`` $x_1$ \\alpha \\* C:\\dir',
      '=== ',
      '---',
      '***',
      '| a | b |',
      'x^2 != 3 ! [a] [b][c]',
      'https://x.example/~a_b_c/* (see http://y.example/_d_.), a_b@x.example, www.x.example/a_b',
      'www.x.example/~name/_a_/a*b\\\\&copy; WWW.X.example/_b_ and as [12] says [a-b]',
      'What is new in C ##',
      '_a_b_ __init__ x_ _y é_ü',
    ];
    const page = read(toMarkdown(texts.map((text) => highlight(text)), {}, 'About.'));
    expect(quotes(page)).toEqual(texts.map((text) => text.trim()));
    expect(page.querySelectorAll('blockquote :not(p):not(a)')).toHaveLength(0);
    expect(page.querySelectorAll('h1, h2')).toHaveLength(2);
    expect(page.querySelector('h2')).toHaveTextContent('Bag All You Need');
  });

  it('puts the highlights of a paper in the order of its pages, with notes and tags', () => {
    const items = [highlight('late', { page: 9, note: 'Why?', tags: ['Chapter 3', 'a_b'] }), highlight('early', { page: 2 })];
    const note: ApiNotebookItem = { ...highlight('Use *this*.'), id: 'note:src:pdf/a', kind: 'note', at: null };
    const page = read(toMarkdown([...items, note], {}, 'About.'));
    expect(quotes(page)).toEqual(['early', 'late']);
    expect(page).toHaveTextContent(`Method, p. 9, ${toDay('2026-12-27T10:00:00Z')}. Tags: Chapter 3, a_b`);
    expect(page).toHaveTextContent('My note: Why?');
    expect(page.querySelector('em')).toHaveTextContent('this'); // the user's own Markdown stays
  });

  it('gives a saved answer with its question, model, day and passages', () => {
    const page = read(toMarkdown([ANSWER], {}, 'About.'));
    expect(page.querySelector('h3')).toHaveTextContent('How often?');
    expect(page).toHaveTextContent('It won often[1].');
    expect(page).toHaveTextContent(`Answered by default:4b on ${toDay('2026-12-20T10:00:00Z')}. Tags: Chapter 3`);
    expect(page).toHaveTextContent('[1] Bag All You Need, p. 4');
    expect(quotes(page)).toEqual([PASSAGE.text]);
    expect(page.textContent).not.toMatch(/chk:|\uE000/);
  });

  it('gives an answer that some other version kept as far as it can', () => {
    const strange = [undefined, { question: null, answer: null }, { question: 3, answer: { content: 'Kept.', citations: 'x', model: 4, timestamp: 'never' } }];
    for (const saved of strange) {
      const page = read(toMarkdown([{ ...ANSWER, question: '', saved, tags: [] }], {}, 'About.'));
      expect(page.querySelector('h3')).toHaveTextContent('Answer without its question');
      expect(page.textContent).toMatch(saved?.answer ? /Kept\./ : /It won often\./);
      expect(page.textContent).not.toMatch(/Invalid|undefined|NaN/);
    }
  });

  it('keeps what follows a piece of Markdown that was left open', () => {
    const open = ['```python\nfor x in y:', '~~~~\n```\n~~~', '<!-- todo', '<pre>\n\nx', '1. a\n\n   ```\n   b', '[12]: https://x.example', '```\nwhole\n```'];
    for (const left of open) {
      const answer = { ...ANSWER, saved: { ...ANSWER.saved!, answer: { ...(ANSWER.saved!.answer as object), content: `Run [[chk:pdf/a:0001]]:\n\n${left}` } } };
      const note = { ...highlight(left), id: 'note:src:pdf/a', kind: 'note' as const };
      const page = read(toMarkdown([note, highlight('one [12]', { page: 1, note: left }), highlight('two_ [12] 9 * 3', { page: 2 }), answer, { ...ANSWER, id: 'answer:2' }], {}, 'About.'));
      expect(quotes(page), left).toEqual(['one [12]', 'two_ [12] 9 * 3', PASSAGE.text, PASSAGE.text]);
      expect(page.querySelectorAll('h3'), left).toHaveLength(2);
    }
    expect(closed('```\na\n```')).toBe('```\na\n```');
  });

  it.each([
    ['a fence that ends in its list', '- ```\n  pip install x\n  ```\n\nDone.', '- ```\n  pip install x\n  ```\n\nDone.'],
    ['a fence left open in a list, which ends with it', '- a\n\n  ```\n  b', '- a\n\n  ```\n  b'],
    ['a fence whose start is HTML to a reader', '<details>\n```\na\n\nb\n```\n</details>', '<details>\n```\na\n\nb\n```\n</details>\n```'],
    ['a longer fence', '````\n```\n', '````\n```\n````'],
    ['a comment in code', '```\n<!-- a -->\n```', '```\n<!-- a -->\n```'],
    ['a comment that swallowed the next', '<!-- a\n\n<!-- b', '\\<!-- a\n\n\\<!-- b'],
    ['a comment in a line', 'a <!-- b --> c', 'a <!-- b --> c'],
    ['a comment in a list', '- <!-- a', '- \\<!-- a'],
  ])('leaves nothing open, and closes nothing that is closed: %s', (_, markdown, expected) => {
    expect(closed(markdown)).toBe(expected);
  });

  it('gives the words a question was about', () => {
    expect(quotes(read(toMarkdown([{ ...ANSWER, about: 'fails on _wet_ boxes' }], {}, 'About.')))[0]).toBe('fails on _wet_ boxes');
  });

  it('has a note file whole, not only the part in the list', () => {
    const file: ApiNotebookItem = { ...highlight('a part'), id: 'file:src:note/n', kind: 'note', sources: ['src:note/n'], titles: ['Week'] };
    expect(toMarkdown([file], { 'src:note/n': 'All of the week.' }, 'About.')).toContain('All of the week.');
  });

  it('has what was decided and asked first, with what each rests on', () => {
    const own = { sources: [], titles: [], tags: [], at: '2026-12-27T10:00:00+00:00', updated_at: 'v1' };
    const paper = { sources: ['src:pdf/a'], titles: ['Bag_All_You_Need'] };
    const decision: ApiNotebookItem = {
      ...own,
      id: 'entry:d',
      kind: 'decision',
      title: '# Use *512* px',
      text: 'Because:\n\n```\nleft open',
      status: 'done',
      tags: ['Chapter 3'],
      rests_on: [
        { ...paper, id: 'source:src:pdf/a', kind: 'paper', text: '' },
        { ...paper, id: 'highlight:h', kind: 'highlight', highlight_kind: 'result', text: 'We won 9 * 3 of _ten_.', page: 3, gone: true },
        { id: 'entry:q', kind: 'question', text: 'Which size?', sources: [], titles: [] },
      ],
    };
    const question: ApiNotebookItem = { ...own, id: 'entry:q', kind: 'question', title: 'Which size?', text: '', status: 'open', rests_on: [] };
    const page = read(toMarkdown([question, highlight('quoted'), decision], {}, 'About.'));
    expect([...page.querySelectorAll('h2, h3')].map((heading) => heading.textContent)).toEqual([
      'Decisions',
      '# Use *512* px',
      'Questions',
      'Which size?',
      'Bag All You Need',
    ]);
    expect([...page.querySelectorAll('li')].map((line) => line.textContent)).toEqual([
      'Paper: Bag All You Need',
      'Result: “We won 9 * 3 of _ten_.” (Bag All You Need, p. 3, no longer in RCA)',
      'Question: Which size?',
    ]);
    const cited = toMarkdown([decision], {}, 'About.', undefined, (): ApiReference => ({ ...REFERENCE, authors: ['Chen, Ann'], year: '2022' }));
    expect(cited).toContain('(Chen, 2022, p. 3, no longer in RCA)');
    expect(cited).toMatch(/## References\n\n- Chen, A\. \(2022\)\. Bag All You Need\./);
    expect(page.textContent).toContain(`Decided, written down on ${toDay('2026-12-27T10:00:00+00:00')}. Tags: Chapter 3`);
    expect(quotes(page)).toEqual(['quoted']);
  });

  it('holds an experiment that a decision rests on in full, once, whatever is in the file', () => {
    const run = { id: 'source:src:experiment/k', kind: 'experiment' as const, text: '', sources: ['src:experiment/k'], titles: ['Kite'] };
    const gone = { ...run, id: 'source:src:experiment/x', sources: ['src:experiment/x'], titles: ['Lost'], gone: true };
    const own = { at: '2026-12-27T10:00:00+00:00', sources: [], titles: [], tags: [], kind: 'decision' as const, status: 'done' as const, text: '' };
    const items: ApiNotebookItem[] = [
      { ...own, id: 'entry:a', title: 'One', rests_on: [run, gone] },
      { ...own, id: 'entry:b', title: 'Two', rests_on: [run] },
    ];
    expect(items.flatMap(experimentsOf)).toEqual(['src:experiment/k', 'src:experiment/k']);
    const file = 'success: 0.9\n```\n# not a heading';
    const page = read(toMarkdown(items, { 'src:experiment/k': file }, 'About.'));
    expect([...page.querySelectorAll('pre')].map((block) => block.textContent?.trim())).toEqual([file]);
    expect([...page.querySelectorAll('h2, h3')].map((heading) => heading.textContent)).toEqual(['Decisions', 'One', 'Two', 'Experiments', 'Kite']);
    expect(read(toMarkdown(items, {}, 'About.')).querySelector('pre')).toBeNull();
  });
});
