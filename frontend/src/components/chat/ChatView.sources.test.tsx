import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ApiChatResponse, type ApiSourceSummary, getSources, sendChat } from '../../api/client';
import { AskPage } from '../../test/AskPage';

vi.mock('../../api/client', () => ({ getSavedAnswers: async () => ({ answers: [], questions: [] }), sendChat: vi.fn(), getSources: vi.fn() }));

const answer: ApiChatResponse = { answer: 'Done.', citations: [], outcome: 'answered', grounded: true, trace: null };
const refusal: ApiChatResponse = { ...answer, answer: 'It is not in the passages.', outcome: 'not_found' };

const source = (id: string, title: string, kind = 'paper'): ApiSourceSummary => ({
  id,
  title,
  kind,
  chunk_count: 1,
  latest_path: null,
  content_sha256: null,
  latest_revision_created_at: null,
});
const LIBRARY = [
  source('src:pdf/autobag', 'AutoBag: Learning to Open Plastic Bags'),
  source('src:pdf/sayplan', 'SayPlan: Grounding Language Models'),
  source('src:note/lab', 'Lab meeting', 'note'),
];

const chooser = () => screen.findByRole('button', { name: /^Choose sources, now/ });
const box = () => screen.getByRole('textbox', { name: 'Ask a question' });
const asked = (call = 0) => vi.mocked(sendChat).mock.calls[call][4]?.sourceIds;

function renderChat() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false }, queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AskPage />
    </QueryClientProvider>,
  );
}

function save(conversation: Record<string, unknown>, messages: unknown[] = []) {
  window.localStorage.setItem(
    'rca-conversations',
    JSON.stringify({
      conversations: [
        { id: 'a', title: 'A', timestamp: '2026-12-25T10:00:00Z', messageCount: messages.length, ...conversation },
      ],
      messagesByConversation: { a: messages },
    }),
  );
}

