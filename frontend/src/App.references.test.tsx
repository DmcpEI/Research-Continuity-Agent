import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiReference } from './api/client';
import App from './App';
import * as files from './download';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const paper = (name: string, reference: ApiReference | null = null) => ({ id: `src:pdf/${name}`, title: name, kind: 'paper', chunk_count: 3, latest_path: null, content_sha256: null, latest_revision_created_at: null, reference });
const FOUND: ApiReference = { type: 'misc', title: 'Bags', authors: ['Chen, Ann', 'Li, Bo'], year: '2022', venue: '', volume: '', number: '', pages: '', publisher: '', doi: '', arxiv: '2210.17217', url: '', key: 'chen2022bags' };

type Answer = (body: Record<string, unknown>) => Response | Promise<Response>;

function openApp(path: string, sources = [paper('Bags')], on: Record<string, Answer> = {}) {
  const sent: { method: string; url: string; body: Record<string, unknown> }[] = [];
  const server = { sources };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      if (url.startsWith('/api/references')) {
        sent.push({ method, url, body });
      }
      const special = on[`${method} ${url}`];
      if (special) {
        return special(body);
      }
      if (url === '/api/sources') {
        return json(server.sources);
      }
      if (url.startsWith('/api/references/src:')) {
        return json({ reference: null, identifier: 'arXiv:2210.17217' });
      }
      return url.startsWith('/api/paper-work/') ? json({ reading_status: '', notes: '', summary: null, is_being_summarised: false }) : json({});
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
  const user = userEvent.setup();
  const copied: string[] = [];
  vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text) => void copied.push(text));
  return { sent, server, user, copied, client };
}
const AT = `/library?paper=${encodeURIComponent('src:pdf/Bags')}`;
const section = async () => within(await screen.findByRole('region', { name: 'Reference' }));

describe('The reference of a paper (step 74a)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('is found by the number on the paper, and copied', async () => {
    const { sent, server, user, copied } = openApp(AT, [paper('Bags')], {
      'POST /api/references/lookup': () => {
        server.sources = [paper('Bags', FOUND)];
        return json({ found: FOUND, fits: true, is_kept: true });
      },
    });
    const own = await section();
    await waitFor(() => expect(own.getByRole('textbox', { name: 'arXiv ID or DOI' })).toHaveValue('arXiv:2210.17217'));
    await user.click(own.getByRole('button', { name: 'Look it up' }));
    expect(await own.findByText('Chen, A., & Li, B. (2022). Bags. arXiv:2210.17217. https://arxiv.org/abs/2210.17217')).toBeVisible();
    expect(sent.filter(({ method }) => method === 'POST').map(({ body }) => body)).toEqual([{ source_id: 'src:pdf/Bags', identifier: 'arXiv:2210.17217', may_keep: true }]);
    expect(within(screen.getByRole('region', { name: 'Paper' })).getByText('Chen and Li, 2022')).toBeVisible(); // under the title

    await user.click(own.getByRole('button', { name: 'Copy BibTeX' }));
    await user.click(own.getByRole('button', { name: 'Copy reference' }));
    expect(copied[0]).toContain('@misc{chen2022bags,\n  author = {Chen, Ann and Li, Bo},');
    expect(copied[1]).toMatch(/^Chen, A\., & Li, B\./);
    expect(own.getByRole('status')).toHaveTextContent('Reference copied.');
  });

  it('is not taken from another paper unless the user says so', async () => {
    const other = { ...FOUND, title: 'Boxes', key: '' };
    const { sent, user } = openApp(AT, [paper('Bags')], {
      'POST /api/references/lookup': () => json({ found: other, fits: false, is_kept: false }),
      'PATCH /api/references/src:pdf/Bags': ({ reference }) => json({ reference: { ...(reference as object), key: 'chen2022boxes' } }),
    });
    const own = await section();
    await waitFor(() => expect(own.getByRole('button', { name: 'Look it up' })).toBeEnabled());
    await user.click(own.getByRole('button', { name: 'Look it up' }));
    const warning = await own.findByText(/That number is of “Boxes”\. This paper is “Bags” here\./);
    expect(warning).toHaveFocus(); // so it is read out before Save is reached
    expect(sent.some(({ method }) => method === 'PATCH')).toBe(false);
    await user.click(own.getByRole('button', { name: 'Save' }));
    expect(await own.findByText(/\(2022\)\. Boxes\./)).toBeVisible();
    expect(sent.find(({ method }) => method === 'PATCH')?.body).toEqual({ reference: other, before: null });
  });

  it('can be written by hand, with what is pasted made plain', async () => {
    const { sent, user } = openApp(AT, [paper('Bags')], {
      'PATCH /api/references/src:pdf/Bags': ({ reference }) => json({ reference }),
    });
    const own = await section();
    await user.click(own.getByRole('button', { name: 'Write it myself' }));
    await user.type(own.getByRole('textbox', { name: /^Authors/ }), 'Chen, Ann{enter}{enter} Li, Bo ');
    await user.type(own.getByRole('textbox', { name: 'DOI' }), 'https://doi.org/10.1109/x.1');
    await user.type(own.getByRole('textbox', { name: 'arXiv ID' }), 'https://arxiv.org/pdf/2210.17217v2');
    await user.type(own.getByRole('textbox', { name: 'Year' }), '2022');
    await user.selectOptions(own.getByRole('combobox', { name: 'Kind' }), 'Journal article');
    await user.click(own.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(sent.find(({ method }) => method === 'PATCH')).toBeDefined());
    expect(sent.find(({ method }) => method === 'PATCH')?.body).toEqual({
      reference: { ...FOUND, type: 'article', authors: ['Chen, Ann', 'Li, Bo'], doi: '10.1109/x.1', key: '' },
      before: null,
    });
  });

  it('keeps what was typed when it is not saved, and says why', async () => {
    const { sent, user } = openApp(AT, [paper('Bags', FOUND)], {
      'PATCH /api/references/src:pdf/Bags': () => json({ detail: '“k” is the key of “Arms”.' }, 422),
    });
    const own = await section();
    await user.click(await own.findByRole('button', { name: 'Change' }));
    const key = own.getByRole('textbox', { name: 'Citation key' });
    await user.clear(key);
    await user.type(key, 'k');
    await user.click(own.getByRole('button', { name: 'Save' }));
    expect(await own.findByRole('alert')).toHaveTextContent('Not saved: “k” is the key of “Arms”.');
    expect(own.getByRole('textbox', { name: 'Citation key' })).toHaveValue('k');
    expect(sent.find(({ method }) => method === 'PATCH')?.body.before).toEqual(FOUND);
    await user.click(own.getByRole('button', { name: 'Cancel' }));
    expect(own.getByRole('heading', { name: 'Reference' })).toHaveFocus();
  });
});

