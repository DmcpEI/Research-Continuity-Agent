import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import App from './App';
import { DEFAULT_LABELS } from './hooks/useLabels';
import { forgetNotes } from './components/paper/useNotes';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const LOG = 'src:note/log';

/** A server that keeps notes by the rules of the real one: what is saved must name what it replaces. */
function openApp(path = '/library', held: Record<string, string> = {}) {
  const server = { texts: new Map(Object.entries(held)), versions: [] as { id: number; of: string; text: string }[], isDown: false, wait: undefined as Promise<void> | undefined, saves: [] as string[], templates: [{ id: 'talk', name: 'Talk', used: 0, text: '# Talk {date}\n\nWith: \n\n## Said\n' }, { id: 'on', name: 'On a paper', used: 0, text: '# Notes on \n\nPaper: ' }] };
  const keep = (of: string, text: string) => server.versions.unshift({ id: server.versions.length + 1, of, text });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const id = decodeURIComponent(url.replace(/^\/api\/(?:note-text|note-versions|sources|note-version\/\d+)\//, ''));
      if (server.isDown && url.includes('note-text')) {
        throw new TypeError('Failed to fetch');
      }
      if (url === '/api/labels') {
        return json({ ...DEFAULT_LABELS, template: server.templates });
      }
      if (url === '/api/labels/template') {
        const { name, text } = JSON.parse(String(init?.body));
        await server.wait;
        if (server.templates.some((template) => template.name === name)) {
          return json({ detail: `There is one with the name “${name}” already.` }, 422);
        }
        server.templates.push({ id: name, name, used: 0, text });
        return json({ id: name });
      }
      if (url === '/api/sources') {
        return json([...server.texts].map(([own, text]) => ({ id: own, kind: 'note', title: /^# (.*)/.exec(text)?.[1] ?? 'log', can_be_edited: true, chunk_count: 1 })));
      }
      if (url.startsWith('/api/note-text/') && method === 'PUT') {
        const { text, before, keep: isKept } = JSON.parse(String(init?.body));
        const now = server.texts.get(id);
        if (now === undefined && before) {
          return json({ detail: 'This note is no longer in your library, or cannot be changed here.' }, 404);
        }
        if (now !== undefined && now !== before && now !== text) {
          return json({ detail: 'This note was changed in another window.' }, 409);
        }
        if (isKept && now) {
          keep(id, now);
        }
        server.texts.set(id, text);
        server.saves.push(text);
        return json({ id, title: /^# (.*)/.exec(text)?.[1] ?? 'log', text, is_markdown: true });
      }
      if (url.startsWith('/api/note-text/')) {
        const text = server.texts.get(id);
        return text === undefined ? json({ detail: 'gone' }, 404) : json({ id, title: 'log', text, is_markdown: true });
      }
      if (url.startsWith('/api/note-versions/')) {
        return json({ versions: server.versions.filter(({ of }) => of === id).map(({ id: own, text }) => ({ id: own, at: '2026-12-31T10:00:00+00:00', characters: text.length })) });
      }
      if (url.startsWith('/api/note-version/')) {
        return json({ text: server.versions.find(({ id: own }) => url.includes(`/note-version/${own}/`))?.text });
      }
      if (method === 'DELETE') {
        server.texts.delete(id);
        return json({});
      }
      if (url.startsWith('/api/notebook?')) {
        return json({ items: [], total: 0, kept: 0, papers: [], tags: [] });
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
  return { client, server, user: userEvent.setup(), ...view };
}
const body = () => screen.getByRole('textbox', { name: 'Text of the note' });
const title = () => screen.getByRole('textbox', { name: 'Title' });
const page = () => within(screen.getByRole('region', { name: 'Note' }));
const openLog = `/library?paper=${encodeURIComponent(LOG)}`;

describe('A note written in RCA (step 72d)', () => {
  let ids: string[] = [];
  afterEach(() => {
    [LOG, ...ids].forEach(forgetNotes); // what is not saved outlives the page
    ids = [];
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it('is started from the list, saved as it is typed, and listed', async () => {
    const { server, user } = openApp();
    await user.click(await screen.findByRole('button', { name: /^Notes/ }));
    await user.click(screen.getByRole('button', { name: 'New note' }));
    expect(title()).toHaveFocus();
    expect(server.texts.size).toBe(0); // nothing typed, nothing kept
    expect(page().queryByRole('button', { name: 'Ask about this note' })).not.toBeInTheDocument();
    await user.keyboard('Foam cups{Enter}The gripper slips.');
    expect(body()).toHaveValue('The gripper slips.');
    await screen.findByText('Saved', undefined, { timeout: 3000 });
    const [[id, text]] = [...server.texts];
    ids.push(id);
    expect(id).toMatch(/^src:note\/note-[\da-f]{32}$/);
    expect(text).toBe('# Foam cups\n\nThe gripper slips.');
    expect(page().getByRole('button', { name: 'Ask about this note' })).toBeInTheDocument();
    await user.click(page().getByRole('button', { name: 'Library' }));
    expect(await screen.findByRole('button', { name: 'Foam cups' })).toBeInTheDocument();
  });

  it('starts from a template, and is kept once something is typed', async () => {
    const { server, user } = openApp();
    await user.click(await screen.findByRole('button', { name: /^Notes/ }));
    await user.click(screen.getByRole('button', { name: 'New note' }));
    await user.click(await screen.findByRole('button', { name: 'On a paper' }));
    expect(title()).toHaveValue('Notes on ');
    expect(title()).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'On a paper' })); // again: empty
    expect([title(), body()].map((field) => (field as HTMLInputElement).value)).toEqual(['', '']);
    await user.click(screen.getByRole('button', { name: 'Talk' }));
    expect((title() as HTMLInputElement).value).toMatch(/^Talk \d{4}-\d\d-\d\d$/);
    expect(body()).toHaveFocus();
    // Typed and taken back is nothing typed.
    await user.keyboard('x{Backspace}');
    fireEvent.blur(body());
    await act(() => new Promise((resolve) => setTimeout(resolve, 900)));
    expect(server.saves).toEqual([]);
    expect(screen.getByRole('group', { name: 'Start from a template' })).toBeInTheDocument();

    body().focus();
    await user.keyboard('User A');
    expect(screen.queryByRole('group', { name: 'Start from a template' })).not.toBeInTheDocument();
    expect(body()).toHaveValue('With: User A\n\n## Said\n');
    fireEvent.blur(body());
    await waitFor(() => expect(server.texts.size).toBe(1));
    const [[id, text]] = [...server.texts];
    ids.push(id);
    expect(text).toMatch(/^# Talk [\d-]+\n\nWith: User A/);
  });

  it('is saved as a template under a name that is free', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Talk\n\nWith:' });
    await user.click(await screen.findByRole('button', { name: 'Save as a template' }));
    const name = screen.getByRole('textbox', { name: 'Name of the template' });
    expect(name).toHaveValue('Talk');
    await user.keyboard('{Enter}');
    expect(await screen.findByText('There is one with the name “Talk” already.')).toBeInTheDocument();
    await user.type(name, ' short{Enter}');
    expect(await screen.findByText(/Saved as “Talk short”/)).toBeInTheDocument();
    expect(server.templates[server.templates.length - 1].text).toBe('# Talk\n\nWith:');
    expect(server.saves).toEqual([]);
  });

  it('opens to be read, formatted, and is changed on "Write"', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\n## Week 7\n\nThe gripper *slips*.' });
    expect(await screen.findByRole('heading', { level: 1, name: 'Log' })).toHaveFocus();
    expect(screen.getByRole('heading', { level: 2, name: 'Week 7' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Write' }));
    expect(body()).toHaveFocus();
    fireEvent.change(body(), { target: { value: 'Shorter.' } });
    fireEvent.blur(body());
    await waitFor(() => expect(server.texts.get(LOG)).toBe('# Log\n\nShorter.'));
  });

  it('called after its file is not given a title by opening it', async () => {
    const { server, user } = openApp(openLog, { [LOG]: 'Only text.' });
    expect(await screen.findByRole('heading', { level: 1, name: 'log' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Write' }));
    expect(title()).toHaveValue('');
    expect(title()).toHaveAttribute('placeholder', 'log');
    fireEvent.change(body(), { target: { value: 'Only text. More.' } });
    fireEvent.blur(body());
    await waitFor(() => expect(server.texts.get(LOG)).toBe('Only text. More.'));
  });

  it('that another window changed is not replaced unseen, and "Save mine" keeps the other text', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\nOne.' });
    await user.click(await screen.findByRole('button', { name: 'Write' }));
    server.texts.set(LOG, '# Log\n\nOne. From elsewhere.');
    fireEvent.change(body(), { target: { value: 'One. From here.' } });
    fireEvent.blur(body());
    expect(await screen.findByText(/Not saved: This note was changed in another window/)).toBeInTheDocument();
    expect(server.texts.get(LOG)).toBe('# Log\n\nOne. From elsewhere.');
    await user.click(screen.getByRole('button', { name: 'Save mine' }));
    await waitFor(() => expect(server.texts.get(LOG)).toBe('# Log\n\nOne. From here.'));
    expect(server.versions.map(({ text }) => text)).toEqual(['# Log\n\nOne. From elsewhere.']);
    expect(body()).toHaveValue('One. From here.');
    // What is typed next replaces it as usual, without another version.
    fireEvent.change(body(), { target: { value: 'One. From here. More.' } });
    fireEvent.blur(body());
    await waitFor(() => expect(server.texts.get(LOG)).toBe('# Log\n\nOne. From here. More.'));
    expect(server.versions).toHaveLength(1);
  });

  it('goes back to an earlier version, and the one left stays in the list', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\nNow.' });
    server.versions.push({ id: 1, of: LOG, text: '# Log\n\nBefore.' });
    await user.click(await screen.findByRole('button', { name: /14 characters/ }));
    await user.click(await screen.findByRole('button', { name: 'Go back to this version' }));
    await waitFor(() => expect(server.texts.get(LOG)).toBe('# Log\n\nBefore.'));
    expect(server.versions.map(({ text }) => text)).toContain('# Log\n\nNow.');
    expect(await page().findByText('Before.')).toBeInTheDocument();
  });

  it('keeps what was typed when the server is gone, says so in the Library too, and saves it later', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\nOne.' });
    await user.click(await screen.findByRole('button', { name: 'Write' }));
    server.isDown = true;
    fireEvent.change(body(), { target: { value: 'One. Two.' } });
    fireEvent.blur(body());
    expect(await screen.findByText(/Not saved: RCA could not be reached/)).toBeInTheDocument();
    await user.click(page().getByRole('button', { name: 'Library' }));
    expect(await screen.findByText(/Your note “Log” is not saved: RCA could not be reached/)).toBeInTheDocument();
    server.isDown = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(server.texts.get(LOG)).toBe('# Log\n\nOne. Two.'));
  });

  it('removed in another window does not come back by itself, and what was typed is still there', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\nOne.' });
    await user.click(await screen.findByRole('button', { name: 'Write' }));
    server.texts.delete(LOG);
    fireEvent.change(body(), { target: { value: 'One. Two.' } });
    fireEvent.blur(body());
    expect(await screen.findByText(/Not saved: This note is no longer in your library/)).toBeInTheDocument();
    expect(server.texts.size).toBe(0);
    expect(body()).toHaveValue('One. Two.');
  });

  it('says before it is removed that there is no other copy', async () => {
    const own = `src:note/note-${'0a'.repeat(16)}`;
    const { user } = openApp('/library', { [own]: '# Mine\n\nText.', [LOG]: '# Log\n\nText.' });
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await user.click(await screen.findByRole('button', { name: /^Notes/ }));
    await user.click(await screen.findByRole('button', { name: 'Remove “Mine”' }));
    expect(confirm.mock.lastCall?.[0]).toMatch(/no other copy/);
    await user.click(screen.getByRole('button', { name: 'Remove “Log”' }));
    expect(confirm.mock.lastCall?.[0]).toMatch(/with what you changed in it here; your own file stays/);
  });

  it('opens with its text long after it was written', async () => {
    const { client, server, user } = openApp();
    await user.click(await screen.findByRole('button', { name: /^Notes/ }));
    await user.click(screen.getByRole('button', { name: 'New note' }));
    await user.keyboard('Foam cups{Enter}The gripper slips.');
    await screen.findByText('Saved', undefined, { timeout: 3000 });
    ids.push(...server.texts.keys());
    await user.click(page().getByRole('button', { name: 'Library' }));
    client.removeQueries({ queryKey: ['note-text'] }); // as five minutes after the page was left
    await user.click(await screen.findByRole('button', { name: 'Foam cups' }));
    expect(await screen.findByText('The gripper slips.')).toBeInTheDocument();
  });

  it('keeps a heading that is typed in the text where it is typed', async () => {
    const { server, user } = openApp();
    await user.click(await screen.findByRole('button', { name: /^Notes/ }));
    await user.click(screen.getByRole('button', { name: 'New note' }));
    await user.click(body());
    await user.keyboard('# Hello');
    expect([title(), body()].map((field) => (field as HTMLInputElement).value)).toEqual(['', '# Hello']);
    fireEvent.blur(body());
    await waitFor(() => expect([...server.texts.values()]).toEqual(['\n# Hello']));
    ids.push(...server.texts.keys());
  });

  it('that never reached the server is named by its title in the Library', async () => {
    const { server, user } = openApp();
    server.isDown = true;
    await user.click(await screen.findByRole('button', { name: /^Notes/ }));
    await user.click(screen.getByRole('button', { name: 'New note' }));
    await user.keyboard('Foam cups');
    await user.click(page().getByRole('button', { name: 'Library' }));
    expect(await screen.findByText(/Your note “Foam cups” is not saved/)).toBeInTheDocument();
    server.isDown = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(server.texts.size).toBe(1));
    ids.push(...server.texts.keys());
  });

  it('goes back to a version after another window saved, once that is on the page', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\nNow.' });
    server.versions.push({ id: 1, of: LOG, text: '# Log\n\nBefore.' });
    await user.click(await screen.findByRole('button', { name: /14 characters/ }));
    const back = await screen.findByRole('button', { name: 'Go back to this version' });
    server.texts.set(LOG, '# Log\n\nFrom elsewhere.');
    await user.click(back);
    expect(await screen.findByText(/Not changed: This note was changed in another window/)).toBeInTheDocument();
    expect(await screen.findByText('From elsewhere.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Go back to this version' }));
    await waitFor(() => expect(server.texts.get(LOG)).toBe('# Log\n\nBefore.'));
    expect(server.versions.map(({ text }) => text)).toContain('# Log\n\nFrom elsewhere.');
    await waitFor(() => expect(screen.getByRole('heading', { level: 1, name: 'Log' })).toHaveFocus());
  });

  it('gives the focus back when no template is saved after all', async () => {
    const { user } = openApp(openLog, { [LOG]: '# Log\n\nNow.' });
    await user.click(await screen.findByRole('button', { name: 'Save as a template' }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('button', { name: 'Save as a template' })).toHaveFocus();
  });

  it('goes on being written while a template is saved', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\nNow.' });
    await user.click(await screen.findByRole('button', { name: 'Write' }));
    let answer = () => {};
    server.wait = new Promise((resolve) => (answer = resolve));
    await user.click(screen.getByRole('button', { name: 'Save as a template' }));
    await user.keyboard('{Enter}');
    await user.click(body());
    answer();
    expect(await screen.findByText(/Saved as “Log”/)).toBeInTheDocument();
    expect(body()).toHaveFocus();
  });

  it('that is not there says so', async () => {
    openApp(openLog);
    expect(await screen.findByText('This note is not in your library.')).toBeInTheDocument();
  });

  it('saves again what was typed while a save was on its way', async () => {
    const { server, user } = openApp(openLog, { [LOG]: '# Log\n\n1' });
    await user.click(await screen.findByRole('button', { name: 'Write' }));
    fireEvent.change(body(), { target: { value: '12' } });
    fireEvent.blur(body());
    act(() => void fireEvent.change(body(), { target: { value: '123' } }));
    fireEvent.blur(body());
    await waitFor(() => expect(server.texts.get(LOG)).toBe('# Log\n\n123'));
    expect(server.saves).toEqual(['# Log\n\n12', '# Log\n\n123']);
  });
});
