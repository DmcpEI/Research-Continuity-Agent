import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiHighlight, ApiHighlights, ApiPaperSummary, ApiPaperWork } from './api/client';
import App from './App';
import { forgetNotes } from './components/paper/useNotes';

const PAPER = 'src:pdf/bags';
const AT = `/library?paper=${encodeURIComponent(PAPER)}`;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const source = (id: string, title: string, extra = {}) => ({
  id,
  title,
  kind: 'paper',
  chunk_count: 3,
  latest_path: null,
  content_sha256: null,
  latest_revision_created_at: null,
  added_at: '2026-03-14T10:00:00+00:00',
  ...extra,
});
const passage = (node_id: string, page: number | null) => ({
  node_id,
  text: 'AutoBag opened 16 of 30 bags.',
  text_sha256: `sha-${node_id}`,
  page_start: page,
  page_end: page,
  revision_id: null,
});
const SUMMARY: ApiPaperSummary = {
  fields: {
    problem: [{ text: 'Bags are hard to open.', passages: [passage('chk:pdf/bags:0001', 2)] }],
    approach: [{ text: 'A robot shakes them.', passages: [passage('chk:pdf/bags:0002', null)] }],
    evaluation: [],
    results: [{ text: 'It opened 16 of 30.', passages: [passage('chk:pdf/bags:0003', 6)] }],
    limitations: [],
  },
  model: 'default:4b',
  created_at: '2026-12-26T10:00:00+00:00',
};
const NOTHING: ApiPaperWork = { reading_status: '', notes: '', summary: null, is_being_summarised: false };

type Answer = (body: Record<string, unknown>) => Response | Promise<Response>;

/** The app over a server that holds one paper's work; `on` replaces an answer. */
function openApp(path = AT, { work = NOTHING, paper = {}, on = {} }: { work?: ApiPaperWork; paper?: object; on?: Record<string, Answer> } = {}) {
  const calls: { method: string; url: string; body: Record<string, unknown> }[] = [];
  // The work of `PAPER`; other papers have none.
  const highlights: ApiHighlights = { highlights: [], is_pdf_read: true };
  const placed: string[] = []; // highlights that stand in a section
  const server = { work, on, highlights, placed, sources: [source(PAPER, 'Bags', { page_count: 8, ...paper }), source('src:pdf/crates', 'Crates')] };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      calls.push({ method, url, body });
      const special = server.on[`${method} ${url}`];
      if (special) {
        return special(body);
      }
      if (url === `/api/paper-work/${PAPER}`) {
        const { notes_before, ...change } = body;
        if (notes_before !== undefined && notes_before !== server.work.notes && change.notes !== server.work.notes) {
          return json({ detail: 'Your notes were changed in another window.' }, 409);
        }
        server.work = { ...server.work, ...change };
        return json(server.work);
      }
      if (url.startsWith('/api/paper-work/')) {
        return json(NOTHING);
      }
      if (url === '/api/sources') {
        return json(server.sources);
      }
      if (url === `/api/highlights/${PAPER}`) {
        return json(server.highlights);
      }
      if (method === 'DELETE' && url.startsWith('/api/highlight/')) {
        server.highlights.highlights = server.highlights.highlights.filter(({ id }) => !url.endsWith(id));
        return json({});
      }
      if (method === 'DELETE') {
        server.sources = server.sources.filter(({ id }) => id !== PAPER);
        server.work = NOTHING;
        return json({});
      }
      if (url.startsWith('/api/source-pages') || url === '/api/passages/locate') {
        return json({ pages: [{ width: 600, height: 800 }], found: [] });
      }
      if (url === '/api/passages/check') {
        return json({ results: body.passages.map(({ node_id }: { node_id: string }) => ({ node_id, status: 'same' })) });
      }
      if (url.startsWith('/api/notebook?')) {
        const stands = url.includes('kind=highlight') ? server.placed.map((id) => ({ id: `highlight:${id}`, kind: 'highlight', sections: [{ id: 's1', title: 'Method', outline: 'o1', outline_title: 'Thesis' }] })) : [];
        return json({ items: stands, total: 0, kept: 0, papers: [], tags: [] });
      }
      return json({});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  // What was sent to be kept, with the notes it was written over.
  const saved = () => calls.filter(({ method }) => method === 'PATCH').map(({ body }) => body);
  return { calls, client, saved, server, user: userEvent.setup(), ...view };
}
const goTo = (name: string) => screen.getByRole('link', { name });
const page = () => within(screen.getByRole('region', { name: 'Paper' }));
const notes = () => screen.findByRole('textbox', { name: 'My notes' });

