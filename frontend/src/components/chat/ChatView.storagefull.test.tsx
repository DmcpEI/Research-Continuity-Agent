import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { getSources } from '../../api/client';
import { AskPage } from '../../test/AskPage';

vi.mock('../../api/client', () => ({ sendChat: vi.fn(), getSources: vi.fn() }));

function renderChat() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AskPage />
    </QueryClientProvider>,
  );
}

describe('Chat history when browser storage is full', () => {
  const original = window.HTMLElement.prototype.scrollIntoView;

  beforeEach(() => {
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
  });

  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = original;
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it('keeps the chat on screen and says new messages will not be kept', async () => {
    // Saving threw inside a React effect, which unmounted the whole app: a blank page.
    vi.mocked(getSources).mockResolvedValue([]);
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    const realSetItem = window.localStorage.setItem;
    const quota = () => {
      throw new DOMException('exceeded the quota', 'QuotaExceededError');
    };
    // The test setup may install its own Storage object; make both paths throw.
    setItem.mockImplementation(quota);
    window.localStorage.setItem = quota;
    try {
      renderChat();

      expect(await screen.findByText(/Chat history is full/)).toBeInTheDocument();
      expect(screen.getByRole('textbox', { name: 'Ask a question' })).toBeInTheDocument();

      const user = userEvent.setup();
      await user.click(screen.getByRole('button', { name: 'New question' }));
      expect(screen.getByRole('textbox', { name: 'Ask a question' })).toBeInTheDocument();
    } finally {
      window.localStorage.setItem = realSetItem;
    }
  });

  it('shows no notice while saving works', async () => {
    vi.mocked(getSources).mockResolvedValue([]);
    renderChat();

    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toBeInTheDocument();
    expect(screen.queryByText(/Chat history is full/)).not.toBeInTheDocument();
  });
});
