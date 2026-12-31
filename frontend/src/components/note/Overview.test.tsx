import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import App from '../../App';
import type { ApiNoteHelp, ApiNoteLine } from '../../api/client';
import { DEFAULT_LABELS } from '../../hooks/useLabels';
import { forgetNotes } from '../paper/useNotes';
import { placeOf } from './noteText';
import { linesAsNote } from './Overview';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const ID = 'src:note/log';
const TEXT = '# Arm notes\n\ntues\n- speed stays at 0.2\n- buy grease. Is it enough?\n- blue pads\n';

const line = (at: number, text: string, more: Partial<ApiNoteLine> = {}): ApiNoteLine => ({ line: at, at: 2, text, under: 'tues', about: '', kind: null, is_main: false, by_me: false, ...more });
const LINES = [
  line(3, 'speed stays at 0.2', { kind: 'decision', is_main: true }),
  line(4, 'buy grease.', { kind: 'todo' }),
  line(4, 'Is it enough?', { at: 14, kind: 'question' }),
  line(5, 'blue pads'),
];
const made = { model: 'small', created_at: '2026-12-31T10:00:00Z', is_of_now: true };

/** A server that reads a note when it is let go, and keeps what it is told. */
function open(help: Partial<ApiNoteHelp> = {}, isMarkdown = true) {
  const server = {
    text: TEXT,
    lines: LINES,
    help: { lines: null, order: null, under_way: null, ...help } as ApiNoteHelp,
    calls: [] as [string, string, unknown][],
    wait: undefined as Promise<void> | undefined,
    refuse: null as Response | null,
    saved: new Map<string, string>(),
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      if (method !== 'GET' && !url.includes('conversation')) {
        server.calls.push([method, url, body]);
      }
      if (url === '/api/labels') {
        return json(DEFAULT_LABELS);
      }
      if (url === '/api/sources') {
        return json([ID, ...server.saved.keys()].map((id) => ({ id, kind: 'note', title: 'log', can_be_edited: true, chunk_count: 1 })));
      }
      if (url === '/api/note-help' && method === 'POST') {
        await server.wait;
        if (server.refuse) {
          return server.refuse;
        }
        server.help = { ...server.help, under_way: null, [body.what]: body.what === 'lines' ? { ...made, created_at: '2026-12-31T11:00:00Z', lines: server.lines } : { ...made, text: '## Moving\n\n*tues*\n\n- speed stays at 0.2\n' } };
        return json(server.help);
      }
      if (url === '/api/note-help/stop') {
        server.help = { ...server.help, under_way: server.help.under_way && { ...server.help.under_way, is_stopped: true } };
        return json({ id: ID });
      }
      if (method === 'PATCH' && server.help.lines) {
        const lines = server.help.lines.lines.map((one) => (one.text === body.text ? { ...one, kind: body.kind, by_me: true } : one));
        server.help = { ...server.help, lines: { ...server.help.lines, lines } };
        return json(server.help);
      }
      if (url.startsWith('/api/note-help/')) {
        return json(server.help);
      }
      if (url.startsWith('/api/note-text/') && method === 'PUT') {
        const id = url.slice('/api/note-text/'.length);
        if (id === ID) {
          server.text = body.text;
        } else {
          server.saved.set(id, body.text);
        }
        return json({ id, title: 'x', text: body.text, is_markdown: true });
      }
      if (url.startsWith('/api/note-text/')) {
        const own = url.slice('/api/note-text/'.length);
        return json({ id: own, title: 'log', text: server.saved.get(own) ?? server.text, is_markdown: isMarkdown });
      }
      if (url.startsWith('/api/note-versions/')) {
        return json({ versions: [{ id: 2, at: '2026-12-31T10:00:00Z', characters: 9 }, { id: 1, at: '2026-12-30T10:00:00Z', characters: 9 }] });
      }
      if (url.startsWith('/api/note-changes/')) {
        const same = { what: 'same', text: 'x' };
        return json({ changes: url.includes('/2/') ? [same, same, { what: 'changed', text: 'now 15', was: 'then 17' }, { what: 'removed', text: 'gone' }, same] : [same] });
      }
      if (url.startsWith('/api/notebook')) {
        return json(method === 'POST' ? { id: 'entry:one' } : { items: [], total: 0, kept: 0, papers: [], tags: [] });
      }
      return json({});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const page = (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[`/library?paper=${encodeURIComponent(ID)}`]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(page);
  return { server, page, client, user: userEvent.setup(), ...view };
}
const overview = () => within(screen.getByRole('complementary', { name: 'Overview' }));
const press = (name: string | RegExp) => overview().getByRole('button', { name });
const openOverview = async (user: ReturnType<typeof userEvent.setup>) => user.click(await screen.findByRole('button', { name: 'Overview' }));

describe('The overview of a note (step 72e)', () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    forgetNotes(ID);
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it('reads the note only when it is asked to, and shows its lines by kind', async () => {
    const { server, user } = open();
    await openOverview(user);
    expect(screen.getByRole('heading', { name: 'Overview' })).toHaveFocus();
    await overview().findByText(/in your own words/);
    expect(server.calls).toEqual([]);
    await user.click(press('Read this note'));
    expect(await overview().findByRole('region', { name: 'Decisions' })).toHaveTextContent('speed stays at 0.2');
    expect(overview().queryByText('buy grease.')).not.toBeInTheDocument(); // not a main one
    await user.click(press('All lines'));
    expect(overview().getByRole('region', { name: 'To-dos' })).toHaveTextContent('buy grease.');
    expect(overview().getByText('Other lines (1)')).toBeInTheDocument();
    expect(server.calls.map(([, url]) => url)).toEqual(['/api/note-help']);
  });

  it('reads what was typed last, not what was saved before it', async () => {
    const { server, user } = open();
    await openOverview(user);
    await user.click(screen.getByRole('button', { name: 'Write' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Text of the note' }), { target: { value: 'typed' } });
    await user.click(await overview().findByRole('button', { name: 'Read this note' }));
    await overview().findByRole('region', { name: 'Decisions' });
    expect(server.calls.map(([method]) => method)).toEqual(['PUT', 'POST']);
    expect(server.text).toBe('# Arm notes\n\ntyped');
  });

  it('marks a line in the note, and says when it is not there any more', async () => {
    const { user, container } = open({ lines: { ...made, lines: [...LINES, line(9, 'not there', { kind: 'result', is_main: true })] } });
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: /^speed/ }));
    expect(container.querySelector('mark')).toHaveTextContent('speed stays at 0.2');
    await user.click(press(/^not there/));
    expect(overview().getByText('This line is no longer in the note.')).toBeInTheDocument();
    expect(container.querySelector('mark')).toBeNull();
  });

  it('takes what I say a line is', async () => {
    const { server, user } = open({ lines: { ...made, lines: LINES } });
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: /^speed/ }));
    await user.click(press('Result'));
    expect(await overview().findByRole('region', { name: 'Results' })).toHaveTextContent('speed stays at 0.2');
    expect(server.calls).toEqual([['PATCH', `/api/note-help/${ID}`, { text: 'speed stays at 0.2', kind: 'result' }]]);
    expect(overview().queryByRole('button', { name: 'Add to Notebook' })).not.toBeInTheDocument(); // of decisions and questions
  });

  it('adds a decision to the notebook, linked to the note', async () => {
    const { server, user } = open({ lines: { ...made, lines: LINES } });
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: /^speed/ }));
    await waitFor(() => expect(press('Add to Notebook')).toBeEnabled());
    await user.click(press('Add to Notebook'));
    expect(await overview().findByText(/In your Notebook/)).toBeInTheDocument();
    expect(server.calls[0][2]).toMatchObject({ kind: 'decision', title: 'speed stays at 0.2', links: [`file:${ID}`] });
  });

  it('says how far it is, also after the page was left, and can be stopped', async () => {
    const { server, user, unmount, page } = open();
    let letGo = () => undefined as void;
    server.wait = new Promise((resolve) => (letGo = resolve));
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: 'Read this note' }));
    server.help = { ...server.help, under_way: { what: 'lines', done: 2, of: 8, is_stopped: false } };
    expect(await overview().findByText(/step 3 of 8/)).toBeInTheDocument();
    unmount();
    render(page);
    await openOverview(user);
    expect(await overview().findByText(/step 3 of 8/)).toBeInTheDocument();
    await user.click(press('Stop'));
    expect(await overview().findByText('Stopping…')).toBeInTheDocument();
    server.refuse = json({ ...server.help, under_way: null }); // stopped: nothing was made
    server.help = { ...server.help, under_way: null };
    await act(async () => letGo());
    expect(await overview().findByRole('button', { name: 'Read this note' })).toBeInTheDocument();
  });

  it('says when it failed, and when the note was changed since', async () => {
    const { server, user } = open({ lines: { ...made, is_of_now: false, lines: LINES } });
    server.refuse = json({ detail: 'The model did not finish.' }, 502);
    await openOverview(user);
    expect(await overview().findByText('The note was changed since.')).toBeInTheDocument();
    await user.click(press('Read it again'));
    expect(await overview().findByRole('alert')).toHaveTextContent('The model did not finish.');
    expect(overview().getByRole('region', { name: 'Decisions' })).toBeInTheDocument(); // the last one stays
  });

  it('puts the note in order beside it, and keeps that as a new note', async () => {
    const { server, user } = open();
    await openOverview(user);
    await user.click(press('By topic'));
    await user.click(await overview().findByRole('button', { name: 'Put in order' }));
    expect(await overview().findByRole('heading', { name: 'Moving' })).toBeInTheDocument();
    await user.click(press('Save as a new note'));
    await user.click(await overview().findByRole('button', { name: 'Open' }));
    const [[id, text]] = [...server.saved];
    expect(text).toMatch(/^# Arm notes, in order\n/);
    expect(id).toMatch(/^src:note\/note-/);
    expect(await screen.findByRole('heading', { name: 'Arm notes, in order' })).toBeInTheDocument();
    expect(server.text).toBe(TEXT);
  });

  it('starts afresh when the note was read again', async () => {
    const { server, user } = open({ lines: { ...made, is_of_now: false, lines: [LINES[0]] } });
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: /^speed/ }));
    await waitFor(() => expect(press('Add to Notebook')).toBeEnabled());
    await user.click(press('Add to Notebook'));
    await overview().findByText(/In your Notebook/);
    server.lines = [line(3, 'a new decision', { kind: 'decision', is_main: true }), line(4, 'speed stays at 0.2', { kind: 'decision', is_main: true })];
    await user.click(press('Read it again'));
    const [first] = await overview().findAllByRole('button', { name: /^a new decision/ });
    expect(first).toHaveAttribute('aria-expanded', 'false');
    await user.click(first);
    expect(await overview().findByRole('button', { name: 'Add to Notebook' })).toBeInTheDocument();
  });

  it('keeps the mark on its line when the text is replaced', async () => {
    const { server, user, container, client } = open({ lines: { ...made, lines: LINES } });
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: /^speed/ }));
    server.text = '# Arm notes\n\nmon\n- a line before it\n- speed stays at 0.2\n';
    await act(() => client.invalidateQueries());
    expect(await screen.findByText('a line before it')).toBeInTheDocument();
    expect(container.querySelector('mark')).toHaveTextContent(/^speed stays at 0.2$/);
    server.text = '# Arm notes\n\nmon\n- all other words here now\n';
    await act(() => client.invalidateQueries());
    await screen.findByText('all other words here now');
    expect(container.querySelector('mark')).toBeNull();
  });

  it('can be stopped again after another window started it anew', async () => {
    const { server, user, client } = open({ under_way: { what: 'lines', done: 1, of: 8, is_stopped: false } });
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: 'Stop' }));
    expect(await overview().findByText('Stopping…')).toBeInTheDocument();
    server.help = { ...server.help, under_way: { what: 'lines', done: 0, of: 8, is_stopped: false } };
    await act(() => client.invalidateQueries());
    expect(await overview().findByText(/step 1 of 8/)).toBeInTheDocument();
    expect(press('Stop')).toBeEnabled();
  });

  it('saves the same lines once, and what was corrected again', async () => {
    const { server, user } = open({ lines: { ...made, lines: LINES } });
    await openOverview(user);
    await user.click(await overview().findByRole('button', { name: 'Save as a new note' }));
    await overview().findByText(/Saved as a new note/);
    await user.click(press('All lines'));
    expect(press('Save as a new note')).toBeInTheDocument();
    await user.click(press('Main lines'));
    expect(overview().getByText(/Saved as a new note/)).toBeInTheDocument();
    await user.click(press(/^speed/));
    await user.click(press('Result'));
    expect(await overview().findByRole('button', { name: 'Save as a new note' })).toBeInTheDocument();
    expect(server.saved.size).toBe(1);
  });

  it('shows the pieces of a note that is no Markdown as they were typed', async () => {
    const { user, container } = open({ order: { ...made, text: '## Moving\n\nthree __init__ files\n' } }, false);
    await openOverview(user);
    await user.click(press('By topic'));
    await waitFor(() => expect(container.querySelector('.note-in-order')).toHaveTextContent('three __init__ files'));
  });

  it('shows what changed since a version that can be chosen', async () => {
    const { user } = open();
    await openOverview(user);
    await user.click(press('Changes'));
    expect(await overview().findByText('now 15')).toBeInTheDocument();
    expect(overview().getAllByRole('listitem').map((item) => item.textContent)).toEqual(['2 lines as before', 'Changedthen 17now 15', 'Removedgone', '1 line as before']);
    await user.selectOptions(overview().getByRole('combobox', { name: 'Since' }), '1');
    expect(await overview().findByText('No line is different.')).toBeInTheDocument();
  });
});

