import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import App from '../../App';

const OLD = 'model-a:1b';
const NEW = 'qwen3.5:4b';

describe('Choosing a model while chat history cannot be saved', () => {
  const originalScroll = window.HTMLElement.prototype.scrollIntoView;
  const realSetItem = window.localStorage.setItem;

  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = originalScroll;
    window.localStorage.setItem = realSetItem;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it('keeps the model the user picked', async () => {
    // A failed save still announced the conversations as updated, so the status bar re-read the
    // stale stored copy and switched the server back to that conversation's old model.
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    let current = OLD;
    const selects: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === '/api/models/select') {
          current = JSON.parse(String(init?.body)).model;
          selects.push(current);
          return new Response(JSON.stringify({ model: current }), { status: 200 });
        }
        if (url === '/api/models') {
          const entry = (name: string) => ({ name, recommended: true, score: 1, reasons: [] });
          return new Response(
            JSON.stringify({ models: [OLD, NEW], current, recommended: [entry(OLD), entry(NEW)], other: [] }),
          );
        }
        if (url === '/api/status') {
          return new Response(
            JSON.stringify({ papers: 1, chunks: 1, backend: 'ollama', model: current, ollama_connected: true, warnings: [] }),
          );
        }
        if (url === '/api/sources') {
          return new Response('[]');
        }
        return new Response('{}');
      }),
    );
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: [{ id: 'A', title: 'A', model: OLD, createdAt: new Date().toISOString() }],
        messagesByConversation: { A: [] },
        selectedSourceByConversation: {},
        activeConversationId: 'A',
      }),
    );
    window.localStorage.setItem('rca-current-chat-model', OLD);
    const full = (key: string, value: string) => {
      if (key === 'rca-conversations') {
        throw new DOMException('exceeded the quota', 'QuotaExceededError');
      }
      return realSetItem.call(window.localStorage, key, value);
    };
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(full);
    window.localStorage.setItem = full;

    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/']}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    await user.click(await screen.findByLabelText(/Choose model/));
    await user.click(await screen.findByRole('button', { name: new RegExp(NEW) }));
    await new Promise((resolve) => setTimeout(resolve, 300));

    expect(screen.getByText(/Chat history is full/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: `Choose model, now ${NEW}` })).toBeInTheDocument();
    expect(selects).toEqual([]); // the choice belongs to this conversation, not to the server
  });
});