describe('A look-up that ends while the user does something else (step 74a)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
  /** The page of a paper with a look-up under way; `end` lets its answer come. */
  const lookingUp = async (reference: ApiReference | null = null) => {
    let answer = (_: Response) => {};
    const app = openApp(AT, [paper('Bags', reference)], {
      'POST /api/references/lookup': () => new Promise<Response>((resolve) => (answer = resolve)),
      'PATCH /api/references/src:pdf/Bags': ({ reference: next }) => json({ reference: next }),
    });
    const own = await section();
    if (reference) {
      await app.user.click(await own.findByRole('button', { name: 'Change' }));
    }
    await waitFor(() => expect(own.getByRole('button', { name: 'Look it up' })).toBeEnabled());
    await app.user.click(own.getByRole('button', { name: 'Look it up' }));
    const end = (body: unknown) => act(async () => answer(json(body)));
    return { ...app, own, end };
  };
  const OTHER = { found: { ...FOUND, title: 'Boxes', authors: ['Berg, Eve'], key: '' }, fits: false, is_kept: false };

  it('leaves the focus where the user is by now', async () => {
    const { own, end, user } = await lookingUp();
    const notes = await screen.findByRole('textbox', { name: 'My notes' });
    await user.click(notes);
    await user.keyboard('abc');
    await end(OTHER);
    await user.keyboard('def');
    expect(notes).toHaveValue('abcdef');
    expect(own.getByRole('textbox', { name: 'Title' })).toHaveValue('Boxes');
  });

  it('closes no form that was opened since', async () => {
    const { own, end, user } = await lookingUp();
    await user.click(own.getByRole('button', { name: 'Write it myself' }));
    await user.type(own.getByRole('textbox', { name: /^Authors/ }), 'Mine, A.');
    await end({ found: FOUND, fits: true, is_kept: true });
    expect(own.getByRole('textbox', { name: /^Authors/ })).toHaveValue('Mine, A.');
  });

  it('puts nothing over what was written, but offers it', async () => {
    const { own, end, user, sent } = await lookingUp(FOUND);
    expect(sent.find(({ method }) => method === 'POST')?.body.may_keep).toBe(false);
    const authors = own.getByRole('textbox', { name: /^Authors/ });
    await user.type(authors, '{enter}Mine, A.');
    await end(OTHER);
    expect(authors).toHaveValue('Chen, Ann\nLi, Bo\nMine, A.');
    expect(authors).toHaveFocus();
    expect(own.getByText(/That number is of “Boxes”.* Found: Berg, E\./)).toBeVisible();
    await user.click(own.getByRole('button', { name: 'Use it instead of what I wrote' }));
    expect(authors).toHaveValue('Berg, Eve');
    expect(own.getByRole('textbox', { name: 'Citation key' })).toHaveValue('chen2022bags');
  });

  it('says so when what was found differs only in its year', async () => {
    const { own, end, user } = await lookingUp(FOUND);
    await user.type(own.getByRole('textbox', { name: 'Citation key' }), 'x');
    await user.click(own.getByRole('textbox', { name: 'Volume' }));
    await end({ found: { ...FOUND, year: '2023', venue: 'ICRA' }, fits: true, is_kept: false });
    expect(own.getByRole('textbox', { name: 'Volume' })).toHaveFocus();
    expect(own.queryByText(/This is what was found/)).toBeNull();
    await user.click(own.getByRole('button', { name: 'Use it instead of what I wrote' }));
    expect(own.getByRole('textbox', { name: 'Year' })).toHaveValue('2023');
    expect(own.getByText(/This is what was found/)).toBeVisible();
    expect(own.getByRole('textbox', { name: 'Citation key' })).toHaveValue('chen2022bagsx');
  });

  it('opens no form again after Cancel', async () => {
    const { own, end, user } = await lookingUp(FOUND);
    await user.click(own.getByRole('button', { name: 'Cancel' }));
    await end(OTHER);
    expect(own.queryByRole('textbox', { name: 'Title' })).toBeNull();
  });
});