describe('Asking only chosen sources (step 64)', () => {
  const original = window.HTMLElement.prototype.scrollIntoView;
  beforeEach(() => {
    window.localStorage.clear();
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
    vi.mocked(getSources).mockResolvedValue(LIBRARY);
    vi.mocked(sendChat).mockResolvedValue(answer);
  });
  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = original;
    vi.mocked(sendChat).mockReset();
    vi.mocked(getSources).mockReset();
    window.localStorage.clear();
  });

  it('searches everything until something is chosen', async () => {
    const user = userEvent.setup();
    renderChat();
    expect(await chooser()).toHaveTextContent('All 3 sources');
    await user.type(box(), 'How?{Enter}');
    await screen.findByText('Done.');
    expect(asked()).toBeUndefined();
    expect(screen.queryByText(/^Asked only of/)).not.toBeInTheDocument();
  });

  it('asks only the ticked sources, says so, and keeps the choice for this conversation', async () => {
    const user = userEvent.setup();
    const { unmount } = renderChat();
    await user.click(await chooser());
    const list = screen.getByRole('group', { name: 'Sources to ask' });
    expect(within(list).getByRole('searchbox', { name: 'Find a source' })).toHaveFocus();

    await user.keyboard('open bags');
    expect(within(list).getAllByRole('checkbox')).toHaveLength(1);
    await user.click(within(list).getByRole('checkbox', { name: /AutoBag/ }));
    expect(await chooser()).toHaveTextContent('AutoBag');
    await user.clear(within(list).getByRole('searchbox'));
    await user.click(within(list).getByRole('checkbox', { name: /Lab meeting/ }));
    expect(await chooser()).toHaveTextContent('2 of 3 sources');

    await user.type(box(), 'How?{Enter}');
    await screen.findByText('Done.');
    expect(asked()).toEqual(['src:pdf/autobag', 'src:note/lab']);
    expect(screen.getByText('Asked only of: AutoBag, Lab meeting')).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Sources to ask' })).not.toBeInTheDocument();

    unmount();
    renderChat();
    expect(await screen.findByRole('button', { name: /2 of 3 sources/ })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'New question' }));
    expect(await chooser()).toHaveTextContent('All 3 sources');
  });

  it('closes on Escape with the focus back on its button, and Enter in it sends nothing', async () => {
    const user = userEvent.setup();
    renderChat();
    await user.type(box(), 'How?');
    await user.click(await chooser());
    await user.keyboard('zzz{Enter}');
    expect(screen.getByText('No source matches “zzz”.')).toBeInTheDocument();
    expect(sendChat).not.toHaveBeenCalled();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('group', { name: 'Sources to ask' })).not.toBeInTheDocument();
    expect(await chooser()).toHaveFocus();
  });

  it('goes back to all with "Everything", or when the last tick goes', async () => {
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/autobag'] });
    renderChat();
    await user.click(await chooser());
    await user.click(screen.getByRole('button', { name: 'Everything' }));
    expect(await chooser()).toHaveTextContent('All 3 sources');
    expect(screen.getByRole('button', { name: 'Everything' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(screen.getByRole('checkbox', { name: /SayPlan/ }));
    await user.click(screen.getByRole('checkbox', { name: /SayPlan/ }));
    expect(await chooser()).toHaveTextContent('All 3 sources');
  });

  it('offers the whole library after a refusal, and asks the same question of it', async () => {
    vi.mocked(sendChat).mockResolvedValueOnce(refusal);
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/autobag'] });
    renderChat();
    await chooser();
    await user.type(box(), 'How does SayPlan replan?{Enter}');
    expect(await screen.findByText('The sources you chose do not answer this.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Search everything' }));
    await screen.findByText('Done.');
    expect(vi.mocked(sendChat).mock.calls[1][0]).toBe('How does SayPlan replan?');
    expect(asked(1)).toBeUndefined();
    expect(await chooser()).toHaveTextContent('All 3 sources');
    // The first one still says what it was asked of.
    expect(screen.getByText('Asked only of: AutoBag')).toBeInTheDocument();
  });

  it('says that a named paper is not among the chosen ones', async () => {
    vi.mocked(sendChat).mockResolvedValue({ ...refusal, missing_papers: ['the SayPlan paper'] });
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/autobag'] });
    renderChat();
    await chooser();
    await user.type(box(), 'What does the SayPlan paper report?{Enter}');
    expect(
      await screen.findByText('No paper title among the sources you chose matches “the SayPlan paper”.'),
    ).toBeInTheDocument();
  });

  it('offers no wider search when the whole library was searched', async () => {
    vi.mocked(sendChat).mockResolvedValue(refusal);
    const user = userEvent.setup();
    renderChat();
    await chooser();
    await user.type(box(), 'How?{Enter}');
    expect(await screen.findByText('Your library does not answer this.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Search everything' })).not.toBeInTheDocument();
  });

  it('does not widen a choice whose sources were all removed', async () => {
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/gone'] });
    renderChat();
    expect(await screen.findByText(/no longer in the library/)).toBeInTheDocument();
    await user.click(await chooser());
    await user.click(screen.getByRole('checkbox', { name: /SayPlan/ }));
    expect(screen.queryByText(/no longer in the library/)).not.toBeInTheDocument();
    await user.type(box(), 'How?{Enter}');
    await screen.findByText('Done.');
    expect(asked()).toEqual(['src:pdf/sayplan']);
  });

  it('tries a failed question again of what it was asked of', async () => {
    vi.mocked(sendChat).mockRejectedValueOnce(new Error('down'));
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/autobag'] });
    renderChat();
    await chooser();
    await user.type(box(), 'How?{Enter}');
    const retry = await screen.findByRole('button', { name: /try again|retry/i });
    await user.click(await chooser());
    await user.click(screen.getByRole('button', { name: 'Everything' }));
    await user.click(retry);
    await screen.findByText('Done.');
    expect(asked(1)).toEqual(['src:pdf/autobag']);
    expect(screen.getByText('Asked only of: AutoBag')).toBeInTheDocument();
  });

  it('sends no earlier answer of sources that are not chosen', async () => {
    vi.mocked(sendChat).mockResolvedValueOnce({ ...answer, answer: 'SayPlan reaches 86.7%.' });
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/sayplan'] });
    renderChat();
    await user.click(await chooser());
    await user.type(box(), 'What does it reach?{Enter}');
    await screen.findByText('SayPlan reaches 86.7%.');
    await user.click(await chooser());
    await user.click(screen.getByRole('checkbox', { name: /AutoBag/ }));
    await user.click(screen.getByRole('checkbox', { name: /SayPlan/ }));
    await user.type(box(), 'And why?{Enter}');
    await screen.findByText('Done.');
    expect(asked(1)).toEqual(['src:pdf/autobag']);
    expect(vi.mocked(sendChat).mock.calls[1][3]).toEqual([]);
  });

  it('looks only in papers or only in my notes, and says so', async () => {
    const user = userEvent.setup();
    const { unmount } = renderChat();
    await user.click(await chooser());
    await user.click(screen.getByRole('button', { name: 'My notes' }));
    expect(await chooser()).toHaveTextContent('Only my notes');
    expect(screen.getByRole('button', { name: 'My notes' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Everything' })).toHaveAttribute('aria-pressed', 'false');
    await user.type(box(), 'What did I do?{Enter}');
    await screen.findByText('Done.');
    expect(vi.mocked(sendChat).mock.calls[0][4]).toMatchObject({ scope: 'notes', sourceIds: undefined });
    expect(screen.getByText('Asked only of: your notes and highlights')).toBeInTheDocument();

    unmount();
    renderChat();
    expect(await chooser()).toHaveTextContent('Only my notes');
    // One or the other: a ticked source takes the place of the scope, and back.
    await user.click(await chooser());
    await user.click(screen.getByRole('checkbox', { name: /AutoBag/ }));
    expect(screen.getByRole('button', { name: 'My notes' })).toHaveAttribute('aria-pressed', 'false');
    await user.click(screen.getByRole('button', { name: 'Papers' }));
    expect(screen.getByRole('checkbox', { name: /AutoBag/ })).not.toBeChecked();
    await user.type(box(), 'And the papers?{Enter}');
    await waitFor(() => expect(sendChat).toHaveBeenCalledTimes(2));
    expect(vi.mocked(sendChat).mock.calls[1][4]).toMatchObject({ scope: 'papers', sourceIds: undefined });
  });

  it('asks a question about my notes again of everything after a refusal, and a failed one of my notes', async () => {
    vi.mocked(sendChat).mockRejectedValueOnce(new Error('down'));
    vi.mocked(sendChat).mockResolvedValueOnce({ ...answer, answer: 'No.', outcome: 'not_found' });
    const user = userEvent.setup();
    save({ scope: 'notes' });
    renderChat();
    await chooser();
    await user.type(box(), 'How?{Enter}');
    await user.click(await screen.findByRole('button', { name: /try again|retry/i }));
    expect(await screen.findByText('Your notes do not answer this.')).toBeInTheDocument();
    expect(vi.mocked(sendChat).mock.calls[1][4]?.scope).toBe('notes');
    await user.click(screen.getByRole('button', { name: 'Search everything' }));
    await screen.findByText('Done.');
    expect(vi.mocked(sendChat).mock.calls[2][4]?.scope).toBeUndefined();
    expect(await chooser()).toHaveTextContent('All 3 sources');
  });

  it('drops a saved scope it does not know', async () => {
    save({ scope: 'dreams' });
    renderChat();
    expect(await chooser()).toHaveTextContent('All 3 sources');
  });

  it.each([
    ['does not load', () => vi.mocked(getSources).mockRejectedValue(new Error('down'))],
    ['is empty', () => vi.mocked(getSources).mockResolvedValue([])],
  ])('still shows and clears a choice when the library %s', async (_, prepare) => {
    prepare();
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/autobag'] });
    renderChat();
    expect(await chooser()).toHaveTextContent('1 chosen source');
    await user.click(await chooser());
    expect(screen.getByText('There is no source to choose.')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Everything' }));
    expect(screen.queryByText(/no longer in the library/)).not.toBeInTheDocument();
  });

  it('suggests questions about the chosen papers only', async () => {
    const user = userEvent.setup();
    renderChat();
    await user.click(await chooser());
    expect(screen.getByRole('button', { name: /What problem does “SayPlan/ })).toBeInTheDocument();
    await user.click(screen.getByRole('checkbox', { name: /AutoBag/ }));
    expect(screen.queryByRole('button', { name: /What problem does “SayPlan/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /What problem does “AutoBag/ })).toBeInTheDocument();
  });

  it('tells sources of one title apart', async () => {
    vi.mocked(getSources).mockResolvedValue([...LIBRARY, source('src:note/lab-2', 'Lab meeting', 'note')]);
    const user = userEvent.setup();
    renderChat();
    await user.click(await chooser());
    expect(screen.getByRole('checkbox', { name: 'Lab meeting note, lab' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Lab meeting note, lab-2' })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /^SayPlan: Grounding Language Models$/ })).toBeInTheDocument();
  });

  it('survives a damaged saved choice', async () => {
    save({ sourceIds: 7 }, [
      { id: 'q', role: 'user', content: 'How?', sourceIds: 7, timestamp: '2026-12-25T10:00:00Z' },
      { id: 'r', role: 'assistant', content: 'So.', outcome: 'answered', timestamp: '2026-12-25T10:00:01Z' },
    ]);
    renderChat();
    expect(await chooser()).toHaveTextContent('All 3 sources');
  });

  it('draws at most 100 rows and says how to reach the others', async () => {
    vi.mocked(getSources).mockResolvedValue(
      Array.from({ length: 150 }, (_, i) => source(`src:pdf/p${i}`, `Paper ${i}`)),
    );
    const user = userEvent.setup();
    save({ sourceIds: ['src:pdf/p149'] });
    renderChat();
    await user.click(await chooser());
    const boxes = screen.getAllByRole('checkbox');
    expect(boxes).toHaveLength(100);
    expect(boxes[0]).toBeChecked(); // the chosen one stands first
    expect(screen.getByText('Showing 100 of 150. Type to find the others.')).toBeInTheDocument();
  });

  describe('about selected words of a paper (step 66a)', () => {
    const about = { sourceId: 'src:pdf/autobag', text: 'This action', page: 4, around: 'Flip. This action turns' };
    const options = (call = 0) => vi.mocked(sendChat).mock.calls[call][4];
    const words = () => screen.queryByRole('group', { name: 'About these words' });

    it('shows them in the question box, asks one question about them, and keeps them above it', async () => {
      save({ about });
      const user = userEvent.setup();
      const { unmount } = renderChat();
      expect(await screen.findByText('AutoBag, p. 4')).toBeInTheDocument();
      expect(words()).toHaveTextContent('This action');
      expect(screen.queryByRole('button', { name: /^What problem does/ })).not.toBeInTheDocument();
      expect(box()).toHaveAccessibleDescription(/This action/);
      expect(screen.queryByRole('button', { name: /^Choose sources/ })).not.toBeInTheDocument();

      await user.type(box(), 'Which one?{Enter}');
      await screen.findByText('Done.');
      expect(options()).toMatchObject({ sourceIds: ['src:pdf/autobag'], selection: { text: 'This action', page: 4, around: about.around } });
      expect(options()?.selection).not.toHaveProperty('sourceId');
      expect(words()).not.toBeInTheDocument();
      const turn = () => screen.getByRole('region', { name: 'Question and answer' });
      expect(within(turn()).getByRole('button', { name: /This action/ })).toBeInTheDocument();

      // The next question is one like any other; the model reads what the last one was about.
      await user.type(box(), 'And the others?{Enter}');
      await vi.waitFor(() => expect(sendChat).toHaveBeenCalledTimes(2));
      expect(options(1)?.selection).toBeUndefined();
      expect(asked(1)).toBeUndefined();
      expect(vi.mocked(sendChat).mock.calls[1][3]?.[0].content).toBe('Which one? (about “This action”)');

      unmount();
      renderChat();
      const [first] = await screen.findAllByRole('region', { name: 'Question and answer' });
      expect(within(first).getByRole('button', { name: /This action/ })).toBeInTheDocument();
    });

    it('keeps the question first and only the start of long words for what is asked later', async () => {
      const text = `${'𝑥 slips. '.repeat(100)}The end.`;
      save({ about: { ...about, text } });
      const user = userEvent.setup();
      renderChat();
      await user.type(box(), 'Why?{Enter}');
      await screen.findByText('Done.');
      expect(options()?.selection?.text).toBe(text);
      expect(document.body).not.toHaveTextContent('The end.'); // nor is it read out in full
      expect(screen.getByRole('button', { name: /^Why\? \(about “𝑥 slips/ })).toBeInTheDocument(); // in the list
      await user.type(box(), 'And how is that solved?{Enter}');
      await vi.waitFor(() => expect(sendChat).toHaveBeenCalledTimes(2));
      const turn = vi.mocked(sendChat).mock.calls[1][3]?.[0].content ?? '';
      expect(turn).toMatch(/^Why\? \(about “𝑥 slips\. .*…”\)$/u);
      expect(turn.length).toBeLessThan(400);
      expect(turn).not.toMatch(/\p{Surrogate}/u); // no letter cut in half: the server would refuse it
    });

    it('can be taken out of the question, which keeps what was typed', async () => {
      save({ about });
      const user = userEvent.setup();
      renderChat();
      await user.type(box(), 'Which one?');
      await user.click(screen.getByRole('button', { name: 'Ask without these words' }));
      expect(words()).not.toBeInTheDocument();
      expect(box()).toHaveValue('Which one?');
      expect(box()).toHaveFocus();
      await user.keyboard('{Enter}');
      await screen.findByText('Done.');
      expect(options()?.selection).toBeUndefined();
      expect(asked()).toBeUndefined();
    });

    it('sends them again with a retry, and offers no search of all sources for them', async () => {
      save({ about });
      vi.mocked(sendChat).mockRejectedValueOnce(new Error('down')).mockResolvedValueOnce(refusal);
      const user = userEvent.setup();
      renderChat();
      await user.type(box(), 'Which one?{Enter}');
      await user.click(await screen.findByRole('button', { name: /try again|retry/i }));
      await screen.findByText(refusal.answer);
      expect(options(1)).toMatchObject({ sourceIds: ['src:pdf/autobag'], selection: { text: 'This action' } });
      expect(screen.queryByRole('button', { name: /Search all/ })).not.toBeInTheDocument();
    });

    it('says when their paper has left the library', async () => {
      save({ about: { ...about, sourceId: 'src:pdf/gone' } });
      renderChat();
      expect(await screen.findByText(/The paper you selected these words in is no longer in the library/)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled();
    });

    it.each([['text'], { text: 'x' }, { ...about, page: 'four' }, { ...about, page: 0 }, { ...about, text: 'x'.repeat(4001) }, { ...about, around: 'x'.repeat(8001) }, { ...about, text: ' ' }, { ...about, around: 3 }])(
      'ignores what is saved in another form: %j',
      async (broken) => {
        save({ about: broken }, [
          { id: 'm', role: 'user', content: 'Old question', about: broken, timestamp: '2026-12-25T10:00:00Z' },
        ]);
        renderChat();
        expect(await screen.findByText('Old question')).toBeInTheDocument();
        expect(words()).not.toBeInTheDocument();
      },
    );
  });
});
