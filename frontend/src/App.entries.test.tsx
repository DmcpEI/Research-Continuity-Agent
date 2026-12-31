import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiLinked, ApiNotebookItem } from './api/client';
import App from './App';

const PAPER = 'src:pdf/bags';
const RUN = 'src:experiment/run1';
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const entry = (id: string, extra: Partial<ApiNotebookItem> = {}): ApiNotebookItem => ({
  id: `entry:${id}`,
  kind: 'decision',
  at: '2026-12-27T10:00:00+00:00',
  sources: [],
  titles: [],
  tags: [],
  title: 'Use 512 px',
  text: 'Smaller ones miss the handles.',
  status: 'open',
  updated_at: 'v1',
  rests_on: [],
  used_in: [],
  ...extra,
});
const HIGHLIGHT: ApiNotebookItem = {
  id: 'highlight:h1',
  kind: 'highlight',
  at: '2026-12-26T10:00:00+00:00',
  sources: [PAPER],
  titles: ['Bags'],
  tags: [],
  text: 'It opened 16 of 30 bags.',
  highlight_kind: 'result',
  note: '',
  page: 6,
  used_in: [],
};
const linked = (extra: Partial<ApiLinked>): ApiLinked => ({ id: `source:${PAPER}`, kind: 'paper', text: '', sources: [PAPER], titles: ['Bags'], ...extra });

let made = 0;
/** The one it was given, else another each time, as the server does. */
const idOf = ({ id }: Record<string, unknown>) => `entry:${id ?? `own${(made += 1)}`}`;

type Answer = (body: Record<string, unknown>) => Response | Promise<Response>;

/** The app over a server that keeps `items`; `on` replaces an answer. */
function openApp(items: ApiNotebookItem[], path = '/notebook') {
  const server = { items, on: {} as Record<string, Answer> };
  const calls: { method: string; url: string; body: Record<string, unknown> }[] = [];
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
      if (url.startsWith('/api/notebook?')) {
        const asked = new URLSearchParams(url.split('?')[1]);
        const found = server.items.filter(
          ({ id, title, text, sources }) =>
            (!asked.get('item') || id === asked.get('item')) &&
            (asked.get('kind') !== 'entry' || id.startsWith('entry:')) &&
            (!asked.get('source_id') || sources.includes(asked.get('source_id') as string)) &&
            `${title} ${text}`.toLowerCase().includes((asked.get('q') ?? '').toLowerCase()),
        );
        return json({ items: found, total: found.length, kept: server.items.length, papers: [], tags: [] });
      }
      if (method === 'POST' && url === '/api/notebook/entries') {
        const made = entry('', { ...body, id: idOf(body), rests_on: [] });
        server.items = [made, ...server.items.filter(({ id }) => id !== made.id)];
        return json({ id: made.id });
      }
      if (url.startsWith('/api/notebook/entries/')) {
        const id = url.split('/').pop();
        server.items = method === 'DELETE' ? server.items.filter((item) => item.id !== id) : server.items.map((item) => (item.id === id ? { ...item, ...body } : item));
        return json({ id });
      }
      if (url === '/api/notebook/answers') {
        return json({ answers: [] });
      }
      if (url === '/api/sources') {
        return json([
          { id: PAPER, title: 'Bags', kind: 'paper', chunk_count: 3 },
          { id: RUN, title: 'Run 1', kind: 'experiment', chunk_count: 1 },
        ]);
      }
      if (url.startsWith('/api/source-text/')) {
        return json({ text: 'seed: 1' });
      }
      if (url.startsWith('/api/paper-work/')) {
        return json({ reading_status: '', notes: '', summary: null, is_being_summarised: false });
      }
      if (url.startsWith('/api/highlights/')) {
        return json({ highlights: [], is_pdf_read: true });
      }
      if (url.startsWith('/api/source-pages') || url === '/api/passages/locate') {
        return json({ pages: [{ width: 600, height: 800 }], found: [] });
      }
      return json({});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const sent = () => calls.filter(({ method }) => method !== 'GET').map(({ method, url, body }) => [`${method} ${url}`, body]);
  return { calls, client, sent, server, user: userEvent.setup() };
}
const book = () => within(screen.getByRole('region', { name: 'Notebook' }));
const dialog = () => within(screen.getByRole('dialog'));