describe('Writing and saving at the same time (step 74a)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
  const saving = async (reference: ApiReference | null = FOUND) => {
    let end = () => {};
    const app = openApp(AT, [paper('Bags', reference)], {
      'PATCH /api/references/src:pdf/Bags': ({ reference: next }) => new Promise<Response>((resolve) => (end = () => resolve(json({ reference: next })))),
    });
    const own = await section();
    await app.user.click(await own.findByRole('button', { name: reference ? 'Change' : 'Write it myself' }));
    return { ...app, own, end: () => act(async () => end()), saved: () => app.sent.filter(({ method }) => method === 'PATCH').map(({ body }) => body) };
  };

  it.each([
    ['arXiv ID', '1412.6980v10', { arxiv: '1412.6980' }],
    ['arXiv ID', 'https://www.arxiv.org/abs/2210.17217v12', { arxiv: '2210.17217' }],
    ['DOI', 'doi.org/10.1234/a.b', { doi: '10.1234/a.b' }],
    ['DOI', 'https://www.doi.org/10.1234/a.b', { doi: '10.1234/a.b' }],
  ])('takes a %s that is typed letter by letter: %s', async (label, text, kept) => {
    const { own, user, saved } = await saving({ ...FOUND, arxiv: '', doi: '' });
    await user.type(own.getByRole('textbox', { name: label }), ` ${text} {Enter}`); // before it was left
    expect(saved()[0].reference).toMatchObject(kept);
  });

  it('takes nothing from where the user went on writing', async () => {
    const { own, user, end } = await saving();
    await user.click(own.getByRole('button', { name: 'Save' }));
    const notes = await screen.findByRole('textbox', { name: 'My notes' });
    await user.click(notes);
    await user.keyboard('abc');
    await end();
    await user.keyboard('def');
    expect(notes).toHaveValue('abcdef');
  });

  it('keeps what was written while it saved', async () => {
    const { own, user, end, saved } = await saving();
    await user.click(own.getByRole('button', { name: 'Save' }));
    await user.type(own.getByRole('textbox', { name: 'Volume' }), '38');
    await end();
    expect(own.getByRole('textbox', { name: 'Volume' })).toHaveValue('38');
    expect(own.getByText('Saved, but not what you wrote since.')).toBeVisible();
    await user.click(own.getByRole('button', { name: 'Save' }));
    expect(saved()[1]).toMatchObject({ reference: { volume: '38' }, before: saved()[0].reference });
    await end();
    expect(own.queryByRole('textbox', { name: 'Volume' })).toBeNull();
  });

  it('keeps nothing when nothing was written', async () => {
    const { own, user, saved, end } = await saving(null);
    await user.click(own.getByRole('button', { name: 'Save' }));
    expect(saved()[0].reference).toMatchObject({ title: '', year: '' });
    await end();
  });
});

