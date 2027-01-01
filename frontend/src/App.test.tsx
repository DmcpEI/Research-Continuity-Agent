import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

const source = (id: string, title: string) => ({
  id,
  title,
  kind: 'paper',
  chunk_count: 3,
  latest_path: null,
  content_sha256: null,
  latest_revision_created_at: null,
});
const note = (id: string, title: string) => ({ ...source(id, title), kind: 'note' });
const sources = [
  source('src:pdf/a', 'Paper A'),
  source('src:pdf/b', 'Paper B'),
  note('src:note/a', 'Note A'),
  note('src:note/b', 'Note B'),
];

function renderApp(path: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = url === '/api/sources' ? sources : url.startsWith('/api/source-pages/')
          ? { pages: [], found: [] }
          : url.startsWith('/api/source-text/')
            ? { text: 'We met.' }
            : {};
      return new Response(JSON.stringify(init?.method === 'DELETE' ? {} : body), { status: 200 });
    }),
  );
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('App without the graph (step 56)', () => {
  // jsdom has no scrollIntoView; the thread calls it after every render.
  const original = Element.prototype.scrollIntoView;
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
  });

  afterEach(() => {
    Element.prototype.scrollIntoView = original;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it('opens on the chat alone: no graph, no scores', async () => {
    const { container } = renderApp('/');

    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toBeVisible();
    expect(container.querySelector('svg[role="img"]')).toBeNull();
    expect(screen.queryByText(/active sources|concepts/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('complementary', { name: /source|panel/i })).not.toBeInTheDocument();
    const links = within(screen.getByRole('navigation')).getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual(['Home', 'Ask', 'Library', 'Notebook', 'Tasks', 'Settings']);
  });

  it('sends an unknown address to the chat', async () => {
    renderApp('/graph');
    expect(await screen.findByRole('link', { name: 'Ask' })).toHaveAttribute('aria-current', 'page');
  });

  it('is not replaced by a file dropped outside the library', async () => {
    renderApp('/');
    const box = await screen.findByRole('textbox', { name: 'Ask a question' });
    // fireEvent gives false when something prevented the browser from opening the file.
    expect(fireEvent.dragOver(box, { dataTransfer: { types: ['Files'] } })).toBe(false);
    expect(fireEvent.drop(box, { dataTransfer: { types: ['Files'] } })).toBe(false);
    expect(fireEvent.drop(box, { dataTransfer: { types: ['text/plain'] } })).toBe(true); // text still can
  });

  it('gives the keyboard back to the page when the opened row is no longer listed', async () => {
    const user = userEvent.setup();
    renderApp('/library');
    await user.click(await screen.findByRole('button', { name: 'Notes 2' }));
    await user.click(screen.getByRole('button', { name: 'Note A' }));
    await user.click(screen.getByRole('button', { name: 'Papers 2' }));
    await user.click(screen.getByRole('button', { name: 'Close source' }));
    expect(screen.getByRole('main')).toHaveFocus();

    await user.click(screen.getByRole('button', { name: 'Notes 2' }));
    (document.activeElement as HTMLElement).blur();
    fireEvent.click(screen.getByRole('button', { name: 'Note A' })); // a click that gives no focus
    await user.click(screen.getByRole('button', { name: 'Close source' }));
    expect(screen.getByRole('main')).toHaveFocus();
  });

  it('opens a source beside the library, and closes it by hand or when it is removed', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderApp('/library');

    await user.click(await screen.findByRole('button', { name: 'Notes 2' }));
    await user.click(screen.getByRole('button', { name: 'Note A' }));
    const panel = screen.getByRole('complementary', { name: 'Source' });
    expect(within(panel).getByText('Note A')).toBeInTheDocument();

    await user.click(within(panel).getByRole('button', { name: 'Close source' }));
    expect(screen.queryByRole('complementary', { name: 'Source' })).not.toBeInTheDocument();

    const removeRow = (title: string) => user.click(screen.getByRole('button', { name: `Remove “${title}”` }));
    await user.click(screen.getByRole('button', { name: 'Note A' }));
    await removeRow('Note B');
    await screen.findByText('Removed “Note B”.');
    expect(screen.getByRole('complementary', { name: 'Source' })).toBeInTheDocument(); // another one was removed
    await removeRow('Note A');
    await vi.waitFor(() => expect(screen.queryByRole('complementary', { name: 'Source' })).not.toBeInTheDocument());
  });
});
