import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ApiChatResponse, compareRuns, type RunsQuery, sendChat } from '../../api/client';
import { AskPage } from '../../test/AskPage';

vi.mock('../../api/client', () => ({
  getSavedAnswers: async () => ({ answers: [], questions: [] }),
  sendChat: vi.fn(),
  compareRuns: vi.fn(),
  getRuns: async () => ({
    runs: [{ id: 'src:experiment/kite', name: 'Kite' }],
    fields: ['score', 'loss'].map((name) => ({ name, values: ['1'], is_measure: true })),
  }),
  getSources: vi.fn().mockResolvedValue([]),
}));

const query: RunsQuery = { kind: 'best', measure: 'score', order: 'highest', where: [], runs: [], show: [], unfinished: false };
const reply = (answer: string, runs: RunsQuery | null): ApiChatResponse => ({
  answer,
  citations: [],
  outcome: 'answered',
  grounded: true,
  runs_query: runs,
  trace: { read_as: 'Which of my runs is the best?' },
});

describe('Comparing runs again in a conversation (step 68)', () => {
  // jsdom has no scrollIntoView; the thread calls it after every render.
  const original = window.HTMLElement.prototype.scrollIntoView;
  beforeEach(() => {
    window.localStorage.clear();
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = original;
    vi.mocked(sendChat).mockReset();
    vi.mocked(compareRuns).mockReset();
  });

  it('keeps the old answer when it was cancelled before the new one came', async () => {
    vi.mocked(sendChat).mockResolvedValue(reply('Kite leads.', query));
    let arrive: (response: ApiChatResponse) => void = () => undefined;
    vi.mocked(compareRuns).mockReturnValue(new Promise((resolve) => (arrive = resolve)));
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AskPage />
      </QueryClientProvider>,
    );
    await user.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'The best?{Enter}');
    await screen.findByText('Kite leads.');
    await user.click(screen.getByRole('button', { name: 'Change' }));
    await user.click(await screen.findByRole('button', { name: 'Compare again' }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    await act(async () => arrive(reply('Wren leads.', query)));
    expect(screen.getByText('Kite leads.')).toBeInTheDocument();
    expect(screen.queryByText('Wren leads.')).not.toBeInTheDocument();
  });

  it('puts the new answer in place of the old one, and the next question is asked with it', async () => {
    vi.mocked(sendChat).mockResolvedValueOnce(reply('Kite leads.', query)).mockResolvedValueOnce(reply('From a paper.', null));
    vi.mocked(compareRuns).mockResolvedValue({ ...reply('Wren leads.', { ...query, measure: 'loss' }), trace: null });
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AskPage />
      </QueryClientProvider>,
    );
    const box = screen.getByRole('textbox', { name: 'Ask a question' });
    await user.type(box, 'And the best?{Enter}');
    await screen.findByText('Kite leads.');
    await user.click(screen.getByRole('button', { name: 'Change' }));
    await user.selectOptions(await screen.findByRole('combobox', { name: 'Value to go by' }), 'loss');
    await user.click(screen.getByRole('button', { name: 'Compare again' }));

    await screen.findByText('Wren leads.');
    expect(vi.mocked(compareRuns).mock.calls).toEqual([[{ ...query, measure: 'loss' }, undefined]]);
    expect(screen.queryByText('Kite leads.')).not.toBeInTheDocument();
    expect(screen.getByText('Looked for: highest loss')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Change' })).toHaveFocus());

    await user.type(box, 'What do papers say?{Enter}');
    await screen.findByText('From a paper.');
    expect(vi.mocked(sendChat).mock.calls[1][3]).toEqual([
      { role: 'user', content: 'And the best?', read_as: 'Which of my runs is the best?' },
      { role: 'assistant', content: 'Wren leads.' },
    ]);
    // The library puts a changed turn at the end: an earlier one stays as it is.
    expect(screen.queryByRole('button', { name: 'Change' })).not.toBeInTheDocument();
  });
});