describe('Details that were kept elsewhere (step 74a)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('are shown before they can be replaced', async () => {
    const { server, sent, user } = openApp(AT, [paper('Bags')], {
      'PATCH /api/references/src:pdf/Bags': ({ reference, before }) =>
        before ? json({ reference }) : json({ detail: 'Other details were kept for this paper in the meantime.' }, 409),
    });
    const own = await section();
    await user.click(own.getByRole('button', { name: 'Write it myself' }));
    await user.type(own.getByRole('textbox', { name: 'Year' }), '2020');
    server.sources = [paper('Bags', FOUND)];
    await user.click(own.getByRole('button', { name: 'Save' }));
    expect(await own.findByRole('alert')).toHaveTextContent('Meanwhile this was kept for the paper: Chen, A., & Li, B. (2022).');
    expect(own.getByRole('textbox', { name: 'Year' })).toHaveValue('2020');
    await user.click(own.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(own.queryByRole('textbox', { name: 'Year' })).toBeNull());
    expect(sent.filter(({ method }) => method === 'PATCH').map(({ body }) => body.before)).toEqual([null, FOUND]);
  });

  it('are removed when the user says so', async () => {
    const { sent, user } = openApp(AT, [paper('Bags', FOUND)], {
      'PATCH /api/references/src:pdf/Bags': () => json({ reference: null }),
    });
    const ask = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true);
    const own = await section();
    await user.click(await own.findByRole('button', { name: 'Change' }));
    await user.click(own.getByRole('button', { name: 'Remove these details' }));
    expect(sent.some(({ method }) => method === 'PATCH')).toBe(false);
    await user.click(own.getByRole('button', { name: 'Remove these details' }));
    expect(await own.findByRole('button', { name: 'Write it myself' })).toBeVisible();
    expect(ask).toHaveBeenLastCalledWith(expect.stringContaining('“chen2022bags”'));
  });

  it('says in words what the server does not take', async () => {
    const { user } = openApp(AT, [paper('Bags', FOUND)], {
      'PATCH /api/references/src:pdf/Bags': () =>
        json({ detail: [{ loc: ['body', 'reference', 'authors', 3], msg: 'String should have at most 300 characters' }] }, 422),
    });
    const own = await section();
    await user.click(await own.findByRole('button', { name: 'Change' }));
    await user.click(own.getByRole('button', { name: 'Save' }));
    expect(await own.findByRole('alert')).toHaveTextContent('Not saved: authors: String should have at most 300 characters');
  });

  it('are asked for again when another paper takes the place of a removed one', async () => {
    let number = 'arXiv:2210.17217';
    const { user, server, client } = openApp('/library', [paper('Bags')], {
      'GET /api/references/src:pdf/Bags': () => json({ reference: null, identifier: number }),
      'DELETE /api/sources/src:pdf/Bags': () => {
        server.sources = [];
        return json({});
      },
    });
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await user.click(await screen.findByRole('button', { name: 'Bags' }));
    await waitFor(async () => expect((await section()).getByRole('textbox', { name: 'arXiv ID or DOI' })).toHaveValue(number));
    await user.click(screen.getByRole('button', { name: 'Library' }));
    await user.click(screen.getByRole('button', { name: 'Remove “Bags”' }));
    await screen.findByText('Removed “Bags”.');
    number = '';
    server.sources = [paper('Bags')];
    await act(() => client.refetchQueries({ queryKey: ['sources'] }));
    await user.click(await screen.findByRole('button', { name: 'Bags' }));
    expect((await section()).getByRole('textbox', { name: 'arXiv ID or DOI' })).toHaveValue('');
  });
});

