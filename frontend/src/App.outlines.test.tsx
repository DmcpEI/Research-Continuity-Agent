import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createEvent, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiLinked, ApiNotebookItem, ApiOutline, ApiSection } from './api/client';
import App from './App';
import { withItem, withSection, withThoseIn } from './components/outline/sections';
import { forgetNotes } from './components/paper/useNotes';

const PAPER = { sources: ['src:pdf/bags'], titles: ['Bags'] };
const idea = (id: string, title: string, extra: Partial<ApiNotebookItem> = {}): ApiNotebookItem => ({
  id: `entry:${id}`, kind: 'idea', at: '2026-12-27T10:00:00+00:00', sources: [], titles: [], tags: [], title, text: '', status: 'open', rests_on: [], used_in: [], ...extra,
});
const QUOTE = { id: 'highlight:h1', kind: 'highlight', at: null, ...PAPER, tags: [], text: 'It opened 16 of 30 bags.', highlight_kind: 'result', note: '', page: 6, used_in: [] } as ApiNotebookItem;
const linked = ({ id, kind, title, text, sources, titles, page }: ApiNotebookItem): ApiLinked => ({ id, kind, text: title ?? text, sources, titles, page });
const section = (id: string, title: string, depth: number, parent: string | null, ...items: ApiLinked[]): ApiSection => ({ id, title, depth, parent, text: '', items });
const thesis = (...items: ApiLinked[]): ApiOutline => ({
  id: 'o1',
  title: 'Thesis',
  sections: [section('o1', 'Thesis', 0, null), section('a', 'Method', 1, 'o1', ...items), section('b', 'Data', 2, 'a'), section('c', 'Results', 1, 'o1')],
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
type Body = Record<'id' | 'title' | 'text' | 'parent' | 'before' | 'into' | 'out_of', string> & { items: string[]; sections: { title: string; depth: number }[] };

/** The app over a server that keeps `outlines` and `items`; `on` replaces an answer. */
function openApp(outlines: ApiOutline[], items: ApiNotebookItem[] = [], path = '/notebook?outline=o1') {
  const server = { outlines, items, usedAt: {} as Record<string, string>, on: {} as Record<string, () => Response | Promise<Response>> };
  const asked: string[] = [];
  const calls: [string, Body][] = [];
  const change = (of: string | undefined, next: (outline: ApiOutline) => ApiOutline) => {
    server.outlines = server.outlines.map((outline) => (outline.sections.some(({ id }) => id === of) ? next(outline) : outline));
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const body = (init?.body ? JSON.parse(String(init.body)) : {}) as Body;
      if (method === 'GET') {
        asked.push(url);
      } else {
        calls.push([`${method} ${url}`, body]);
      }
      const special = server.on[`${method} ${url}`];
      if (special) {
        return special();
      }
      if (url === '/api/outlines') {
        return json({ outlines: server.outlines.map(({ id, title, sections }) => ({ id, title, sections: sections.map((one) => ({ id: one.id, title: one.title, depth: one.depth, count: one.items.length, used_at: server.usedAt[one.id] ?? null })) })) });
      }
      if (url === '/api/outlines/items') {
        const paper: ApiLinked = { id: 'source:src:pdf/bags', kind: 'paper', text: '', ...PAPER };
        const all = [paper, ...server.items.map(linked), ...server.outlines.flatMap(({ sections }) => sections).flatMap((one) => one.items)];
        for (const id of body.items) {
          const item = all.find((one) => one.id === id) as ApiLinked;
          change(body.into ?? body.out_of, (now) => withItem(now, item, body.out_of, body.into ? { into: body.into, before: body.before } : undefined));
        }
        return json({ items: body.items });
      }
      if (method === 'POST' && url === '/api/outlines/sections') {
        const made = section(body.id, body.title, 0, null);
        if (body.parent) {
          change(body.parent, (now) => ({ ...now, sections: [...now.sections, { ...made, depth: 1, parent: body.parent }] }));
        } else {
          server.outlines = [{ id: body.id, title: body.title, sections: [made, ...body.sections.map((line, n) => section(`s${n}`, line.title, line.depth, body.id))] }, ...server.outlines];
        }
        return json({ id: body.id });
      }
      if (url.startsWith('/api/outlines/sections/')) {
        const of = url.split('/')[4];
        if (url.endsWith('/move')) {
          change(of, (now) => withSection(now, of, { parent: body.parent, before: body.before }));
        } else if (method === 'DELETE') {
          server.outlines = server.outlines.filter(({ id }) => id !== of);
          change(of, (now) => ({ ...now, sections: now.sections.filter((one) => !withThoseIn(now.sections, of).includes(one)) }));
        } else {
          change(of, (now) => ({ ...now, sections: now.sections.map((one) => (one.id === of ? { ...one, title: body.title ?? one.title, text: body.text ?? one.text } : one)) }));
        }
        return json({ id: of });
      }
      if (url.startsWith('/api/outlines/')) {
        const id = url.split('/')[3];
        const whole = server.outlines.find((outline) => outline.sections.some((one) => one.id === id));
        const sections = withThoseIn(whole?.sections ?? [], id);
        return whole ? json({ id, title: sections[0].title, sections: sections.map((one) => ({ ...one, depth: one.depth - sections[0].depth })) }) : json({ detail: 'This section is no longer there.' }, 404);
      }
      if (url.startsWith('/api/notebook?')) {
        const asked = new URLSearchParams(url.split('?')[1]);
        const found = server.items.filter(({ title, text }) => asked.get('section') || `${title} ${text}`.toLowerCase().includes((asked.get('q') ?? '').toLowerCase()));
        return json({ items: found, total: found.length, kept: server.items.length, papers: [], tags: [] });
      }
      if (url === '/api/notebook/answers') {
        return json({ answers: [] });
      }
      if (url === '/api/sources') {
        return json([{ id: 'src:pdf/bags', title: 'Bags', kind: 'paper', chunk_count: 3 }]);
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
  return { asked, calls, client, server, user: userEvent.setup() };
}
const read = (file: Blob) =>
  new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.readAsText(file);
  });
const book = () => within(screen.getByRole('region', { name: 'Notebook' }));
const at = async (title: string) => within(await screen.findByRole('region', { name: title }));
const inside = async (title: string) => (await at(title)).queryAllByRole('listitem').map((row) => row.querySelector('[data-open]')?.textContent?.replace(/^(Idea|Paper|Highlight.*p\. \d)/, ''));

describe('Outlines (step 72c)', () => {
  afterEach(() => {
    ['o1', 'a', 'b', 'c'].forEach((id) => forgetNotes(`section/${id}`));
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it('makes one of a title and pasted lines, and opens it', async () => {
    const { calls, user } = openApp([], [], '/notebook');
    await user.click(await book().findByRole('button', { name: 'Outlines' }));
    await user.type(await book().findByRole('textbox', { name: 'Title' }), ' Thesis ');
    await user.click(book().getByRole('textbox', { name: /^Sections/ }));
    await user.paste('Intro\nMethod\n  Data');
    await user.click(book().getByRole('button', { name: 'Make it with 3 sections' }));
    expect(await at('Data')).toBeTruthy();
    expect(calls).toEqual([
      ['POST /api/outlines/sections', { id: expect.any(String), title: 'Thesis', sections: [{ title: 'Intro', depth: 1 }, { title: 'Method', depth: 1 }, { title: 'Data', depth: 2 }] }],
    ]);
    expect(book().getByText('2.1')).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'All outlines' }));
    expect(await book().findByRole('button', { name: 'Thesis 3 sections, 0 things' })).toBeInTheDocument();
  });

  it('moves a thing by steps, two pressed at once, and the focus goes along', async () => {
    const [x, y] = [idea('x', 'Foam'), idea('y', 'Rubber')];
    const { calls, server, user } = openApp([thesis(linked(x), linked(y))], [x, y]);
    await user.click((await at('Method')).getByRole('button', { name: 'Move down: idea Foam' }));
    await user.click((await at('Method')).getByRole('button', { name: 'Move down: idea Foam' }));
    await waitFor(async () => expect(await inside('Data')).toEqual(['Foam']));
    expect((await at('Data')).getByRole('button', { name: 'Idea Foam' })).toHaveFocus();
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls.map(([, body]) => body)).toEqual([
      { items: ['entry:x'], out_of: 'a', into: 'a' },
      { items: ['entry:x'], out_of: 'a', into: 'b' },
    ]);
    expect(server.outlines[0].sections[2].items.map(({ id }) => id)).toEqual(['entry:x']);
    expect(await book().findByText('Moved to “Data”.')).toBeInTheDocument();
  });

  it('puts a thing back, and says why, when it was not moved', async () => {
    const x = idea('x', 'Foam');
    const { server, user } = openApp([thesis(linked(x))], [x]);
    server.on['PATCH /api/outlines/items'] = () => json({ detail: 'This section is no longer there.' }, 404);
    await user.click((await at('Method')).getByRole('button', { name: 'Move down: idea Foam' }));
    expect(await book().findByText('Not changed: This section is no longer there.')).toBeInTheDocument();
    await waitFor(async () => expect(await inside('Method')).toEqual(['Foam']));
  });

  it('drags a thing before another one', async () => {
    const [x, y] = [idea('x', 'Foam'), idea('y', 'Rubber')];
    const outline = thesis(linked(x));
    outline.sections[3].items = [linked(y)];
    const { calls } = openApp([outline], [x, y]);
    const [from] = (await at('Method')).getAllByRole('listitem');
    const [to] = (await at('Results')).getAllByRole('listitem');
    const dataTransfer = { setData: vi.fn(), effectAllowed: '', types: ['text/plain'] };
    fireEvent.dragStart(from, { dataTransfer });
    const over = createEvent.dragOver(to, { dataTransfer });
    Object.defineProperty(over, 'clientY', { value: -1 }); // jsdom gives everything the size 0, at 0
    fireEvent(to, over);
    expect(over.defaultPrevented).toBe(true);
    fireEvent.drop(to, { dataTransfer });
    await waitFor(async () => expect(await inside('Results')).toEqual(['Foam', 'Rubber']));
    expect(calls).toEqual([['PATCH /api/outlines/items', { items: ['entry:x'], out_of: 'a', into: 'c', before: 'entry:y' }]]);
  });

  it('adds what is found, and stays open for the next', async () => {
    const [x, y] = [idea('x', 'Foam bags'), idea('y', 'Rubber')];
    const { calls, user } = openApp([thesis()], [x, y, QUOTE]);
    await user.click((await at('Results')).getByRole('button', { name: 'Add' }));
    const finder = within(await screen.findByRole('group', { name: 'Add to Results' }));
    const field = finder.getByRole('textbox', { name: 'Find something to add' });
    expect(field).toHaveFocus();
    await user.type(field, 'bags');
    await waitFor(() => expect(finder.getAllByRole('button').map((button) => button.textContent)).toEqual(['PaperBags', 'IdeaFoam bags', expect.stringContaining('16 of 30'), 'Close']));
    await user.click(finder.getByRole('button', { name: 'Paper Bags' }));
    await user.click(finder.getByRole('button', { name: 'Idea Foam bags' }));
    await waitFor(async () => expect((await inside('Results')).slice(0, 2)).toEqual(['Bags', 'Foam bags']));
    expect(finder.queryByRole('button', { name: 'Idea Foam bags' })).not.toBeInTheDocument();
    expect(field).toHaveFocus();
    expect(calls.map(([, body]) => body)).toEqual([{ items: ['source:src:pdf/bags'], into: 'c' }, { items: ['entry:x'], into: 'c' }]);
  });

  it('takes a thing out, and asks first when its last words are only here', async () => {
    const x = idea('x', 'Foam');
    const { calls, user } = openApp([thesis(linked(x), { ...linked(QUOTE), gone: true })], [x]);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    const row = await at('Method');
    expect(await row.findByText('no longer there')).toBeInTheDocument();
    await user.click(row.getByRole('button', { name: /^Take out .*16 of 30/ }));
    expect(calls).toEqual([]);
    await user.click(row.getByRole('button', { name: /^Take out .*16 of 30/ }));
    await user.click(row.getByRole('button', { name: 'Take out idea Foam' }));
    await waitFor(async () => expect(await inside('Method')).toEqual([]));
    expect(confirm).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(calls).toHaveLength(2));
  });

  it('moves a section with what is in it, and asks before one goes with others', async () => {
    const { calls, server, user } = openApp([thesis()]);
    const method = await at('Method');
    await user.click(method.getByRole('button', { name: 'Change or export Method' }));
    expect(method.getByRole('button', { name: 'Up' })).toBeDisabled();
    await user.click(method.getByRole('button', { name: 'Down' }));
    await waitFor(() => expect(server.outlines[0].sections.map(({ title }) => title)).toEqual(['Thesis', 'Results', 'Method', 'Data']));
    expect(calls[0]).toEqual(['POST /api/outlines/sections/a/move', { parent: 'o1' }]);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await user.click((await at('Method')).getByRole('button', { name: 'Remove' }));
    expect(confirm).toHaveBeenCalledWith('Remove “Method”, with the 1 section in it?');
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Data' })).not.toBeInTheDocument());
  });

  it('saves what a section is to say while it is typed, and its new title', async () => {
    const { calls, server, user } = openApp([thesis()]);
    const results = await at('Results');
    await user.click(results.getByRole('button', { name: 'Write' }));
    await user.type(results.getByRole('textbox', { name: 'What Results is to say' }), 'Swift wins.');
    await user.tab();
    await waitFor(() => expect(calls).toEqual([['PATCH /api/outlines/sections/c', { text: 'Swift wins.', text_before: '' }]]));
    const title = results.getByRole('textbox', { name: 'Title: Results' });
    await user.clear(title);
    await user.type(title, 'Findings{Enter}');
    await waitFor(() => expect(server.outlines[0].sections[3]).toMatchObject({ title: 'Findings', text: 'Swift wins.' }));
    expect(await screen.findByRole('region', { name: 'Findings' })).toBeInTheDocument();
  });

  it('exports one section with what stands in it, also what is not saved yet', async () => {
    const files: Blob[] = [];
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: (file: Blob) => `blob:${files.push(file)}`, revokeObjectURL: () => undefined }));
    const names: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      names.push(this.download);
    });
    const outline = thesis(linked(QUOTE));
    outline.sections[3].items = [linked(idea('x', 'Not in it'))];
    const { server, user } = openApp([outline], [QUOTE]);
    server.on['PATCH /api/outlines/sections/a'] = () => new Promise(() => undefined);
    const method = await at('Method');
    await user.click(method.getByRole('button', { name: 'Write' }));
    await user.type(method.getByRole('textbox', { name: 'What Method is to say' }), 'Say 50% why.');
    await user.click(method.getByRole('button', { name: 'Change or export Method' }));
    await user.click(method.getByRole('button', { name: 'Export as Markdown' }));
    await waitFor(() => expect(files).toHaveLength(1));
    await user.click(method.getByRole('button', { name: 'Export as LaTeX' }));
    await waitFor(() => expect(files).toHaveLength(2));
    expect(names).toEqual(['method.md', 'method.tex']);
    expect(await read(files[0])).toBe('# Method\n\nSay 50% why.\n\n> It opened 16 of 30 bags.\n\nBags, p. 6\n\n## Data\n\n## Sources\n\n- Bags\n');
    expect(await read(files[1])).toContain('Say 50\\% why.\n\n\\begin{quote}\nIt opened 16 of 30 bags.\n\\end{quote}');
  });

  it('is found by “Use in…”, and what stands in a section says so', async () => {
    const x = idea('x', 'Foam', { sections: [{ id: 'c', title: 'Results', outline: 'o1', outline_title: 'Thesis' }] });
    const { calls, user } = openApp([thesis()], [x], '/notebook');
    await user.click(await book().findByRole('button', { name: 'Use in…' }));
    await user.type(book().getByRole('textbox', { name: 'Section, question, idea or decision' }), 'meth');
    await user.click(await book().findByRole('button', { name: 'Section Method' }));
    expect(await book().findByText(/Put in “Method”/)).toBeInTheDocument();
    expect(calls).toEqual([['PATCH /api/outlines/items', { items: ['entry:x'], into: 'a' }]]);
    await user.click(book().getByRole('button', { name: 'Results · Thesis' }));
    expect(await inside('Method')).toEqual(['Foam']);
  });

  it('leads out of an outline that is gone, and back to one that was open', async () => {
    const { user } = openApp([thesis()], [], '/notebook?outline=other');
    await user.click(await book().findByRole('button', { name: 'All outlines' }));
    await user.click(await book().findByRole('button', { name: /^Thesis/ }));
    await at('Method');
    await user.click(screen.getByRole('link', { name: 'Settings' }));
    await user.click(screen.getByRole('link', { name: 'Notebook' }));
    expect(await at('Method')).toBeTruthy();
    await user.click(book().getByRole('button', { name: 'Everything' }));
    expect(screen.queryByRole('region', { name: 'Method' })).not.toBeInTheDocument();
  });

  const RENAME = 'PATCH /api/outlines/sections/c';
  const refused = (status = 500) => () => json({ detail: 'Not now.' }, status);
  /** An answer that waits until it is let go. */
  const held = () => {
    let go = (_: Response) => {};
    return [() => new Promise<Response>((resolve) => (go = resolve)), (answer: Response) => go(answer)] as const;
  };

  it('asks before a section goes with words that are not saved, and forgets them then', async () => {
    const { calls, server, user } = openApp([thesis()]);
    server.on[RENAME] = refused(409);
    const results = await at('Results');
    await user.click(results.getByRole('button', { name: 'Write' }));
    await user.type(results.getByRole('textbox', { name: 'What Results is to say' }), 'Only here.');
    await user.tab();
    expect(await results.findByText(/Not saved: Not now\./)).toBeInTheDocument();
    await user.click(results.getByRole('button', { name: 'Change or export Results' }));
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true);
    await user.click(results.getByRole('button', { name: 'Remove' }));
    expect(confirm).toHaveBeenCalledWith('Remove “Results”, with what you wrote there?');
    expect(results.getByDisplayValue('Only here.')).toBeInTheDocument();
    await user.click(results.getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Results' })).not.toBeInTheDocument());
    expect(calls.filter(([call]) => call.startsWith('DELETE'))).toHaveLength(1);
    expect(await book().findByText('“Results” removed.')).toBeInTheDocument();
    expect(screen.queryByText(/What you wrote for the section/)).not.toBeInTheDocument();
  });

  it('keeps what was typed in a section that another window removed, in the outline and in the list', async () => {
    const { client, server, user } = openApp([thesis()]);
    const results = await at('Results');
    await user.click(results.getByRole('button', { name: 'Write' }));
    await user.type(results.getByRole('textbox', { name: 'What Results is to say' }), 'Only here.');
    server.outlines = [{ ...server.outlines[0], sections: server.outlines[0].sections.slice(0, 3) }];
    server.on[RENAME] = refused(404);
    await user.tab();
    await client.invalidateQueries({ queryKey: ['outlines'] });
    expect(await book().findByRole('button', { name: 'Copy it' })).toBeInTheDocument();
    expect(book().getByText('Only here.')).toBeInTheDocument();
    server.outlines = [];
    await client.invalidateQueries({ queryKey: ['outlines'] });
    await user.click(await book().findByRole('button', { name: 'All outlines' }));
    expect(await book().findByText('Only here.')).toBeInTheDocument();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await user.click(book().getByRole('button', { name: 'Discard it' }));
    expect(book().queryByText('Only here.')).not.toBeInTheDocument();
  });

  it('sends quick changes one after the other, tells of the first that failed, and reads again after the last', async () => {
    const [x, y] = [idea('x', 'Foam'), idea('y', 'Rubber')];
    const { asked, calls, server, user } = openApp([thesis(linked(x), linked(y))], [x, y]);
    const [hold, go] = held();
    const method = await at('Method');
    await waitFor(() => expect(asked.filter((url) => url === '/api/outlines/o1')).toHaveLength(1));
    server.on['PATCH /api/outlines/items'] = hold;
    await user.click(method.getByRole('button', { name: 'Take out idea Foam' }));
    await user.click(method.getByRole('button', { name: 'Take out idea Rubber' }));
    expect(await inside('Method')).toEqual([]); // shown before the server has it
    expect(calls).toHaveLength(1);
    delete server.on['PATCH /api/outlines/items'];
    go(json({ detail: 'Not now.' }, 500));
    await waitFor(() => expect(calls).toHaveLength(2));
    await waitFor(async () => expect(await inside('Method')).toEqual(['Foam']));
    expect(book().getByText('Not changed: Not now.')).toBeInTheDocument();
    expect(asked.filter((url) => url === '/api/outlines/o1')).toHaveLength(2);
  });

  it('shows no older answer over a change', async () => {
    const x = idea('x', 'Foam');
    const { client, server, user } = openApp([thesis(linked(x))], [x]);
    const method = await at('Method');
    const old = json(server.outlines[0]);
    const [[hold, go], [holdChange, goChange]] = [held(), held()];
    server.on['GET /api/outlines/o1'] = hold;
    server.on['PATCH /api/outlines/items'] = holdChange;
    void client.invalidateQueries({ queryKey: ['outlines', 'o1'] });
    await user.click(method.getByRole('button', { name: 'Take out idea Foam' }));
    await waitFor(async () => expect(await inside('Method')).toEqual([]));
    go(old);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(await inside('Method')).toEqual([]);
    delete server.on['GET /api/outlines/o1'];
    server.outlines = [thesis()];
    goChange(json({ items: ['entry:x'] }));
    expect(await book().findByText('Taken out of this section.')).toBeInTheDocument();
  });

  it('gives back a title or a new section that was not saved', async () => {
    const { server, user } = openApp([thesis()]);
    server.on[RENAME] = refused();
    server.on['POST /api/outlines/sections'] = refused();
    const title = (await at('Results')).getByRole('textbox', { name: 'Title: Results' });
    await user.clear(title);
    await user.type(title, 'Findings{Enter}');
    expect(await book().findByText('Not changed: Not now.')).toBeInTheDocument();
    await waitFor(() => expect(book().getByRole('textbox', { name: 'Title: Results' })).toHaveValue('Findings'));
    const field = book().getByRole('textbox', { name: 'New section' });
    await user.type(field, 'Outlook{Enter}');
    await waitFor(() => expect(field).toHaveValue('Outlook'));
  });

  it('keeps a half-written outline while something else is looked at', async () => {
    const { calls, server, user } = openApp([thesis()], [], '/notebook?outline=');
    await user.click(await book().findByRole('button', { name: 'New outline' }));
    await user.type(book().getByRole('textbox', { name: 'Title' }), 'Talk');
    await user.click(book().getByRole('button', { name: 'Everything' }));
    await user.click(book().getByRole('button', { name: 'Outlines' }));
    expect(await book().findByRole('textbox', { name: 'Title' })).toHaveValue('Talk');

    // The reply is lost, and it is sent again: as it was, and then with other words.
    server.on['POST /api/outlines/sections'] = refused();
    const press = () => user.click(book().getByRole('button', { name: /^Make it/ }));
    await press();
    expect(await book().findByText('Not made: Not now.')).toBeInTheDocument();
    await press();
    await waitFor(() => expect(calls).toHaveLength(2));
    await user.type(await book().findByRole('textbox', { name: /^Sections/ }), 'Intro');
    delete server.on['POST /api/outlines/sections'];
    await press();
    expect(await at('Intro')).toBeTruthy();
    expect(calls).toHaveLength(3); // the first may have been made and worked in: it is not removed
    const [first, again, last] = calls;
    expect(again).toEqual(first);
    expect(last[1].id).not.toBe(first[1].id);
    expect(last[1].sections).toEqual([{ title: 'Intro', depth: 1 }]);
  });

  it('makes a new outline each time, and shows one of which only the reply was lost', async () => {
    const { calls, server, user } = openApp([thesis()], [], '/notebook?outline=');
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const make = async () => {
      await user.click(await book().findByRole('button', { name: 'New outline' }));
      await user.type(book().getByRole('textbox', { name: 'Title' }), 'Talk');
      await user.click(book().getByRole('button', { name: 'Make it' }));
    };
    server.on['POST /api/outlines/sections'] = () => {
      server.outlines = [...server.outlines, { id: 'made', title: 'Talk', sections: [section('made', 'Talk', 0, null)] }];
      return json({ detail: 'Not now.' }, 504);
    };
    await make();
    expect(await book().findByRole('button', { name: /^Talk/ })).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'Cancel' }));
    delete server.on['POST /api/outlines/sections'];
    await make();
    await at('Talk');
    await user.click(book().getByRole('button', { name: 'All outlines' }));
    await make();
    await waitFor(() => expect(calls).toHaveLength(3));
    expect(calls.map(([call]) => call)).toEqual(Array(3).fill('POST /api/outlines/sections'));
    expect(new Set(calls.map(([, body]) => body.id)).size).toBe(3);
  });

  it('puts no title that was refused over a later one, and says which is not saved', async () => {
    const { calls, server, user } = openApp([thesis()]);
    const field = async () => book().findByRole('textbox', { name: /^Title: (?!Thesis|Method|Data|Outlook)/ });
    const rename = async (title: string) => {
      await user.clear(await field());
      await user.type(await field(), title);
    };
    await at('Results');
    const [hold, go] = held();
    server.on[RENAME] = hold;
    await rename('First{Enter}');
    await waitFor(() => expect(calls).toHaveLength(1));
    delete server.on[RENAME];
    await rename('Second{Enter}');
    go(json({ detail: 'Not now.' }, 500));
    await waitFor(() => expect(calls).toHaveLength(2));
    await waitFor(async () => expect(await field()).toHaveValue('Second'));
    expect(book().queryByText('Not saved')).not.toBeInTheDocument();

    // Another refused; what is typed meanwhile stays.
    const [holdNext, goNext] = held();
    server.on[RENAME] = holdNext;
    await rename('Third{Enter}');
    await waitFor(() => expect(calls).toHaveLength(3));
    await rename('Fourth');
    goNext(json({ detail: 'Not now.' }, 500));
    expect(await book().findByText('Not changed: Not now.')).toBeInTheDocument();
    expect(await field()).toHaveValue('Fourth');

    // Not saved, also when something else is changed after it: only that message goes.
    server.on[RENAME] = refused();
    await user.keyboard('{Enter}');
    expect(await book().findByText('Not saved')).toBeInTheDocument();
    await user.type(book().getByRole('textbox', { name: 'New section' }), 'Outlook{Enter}');
    await at('Outlook');
    await waitFor(() => expect(book().queryByText(/^Not changed/)).not.toBeInTheDocument());
    expect(await field()).toHaveValue('Fourth');
    expect(book().getByText('Not saved')).toBeInTheDocument();
    delete server.on[RENAME];
    await user.click(await field());
    await user.keyboard('{Enter}');
    await waitFor(() => expect(book().queryByText('Not saved')).not.toBeInTheDocument());
  });

  it('keeps what is typed for the next section when the one before is refused', async () => {
    const { calls, server, user } = openApp([thesis()]);
    await at('Results');
    const [hold, go] = held();
    server.on['POST /api/outlines/sections'] = hold;
    const field = book().getByRole('textbox', { name: 'New section' });
    await user.type(field, 'One{Enter}');
    await waitFor(() => expect(calls).toHaveLength(1));
    await user.type(field, 'Two');
    go(json({ detail: 'Not now.' }, 500));
    expect(await book().findByText('Not changed: Not now.')).toBeInTheDocument();
    expect(field).toHaveValue('Two');
  });

  it('opens at the section that was asked for', async () => {
    const scrolled = vi.fn();
    const before = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled((this as HTMLElement).dataset.section);
    };
    try {
      openApp([thesis()], [], '/notebook?outline=o1#c');
      await at('Results');
      await waitFor(() => expect(scrolled.mock.calls).toEqual([['c']]));
    } finally {
      Element.prototype.scrollIntoView = before;
    }
  });

  it('leaves the focus where the work is', async () => {
    const { user } = openApp([thesis()]);
    await user.click((await at('Method')).getByRole('button', { name: 'Change or export Method' }));
    await user.click((await at('Method')).getByRole('button', { name: 'Down' }));
    await waitFor(async () => expect((await at('Method')).getByRole('button', { name: 'Change or export Method' })).toHaveFocus());
    const add = async () => (await at('Results')).getByRole('button', { name: 'Add' });
    await user.click(await add());
    await user.keyboard('{Escape}');
    expect(await add()).toHaveFocus();
  });

  it('finds what is not in the section yet, however much is', async () => {
    const all = Array.from({ length: 60 }, (_, n) => idea(`i${n}`, `Foam ${n}`));
    const { asked, user } = openApp([thesis(...all.slice(0, 55).map(linked))], all);
    await user.click((await at('Method')).getByRole('button', { name: 'Add' }));
    await user.type(await screen.findByRole('textbox', { name: 'Find something to add' }), 'foam');
    await waitFor(() => expect(asked.some((url) => url.includes('q=foam') && Number(new URLSearchParams(url.split('?')[1]).get('limit')) > 55)).toBe(true));
  });

  it('says so when an outline does not load, and tries again', async () => {
    const { server, user } = openApp([thesis()], [], '/notebook');
    server.on['GET /api/outlines/o1'] = refused();
    await user.click(await book().findByRole('button', { name: 'Outlines' }));
    await user.click(await book().findByRole('button', { name: /^Thesis/ }));
    expect(await book().findByText(/could not be loaded: Not now\./)).toBeInTheDocument();
    delete server.on['GET /api/outlines/o1'];
    await user.click(book().getByRole('button', { name: 'Try again' }));
    expect(await at('Method')).toBeTruthy();
  });

  it('offers the section used last first', async () => {
    const x = idea('x', 'Foam');
    const { server, user } = openApp([thesis()], [x], '/notebook');
    server.usedAt = { a: '2026-12-01T10:00:00+00:00', c: '2026-12-02T10:00:00+00:00' };
    await user.click(await book().findByRole('button', { name: 'Use in…' }));
    await waitFor(() => expect(book().getAllByRole('button', { name: /^Section / }).map((button) => button.textContent)).toEqual(['SectionResults', 'SectionMethod']));
  });
});
