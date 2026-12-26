import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { LibraryView } from './LibraryView';

// The server answers each upload only when the test releases it, so the in-progress state is visible.
function renderLibrary(reply: (name: string) => Response) {
  const pending: (() => void)[] = [];
  const sent: string[] = [];
  let sourceGets = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if (url === '/api/sources/ingest') {
        const name = ((init?.body as FormData).get('file') as File).name;
        sent.push(name);
        return new Promise<Response>((resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
          pending.push(() => resolve(reply(name)));
        });
      }
      if (url === '/api/sources') sourceGets += 1;
      return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const { container } = render(
    <QueryClientProvider client={client}>
      <LibraryView onOpenPaper={vi.fn()} onSourceRemoved={() => undefined} />
    </QueryClientProvider>,
  );
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  const choose = (...names: string[]) =>
    fireEvent.change(input, { target: { files: names.map((n) => new File(['%PDF'], n, { type: 'application/pdf' })) } });
  const release = async () => {
    await vi.waitFor(() => expect(pending.length).toBeGreaterThan(0));
    pending.shift()?.();
  };
  return { sent, choose, release, sourceLoads: () => sourceGets };
}

const ok = () => new Response(JSON.stringify({ source_id: 's', ingest_status: 'created' }), { status: 200 });

describe('LibraryView adds files one at a time (step 33)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows which file is being added, sends the next only after it, and names a failure', async () => {
    const { sent, choose, release } = renderLibrary((name) =>
      name === 'scan.pdf'
        ? new Response(JSON.stringify({ detail: 'scan.pdf has no text layer' }), { status: 422 })
        : ok(),
    );
    choose('a.pdf', 'scan.pdf', 'c.pdf');

    expect(await screen.findByText('Adding 1 of 3: a.pdf')).toBeInTheDocument();
    expect(sent).toEqual(['a.pdf']);
    await release();
    expect(await screen.findByText('Adding 2 of 3: scan.pdf')).toBeInTheDocument();
    await release();
    await release();

    expect(await screen.findByText('Added 2 of 3 files.')).toBeInTheDocument();
    expect(screen.getByText('scan.pdf has no text layer')).toBeInTheDocument();
    expect(sent).toEqual(['a.pdf', 'scan.pdf', 'c.pdf']);
  });

  it('Stop lets the file in flight finish, sends no more, then lists it', async () => {
    const { sent, choose, release, sourceLoads } = renderLibrary(ok);
    choose('a.pdf', 'b.pdf', 'c.pdf');
    await release();
    await screen.findByText('Adding 2 of 3: b.pdf');

    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    expect(await screen.findByText('Finishing b.pdf, then stopping.')).toHaveFocus(); // Stop is gone
    const loadsBefore = sourceLoads();
    await release();

    expect(await screen.findByText('Stopped after adding 2 of 3 files.')).toBeInTheDocument();
    expect(sent).toEqual(['a.pdf', 'b.pdf']);
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
    await vi.waitFor(() => expect(sourceLoads()).toBeGreaterThan(loadsBefore)); // b.pdf shows up
  });

  it('announces progress to screen readers', async () => {
    const { choose } = renderLibrary(ok);
    choose('a.pdf');
    expect(await screen.findByRole('status')).toHaveTextContent('Adding 1 of 1: a.pdf');
  });
});