describe('The references of the library (step 74a)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
  const four = () => [paper('Arms', FOUND), paper('Bags'), paper('Crates'), paper('Doors')];

  it('looks up what is missing one after the other, and says what it could not find', async () => {
    const { sent, server, user } = openApp('/library', four(), {
      'GET /api/references/src:pdf/Crates': () => json({ reference: null, identifier: '' }),
      'POST /api/references/lookup': ({ source_id: id }) => {
        if (id === 'src:pdf/Doors') {
          return json({ found: { ...FOUND, title: 'Windows' }, fits: false, is_kept: false });
        }
        const reference = { ...FOUND, authors: ['Berg, Eve'], key: 'berg2022bags' };
        server.sources = server.sources.map((one) => (one.id === id ? { ...one, reference } : one));
        return json({ found: reference, fits: true, is_kept: true });
      },
    });
    expect(await screen.findByText('1 of 4 papers have details to cite them by.')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Look up the other 3' }));
    expect(await screen.findByText('Found the details of 1 of 3 papers.')).toBeVisible();
    const [crates, doors] = within(screen.getByText('Found the details of 1 of 3 papers.').closest('.look-up-all') as HTMLElement).getAllByRole('listitem');
    expect(crates).toHaveTextContent('Crates no arXiv ID or DOI on its first page.');
    expect(doors).toHaveTextContent('Doors arXiv:2210.17217 is of “Windows”. Open the paper to decide.');
    expect(await screen.findByText('2 of 4 papers have details to cite them by.')).toBeVisible();
    expect(sent.filter(({ method }) => method === 'POST')).toHaveLength(2);

    await user.type(screen.getByRole('searchbox', { name: 'Find' }), 'berg');
    expect(screen.getByRole('button', { name: 'Bags' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Arms' })).toBeNull();
    await user.clear(screen.getByRole('searchbox', { name: 'Find' }));
    await user.click(within(crates.isConnected ? crates : screen.getAllByRole('listitem').find((item) => item.textContent?.startsWith('Crates')) as HTMLElement).getByRole('button', { name: 'Crates' }));
    expect(await screen.findByRole('region', { name: 'Reference' })).toBeVisible();
  });

  it('stops after the one it is at', async () => {
    let answer = (_: Response) => {};
    const { sent, user } = openApp('/library', four(), {
      'POST /api/references/lookup': () => new Promise<Response>((resolve) => (answer = resolve)),
    });
    await user.click(await screen.findByRole('button', { name: 'Look up the other 3' }));
    await waitFor(() => expect(sent.filter(({ method }) => method === 'POST')).toHaveLength(1));
    await user.click(screen.getByRole('button', { name: 'Stop' }));
    await act(async () => answer(json({ found: FOUND, fits: true, is_kept: true })));
    expect(await screen.findByText('Stopped. Found the details of 1 of 3 papers.')).toBeVisible();
    expect(sent.filter(({ method }) => method === 'POST')).toHaveLength(1);
  });

  it('goes on, with its Stop, while nothing or something else is listed', async () => {
    const { user } = openApp('/library', four(), { 'POST /api/references/lookup': () => new Promise<Response>(() => {}) });
    await user.click(await screen.findByRole('button', { name: 'Look up the other 3' }));
    const find = screen.getByRole('searchbox', { name: 'Find' });
    await user.type(find, 'zzz');
    expect(screen.getByRole('button', { name: 'Stop' })).toBeVisible();
    await user.clear(find);
    await user.click(screen.getByRole('button', { name: /^Notes/ }));
    expect(screen.getByRole('button', { name: 'Stop' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: /^Papers/ }));
    expect(screen.queryByRole('button', { name: /^Look up/ })).toBeNull();
  });

  it.each([
    [403, 'Downloads are turned off in Settings.', 1],
    [502, 'Could not reach arXiv.', 3],
  ])('asks no more when all would say the same (%i)', async (status, detail, times) => {
    const { sent, user } = openApp('/library', [...four(), paper('Eggs')], {
      'POST /api/references/lookup': () => json({ detail }, status),
    });
    await user.click(await screen.findByRole('button', { name: 'Look up the other 4' }));
    expect(await screen.findByText(`${detail} Found the details of 0 of 4 papers.`)).toBeVisible();
    expect(sent.filter(({ method }) => method === 'POST')).toHaveLength(times);
  });

  it('gives the listed ones as one file', async () => {
    const saved = vi.spyOn(files, 'download').mockImplementation(() => {});
    const { user } = openApp('/library', [paper('Bags', FOUND), paper('Arms', { ...FOUND, key: 'a' }), paper('Crates')]);
    await user.click(await screen.findByRole('button', { name: 'Export BibTeX' }));
    const [file, name] = saved.mock.calls[0];
    expect(name).toBe('rca-references.bib');
    const text = await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.readAsText(file);
    });
    expect(String(text).match(/@misc\{\w+/g)).toEqual(['@misc{a', '@misc{chen2022bags']);
  });
});