describe('The page of a paper (step 66)', () => {
  const original = Element.prototype.scrollIntoView;
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    vi.useRealTimers();
    Element.prototype.scrollIntoView = original;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
    [PAPER, 'src:pdf/crates'].forEach(forgetNotes); // unsaved notes outlive the page
  });

  it('opens from the list, says what is known, and goes back to the same row', async () => {
    const { user } = openApp('/library');
    await user.click(await screen.findByRole('button', { name: 'Bags' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Bags' })).toHaveFocus();
    expect(screen.getByText(/^8 pages, added /)).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Library' }));
    expect(screen.getByRole('button', { name: 'Bags' })).toHaveFocus();
    expect(screen.queryByRole('region', { name: 'Paper' })).not.toBeInTheDocument();
  });

  it('is still open after a look at another page, and the link then goes to the list', async () => {
    const { user } = openApp();
    await screen.findByRole('heading', { level: 1, name: 'Bags' });
    await user.click(goTo('Ask'));
    await user.click(goTo('Library'));
    expect(screen.getByRole('heading', { level: 1, name: 'Bags' })).toBeVisible();
    await user.click(goTo('Library'));
    expect(screen.queryByRole('heading', { level: 1, name: 'Bags' })).not.toBeInTheDocument();
  });

  it('says so when the library has no such paper', async () => {
    const { user } = openApp('/library?paper=src%3Apdf%2Fgone');
    expect(await screen.findByText('This paper is not in your library.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Library' }));
    expect(await screen.findByRole('button', { name: 'Bags' })).toBeInTheDocument();
  });

  it('keeps the reading status, here and in the list', async () => {
    const { saved, user } = openApp();
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Reading status' }), 'Reading');
    await waitFor(() => expect(saved()).toEqual([{ reading_status: 'reading' }]));
    await user.click(screen.getByRole('button', { name: 'Library' }));
    expect(within(screen.getByRole('row', { name: /^Bags/ })).getByRole('cell', { name: 'Reading' })).toBeInTheDocument();
  });

  it('shows no other reading status when the names could not be loaded', async () => {
    openApp(AT, { work: { ...NOTHING, reading_status: 'a1b2' }, on: { 'GET /api/labels': () => json({ detail: 'Busy.' }, 500) } });
    const status = await screen.findByRole('combobox', { name: 'Reading status' });
    await waitFor(() => expect(status).toHaveValue('a1b2'));
  });

  it('puts the reading status back when it could not be saved, and says why', async () => {
    const { user } = openApp(AT, {
      work: { ...NOTHING, reading_status: 'to_read' },
      on: { [`PATCH /api/paper-work/${PAPER}`]: () => json({ detail: 'The library is busy.' }, 500) },
    });
    const status = await screen.findByRole('combobox', { name: 'Reading status' });
    await user.selectOptions(status, 'Read');
    expect(await screen.findByRole('alert')).toHaveTextContent('The reading status was not saved: The library is busy.');
    expect(status).toHaveValue('to_read');
  });

  it('saves the notes once after typing stops', async () => {
    const { saved } = openApp();
    const box = await notes();
    vi.useFakeTimers();
    fireEvent.change(box, { target: { value: 'Use the' } });
    fireEvent.change(box, { target: { value: 'Use the shaking' } });
    expect(saved()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(saved()).toEqual([{ notes: 'Use the shaking', notes_before: '' }]);
    expect(screen.getByText('Saved')).toBeInTheDocument();
  });

  it('saves the notes when the page is left before typing stopped', async () => {
    const { saved, user } = openApp();
    fireEvent.change(await notes(), { target: { value: 'Left early' } });
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await waitFor(() => expect(saved()).toEqual([{ notes: 'Left early', notes_before: '' }]));
    await user.click(screen.getByRole('button', { name: 'Bags' }));
    expect(await notes()).toHaveValue('Left early');
  });

  it('saves what was typed while a save was on its way, last', async () => {
    const waiting: (() => void)[] = [];
    const { saved } = openApp(AT, {
      on: {
        [`PATCH /api/paper-work/${PAPER}`]: () => new Promise((resolve) => waiting.push(() => resolve(json(NOTHING)))),
      },
    });
    const box = await notes();
    fireEvent.change(box, { target: { value: 'one' } });
    fireEvent.blur(box);
    await waitFor(() => expect(saved()).toHaveLength(1));
    fireEvent.change(box, { target: { value: 'one two' } });
    fireEvent.blur(box);
    expect(saved()).toHaveLength(1); // not two at once: the older could arrive last
    await act(async () => waiting[0]());
    await waitFor(() => expect(saved().map(({ notes }) => notes)).toEqual(['one', 'one two']));
    await act(async () => waiting[1]());
    expect(await screen.findByText('Saved')).toBeInTheDocument();
  });

  it('keeps notes that could not be saved, says so, and saves them on the next try', async () => {
    let up = false;
    const { saved, user } = openApp(AT, {
      on: { [`PATCH /api/paper-work/${PAPER}`]: () => (up ? json(NOTHING) : json({ detail: 'Disk full.' }, 500)) },
    });
    const box = await notes();
    fireEvent.change(box, { target: { value: 'Precious' } });
    fireEvent.blur(box);
    expect(await screen.findByText(/Not saved: Disk full\./)).toBeInTheDocument();
    const closing = new Event('beforeunload', { cancelable: true });
    await act(async () => window.dispatchEvent(closing));
    expect(closing.defaultPrevented).toBe(true); // the browser asks first

    await user.click(screen.getByRole('button', { name: 'Library' }));
    await user.click(screen.getByRole('button', { name: 'Bags' }));
    expect(await notes()).toHaveValue('Precious');
    up = true;
    await user.click(await screen.findByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(saved().pop()).toEqual({ notes: 'Precious', notes_before: '' });
  });

  it('shows each statement with its page, and says what is not stated', async () => {
    openApp(AT, { work: { ...NOTHING, summary: SUMMARY } });
    const summary = await screen.findByRole('region', { name: 'Summary' });
    expect(within(summary).getAllByText('Not stated in the passages RCA read.')).toHaveLength(2);
    expect(within(summary).getByRole('button', { name: 'Open p. 6: It opened 16 of 30.' })).toHaveTextContent('p. 6');
    expect(within(summary).getByRole('button', { name: 'Open passage: A robot shakes them.' })).toBeInTheDocument();
    expect(within(summary).getByText(/^Written by default:4b on /)).toBeInTheDocument();
    expect(within(summary).queryByText(/read again since/)).not.toBeInTheDocument();
  });

  it('shows the paper beside its page only while the window has room, unless it was opened by hand', async () => {
    let isWide = true;
    const listeners = new Set<() => void>();
    vi.stubGlobal('matchMedia', () => ({
      get matches() {
        return isWide;
      },
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
    }));
    const resize = (wide: boolean) =>
      act(() => {
        isWide = wide;
        listeners.forEach((listener) => listener());
      });
    const { user } = openApp();
    const reader = () => screen.queryByRole('complementary', { name: 'Source' });
    await screen.findByRole('heading', { level: 1, name: 'Bags' });
    expect(reader()).toBeInTheDocument();
    resize(false);
    expect(reader()).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Read the paper' }));
    resize(true);
    resize(false);
    expect(reader()).toBeInTheDocument();
  });

  it('opens the paper at the passage of a statement', async () => {
    const { calls, user } = openApp(AT, { work: { ...NOTHING, summary: SUMMARY } });
    expect(screen.queryByRole('complementary', { name: 'Source' })).not.toBeInTheDocument(); // no room for both
    await user.click(await screen.findByRole('button', { name: /^Open p\. 6/ }));
    expect(screen.getByRole('complementary', { name: 'Source' })).toBeInTheDocument();
    await waitFor(() =>
      expect(calls.find(({ url }) => url === '/api/passages/locate')?.body).toMatchObject({ source_id: PAPER, text: 'AutoBag opened 16 of 30 bags.', page: 6 }),
    );
    await user.click(screen.getByRole('button', { name: 'Close source' }));
    expect(screen.getByRole('button', { name: 'Read the paper' })).toBeInTheDocument();
  });

  it('tells two passages of one page apart', async () => {
    const both = [passage('chk:pdf/bags:0001', 2), passage('chk:pdf/bags:0002', 2), passage('chk:pdf/bags:0003', 3)];
    openApp(AT, { work: { ...NOTHING, summary: { ...SUMMARY, fields: { problem: [{ text: 'Bags tear.', passages: both }] } } } });
    const pages = await screen.findAllByRole('button', { name: /: Bags tear\.$/ });
    expect(pages.map(({ textContent }) => textContent)).toEqual(['p. 2', 'p. 2 (2)', 'p. 3']);
  });

  it('says when the paper was read again since its summary', async () => {
    openApp(AT, {
      work: { ...NOTHING, summary: SUMMARY },
      on: { 'POST /api/passages/check': () => json({ results: [{ node_id: 'chk:pdf/bags:0001', status: 'changed' }] }) },
    });
    expect(await screen.findByText(/This paper was read again since/)).toBeInTheDocument();
  });

  it('writes a summary only when asked, once, and goes on when the page is left', async () => {
    let finish: () => void = () => undefined;
    let work = NOTHING;
    const { calls, user } = openApp(AT, {
      on: {
        [`GET /api/paper-work/${PAPER}`]: () => json(work),
        'POST /api/paper-summary': () => new Promise((resolve) => (finish = () => ((work = { ...NOTHING, summary: SUMMARY }), resolve(json(SUMMARY))))),
      },
    });
    const asked = () => calls.filter(({ url }) => url === '/api/paper-summary');
    const write = await screen.findByRole('button', { name: 'Write a summary' });
    expect(asked()).toHaveLength(0);
    await user.click(write);
    expect(await screen.findByText(/You can leave this page/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Write a summary' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await user.click(screen.getByRole('button', { name: 'Bags' }));
    expect(await screen.findByText(/You can leave this page/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await act(async () => finish());
    await user.click(screen.getByRole('button', { name: 'Bags' }));
    expect(await screen.findByText('Bags are hard to open.')).toBeInTheDocument();
    expect(asked().map(({ body }) => body)).toEqual([{ source_id: PAPER }]);
  });

  it('says why no summary was written, and keeps the one there was', async () => {
    const { user } = openApp(AT, {
      work: { ...NOTHING, summary: SUMMARY },
      on: { 'POST /api/paper-summary': () => json({ detail: 'The model did not finish the summary.' }, 502) },
    });
    await user.click(await screen.findByRole('button', { name: 'Write it again' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The model did not finish the summary.');
    expect(screen.getByText('Bags are hard to open.')).toBeInTheDocument();
  });

  it('starts a question asked only of this paper', async () => {
    const { calls, user } = openApp();
    await user.click(await screen.findByRole('button', { name: 'Ask about this paper' }));
    const box = screen.getByRole('textbox', { name: 'Ask a question' });
    expect(box).toHaveFocus();
    await user.type(box, 'Does it open bags?{Enter}');
    await waitFor(() => expect(calls.find(({ url }) => url === '/api/chat/stream')?.body.source_ids).toEqual([PAPER]));
  });

  it('starts a question about words selected in it', async () => {
    const words = [{ text: 'Bags', boxes: [{ x: 0.1, y: 0.1, width: 0.1, height: 0.02 }] }];
    const { calls, user } = openApp(AT, { on: { [`GET /api/source-words/${PAPER}?page=1`]: () => json({ words }) } });
    vi.stubGlobal('PointerEvent', class extends MouseEvent { pointerType = 'mouse'; });
    await user.click(await screen.findByRole('button', { name: 'Read the paper' }));
    const image = await screen.findByRole('img', { name: 'Page 1' });
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, 0, 600, 800));
    await waitFor(() => expect(calls.some(({ url }) => url.startsWith('/api/source-words'))).toBe(true));
    await act(async () => undefined);
    fireEvent.doubleClick(image, { clientX: 70, clientY: 85 });
    await user.click(screen.getByRole('button', { name: 'Ask about this' }));
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toHaveFocus();
    await user.keyboard('What are they?{Enter}');
    await waitFor(() =>
      expect(calls.find(({ url }) => url === '/api/chat/stream')?.body).toMatchObject({
        query: 'What are they?',
        source_ids: [PAPER],
        selection: { text: 'Bags', page: 1, around: 'Bags' },
      }),
    );

    // Pressing them opens the paper beside the answer, where words can be asked about as well.
    await user.click(await screen.findByRole('button', { name: /^Bags.*p\. 1$/ }));
    await waitFor(() =>
      expect(calls.find(({ url, body }) => url.includes('/locate') && body?.quote)?.body).toMatchObject({ text: 'Bags', quote: 'Bags' }),
    );
    fireEvent.doubleClick(await screen.findByRole('img', { name: 'Page 1' }), { clientX: 70, clientY: 85 });
    await user.click(await screen.findByRole('button', { name: 'Ask about this' }));
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toHaveFocus();
    expect(screen.getByRole('group', { name: 'About these words' })).toHaveTextContent('Bags');
  });

  it('lists the questions about it and opens one in its conversation', async () => {
    const stamp = '2026-12-20T10:00:00.000Z';
    const turn = (id: string, cites: string) => [
      { id: `q-${id}`, role: 'user', content: `Question ${id}`, timestamp: stamp },
      { id: `a-${id}`, role: 'assistant', content: `Answer ${id}`, outcome: 'answered', timestamp: stamp, citations: [{ source_id: cites, title: 't', excerpt: 'x' }] },
    ];
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: ['a', 'b'].map((id) => ({ id, title: id, timestamp: stamp, messageCount: 2 })),
        messagesByConversation: { a: turn('a', 'src:pdf/crates'), b: [...turn('b', PAPER), ...turn('c', 'src:pdf/crates')] },
        activeConversationId: 'a',
      }),
    );
    const { user } = openApp();
    const list = await screen.findByRole('region', { name: 'Questions about it' });
    expect(within(list).getAllByRole('button')).toHaveLength(1);
    await user.click(within(list).getByRole('button', { name: /^Question b/ }));
    expect(await screen.findByText('Answer b')).toBeVisible();
    const scrolled = vi.mocked(Element.prototype.scrollIntoView).mock.contexts as Element[];
    expect([...scrolled].pop()?.id).toBe('turn-q-b'); // not the last question of the conversation
  });

  it('gives a lost PDF its place, and shows the text that was kept', async () => {
    const { user } = openApp(AT, { paper: { file_missing: true }, on: { [`GET /api/source-text/${PAPER}`]: () => json({ text: 'Crates were washed.' }) } });
    await screen.findByRole('heading', { level: 1, name: 'Bags' });
    expect(within(screen.getByRole('region', { name: 'Paper' })).getByText(/The PDF is not where RCA read it/)).toBeInTheDocument();
    const choose = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => undefined);
    await user.click(screen.getByRole('button', { name: 'Add the PDF again' }));
    expect(choose).toHaveBeenCalledOnce();
    await user.click(screen.getByRole('button', { name: 'Read the paper' }));
    expect(await screen.findByText('Crates were washed.')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Open PDF' })).not.toBeInTheDocument();
  });

  it('can still be asked about and read when its notes cannot be loaded', async () => {
    let up = false;
    const { user } = openApp(AT, { on: { [`GET /api/paper-work/${PAPER}`]: () => (up ? json(NOTHING) : json({}, 500)) } });
    expect(await screen.findByText(/could not be loaded/)).toBeInTheDocument();
    expect(screen.queryByRole('textbox', { name: 'My notes' })).not.toBeInTheDocument(); // or empty notes could be saved over them
    up = true;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await notes()).toBeInTheDocument();
  });

  it('shows what another window wrote, when the paper is opened again', async () => {
    const { server, saved, user } = openApp();
    fireEvent.change(await notes(), { target: { value: 'first' } });
    fireEvent.blur(await notes());
    await screen.findByText('Saved');
    await user.click(screen.getByRole('button', { name: 'Library' }));
    server.work = { ...server.work, notes: 'first, and more' };
    await user.click(screen.getByRole('button', { name: 'Bags' }));
    await waitFor(async () => expect(await notes()).toHaveValue('first, and more'));
    fireEvent.change(await notes(), { target: { value: 'first, and more!' } });
    fireEvent.blur(await notes());
    await waitFor(() => expect(saved().pop()).toEqual({ notes: 'first, and more!', notes_before: 'first, and more' }));
  });

  it('does not save over notes changed meanwhile in another window, and can keep both', async () => {
    const { server, user } = openApp();
    const box = await notes();
    server.work = { ...server.work, notes: 'Theirs' };
    await user.type(box, 'Mine'); // and stays in the field
    expect(await page().findByText(/changed in another window/, undefined, { timeout: 3000 })).toBeInTheDocument();
    expect([server.work.notes, (await notes() as HTMLTextAreaElement).value]).toEqual(['Theirs', 'Mine']);
    await user.click(screen.getByRole('button', { name: 'Keep both' }));
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(server.work.notes).toBe('Theirs\n\nMine');
    expect(box).toHaveValue('Theirs\n\nMine');
  });

  it('is not put back by an older answer that arrives after a save', async () => {
    const { server, user } = openApp(AT, { work: { ...NOTHING, notes: 'A' } });
    await notes();
    await user.click(screen.getByRole('button', { name: 'Library' }));
    let release = () => undefined as void;
    const old = json(server.work);
    server.on[`GET /api/paper-work/${PAPER}`] = () => new Promise((resolve) => (release = () => resolve(old)));
    await user.click(screen.getByRole('button', { name: 'Bags' }));
    fireEvent.change(await notes(), { target: { value: 'A and B' } });
    fireEvent.blur(await notes());
    await user.selectOptions(screen.getByRole('combobox', { name: 'Reading status' }), 'Read');
    await screen.findByText('Saved');
    await waitFor(() => expect(server.work.reading_status).toBe('read'));
    await act(async () => release());
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(await notes()).toHaveValue('A and B');
    expect(screen.getByRole('combobox', { name: 'Reading status' })).toHaveValue('read');
  });

  it('sends one save of a paper at a time, also when its page is left and opened again', async () => {
    const waiting: (() => void)[] = [];
    const { saved, server, user } = openApp();
    server.on[`PATCH /api/paper-work/${PAPER}`] = (body) =>
      new Promise((resolve) =>
        waiting.push(() => {
          server.work = { ...server.work, notes: String(body.notes) };
          resolve(json(server.work));
        }),
      );
    fireEvent.change(await notes(), { target: { value: 'old' } });
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await user.click(screen.getByRole('button', { name: 'Bags' }));
    fireEvent.change(await notes(), { target: { value: 'old and new' } });
    fireEvent.blur(await notes());
    expect(saved()).toHaveLength(1);
    await act(async () => waiting[0]());
    await waitFor(() => expect(saved().pop()).toEqual({ notes: 'old and new', notes_before: 'old' }));
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
    await act(async () => waiting[1]());
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(server.work.notes).toBe('old and new');
  });

  it('says on the list that notes are not saved, asks before closing, and gives none of them to a paper added later', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { saved, server, user } = openApp();
    server.on[`PATCH /api/paper-work/${PAPER}`] = () => json({ detail: 'Disk full.' }, 500);
    fireEvent.change(await notes(), { target: { value: 'About the old paper' } });
    await user.click(screen.getByRole('button', { name: 'Library' }));
    expect(await screen.findByText(/Your notes about “Bags” are not saved: Disk full\./)).toBeInTheDocument();
    const before = saved().length;
    const closing = new Event('beforeunload', { cancelable: true });
    await act(async () => window.dispatchEvent(closing));
    expect(closing.defaultPrevented).toBe(true);
    expect(saved()).toHaveLength(before + 1); // tried once more

    delete server.on[`PATCH /api/paper-work/${PAPER}`];
    await user.click(screen.getByRole('button', { name: /^Remove .*Bags/ }));
    expect(confirm.mock.calls[0][0]).toMatch(/Your notes about it are deleted too/);
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Bags' })).not.toBeInTheDocument());
    expect(screen.queryByText(/are not saved/)).not.toBeInTheDocument();
    server.sources = [source(PAPER, 'Bags again')];
    await user.upload(document.querySelector<HTMLInputElement>('input[type=file]')!, new File(['x'], 'bags.pdf'));
    await user.click(await screen.findByRole('button', { name: 'Bags again' }));
    expect(await notes()).toHaveValue('');
    expect(server.work.notes).toBe('');
  });

  it('shows the kept notes of a removed paper to no paper added later', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { server, user } = openApp(AT, { work: { ...NOTHING, notes: 'About the old paper' } });
    expect(await notes()).toHaveValue('About the old paper');
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await user.click(screen.getByRole('button', { name: /^Remove .*Bags/ }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Bags' })).not.toBeInTheDocument());
    server.sources = [source(PAPER, 'Bags again')];
    server.on[`GET /api/paper-work/${PAPER}`] = () => new Promise(() => undefined);
    await user.upload(document.querySelector<HTMLInputElement>('input[type=file]')!, new File(['x'], 'bags.pdf'));
    await user.click(await screen.findByRole('button', { name: 'Bags again' }));
    expect(screen.queryByDisplayValue('About the old paper')).not.toBeInTheDocument();
  });

  it('keeps the words of two papers apart', async () => {
    const { calls, user } = openApp();
    fireEvent.change(await notes(), { target: { value: 'About bags' } });
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await user.click(screen.getByRole('button', { name: 'Crates' }));
    expect(await notes()).toHaveValue('');
    fireEvent.change(await notes(), { target: { value: 'About crates' } });
    fireEvent.blur(await notes());
    await screen.findByText('Saved');
    const sent = calls.filter(({ method }) => method === 'PATCH').map(({ url, body }) => [url, body.notes]);
    expect(sent).toEqual([[`/api/paper-work/${PAPER}`, 'About bags'], ['/api/paper-work/src:pdf/crates', 'About crates']]);
  });

  it('shows a summary that is being written elsewhere, and then the summary', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { server } = openApp(AT, { work: { ...NOTHING, is_being_summarised: true } });
    expect(await screen.findByText(/You can leave this page/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Write a summary' })).not.toBeInTheDocument();
    server.work = { ...NOTHING, summary: SUMMARY };
    await act(() => vi.advanceTimersByTimeAsync(2500));
    expect(await screen.findByText('Bags are hard to open.')).toBeInTheDocument();
  });

  it('waits for the summary when it turns out to be written already', async () => {
    const { server, user } = openApp();
    server.on['POST /api/paper-summary'] = () => {
      server.work = { ...NOTHING, is_being_summarised: true };
      return json({ detail: 'The summary of this paper is already being written.' }, 409);
    };
    await user.click(await screen.findByRole('button', { name: 'Write a summary' }));
    expect(await screen.findByText(/You can leave this page/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps the keyboard at the summary while it is written, and says when it is there', async () => {
    let finish = () => undefined as void;
    const { server, user } = openApp();
    server.on['POST /api/paper-summary'] = () => new Promise((resolve) => (finish = () => resolve(json(SUMMARY))));
    await user.click(await screen.findByRole('button', { name: 'Write a summary' }));
    expect(screen.getByRole('heading', { name: 'Summary' })).toHaveFocus();
    await act(async () => finish());
    expect(await screen.findByText('The summary is ready.')).toBeInTheDocument();
  });

  it('says when the library could not be loaded, not that the paper is gone', async () => {
    const { server, user } = openApp(AT, { on: { 'GET /api/sources': () => json({}, 500) } });
    expect(await page().findByText('Your library could not be loaded.')).toBeInTheDocument();
    expect(screen.queryByText(/not in your library/)).not.toBeInTheDocument();
    delete server.on['GET /api/sources'];
    await user.click(page().getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Bags' })).toBeInTheDocument();
  });

  it('shows the list for an address that names no paper', async () => {
    openApp('/library?paper=');
    expect(await screen.findByRole('table')).toBeVisible();
  });

  it('gives the keyboard a place on the list when the paper is no longer in it', async () => {
    const { server, user } = openApp('/library', { paper: { reading_status: 'to_read' } });
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Reading status' }), 'To read');
    await user.click(await screen.findByRole('button', { name: 'Bags' }));
    await notes();
    await user.selectOptions(screen.getByRole('combobox', { name: 'Reading status' }), 'Read');
    await waitFor(() => expect(server.work.reading_status).toBe('read'));
    await user.click(screen.getByRole('button', { name: 'Library' }));
    expect(screen.getByRole('heading', { level: 1, name: 'Library' })).toHaveFocus();
  });

  it('sends the last words also when the tab closes right after', async () => {
    openApp();
    fireEvent.change(await notes(), { target: { value: 'Last words' } });
    await act(async () => window.dispatchEvent(new Event('beforeunload', { cancelable: true })));
    const sent = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'PATCH');
    expect(sent?.[1]?.keepalive).toBe(true);
  });

  it('can write the summary of another paper meanwhile', async () => {
    const { server, user } = openApp();
    server.on['POST /api/paper-summary'] = () => new Promise(() => undefined);
    await user.click(await screen.findByRole('button', { name: 'Write a summary' }));
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await user.click(screen.getByRole('button', { name: 'Crates' }));
    expect(await screen.findByRole('button', { name: 'Write a summary' })).toBeInTheDocument();
  });

  it('goes to the list when files are added from the page, where it is told what becomes of them', async () => {
    const { user } = openApp();
    await notes();
    await user.upload(document.querySelector<HTMLInputElement>('input[type=file]')!, new File(['x'], 'more.pdf'));
    expect(await screen.findByRole('table')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Paper' })).not.toBeInTheDocument();
  });

  it('opens from the paper that is read beside an answer', async () => {
    const stamp = '2026-12-20T10:00:00.000Z';
    const cited = { source_id: PAPER, node_id: 'chk:pdf/bags:0001', title: 'Bags', excerpt: 'Bags tear.', page_start: 2, page_end: 2 };
    const messages = [
      { id: 'q', role: 'user', content: 'Do bags tear?', timestamp: stamp },
      { id: 'a', role: 'assistant', content: 'They do [1].', outcome: 'answered', timestamp: stamp, citations: [cited] },
    ];
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: [{ id: 'a', title: 'a', timestamp: stamp, messageCount: 2 }],
        messagesByConversation: { a: messages },
        activeConversationId: 'a',
      }),
    );
    const { user } = openApp('/');
    await user.click(await screen.findByRole('button', { name: /^Open .*Bags|^Bags, p/ }));
    await user.click(await screen.findByRole('button', { name: 'Notes and summary' }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Bags' })).toBeInTheDocument();
  });

  const marked = (id: string, more: Partial<ApiHighlight> = {}): ApiHighlight => ({
    id,
    kind: 'result',
    note: '',
    text: `Words of ${id}`,
    page: 1,
    place: { first_page: 1, first_word: 0, last_page: 1, last_word: 0 },
    created_at: '2026-12-26T10:00:00+00:00',
    ...more,
  });
  const highlights = async () => within(await screen.findByRole('region', { name: 'My highlights' }));

  it('lists my highlights, and opens the paper at one', async () => {
    const { server, user } = openApp();
    server.highlights.highlights = [marked('one', { note: 'Ask User A' }), ...['2', '3', '4', '5', '6'].map((id) => marked(id))];
    server.on['GET /api/source-words/src:pdf/bags?page=1'] = () =>
      json({ words: [{ text: 'Words', boxes: [{ x: 0.1, y: 0.5, width: 0.1, height: 0.01 }] }] });
    const list = await highlights();
    expect(await list.findAllByRole('listitem')).toHaveLength(5);
    const first = list.getByRole('button', { name: /Result.*Words of one.*Ask User A.*p\. 1/ });
    await user.click(list.getByRole('button', { name: 'Show all 6' }));
    expect(list.getAllByRole('listitem')).toHaveLength(6);
    await user.click(screen.getByRole('button', { name: 'Read the paper' }));
    await user.click(first);
    expect(await screen.findByRole('group', { name: 'Category of the highlight' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Close source' }));
    expect(first).toHaveFocus();
  });

  it('leaves the highlight when a passage is opened after it', async () => {
    const { server, user } = openApp(AT, { work: { ...NOTHING, summary: SUMMARY } });
    server.highlights.highlights = [marked('one')];
    server.on['GET /api/source-words/src:pdf/bags?page=1'] = () =>
      json({ words: [{ text: 'Words', boxes: [{ x: 0.1, y: 0.5, width: 0.1, height: 0.01 }] }] });
    await user.click(await (await highlights()).findByRole('button', { name: /Words of one/ }));
    expect(await screen.findByRole('group', { name: 'Category of the highlight' })).toBeInTheDocument();
    await user.click(page().getByRole('button', { name: /p\. 2/ }));
    expect(await screen.findByText(/This passage was not found/)).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Category of the highlight' })).not.toBeInTheDocument();
  });

  it('forgets a note that was not saved when its paper is removed', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { server, user } = openApp();
    server.highlights.highlights = [marked('one')];
    server.on['GET /api/source-words/src:pdf/bags?page=1'] = () =>
      json({ words: [{ text: 'Words', boxes: [{ x: 0.1, y: 0.5, width: 0.1, height: 0.01 }] }] });
    server.on['PATCH /api/highlight/one'] = () => json({ detail: 'Disk full.' }, 500);
    await user.click(await (await highlights()).findByRole('button', { name: /Words of one/ }));
    fireEvent.change(await screen.findByRole('textbox', { name: 'Note on these words' }), { target: { value: 'Mine' } });
    await user.click(screen.getByRole('button', { name: 'Library' }));
    expect(await screen.findByText(/Your note on a highlight in “Bags” is not saved: Disk full\./)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^Remove .*Bags/ }));
    await waitFor(() => expect(screen.queryByText(/is not saved/)).not.toBeInTheDocument());
    expect(window.localStorage.getItem(`rca.read-at.${PAPER}`)).toBe('null'); // where it was left, too
  });

  it('offers in the Library to keep both notes on a highlight, and a note whose highlight is gone', async () => {
    const { server, user } = openApp();
    server.highlights.highlights = [marked('one')];
    server.on['GET /api/source-words/src:pdf/bags?page=1'] = () =>
      json({ words: [{ text: 'Words', boxes: [{ x: 0.1, y: 0.5, width: 0.1, height: 0.01 }] }] });
    let kept = 'Theirs';
    server.on['PATCH /api/highlight/one'] = ({ note, note_before }) => {
      if (note_before !== kept) {
        return json({ detail: 'This note was changed in another window.' }, 409);
      }
      kept = String(note);
      return json({});
    };
    await user.click(await (await highlights()).findByRole('button', { name: /Words of one/ }));
    fireEvent.change(await screen.findByRole('textbox', { name: 'Note on these words' }), { target: { value: 'Mine' } });
    await user.click(screen.getByRole('button', { name: 'Library' }));
    server.highlights.highlights = [marked('one', { note: 'Theirs', place: null })]; // no card to do it on
    await user.click(await screen.findByRole('button', { name: 'Keep both' }));
    await waitFor(() => expect(kept).toBe('Theirs\n\nMine'));
    await waitFor(() => expect(screen.queryByText(/is not saved/)).not.toBeInTheDocument());
  });

  it('starts with no highlights when a paper is added again after its removal', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { server, user } = openApp();
    server.highlights.highlights = [marked('one')];
    await (await highlights()).findByText('Words of one');
    await user.click(screen.getByRole('button', { name: 'Library' }));
    const before = server.sources;
    await user.click(screen.getByRole('button', { name: /^Remove .*Bags/ }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Bags' })).not.toBeInTheDocument());
    server.sources = before;
    server.on[`GET /api/highlights/${PAPER}`] = () => new Promise<Response>(() => undefined);
    await user.click(goTo('Ask'));
    await act(async () => void window.dispatchEvent(new Event('visibilitychange')));
    await user.click(goTo('Library'));
    await user.click(await screen.findByRole('button', { name: 'Bags' }));
    expect((await highlights()).queryByText('Words of one')).not.toBeInTheDocument();
  });

  it('keeps a lost highlight in the list, to copy or to remove', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { server, user } = openApp();
    server.highlights.highlights = [marked('lost', { place: null, page: 3, note: 'Mine' })];
    const written = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    const list = await highlights();
    expect(await list.findByText('not found, was p. 3')).toBeInTheDocument();
    expect(list.getByText(/The PDF has changed since/)).toBeInTheDocument();
    await user.click(list.getByRole('button', { name: 'Copy' }));
    expect(written).toHaveBeenCalledWith('“Words of lost” (Bags, p. 3)\n\nMine');
    await user.click(list.getByRole('button', { name: 'Remove' }));
    expect(await list.findByText(/^None yet\./)).toBeInTheDocument();
  });

  it('asks before a lost highlight goes that stands in a section, and asks the server once for all', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { client, server, user } = openApp();
    server.highlights.highlights = ['one', 'two', 'three'].map((id) => marked(id, { place: null }));
    server.placed = ['two'];
    const list = await highlights();
    await list.findByText('Words of two');
    const asked = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes('kind=highlight')).length;
    await waitFor(() => expect(asked()).toBe(1));
    const remove = (at: number) => user.click(list.getAllByRole('button', { name: 'Remove' })[at]);
    await waitFor(async () => {
      await remove(1);
      expect(confirm).toHaveBeenCalledWith('Remove this highlight? What you use it in keeps its words, but no longer leads to the paper.');
    });
    // It is put in a section meanwhile: whatever changes the notebook has it read again.
    server.placed = ['one'];
    confirm.mockClear();
    await act(async () => void (await client.invalidateQueries({ queryKey: ['notebook'] })));
    await remove(0);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(asked()).toBe(2);
  });

  it('does not call highlights lost when the PDF itself is gone', async () => {
    const { server } = openApp();
    server.highlights = { highlights: [marked('one', { place: null })], is_pdf_read: false };
    const list = await highlights();
    expect(await list.findByText(/cannot be read, so they cannot be shown/)).toBeInTheDocument();
    expect(list.queryByText(/not found/)).not.toBeInTheDocument();
    expect(list.getByText('p. 1')).toBeInTheDocument();
  });
});
