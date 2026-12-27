import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { getConversations, getSources, keepConversation, sendChat } from '../../api/client';
import { AskPage } from '../../test/AskPage';

vi.mock('../../api/client', () => ({
  getSavedAnswers: async () => ({ answers: [], questions: [] }),
  ApiError: class extends Error {},
  sendChat: vi.fn(),
  getSources: vi.fn(),
  getConversations: vi.fn(),
  keepConversation: vi.fn(),
}));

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

  it.each([
    ['says new messages will not be kept while the library cannot be reached', false],
    ['says nothing while the library keeps them', true],
  ])('keeps the chat on screen and %s', async (_, isReachable) => {
    // Saving threw inside a React effect, which unmounted the whole app: a blank page.
    vi.mocked(getSources).mockResolvedValue([]);
    vi.mocked(sendChat).mockRejectedValue(new Error('no answer'));
    vi.mocked(getConversations).mockResolvedValue({ etag: '"0"', conversations: [] });
    const keep = vi.mocked(keepConversation).mockReset();
    if (isReachable) {
      keep.mockResolvedValue({ before: '"0"', after: '"1"' });
    } else {
      keep.mockRejectedValue(new TypeError('Failed to fetch'));
    }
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

      const user = userEvent.setup();
      await user.type(await screen.findByRole('textbox', { name: 'Ask a question' }), 'Which gripper?{Enter}');
      await screen.findByText(/I could not complete the request/);
      if (isReachable) {
        await waitFor(() => expect(keep).toHaveBeenCalled());
        await waitFor(() => expect(screen.queryByText(/Not saved/)).not.toBeInTheDocument());
      } else {
        expect(await screen.findByText(/this browser has no room left/)).toBeInTheDocument();
      }
      expect(screen.getByRole('textbox', { name: 'Ask a question' })).toBeInTheDocument();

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
    expect(screen.queryByText(/Not saved/)).not.toBeInTheDocument();
  });
});
