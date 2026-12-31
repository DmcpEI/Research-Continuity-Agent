import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiNotebookItem } from './api/client';
import App from './App';
import { DEFAULT_LABELS } from './hooks/useLabels';
import { toDay } from './components/paper/paperWork';

const PAPER = 'src:pdf/bags';
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const entry = (id: string, extra: Partial<ApiNotebookItem> = {}): ApiNotebookItem => ({
  id,
  kind: 'highlight',
  at: '2026-12-27T10:00:00+00:00',
  sources: [PAPER],
  titles: ['Bags'],
  tags: [],
  text: 'It opened 16 of 30 bags.',
  highlight_kind: 'result',
  note: '',
  page: 6,
  ...extra,
});
const MARK = {
  id: 'h1',
  kind: 'result',
  note: '',
  text: 'It opened 16 of 30 bags.',
  created_at: '2026-12-27T10:00:00+00:00',
  place: { start: 0, end: 5, pages: [{ page: 6, boxes: [{ x: 0.1, y: 0.1, width: 0.2, height: 0.1 }] }] },
};
const ANSWER = entry('answer:a1', {
  kind: 'answer',
  text: 'It opens half of them.',
  question: 'How often does it open a bag?',
  conversation_id: 'c1',
  saved: {
    question: { id: 'q1', role: 'user', content: 'How often does it open a bag?' },
    answer: {
      id: 'm1',
      role: 'assistant',
      content: 'It opens half of them [[chk:pdf/bags:0001]].',
      outcome: 'answered',
      grounded: true,
      model: 'default:4b',
      timestamp: '2026-12-20T10:00:00Z',
      citations: [
        {
          source_id: 'chk:pdf/bags:0001',
          title: 'Bags',
          passages: [{ node_id: 'chk:pdf/bags:0001', text: 'Opened 16.', text_sha256: 'a'.repeat(64), page_start: 6, page_end: 6 }],
        },
      ],
    },
  },
});

type Server = { items: ApiNotebookItem[]; kept?: number; total?: number; highlights?: object; hasPaper?: boolean; on?: Record<string, () => Response | Promise<Response>> };

/** The Notebook page over a server that lists `items`, whatever is asked. */
function openNotebook(server: Server) {
  const calls: { method: string; url: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : {} });
      const special = server.on?.[`${method} ${url}`];
      if (special) {
        return special();
      }
      if (url.startsWith('/api/notebook?')) {
        const tags = [...new Set(server.items.flatMap((item) => item.tags))].map((name) => ({ name, count: 1 }));
        const { items, kept = items.length, total = items.length } = server;
        return json({ items, total: Math.max(total, items.length), kept, papers: [{ id: PAPER, title: 'Bags', count: items.length }], tags });
      }
      if (url === '/api/notebook/tags') {
        return json({ tags: [] });
      }
      if (url === '/api/notebook/answers') {
        return json({ answers: [] });
      }
      if (url === '/api/sources') {
        return json(server.hasPaper === false ? [] : [{ id: PAPER, title: 'Bags', kind: 'paper', chunk_count: 3 }]);
      }
      if (url.startsWith('/api/highlights/')) {
        return json(server.highlights ?? { highlights: [MARK], is_pdf_read: true });
      }
      if (url.startsWith('/api/source-pages') || url === '/api/passages/locate') {
        return json({ pages: Array.from({ length: 8 }, () => ({ width: 600, height: 800 })), found: [] });
      }
      if (url === '/api/passages/check') {
        return json({ results: [{ node_id: 'chk:pdf/bags:0001', status: 'same' }] });
      }
      return json({});
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/notebook']}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const asked = () => calls.filter(({ url }) => url.startsWith('/api/notebook?')).map(({ url }) => Object.fromEntries(new URLSearchParams(url.split('?')[1])));
  return { calls, asked, server, user: userEvent.setup() };
}
const book = () => within(screen.getByRole('region', { name: 'Notebook' }));
const press = (name: RegExp) => book().findByRole('button', { name });

