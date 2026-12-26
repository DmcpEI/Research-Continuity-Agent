import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiPaperSummary, ApiPaperWork } from './api/client';
import App from './App';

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
const NOTHING: ApiPaperWork = { reading_status: '', notes: '', summary: null };

type Answer = (body: Record<string, unknown>) => Response | Promise<Response>;

/** The app over a server that holds one paper's work; `on` replaces an answer. */
function openApp(path = AT, { work = NOTHING, paper = {}, on = {} }: { work?: ApiPaperWork; paper?: object; on?: Record<string, Answer> } = {}) {
  const calls: { method: string; url: string; body: Record<string, unknown> }[] = [];
  let kept = work;
  const sources = [source(PAPER, 'Bags', { page_count: 8, ...paper }), source('src:pdf/crates', 'Crates')];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      calls.push({ method, url, body });
      const special = on[`${method} ${url}`];
      if (special) {
        return special(body);
      }
      if (url.startsWith('/api/paper-work/')) {
        kept = method === 'PATCH' ? { ...kept, ...body } : kept;
        return json(kept);
      }
      if (url === '/api/sources') {
        return json(sources);
      }
      if (url.startsWith('/api/source-pages') || url === '/api/passages/locate') {
        return json({ pages: [{ width: 600, height: 800 }], found: [] });
      }
      if (url === '/api/passages/check') {
        return json({ results: body.passages.map(({ node_id }: { node_id: string }) => ({ node_id, status: 'same' })) });
      }
      return json({});
    }),
  );
  const view = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const saved = () => calls.filter(({ method }) => method === 'PATCH').map(({ body }) => body);
  return { calls, saved, user: userEvent.setup(), ...view };
}
const goTo = (name: string) => screen.getByRole('link', { name });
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
    expect(saved()).toEqual([{ notes: 'Use the shaking' }]);
    expect(screen.getByText('Saved')).toBeInTheDocument();
  });

  it('saves the notes when the page is left before typing stopped', async () => {
    const { saved, user } = openApp();
    fireEvent.change(await notes(), { target: { value: 'Left early' } });
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await waitFor(() => expect(saved()).toEqual([{ notes: 'Left early' }]));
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
    await waitFor(() => expect(saved()).toEqual([{ notes: 'one' }, { notes: 'one two' }]));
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
    expect(saved().pop()).toEqual({ notes: 'Precious' });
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
});
