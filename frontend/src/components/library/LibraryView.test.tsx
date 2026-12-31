import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ApiSourceSummary } from '../../api/client';
import { LibraryView } from './LibraryView';

const source = (id: string, title: string, kind: string, extra: Partial<ApiSourceSummary> = {}): ApiSourceSummary => ({
  id,
  title,
  kind,
  chunk_count: 3,
  latest_path: null,
  content_sha256: null,
  latest_revision_created_at: '2026-05-04T10:00:00+00:00',
  added_at: '2026-03-14T10:00:00+00:00',
  ...extra,
});
const LIBRARY = [
  source('src:pdf/bags', 'Bag_All_You_Need', 'paper', { page_count: 8 }),
  source('src:pdf/crates', 'Crates for Fresh Produce', 'paper', { page_count: 17, file_missing: true }),
  source('src:note/meeting', 'Lab meeting on bags', 'note'),
  source('src:experiment/a', 'Run A', 'experiment'),
];

/** The library page on a server that holds `sources`; `answer` replies to anything but the list. */
function show(sources: ApiSourceSummary[], answer: (url: string, init?: RequestInit) => Response | Promise<Response> = () => json({})) {
  let held = sources;
  const calls: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? 'GET'} ${url}`);
      if (url === '/api/sources') {
        return json(held);
      }
      const reply = await answer(url, init);
      if (init?.method === 'DELETE' && reply.ok) {
        held = held.filter(({ id }) => !url.endsWith(id));
      }
      return reply;
    }),
  );
  const onSourceRemoved = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <LibraryView onOpenPaper={vi.fn()} onSourceRemoved={onSourceRemoved} />
    </QueryClientProvider>,
  );
  return { calls, onSourceRemoved, user: userEvent.setup() };
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const titles = () => screen.getAllByRole('row').slice(1).map((row) => within(row).getAllByRole('button')[0].textContent);

describe('The Library page (step 61d)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('lists papers, notes and experiments apart, by title', async () => {
    const { user } = show(LIBRARY);
    expect(await screen.findByRole('button', { name: 'Papers 2' })).toHaveAttribute('aria-pressed', 'true');
    expect(titles()).toEqual(['Bag All You Need', 'Crates for Fresh Produce']);
    expect(within(screen.getAllByRole('row')[1]).getByRole('cell', { name: '8' })).toBeInTheDocument();
    expect(screen.queryByText(/chunk|src:/)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Notes 1' }));
    expect(titles()).toEqual(['Lab meeting on bags']);
    expect(screen.queryByRole('columnheader', { name: 'Pages' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Experiments 1' }));
    expect(titles()).toEqual(['Run A']);
  });

  it('finds a title in every kind, and the counts say where', async () => {
    const { user } = show(LIBRARY);
    await user.type(await screen.findByRole('searchbox', { name: 'Find' }), 'BAG');
    expect(titles()).toEqual(['Bag All You Need']);
    expect(screen.getByRole('button', { name: 'Notes 1' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Experiments 0' }));
    expect(screen.getByText('No experiment matches “BAG”.')).toBeInTheDocument();
  });

  it('says what goes in an empty library', async () => {
    const { user } = show([]);
    expect(await screen.findByText(/No papers yet\. Add PDFs from this computer/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Notes 0' }));
    expect(screen.getByText(/No notes yet\. Write one here, or add Markdown or text files/)).toBeInTheDocument();
  });

  it('explains a missing PDF and offers to add it again', async () => {
    const { user } = show(LIBRARY);
    expect(await screen.findByText(/The PDF is not where RCA read it/)).toBeInTheDocument();
    const choose = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => undefined);
    await user.click(screen.getByRole('button', { name: 'Add the PDF of “Crates for Fresh Produce” again' }));
    expect(choose).toHaveBeenCalledOnce();
  });

  it('removes a source after asking, says so, and keeps the keyboard on the page', async () => {
    const { calls, onSourceRemoved, user } = show(LIBRARY);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    const remove = await screen.findByRole('button', { name: 'Remove “Bag All You Need”' });
    await user.click(remove);
    expect(String(confirm.mock.calls[0][0])).toMatch(/Remove “Bag All You Need” from your library\?.*your own file stays/s);
    expect(calls.some((call) => call.startsWith('DELETE'))).toBe(false);

    await user.click(remove);
    const said = await screen.findByText('Removed “Bag All You Need”.');
    expect(said).toHaveAttribute('role', 'status');
    expect(said).toHaveFocus();
    expect(onSourceRemoved).toHaveBeenCalledWith('src:pdf/bags');
    await waitFor(() => expect(titles()).toEqual(['Crates for Fresh Produce']));
  });

  it('says why a source could not be removed, and keeps it', async () => {
    const { onSourceRemoved, user } = show(LIBRARY, () => json({ detail: 'The index is busy.' }, 500));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await user.click(await screen.findByRole('button', { name: 'Remove “Bag All You Need”' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not remove “Bag All You Need”: The index is busy.',
    );
    expect(onSourceRemoved).not.toHaveBeenCalled();
    expect(titles()).toHaveLength(2);
  });

  it('adds files dropped on the page, and names the ones it cannot', async () => {
    const { calls } = show(LIBRARY, () => json({ source_id: 'src:note/x', ingest_status: 'updated' }));
    await screen.findByText('Bag All You Need');
    const files = [new File(['x'], 'log.md'), new File(['x'], 'slides.pptx')];
    const dropped = fireEvent.drop(screen.getByRole('region', { name: 'Library' }), {
      dataTransfer: { types: ['Files'], files },
    });
    expect(dropped).toBe(false); // the browser must not open the file itself
    expect(await screen.findByText('Added 1 of 2 files. 1 replaced an earlier version.')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('slides.pptx: not a PDF, a note');
    expect(calls.filter((call) => call === 'POST /api/sources/ingest')).toHaveLength(1);
    expect(screen.getByRole('button', { name: /^Notes/ })).toHaveAttribute('aria-pressed', 'true');
  });

  it('adds files dropped on the paper that is open beside the list', async () => {
    const { user } = show(LIBRARY, (url) =>
      url.startsWith('/api/source-text/') ? json({ text: 'We met.' }) : json({ source_id: 'x', ingest_status: 'created' }),
    );
    await user.click(await screen.findByRole('button', { name: 'Notes 1' }));
    await user.click(screen.getByRole('button', { name: 'Lab meeting on bags' }));
    const files = [new File(['x'], 'log.md')];
    fireEvent.drop(screen.getByRole('complementary', { name: 'Source' }), { dataTransfer: { types: ['Files'], files } });
    expect(await screen.findByText('Added 1 of 1 file.')).toBeInTheDocument();
  });

  it('counts a PDF that a paper had lost as added, not as one it already had', async () => {
    show(LIBRARY, () => json({ source_id: 'src:pdf/crates', ingest_status: 'unchanged' }));
    await screen.findByText('Bag All You Need');
    fireEvent.drop(screen.getByRole('region', { name: 'Library' }), {
      dataTransfer: { types: ['Files'], files: [new File(['x'], 'crates.pdf')] },
    });
    expect(await screen.findByText('Added 1 of 1 file. 1 gave a paper its PDF back.')).toBeInTheDocument();
  });

  it('drops the filter when files are added, so they can be seen', async () => {
    const { user } = show(LIBRARY, () => json({ source_id: 'x', ingest_status: 'created' }));
    await user.type(await screen.findByRole('searchbox', { name: 'Find' }), 'bag');
    fireEvent.drop(screen.getByRole('region', { name: 'Library' }), {
      dataTransfer: { types: ['Files'], files: [new File(['x'], 'log.md')] },
    });
    expect(await screen.findByText('Added 1 of 1 file.')).toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: 'Find' })).toHaveValue('');
  });

  it('removes two sources one after the other, and says it is at work', async () => {
    const answers: (() => void)[] = [];
    const { calls, onSourceRemoved, user } = show(LIBRARY, () => new Promise((done) => answers.push(() => done(json({})))));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await user.click(await screen.findByRole('button', { name: 'Remove “Bag All You Need”' }));
    expect(screen.getByRole('status')).toHaveTextContent('Removing “Bag All You Need”…');
    await user.click(screen.getByRole('button', { name: 'Remove “Crates for Fresh Produce”' }));
    expect(calls.filter((call) => call.startsWith('DELETE'))).toHaveLength(2);
    answers.forEach((answer) => answer());
    await waitFor(() => expect(onSourceRemoved).toHaveBeenCalledTimes(2));
  });

  it('takes a source that is already gone off the list', async () => {
    const { onSourceRemoved, user } = show(LIBRARY, () => json({ detail: 'Source not found' }, 404));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    await user.click(await screen.findByRole('button', { name: 'Remove “Bag All You Need”' }));
    expect(await screen.findByText('Removed “Bag All You Need”.')).toBeInTheDocument();
    expect(onSourceRemoved).toHaveBeenCalledWith('src:pdf/bags');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says a fetch failed after its form was closed', async () => {
    let answer = () => {};
    const { user } = show(LIBRARY, () => new Promise((done) => (answer = () => done(json({ detail: 'Not on arXiv.' }, 404)))));
    await user.click(await screen.findByRole('button', { name: 'Add by arXiv ID or DOI' }));
    await user.type(screen.getByLabelText('arXiv ID or DOI'), '9999.99999{Enter}{Escape}');
    answer();
    expect(await screen.findByRole('alert')).toHaveTextContent('9999.99999: Not on arXiv.');
  });

  it('leaves the page alone when a fetch ends while someone types in Find', async () => {
    let answer = () => {};
    const result = { source_id: 'x', title: 'New', ingest_status: 'created', origin: { kind: 'arxiv', identifier: '1' } };
    const { user } = show(LIBRARY, () => new Promise((done) => (answer = () => done(json(result)))));
    await user.click(await screen.findByRole('button', { name: 'Notes 1' }));
    await user.click(screen.getByRole('button', { name: 'Add by arXiv ID or DOI' }));
    await user.type(screen.getByLabelText('arXiv ID or DOI'), '2501.10868{Enter}');
    const find = screen.getByRole('searchbox', { name: 'Find' });
    await user.type(find, 'lab');
    answer();
    expect(await screen.findByText('Added “New” (arXiv 1).')).toBeInTheDocument();
    expect(find).toHaveFocus();
    expect(find).toHaveValue('lab');
    expect(screen.getByRole('button', { name: 'Notes 1' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('shows a source without a title, and a folder of code as text', async () => {
    const odd = source('src:git/tool', null as unknown as string, 'git');
    const { calls, user } = show([odd], () => json({ text: 'def grip(): ...' }));
    await user.click(await screen.findByRole('button', { name: 'Notes 1' }));
    await user.click(screen.getByRole('button', { name: 'src:git/tool' }));
    expect(await screen.findByText('def grip(): ...')).toBeInTheDocument();
    expect(calls.some((call) => call.includes('/pdf'))).toBe(false);
  });

  it('offers another try when the library cannot be loaded', async () => {
    let up = false;
    vi.stubGlobal('fetch', vi.fn(async () => (up ? json(LIBRARY) : json({}, 500))));
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <LibraryView onOpenPaper={vi.fn()} onSourceRemoved={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Your library could not be loaded.');
    up = true;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Bag All You Need')).toBeInTheDocument();
  });

  it('shows the papers with one reading status, and drops that choice when files are added', async () => {
    const papers = [
      source('src:pdf/bags', 'Bags', 'paper', { reading_status: 'to_read' }),
      source('src:pdf/crates', 'Crates', 'paper', { reading_status: 'read' }),
      source('src:pdf/old', 'From an older server', 'paper'),
    ];
    const { user } = show(papers, () => json({ source_id: 'src:pdf/x', ingest_status: 'created' }));
    const status = await screen.findByRole('combobox', { name: 'Reading status' });
    expect(within(await screen.findByRole('row', { name: /^Bags/ })).getByRole('cell', { name: 'To read' })).toBeInTheDocument();
    await user.selectOptions(status, 'Read');
    expect(titles()).toEqual(['Crates']);
    await user.selectOptions(status, 'Reading');
    expect(screen.getByText('No paper has the reading status “Reading”.')).toBeInTheDocument();
    fireEvent.drop(screen.getByRole('region', { name: 'Library' }), {
      dataTransfer: { types: ['Files'], files: [new File(['x'], 'x.pdf')] },
    });
    await waitFor(() => expect(titles()).toHaveLength(3));
  });

  it('says that the notes about a paper go with it, only when there are some', async () => {
    const { user } = show([source('src:pdf/a', 'With', 'paper', { has_notes: true }), source('src:pdf/b', 'Without', 'paper')]);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await user.click(await screen.findByRole('button', { name: 'Remove “With”' }));
    await user.click(screen.getByRole('button', { name: 'Remove “Without”' }));
    expect(confirm.mock.calls.map(([text]) => String(text).includes('Your notes about it are deleted too.'))).toEqual([true, false]);
  });

  it('says how many highlights go with a paper', async () => {
    const { user } = show([
      source('src:pdf/a', 'Many', 'paper', { highlight_count: 3 }),
      source('src:pdf/b', 'One', 'paper', { highlight_count: 1 }),
      source('src:pdf/c', 'None', 'paper', { highlight_count: 0 }),
    ]);
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    for (const title of ['Many', 'One', 'None']) {
      await user.click(await screen.findByRole('button', { name: `Remove “${title}”` }));
    }
    const told = confirm.mock.calls.map(([text]) => /Your (.*) in it, .* will be gone\./.exec(String(text))?.[1]);
    expect(told).toEqual(['3 highlights', 'highlight', undefined]);
  });

  it('opens and closes the form for an identifier by keyboard', async () => {
    const { user } = show(LIBRARY);
    const toggle = await screen.findByRole('button', { name: 'Add by arXiv ID or DOI' });
    await user.click(toggle);
    expect(screen.getByLabelText('arXiv ID or DOI')).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByLabelText('arXiv ID or DOI')).not.toBeInTheDocument();
    expect(toggle).toHaveFocus();
  });
});