describe('Lines of a note', () => {
  it('are found at their place, or where they are by now', () => {
    expect(placeOf('a\nb a\na', { line: 1, at: 2, text: 'a' })).toEqual([4, 5]);
    expect(placeOf('new\nb\na line', { line: 1, at: 0, text: 'a line' })).toEqual([6, 12]);
    expect(placeOf('a', { line: 5, at: 0, text: 'gone' })).toBeNull();
    expect(placeOf('one 😀\ntwo', { line: 1, at: 0, text: 'two' })).toEqual([7, 10]);
    expect(placeOf('- It works well. It works', { line: 0, at: 17, text: 'It works' })).toEqual([17, 25]);
    expect(placeOf('- 😀😀 It works well. It works', { line: 0, at: 20, text: 'It works' })).toEqual([22, 30]); // counted in letters there
    expect(placeOf('not nice\nno', { line: 0, at: 0, text: 'no' })).toEqual([9, 11]);
  });

  it('are a note by kind, each with the day it stood under', () => {
    expect(linesAsNote([line(1, 'ours are not', { kind: 'result', about: 'their stems are straight' })], 'A')).toContain('- ours are not (tues · their stems are straight)\n');
    expect(linesAsNote(LINES, 'Arm')).toBe('# Arm, overview\n\n## Decisions\n\n- speed stays at 0.2 (tues)\n\n## To-dos\n\n- buy grease. (tues)\n\n## Questions\n\n- Is it enough? (tues)\n');
  });
});