describe('The Notebook page (step 72a)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it('says how to start when nothing is kept', async () => {
    openNotebook({ items: [] });
    expect(await book().findByText(/Nothing here yet/)).toBeInTheDocument();
    expect(book().queryByRole('searchbox')).not.toBeInTheDocument();
    expect(book().getByRole('button', { name: 'Export as Markdown' })).toBeDisabled();
  });

  it('asks the server for the words and the filters, and can show all again', async () => {
    const { asked, server, user } = openNotebook({ items: [entry('highlight:h1', { tags: ['Chapter 3'] })], kept: 7 });
    await user.type(await book().findByRole('searchbox', { name: 'Find' }), '16 OF');
    expect((await press(/Result.*It opened/)).querySelectorAll('mark')).toHaveLength(2);
    await user.selectOptions(book().getByRole('combobox', { name: 'Kind' }), 'Highlights: Result');
    await user.selectOptions(book().getByRole('combobox', { name: 'Source' }), 'Bags (1)');
    await user.click(book().getByRole('button', { name: 'Chapter 3' }));
    await waitFor(() => expect(asked().slice(-1)[0]).toEqual({ q: '16 OF', kind: 'highlight', label: 'result', source_id: PAPER, tag: 'Chapter 3', limit: '50' }));
    expect(book().getByText('1 of 7 entries')).toBeInTheDocument();
    server.items = [];
    await user.type(book().getByRole('searchbox', { name: 'Find' }), 'x');
    expect(await book().findByText('Nothing matches.')).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'Show all' }));
    await waitFor(() => expect(asked().slice(-1)[0]).toEqual({ limit: '50' }));
  });

  it('filters by categories and statuses of one’s own, and names them in the export', async () => {
    const labels = structuredClone(DEFAULT_LABELS);
    labels.highlight[2].name = 'Finding';
    labels.decision.push({ id: 'waiting', name: 'Waiting for *User A*', means: 'open', used: 1 });
    const decision = entry('entry:e1', { kind: 'decision', title: 'Use 512 px', status: 'open', label: 'waiting', rests_on: [], titles: [], sources: [], highlight_kind: undefined });
    const blobs: Blob[] = [];
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: (blob: Blob) => (blobs.push(blob), 'blob:x'), revokeObjectURL: () => undefined }));
    const { asked, user } = openNotebook({ items: [entry('highlight:h1'), decision], on: { 'GET /api/labels': () => json(labels) } });
    expect(await press(/Finding.*It opened/)).toBeInTheDocument();
    expect(await press(/Decision\s*Waiting for \*User A\*/)).toBeInTheDocument();
    const kind = book().getByRole('combobox', { name: 'Kind' });
    await user.selectOptions(kind, 'Highlights: Finding');
    await waitFor(() => expect(asked().slice(-1)[0]).toEqual({ kind: 'highlight', label: 'result', limit: '50' }));
    await user.selectOptions(kind, 'Decisions'); // which has another list
    await waitFor(() => expect(asked().slice(-1)[0]).toEqual({ kind: 'decision', limit: '50' }));
    const status = book().getByRole('combobox', { name: 'Status' });
    const words = [...status.querySelectorAll('option')].map(({ textContent }) => textContent);
    expect(words).toEqual(['All', 'Open', 'Done', 'Dropped', 'May be answered now', 'To decide', 'Waiting for *User A*']);
    await user.selectOptions(status, 'Waiting for *User A*');
    await waitFor(() => expect(asked().slice(-1)[0]).toEqual({ kind: 'decision', label: 'waiting', limit: '50' }));
    await user.click(book().getByRole('button', { name: 'Export as Markdown' }));
    await waitFor(() => expect(blobs).toHaveLength(1));
    const text = await new Promise<string>((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.readAsText(blobs[0]);
    });
    expect(text).toContain('only decisions, “Waiting for \\*User A\\*”');
    expect(text).toContain('Waiting for \\*User A\\*, written down on');
    expect(text).toContain('Finding, p. 6');
    labels.decision = labels.decision.filter(({ id }) => id !== 'open'); // removed in another window
    window.dispatchEvent(new Event('visibilitychange'));
    await waitFor(() => expect(within(status).queryByRole('option', { name: 'To decide' })).not.toBeInTheDocument());
    expect(status).toHaveDisplayValue('Waiting for *User A*'); // still chosen, so still named
    await user.selectOptions(status, 'Open'); // all that count as open
    await waitFor(() => expect(asked().slice(-1)[0]).toEqual({ kind: 'decision', status: 'open', limit: '50' }));
  });

  it('opens a highlight in its paper, each time it is pressed', async () => {
    const { user } = openNotebook({ items: [entry('highlight:h1')] });
    await user.click(await press(/It opened/));
    const panel = await screen.findByRole('complementary', { name: /Bags|Source/ });
    expect(panel).toBeInTheDocument();
    expect(book().queryByText(/not found|removed/)).not.toBeInTheDocument();
  });

  it.each([
    ['has changed', { highlights: [{ ...MARK, place: null }], is_pdf_read: true }, /The PDF has changed since/],
    ['cannot be read', { highlights: [MARK], is_pdf_read: false }, /cannot be read/],
    ['lost the highlight', { highlights: [], is_pdf_read: true }, /was removed/],
  ])('says so when the paper %s', async (_, highlights, message) => {
    const { user } = openNotebook({ items: [entry('highlight:h1')], highlights });
    await user.click(await press(/It opened/));
    expect(await book().findByText(message)).toBeInTheDocument();
    expect(screen.queryByRole('complementary', { name: /Bags/ })).not.toBeInTheDocument();
  });

  it('stays with what was pressed last when an earlier paper took long to read', async () => {
    let answer: (reply: Response) => void = () => undefined;
    const note = entry('file:src:note/week', { kind: 'note', sources: ['src:note/week'], titles: ['Week'], text: 'The belt is fast.', highlight_kind: undefined });
    const slow = () => new Promise<Response>((done) => (answer = done));
    const sources = () => json([PAPER, 'src:note/week'].map((id) => ({ id, title: id === PAPER ? 'Bags' : 'Week', kind: 'note', chunk_count: 1 })));
    const text = () => json({ text: 'The belt is fast.', is_markdown: false });
    const { user } = openNotebook({ items: [entry('highlight:h1'), note], on: { [`GET /api/highlights/${PAPER}`]: slow, 'GET /api/sources': sources, 'GET /api/source-text/src:note/week': text } });
    await user.click(await press(/It opened/));
    await user.click(await press(/The belt/));
    const heads = () => [...document.querySelectorAll('.source-panel-title')].map((head) => head.textContent);
    await waitFor(() => expect(heads().join()).toMatch(/Week/));
    await act(async () => answer(json({ highlights: [MARK], is_pdf_read: true })));
    expect(heads().join()).toMatch(/Week/);
    expect(heads().join()).not.toMatch(/Bags/);
  });

  it('says so when the server does not answer', async () => {
    const down = () => json({ detail: 'The library is busy.' }, 503);
    const { user } = openNotebook({ items: [entry('highlight:h1')], on: { [`GET /api/highlights/${PAPER}`]: down } });
    await user.click(await press(/It opened/));
    expect(await book().findByText('Not opened: The library is busy.')).toBeInTheDocument();
  });

  it('shows a saved answer whole, with its model and day, and says when its source is gone', async () => {
    const { user } = openNotebook({ items: [ANSWER], hasPaper: false });
    const opener = await press(/How often does it open/);
    expect(opener).toHaveAttribute('aria-expanded', 'false');
    await user.click(opener);
    expect(opener).toHaveAttribute('aria-expanded', 'true');
    expect(book().getByText(`Answered by default:4b on ${toDay('2026-12-20T10:00:00Z')}`)).toBeInTheDocument();
    expect(book().queryByRole('button', { name: 'Show in its conversation' })).not.toBeInTheDocument(); // it was deleted
    await user.click(book().getAllByRole('button', { name: /^(?:Open )?Bags/ })[0]);
    expect(await book().findByText('This source is no longer in your library.')).toBeInTheDocument();
  });

  it('takes a saved answer out only after a yes', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true);
    const { calls, server, user } = openNotebook({ items: [ANSWER] });
    await user.click(await press(/How often does it open/));
    await user.click(book().getByRole('button', { name: 'Remove' }));
    const removed = () => calls.filter(({ method }) => method === 'DELETE').map(({ url }) => url);
    expect(removed()).toEqual([]);
    server.items = [];
    await user.click(book().getByRole('button', { name: 'Remove' }));
    expect(removed()).toEqual(['/api/notebook/answers/answer:a1']);
    expect(await book().findByText(/Nothing here yet/)).toBeInTheDocument();
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['an entry that rests on', { used_in: [{ id: 'entry:d1', kind: 'decision' as const, text: 'Use 512 px', sources: [], titles: [] }] }],
    ['a section that holds', { used_in: [], sections: [{ id: 's1', title: 'Method', outline: 'o1', outline_title: 'Thesis' }] }],
  ])('says what becomes of %s a saved answer', async (_, used) => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { user } = openNotebook({ items: [{ ...ANSWER, ...used }] });
    await user.click(await press(/How often does it open/));
    await user.click(book().getByRole('button', { name: 'Remove' }));
    expect(confirm).toHaveBeenCalledWith('Take this answer out of your notebook? What you use it in keeps only its question.');
  });

  it('stays usable when a search fails, and does not ask for more words than the server takes', async () => {
    const { server, user } = openNotebook({ items: [entry('highlight:h1')] });
    const field = await book().findByRole('searchbox', { name: 'Find' });
    expect(field).toHaveAttribute('maxlength', '1000');
    server.on = { 'GET /api/notebook?q=x&limit=50': () => json({ detail: 'The library is busy.' }, 503) };
    await user.type(field, 'x');
    expect(await book().findByRole('alert')).toHaveTextContent('The library is busy.');
    expect(field).toHaveFocus();
    await user.clear(field);
    expect(await press(/It opened/)).toBeInTheDocument();
  });

  it('shows the next fifty, and goes to the first of them', async () => {
    const all = Array.from({ length: 70 }, (_, n) => entry(`highlight:h${n}`, { text: `Words ${n}.` }));
    const { asked, server, user } = openNotebook({ items: all.slice(0, 50), total: 70, kept: 70 });
    const more = await press(/^Show 20 more$/);
    server.items = all;
    await user.click(more);
    await waitFor(() => expect(book().getByRole('button', { name: /Words 50\./ })).toHaveFocus());
    expect(asked().slice(-1)[0]).toEqual({ limit: '100' });
    expect(book().queryByRole('button', { name: /more$/ })).not.toBeInTheDocument();
  });

  it('keeps the focus near when a button goes with what it did', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { server, user } = openNotebook({ items: [ANSWER, entry('highlight:h1')], kept: 5 });
    await user.selectOptions(await book().findByRole('combobox', { name: 'Kind' }), 'Notes');
    await user.click(book().getByRole('button', { name: 'Show all' }));
    expect(book().getByRole('searchbox', { name: 'Find' })).toHaveFocus();
    await user.click(await press(/How often does it open/));
    server.items = [entry('highlight:h1')];
    await user.click(book().getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(book().getByRole('button', { name: /It opened/ })).toHaveFocus());
  });

  it('does not take the focus when an empty tag field is left', async () => {
    const { server, user } = openNotebook({ items: [entry('highlight:h1')] });
    await user.click(await press(/^Add tag$/));
    await user.click(document.body);
    server.items = [entry('highlight:h2', { text: 'Made in another window.' }), entry('highlight:h1')];
    act(() => void window.dispatchEvent(new Event('visibilitychange'))); // the list is read again
    expect(await press(/Made in another window/)).toBeInTheDocument();
    expect(book().queryByRole('combobox', { name: 'New tag' })).not.toBeInTheDocument();
    expect(document.body).toHaveFocus();
  });

  it('marks the part of a note that was found, and nothing when nothing was looked for', async () => {
    const note = entry('file:src:note/week', { kind: 'note', sources: ['src:note/week'], titles: ['Week'], text: 'The belt is fast.', highlight_kind: undefined });
    const on = {
      'GET /api/sources': () => json([{ id: 'src:note/week', title: 'Week', kind: 'note', chunk_count: 1 }]),
      'GET /api/source-text/src:note/week': () => json({ text: 'Monday.\n\nThe belt is fast.', is_markdown: false }),
    };
    const { user } = openNotebook({ items: [note], on });
    await user.click(await press(/The belt/));
    const panel = () => document.querySelector('.source-panel');
    await waitFor(() => expect(panel()).toHaveTextContent('Monday.'));
    expect(panel()?.querySelectorAll('mark')).toHaveLength(0);
    await user.type(book().getByRole('searchbox', { name: 'Find' }), 'belt');
    await user.click(await press(/belt/));
    await waitFor(() => expect(panel()?.querySelector('mark')).toHaveTextContent('The belt is fast.'));
  });

  it('shows the words a question was about, and goes to its conversation while that is there', async () => {
    const saved = ANSWER.saved!;
    const messages = [saved.question, saved.answer];
    const conversations = [{ id: 'c1', about: { title: 'Kept', timestamp: '2026-12-20T10:00:00Z' }, messages }];
    const { user } = openNotebook({ items: [{ ...ANSWER, about: 'fails on wet boxes' }], on: { 'GET /api/conversations': () => json({ conversations }) } });
    const opener = await press(/How often does it open/);
    expect(opener).toHaveTextContent('fails on wet boxes');
    await user.click(opener);
    await user.click(await press(/^Show in its conversation$/));
    expect(screen.getByRole('link', { name: 'Ask' })).toHaveAttribute('aria-current', 'page');
    expect(document.getElementById('turn-q1')).toHaveTextContent('How often does it open a bag?');
  });

  it('tells the answers in Ask when tags change: taking one out there asks about them', async () => {
    const { calls, user } = openNotebook({ items: [ANSWER] });
    const lists = () => calls.filter(({ url }) => url === '/api/notebook/answers').length;
    await user.click(await press(/^Add tag$/));
    const before = lists();
    await user.keyboard('Chapter 3{Enter}');
    await waitFor(() => expect(lists()).toBe(before + 1));
  });

  it('adds tags with the keyboard and takes them off', async () => {
    const { calls, user } = openNotebook({ items: [entry('highlight:h1', { tags: ['Old'] })] });
    await user.click(await press(/^Add tag$/));
    await user.keyboard('Chapter 3{Enter}');
    const sent = () => calls.filter(({ method }) => method === 'PATCH').map(({ body }) => body);
    expect(sent()).toEqual([{ item: 'highlight:h1', add: ['Chapter 3'] }]);
    await waitFor(() => expect(book().getByRole('combobox', { name: 'New tag' })).toHaveValue(''));
    await user.keyboard('{Escape}');
    expect(book().getByRole('button', { name: 'Add tag' })).toHaveFocus();
    await user.click(book().getByRole('button', { name: 'Take off the tag Old' }));
    expect(sent()[1]).toEqual({ item: 'highlight:h1', remove: ['Old'] });
    expect(book().getByRole('button', { name: 'Add tag' })).toHaveFocus();
  });

  it('keeps a tag that was refused in its field, and says why', async () => {
    const gone = () => json({ detail: 'This was removed from your notebook.' }, 404);
    const { user } = openNotebook({ items: [entry('highlight:h1')], on: { 'PATCH /api/notebook/tags': gone } });
    await user.click(await press(/^Add tag$/));
    await user.keyboard('Chapter 3{Enter}');
    expect(await book().findByRole('alert')).toHaveTextContent('This was removed from your notebook.');
    expect(book().getByRole('combobox', { name: 'New tag' })).toHaveValue('Chapter 3');
  });

  it('exports what the filters show, all of it, not only the first fifty', async () => {
    let file: Blob | undefined;
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: (made: Blob) => ((file = made), 'blob:x'), revokeObjectURL: vi.fn() }));
    const { asked, user } = openNotebook({ items: [entry('highlight:h1')] });
    await user.type(await book().findByRole('searchbox', { name: 'Find' }), 'bags');
    await user.click(book().getByRole('button', { name: 'Export as Markdown' }));
    await waitFor(() => expect(file).toBeDefined());
    expect(asked().slice(-1)[0]).toEqual({ q: 'bags', limit: '100000' });
    const text = await new Promise((done) => {
      const reader = new FileReader();
      reader.onload = () => done(reader.result);
      reader.readAsText(file!);
    });
    expect(text).toContain('1 entry, only with “bags”.');
    expect(text).toContain('> It opened 16 of 30 bags.');
  });
});