describe('Questions, ideas and decisions (step 72b)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it('writes one from nothing, and opens it to say what it rests on', async () => {
    const { sent, user } = openApp([]);
    await user.click(await book().findByRole('button', { name: 'New entry' }));
    expect(dialog().getByRole('textbox', { name: 'In one line' })).toHaveFocus();
    expect(dialog().getByRole('button', { name: 'Save' })).toBeDisabled();
    await user.click(dialog().getByRole('button', { name: 'Decision' }));
    await user.type(dialog().getByRole('textbox', { name: 'In one line' }), 'Use rubber{Enter}');
    expect(await book().findByRole('button', { name: /Decision To decide.*Use rubber/, expanded: true })).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(sent()).toEqual([['POST /api/notebook/entries', { id: expect.any(String), kind: 'decision', title: 'Use rubber', text: '' }]]);

    await user.selectOptions(book().getByRole('combobox', { name: 'Source to add' }), 'Run 1');
    await user.click(book().getByRole('button', { name: 'Add' }));
    expect(sent().pop()).toEqual(['PATCH /api/notebook/links', { entry: expect.stringMatching(/^entry:entry-/), add: [`source:${RUN}`] }]);
    await user.click(book().getByRole('button', { name: 'Show all' }));
    expect(await book().findByRole('button', { name: /Use rubber/, expanded: false })).toBeInTheDocument();
  });

  it('asks before what was written is thrown away', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { user } = openApp([entry('d1')]);
    await user.click(await book().findByRole('button', { name: 'New entry' }));
    await user.type(dialog().getByRole('textbox', { name: 'Details' }), 'Because');
    await user.keyboard('{Escape}');
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(dialog().getByRole('textbox', { name: 'Details' })).toHaveValue('Because');
    expect(fireEvent(window, new Event('beforeunload', { cancelable: true }))).toBe(false);
    confirm.mockReturnValue(true);
    await user.click(dialog().getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'New entry' }));
    await user.keyboard('{Escape}'); // nothing written, nothing asked
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it('sends only what was changed, and shows what another window saved meanwhile', async () => {
    const { sent, server, user } = openApp([entry('d1')]);
    await user.click(await book().findByRole('button', { name: /Use 512 px/ }));
    await user.click(book().getByRole('button', { name: 'Edit' }));
    const title = dialog().getByRole('textbox', { name: 'In one line' });
    await user.clear(title);
    await user.type(title, 'Use 640 px');
    server.items = [entry('d1', { title: 'Use 256 px', updated_at: 'v2' })];
    server.on['PATCH /api/notebook/entries/entry:d1'] = ({ seen }) =>
      seen === 'v2' ? json({ id: 'entry:d1' }) : json({ detail: 'This was changed in another window.' }, 409);
    await user.click(dialog().getByRole('button', { name: 'Save' }));
    expect(await dialog().findByText('Use 256 px')).toBeInTheDocument();
    expect(title).toHaveValue('Use 640 px');
    await user.click(dialog().getByRole('button', { name: 'Save mine instead' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(sent()).toEqual([
      ['PATCH /api/notebook/entries/entry:d1', { title: 'Use 640 px', seen: 'v1' }],
      ['PATCH /api/notebook/entries/entry:d1', { title: 'Use 640 px', seen: 'v2' }],
    ]);
  });

  it('shows what another window saved, also when it is no longer among those listed', async () => {
    const { sent, server, user } = openApp([entry('d1')]);
    await user.type(await book().findByRole('searchbox', { name: 'Find' }), '512');
    await user.click(await book().findByRole('button', { name: /Use 512 px/ }));
    await user.click(book().getByRole('button', { name: 'Edit' }));
    await user.type(dialog().getByRole('textbox', { name: 'In one line' }), ' at least');
    server.items = [entry('d1', { title: 'Use 256 px', updated_at: 'v2' })];
    server.on['PATCH /api/notebook/entries/entry:d1'] = ({ seen }) =>
      seen === 'v2' ? json({ id: 'entry:d1' }) : json({ detail: 'This was changed in another window.' }, 409);
    await user.click(dialog().getByRole('button', { name: 'Save' }));
    expect(await dialog().findByText('Use 256 px')).toBeInTheDocument();
    await user.click(dialog().getByRole('button', { name: 'Save mine instead' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(sent().map(([, body]) => (body as { seen: string }).seen)).toEqual(['v1', 'v2']);
  });

  it('makes one entry when the reply to the first try was lost', async () => {
    const { server, user } = openApp([]);
    await user.click(await book().findByRole('button', { name: 'New entry' }));
    await user.type(dialog().getByRole('textbox', { name: 'In one line' }), 'Why rubber?');
    server.on['POST /api/notebook/entries'] = (body) => {
      server.items = [entry('', { ...body, id: idOf(body) })];
      throw new TypeError('Failed to fetch');
    };
    await user.click(dialog().getByRole('button', { name: 'Save' }));
    expect(await dialog().findByText(/Not saved/)).toBeInTheDocument();
    delete server.on['POST /api/notebook/entries'];
    await user.click(dialog().getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(server.items).toHaveLength(1);
  });

  it('stands over the page, not in it: the browser’s Back hides the page', async () => {
    const { user } = openApp([]);
    await user.click(await book().findByRole('button', { name: 'New entry' }));
    expect(screen.getByRole('dialog').closest('.page')).toBeNull();
  });

  it('gives the focus back after a change, and says at once that one failed', async () => {
    const { client, server, user } = openApp([entry('d1')]);
    await user.click(await book().findByRole('button', { name: /Use 512 px/ }));
    await user.click(book().getByRole('button', { name: 'Edit' }));
    await user.type(dialog().getByRole('textbox', { name: 'In one line' }), '!');
    // RCA has stopped: the list is tried again and again meanwhile.
    server.on['PATCH /api/notebook/entries/entry:d1'] = () => json({ detail: 'Stopped.' }, 500);
    const reading = vi.spyOn(client, 'invalidateQueries').mockReturnValue(new Promise(() => undefined));
    await user.click(dialog().getByRole('button', { name: 'Save' }));
    expect(await dialog().findByText('Not saved: Stopped.')).toBeInTheDocument();
    reading.mockRestore();
    delete server.on['PATCH /api/notebook/entries/entry:d1'];
    await user.click(dialog().getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(book().getByRole('button', { name: 'Edit' })).toHaveFocus();
  });

  it('does not take the focus from what is typed elsewhere when a link is made', async () => {
    let answer = (_: Response) => {};
    const { server, user } = openApp([HIGHLIGHT, entry('d1')]);
    server.on['PATCH /api/notebook/links'] = () => new Promise<Response>((resolve) => (answer = resolve));
    const item = within((await book().findByText(HIGHLIGHT.text)).closest('li') as HTMLElement);
    await user.click(item.getByRole('button', { name: 'Use in…' }));
    await user.click(await item.findByRole('button', { name: /Use 512 px/ }));
    const find = book().getByRole('searchbox', { name: 'Find' });
    await user.click(find);
    answer(json({}));
    expect(await item.findByText(/Used in “Use 512 px”/)).toBeInTheDocument();
    expect(find).toHaveFocus();
  });

  it('shows what it rests on, opens each, and says what is gone', async () => {
    const items = [
      entry('d1', {
        sources: [PAPER, RUN],
        titles: ['Bags', 'Run 1'],
        rests_on: [
          linked({}),
          linked({ id: `source:${RUN}`, kind: 'experiment', sources: [RUN], titles: ['Run 1'] }),
          linked({ id: 'entry:q1', kind: 'question', text: 'Which size?', sources: [], titles: [] }),
          linked({ id: 'highlight:h9', kind: 'highlight', highlight_kind: 'method', text: 'We cut them out.', page: 3, gone: true }),
        ],
      }),
      entry('q1', { kind: 'question', title: 'Which size?', used_in: [linked({ id: 'entry:d1', kind: 'decision', text: 'Use 512 px' })] }),
    ];
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { sent, user } = openApp(items);
    await user.click(await book().findByRole('button', { name: /Use 512 px.*Smaller/ }));
    expect(book().getByText('no longer there').closest('li')).toHaveTextContent('Method · Bags, p. 3We cut them out.');
    expect(book().queryByRole('button', { name: /^Method/ })).not.toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'Take off method We cut them out.' }));
    expect(sent()).toEqual([]); // nothing else has these words any more
    confirm.mockReturnValue(true);
    await user.click(book().getByRole('button', { name: 'Take off method We cut them out.' }));
    expect(sent().pop()).toEqual(['PATCH /api/notebook/links', { entry: 'entry:d1', remove: ['highlight:h9'] }]);

    await user.click(book().getByRole('button', { name: /^Experiment/ }));
    expect(await screen.findByRole('complementary', { name: /Run 1|Source/ })).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: /^Question ?Which size/ }));
    expect(await book().findByText('1 of 2 entries')).toBeInTheDocument();
    expect(book().getByRole('button', { name: /Which size/, expanded: true })).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'Use 512 px' })); // and back
    await user.click(await book().findByRole('button', { name: /^Paper/ }));
    expect(await screen.findByRole('heading', { level: 1, name: 'Bags' })).toBeInTheDocument();
  });

  it('shows no other status when it does not know the one an entry has', async () => {
    const { user } = openApp([entry('d1', { title: 'Use 512 px', status: 'dropped', label: 'a1b2' })]);
    await user.click(await book().findByRole('button', { name: /Decision.*Use 512 px/ }));
    expect(book().getByRole('combobox', { name: 'Status' })).toHaveDisplayValue('Dropped');
  });

  it('changes the status in the words of its kind, and removes only after a yes', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { sent, user } = openApp([entry('i1', { kind: 'idea', title: 'Try rubber' })]);
    await user.click(await book().findByRole('button', { name: /Idea To try.*Try rubber/ }));
    await user.selectOptions(book().getByRole('combobox', { name: 'Status' }), 'Worked');
    expect(await book().findByRole('button', { name: /Idea Worked.*Try rubber/ })).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'Remove' }));
    expect(sent()).toHaveLength(1);
    confirm.mockReturnValue(true);
    await user.click(book().getByRole('button', { name: 'Remove' }));
    expect(await book().findByText(/Nothing here yet/)).toBeInTheDocument();
  });

  it('links a highlight to an entry that is there, or to a new one of what was typed', async () => {
    const { sent, server, user } = openApp([HIGHLIGHT, entry('d1'), entry('i1', { kind: 'idea', title: 'Try rubber' })]);
    const item = within((await book().findByText(HIGHLIGHT.text)).closest('li') as HTMLElement);
    await user.click(item.getByRole('button', { name: 'Use in…' }));
    const field = item.getByRole('textbox', { name: 'Section, question, idea or decision' });
    expect(field).toHaveFocus();
    expect(item.getByRole('button', { name: 'New idea' })).toBeDisabled();
    await user.type(field, 'rubber');
    await waitFor(() => expect(item.queryByRole('button', { name: /Use 512 px/ })).not.toBeInTheDocument());
    await user.click(item.getByRole('button', { name: 'Idea Try rubber' }));
    expect(await item.findByText(/Used in “Try rubber”/)).toBeInTheDocument();
    expect(item.getByRole('button', { name: 'Use in…' })).toHaveFocus();
    await user.click(item.getByRole('button', { name: 'Use in…' }));
    await user.type(item.getByRole('textbox', { name: 'Section, question, idea or decision' }), ' Why rubber? ');
    server.on['POST /api/notebook/entries'] = () => json({ detail: 'No room.' }, 500);
    await user.click(item.getByRole('button', { name: 'New question' }));
    expect(await item.findByText(/Not linked: No room/)).toBeInTheDocument();
    delete server.on['POST /api/notebook/entries'];
    await user.click(item.getByRole('button', { name: 'New question' }));
    await user.click(await item.findByRole('button', { name: 'Open' }));
    expect(await book().findByRole('button', { name: /Why rubber/, expanded: true })).toBeInTheDocument();
    const { id } = sent()[1][1] as { id: string }; // the same both times: the first may have been kept
    expect(sent()).toEqual([
      ['PATCH /api/notebook/links', { entry: 'entry:i1', add: ['highlight:h1'] }],
      ['POST /api/notebook/entries', { id, kind: 'question', title: 'Why rubber?', links: ['highlight:h1'] }],
      ['POST /api/notebook/entries', { id, kind: 'question', title: 'Why rubber?', links: ['highlight:h1'] }],
    ]);
    expect(id).toMatch(/^[A-Za-z0-9-]{8,64}$/);
  });

  it('leads from a paper to all that rests on it', async () => {
    const { sent, user } = openApp(
      [entry('d1', { sources: [PAPER], rests_on: [linked({ id: 'highlight:h1' })], status: 'done' }), entry('d2', { title: 'Another' })],
      `/library?paper=${encodeURIComponent(PAPER)}`,
    );
    const used = within(await screen.findByRole('region', { name: 'Used in' }));
    await user.click(used.getByRole('button', { name: 'Use in…' }));
    await user.click(await used.findByRole('button', { name: 'Decision Use 512 px' })); // on words of it, not on it all
    expect(sent()).toEqual([['PATCH /api/notebook/links', { entry: 'entry:d1', add: [`source:${PAPER}`] }]]);
    await user.click(await used.findByRole('button', { name: /Use 512 px\s*Decision: Decided/ }));
    expect(await book().findByText('1 of 2 entries')).toBeInTheDocument();
  });

  it('asks for what is open among them only', async () => {
    const { calls, user } = openApp([entry('d1')]);
    await book().findByRole('button', { name: /Use 512 px/ });
    expect(book().queryByRole('combobox', { name: 'Status' })).not.toBeInTheDocument();
    await user.selectOptions(book().getByRole('combobox', { name: 'Kind' }), 'Questions, ideas, decisions');
    await user.selectOptions(book().getByRole('combobox', { name: 'Status' }), 'Open');
    await waitFor(() => expect(calls.map(({ url }) => url)).toContain('/api/notebook?kind=entry&status=open&limit=50'));
    await user.selectOptions(book().getByRole('combobox', { name: 'Kind' }), 'Notes');
    await waitFor(() => expect(calls.map(({ url }) => url)).toContain('/api/notebook?kind=note&limit=50'));
  });

  it('says so when the one asked for is gone', async () => {
    const { user } = openApp([entry('d1')], '/notebook?item=entry%3Anone');
    expect(await book().findByText('This is no longer in your notebook.')).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'Show all' }));
    expect(await book().findByRole('button', { name: /Use 512 px/ })).toBeInTheDocument();
  });

  /** The next file that is saved, as text. */
  const savedFile = () => {
    let file: Blob | undefined;
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: (made: Blob) => ((file = made), 'blob:x'), revokeObjectURL: vi.fn() }));
    return async () => {
      await waitFor(() => expect(file).toBeDefined());
      return new Promise<string>((done) => {
        const reader = new FileReader();
        reader.onload = () => done(String(reader.result));
        reader.readAsText(file!);
        file = undefined;
      });
    };
  };
  const run = linked({ id: `source:${RUN}`, kind: 'experiment', sources: [RUN], titles: ['Run 1'] });

  it('exports one with all it rests on', async () => {
    const file = savedFile();
    const { calls, server, user } = openApp([entry('d1', { rests_on: [run] })]);
    let answer = () => {};
    const slow = new Promise<void>((resolve) => (answer = resolve));
    server.on['GET /api/notebook?item=entry%3Ad1&evidence=true&limit=100000'] = async () => {
      await slow;
      return json({ items: [...server.items, { ...HIGHLIGHT, is_evidence: true }], total: 1, kept: 2, papers: [], tags: [] });
    };
    await user.click(await book().findByRole('button', { name: /Use 512 px/ }));
    await user.dblClick(book().getByRole('button', { name: 'Export' }));
    answer();
    const text = await file();
    expect(calls.filter(({ url }) => url.includes('evidence=true'))).toHaveLength(1);
    expect(text).toContain(': 1 entry, with what it rests on.');
    expect(text).toContain('> It opened 16 of 30 bags.');
    expect(text).toContain('### Run 1\n\n```\nseed: 1\n```');
    expect(calls.filter(({ url }) => url.startsWith('/api/source-text/'))).toHaveLength(1);
  });

  it('exports a list with what it rests on only when asked to', async () => {
    const file = savedFile();
    const { calls, user } = openApp([entry('d1', { rests_on: [run] })]);
    await book().findByRole('button', { name: /Use 512 px/ });
    // All of the notebook has all of it already.
    expect(book().queryByRole('checkbox', { name: 'Export with what they rest on' })).not.toBeInTheDocument();
    await user.type(book().getByRole('searchbox', { name: 'Find' }), '512');
    const tick = await book().findByRole('checkbox', { name: 'Export with what they rest on' });
    await user.click(book().getByRole('button', { name: 'Export as Markdown' }));
    expect(await file()).not.toContain('seed: 1');
    await user.click(tick);
    await user.click(book().getByRole('button', { name: 'Export as Markdown' }));
    expect(await file()).toContain('seed: 1');
    expect(calls.map(({ url }) => url)).toContain('/api/notebook?q=512&evidence=true&limit=100000');
  });

  it('opens one from the answer that cites it, in Ask and in the notebook', async () => {
    const id = 'chk:entry/d1:0000';
    const cites = [{ source_id: 'src:entry/d1', title: 'Use 512 px', passages: [{ node_id: id, text: 'Use 512 px', text_sha256: 'a'.repeat(64), under: 'decision, decided' }] }];
    const messages = [
      { id: 'q', role: 'user', content: 'Which size?', timestamp: '2026-12-27T10:00:00Z' },
      { id: 'a', role: 'assistant', content: `512 px [[${id}]].`, citations: cites, outcome: 'answered', grounded: true, timestamp: '2026-12-27T10:00:00Z' },
    ];
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: [{ id: 'c1', title: 'Which size?', timestamp: '2026-12-27T10:00:00Z', messageCount: 2 }],
        messagesByConversation: { c1: messages },
        activeConversationId: 'c1',
      }),
    );
    const saved: ApiNotebookItem = {
      ...HIGHLIGHT, id: 'answer:s', kind: 'answer', sources: [], titles: [], text: '512 px.', highlight_kind: undefined, question: 'Which size?', conversation_id: 'c1',
      saved: { question: messages[0], answer: messages[1] },
    };
    const { user } = openApp([entry('d1', { status: 'done' }), saved], '/');
    await user.click(await screen.findByRole('button', { name: 'Show passage 1' }));
    await user.click(screen.getByRole('button', { name: 'Open Use 512 px' }));
    await screen.findByRole('region', { name: 'Notebook' });
    expect(await book().findByRole('button', { name: /Decision Decided.*Use 512 px/, expanded: true })).toBeInTheDocument();

    await user.click(book().getByRole('button', { name: 'Show all' }));
    await user.click(await book().findByRole('button', { name: /Saved answer.*Which size/ }));
    await user.click(book().getByRole('button', { name: 'Show passage 1' }));
    await user.click(book().getByRole('button', { name: 'Open Use 512 px' }));
    expect(await book().findByText('1 of 2 entries')).toBeInTheDocument();
  });
});
