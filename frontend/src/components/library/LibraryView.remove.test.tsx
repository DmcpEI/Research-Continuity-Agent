import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { LibraryView } from './LibraryView';

const note = {
  id: 'src:note/idea',
  title: 'Idea',
  kind: 'note',
  chunk_count: 1,
  latest_path: '/home/user/notes/idea.md',
  content_sha256: null,
  latest_revision_created_at: null,
};

describe('Removing a source from the Library (step 26)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('says it removes the source from the library and keeps a file added from disk', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        new Response(JSON.stringify(url === '/api/sources' ? [note] : []), { status: 200 }),
      ),
    );
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <LibraryView onSourceRemoved={() => undefined} />
      </QueryClientProvider>,
    );

    fireEvent.contextMenu((await screen.findByText('Idea')).closest('tr') as HTMLElement);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Remove from library' }));

    const asked = String(confirm.mock.calls[0]?.[0]);
    expect(asked).toContain('Remove Idea from your library?');
    expect(asked).toContain('Files you added from disk stay where they are');
    expect(asked).not.toContain('cannot be undone');
  });
});
