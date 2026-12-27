import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ApiChatResponse, sendChat } from '../../api/client';
import { AskPage } from '../../test/AskPage';

vi.mock('../../api/client', () => ({ getSavedAnswers: async () => ({ answers: [], questions: [] }), sendChat: vi.fn(), getSources: vi.fn().mockResolvedValue([]) }));

const answer: ApiChatResponse = { answer: 'Done.', citations: [], outcome: 'answered', grounded: true, trace: null };

function renderChat(defaultAnswerLength?: 'concise' | 'balanced' | 'detailed') {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AskPage defaultAnswerLength={defaultAnswerLength} />
    </QueryClientProvider>,
  );
}

describe('Answer length picker (step 34)', () => {
  const original = window.HTMLElement.prototype.scrollIntoView;
  beforeEach(() => {
    window.localStorage.clear();
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = original;
    vi.mocked(sendChat).mockReset();
    window.localStorage.clear();
  });

  it("shows the server's default and sends no length until one is picked", async () => {
    vi.mocked(sendChat).mockResolvedValue(answer);
    const user = userEvent.setup();
    renderChat('concise');

    expect(screen.getByRole('combobox', { name: 'Answer length' })).toHaveValue('concise');
    await user.type(screen.getByPlaceholderText('Ask a question about your research…'), 'How does JamPacker work?{Enter}');
    await screen.findByText('Done.');

    expect(vi.mocked(sendChat).mock.calls[0][4]?.answerLength).toBeUndefined();
  });

  it('sends the chosen length with the question, and keeps it for this conversation only', async () => {
    vi.mocked(sendChat).mockResolvedValue(answer);
    const user = userEvent.setup();
    const { unmount } = renderChat();

    const picker = screen.getByRole('combobox', { name: 'Answer length' });
    expect(picker).toHaveValue('balanced');
    await user.selectOptions(picker, 'detailed');
    await user.type(screen.getByPlaceholderText('Ask a question about your research…'), 'How does JamPacker work?{Enter}');
    await screen.findByText('Done.');

    expect(vi.mocked(sendChat).mock.calls[0][4]).toMatchObject({ answerLength: 'detailed' });
    unmount();
    renderChat();
    expect(screen.getByRole('combobox', { name: 'Answer length' })).toHaveValue('detailed');
    // A new one starts on what Settings says.
    await user.click(screen.getByRole('button', { name: 'New question' }));
    expect(screen.getByRole('combobox', { name: 'Answer length' })).toHaveValue('balanced');
  });

  it('ignores a stored value it does not know', () => {
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: [{ id: 'a', title: 'A', timestamp: '2026-12-25T10:00:00Z', messageCount: 0, answerLength: 'verbose' }],
        messagesByConversation: {},
      }),
    );
    renderChat();
    expect(screen.getByRole('combobox', { name: 'Answer length' })).toHaveValue('balanced');
  });
});
