import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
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
const sources = [source('src:pdf/a', 'Paper A'), source('src:pdf/b', 'Paper B')];

function renderApp(path: string) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = url === '/api/sources' ? sources : {};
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

  it('opens on the chat alone: no graph, no scores, no Settings', async () => {
    const { container } = renderApp('/');

    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toBeVisible();
    expect(container.querySelector('svg[role="img"]')).toBeNull();
    expect(screen.queryByText(/active sources|concepts/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('complementary', { name: /source|panel/i })).not.toBeInTheDocument();
    const links = within(screen.getByRole('navigation')).getAllByRole('link');
    expect(links.map((link) => link.getAttribute('aria-label'))).toEqual(['Chat', 'Library', 'Agent']);
  });

  it('sends an old Settings bookmark to the chat', async () => {
    renderApp('/settings');
    expect(screen.queryByText(/coming soon/i)).not.toBeInTheDocument();
    expect(await screen.findByRole('link', { name: 'Chat' })).toHaveClass('active');
  });

  it('opens a source beside the library, and closes it by hand or when it is removed', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    renderApp('/library');

    await user.click(await screen.findByRole('button', { name: 'Open Paper A' }));
    const panel = screen.getByRole('complementary', { name: 'Source' });
    expect(within(panel).getByTitle('PDF viewer')).toHaveAttribute('src', expect.stringContaining('/src:pdf/a/pdf'));

    await user.click(within(panel).getByRole('button', { name: 'Close source' }));
    expect(screen.queryByRole('complementary', { name: 'Source' })).not.toBeInTheDocument();

    const removeRow = async (title: string) => {
      await user.pointer({ keys: '[MouseRight]', target: screen.getByRole('button', { name: `Open ${title}` }) });
      await user.click(screen.getByRole('menuitem', { name: 'Remove from library' }));
    };
    await user.click(screen.getByRole('button', { name: 'Open Paper A' }));
    await removeRow('Paper B');
    await vi.waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    expect(screen.getByTitle('PDF viewer')).toBeInTheDocument(); // another paper was removed
    const removed = vi.fn();
    window.addEventListener('rca-source-removed', removed, { once: true }); // the chat listens
    await removeRow('Paper A');
    expect(removed).toHaveBeenCalledWith(expect.objectContaining({ detail: 'src:pdf/a' }));
    await vi.waitFor(() => expect(screen.queryByTitle('PDF viewer')).not.toBeInTheDocument());
  });
});
