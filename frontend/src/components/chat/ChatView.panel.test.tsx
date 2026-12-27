import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AskPage } from '../../test/AskPage';

vi.mock('../../hooks/useSources', () => ({ useSources: () => ({ data: [], isSuccess: true }) }));
vi.mock('../../hooks/useSavedAnswers', () => ({ useSavedAnswers: () => ({ savedIds: new Set(), toggleSaved: vi.fn() }) }));
vi.mock('../viewer/PaperPages', () => ({
  usePlace: () => null,
  PaperPages: ({ passage }: { passage: { text: string } }) => <p data-testid="page">{passage?.text}</p>,
}));

const chat = vi.hoisted(() => ({ isLoading: false, draft: '', send: vi.fn() }));
// Counts how often answers are drawn.
const markdown = vi.hoisted(() => ({ renders: 0 }));
vi.mock('react-markdown', async () => {
  const actual = await vi.importActual<typeof import('react-markdown')>('react-markdown');
  return {
    ...actual,
    default: (props: object) => {
      markdown.renders += 1;
      return <actual.default {...props} />;
    },
  };
});

vi.mock('../../hooks/useChat', async () => ({
  ...(await vi.importActual<object>('../../hooks/useChat')),
  useChat: () => chat,
}));

const answer = (id: string, ...texts: string[]) => ({
  id,
  role: 'assistant',
  outcome: texts.length > 0 ? 'answered' : 'not_found',
  content: texts.map((text, n) => `${text} [[chk:pdf/${id}:000${n}]].`).join(' ') || 'Nothing found.',
  citations: texts.length > 0 ? [
    {
      source_id: `src:pdf/${id}`,
      title: `Paper_${id}`,
      excerpt: '',
      passages: texts.map((text, n) => ({
        node_id: `chk:pdf/${id}:000${n}`,
        text: `${text}.`,
        text_sha256: 'a'.repeat(64),
        page_start: n + 1,
        page_end: n + 1,
        revision_id: null,
      })),
    },
  ] : [],
  timestamp: new Date().toISOString(),
});
const question = (id: string) => ({ id, role: 'user', content: 'Q', timestamp: new Date().toISOString() });

const saveAll = (messagesByConversation: Record<string, object[]>) =>
  window.localStorage.setItem(
    'rca-conversations',
    JSON.stringify({
      conversations: Object.entries(messagesByConversation).map(([id, messages]) => ({
        id,
        title: `Talk ${id}`,
        timestamp: new Date().toISOString(),
        messageCount: messages.length,
      })),
      messagesByConversation,
      activeConversationId: Object.keys(messagesByConversation)[0],
    }),
  );
const save = (...messages: object[]) => saveAll({ c: messages });

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const panel = () => screen.queryByRole('complementary', { name: 'Passages cited' });

describe('The passages in a panel beside the page (step 63g)', () => {
  const matchMedia = window.matchMedia;
  let isWide = true;
  const listeners = new Set<() => void>();
  const resize = (wide: boolean) =>
    act(() => {
      isWide = wide;
      listeners.forEach((listener) => listener());
    });
  /** A question that is answered when `finish` is called. */
  const holdQuestion = () => {
    let finish = () => undefined as void;
    chat.send.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          chat.isLoading = true;
          finish = () => {
            chat.isLoading = false;
            resolve();
          };
        }),
    );
    return () => act(async () => finish());
  };
  const ask = (user: ReturnType<typeof userEvent.setup>, text: string) =>
    user.type(screen.getByRole('textbox', { name: 'Ask a question' }), `${text}{Enter}`);
  beforeEach(() => {
    window.localStorage.clear();
    isWide = true;
    window.matchMedia = ((query: string) => ({
      get matches() {
        return query === '(min-width: 1100px)' && isWide;
      },
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
    })) as unknown as typeof window.matchMedia;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({ results: [], pages: [], found: [] })));
  });
  afterEach(() => {
    window.matchMedia = matchMedia;
    chat.isLoading = false;
    chat.draft = '';
    chat.send.mockReset();
    vi.restoreAllMocks();
  });

  it('shows the last answer, and an earlier one when its number is pressed', async () => {
    const user = userEvent.setup();
    save(question('q1'), answer('old', 'Boxes are packed first'), question('q2'), answer('new', 'Bags are packed last'));
    render(<AskPage />);
    expect(panel()).toHaveTextContent('Bags are packed last.');
    await user.click(button('Whole passage'));
    expect(button('Whole passage')).toHaveAttribute('aria-expanded', 'true');
    await user.click(screen.getAllByRole('button', { name: 'Show passage 1' })[0]);
    expect(panel()).toHaveTextContent('Boxes are packed first.');
    expect(panel()).not.toHaveTextContent('Bags');
    expect(button('Whole passage')).toHaveAttribute('aria-expanded', 'false'); // that was the other answer
    expect(screen.getByRole('listitem', { name: 'Passage 1' })).toHaveFocus();
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: /^Back to the text/ }));
    expect(screen.getAllByRole('button', { name: 'Show passage 1' })[0]).toHaveFocus();
  });

  it('stands under the answer where there is no room, and moves when there is', () => {
    isWide = false;
    save(question('q'), answer('a', 'Boxes are packed first'));
    render(<AskPage />);
    expect(screen.getByRole('article', { name: 'Answer' })).toContainElement(panel());
    expect(screen.queryByRole('button', { name: 'Close passages' })).not.toBeInTheDocument();
    resize(true);
    expect(screen.getByRole('article', { name: 'Answer' })).not.toContainElement(panel());
    expect(button('Close passages')).toBeInTheDocument();
  });

  it('stays closed after a reload, until the passages are asked for', async () => {
    const user = userEvent.setup();
    save(question('q'), answer('a', 'Boxes are packed first'));
    const { unmount } = render(<AskPage />);
    expect(screen.queryByRole('button', { name: 'Show passages' })).not.toBeInTheDocument();
    await user.click(button('Close passages'));
    expect(panel()).not.toBeInTheDocument();
    expect(button('Show passages')).toHaveFocus();
    unmount();
    render(<AskPage />);
    expect(panel()).not.toBeInTheDocument();
    await user.click(button('Show passages'));
    expect(screen.getByRole('listitem', { name: 'Passage 1' })).toHaveFocus();
  });

  it('opens a paper over the passages, follows the numbers, and goes back to what was pressed', async () => {
    const user = userEvent.setup();
    save(question('q'), answer('a', 'Boxes are packed first', 'Bags are packed last'));
    render(<AskPage />);
    await user.click(button('Open Paper a, p. 1'));
    expect(screen.getByTestId('page')).toHaveTextContent('Boxes are packed first.');
    expect(panel()).not.toBeInTheDocument(); // hidden, so not there for a reader
    expect(button('Back to passages')).toHaveFocus();
    const second = button('Show passage 2');
    await user.click(second);
    expect(screen.getByTestId('page')).toHaveTextContent('Bags are packed last.');
    expect(second).toHaveFocus();
    await user.click(button('Back to passages'));
    expect(screen.queryByTestId('page')).not.toBeInTheDocument();
    expect(second).toHaveFocus();
    expect(screen.getByRole('listitem', { name: 'Passage 2' })).toHaveClass('is-lit');
  });

  it('is open while the answer is written and after a refusal, until another conversation', async () => {
    const user = userEvent.setup();
    const finish = holdQuestion();
    saveAll({ c: [question('q'), answer('a', 'Boxes are packed first'), question('q2'), answer('b')], d: [question('d')] });
    render(<AskPage />);
    expect(screen.queryByRole('button', { name: 'Close passages' })).not.toBeInTheDocument();
    await ask(user, 'And bags?');
    expect(screen.getByText('The passages this answer cites will stand here.')).toBeInTheDocument();
    button('Close passages').focus();
    await finish();
    // The text would move sideways if the panel went now, and the focus would be lost.
    expect(screen.getByText('No passages are cited here.')).toBeInTheDocument();
    expect(button('Close passages')).toHaveFocus();
    await user.click(button('Talk d'));
    await user.click(button('Talk c'));
    expect(screen.queryByRole('button', { name: 'Close passages' })).not.toBeInTheDocument();
  });

  it('goes on to the new answer when a question is asked', async () => {
    const user = userEvent.setup();
    const finish = holdQuestion();
    save(question('q'), answer('old', 'Boxes are packed first'), question('q2'), answer('new', 'Bags are packed last'));
    render(<AskPage />);
    await user.click(screen.getAllByRole('button', { name: 'Show passage 1' })[0]);
    expect(panel()).toHaveTextContent('Boxes');
    await ask(user, 'And cans?');
    expect(panel()).not.toBeInTheDocument();
    await finish();
    expect(panel()).toHaveTextContent('Bags are packed last.');
  });

  it('takes the focus once for a press, not again when it is drawn again', async () => {
    const user = userEvent.setup();
    saveAll({ c: [question('q'), answer('a', 'Boxes first')], d: [question('q2'), answer('a', 'Bags last')] });
    render(<AskPage />);
    await user.click(button('Show passage 1'));
    expect(screen.getByRole('listitem', { name: 'Passage 1' })).toHaveFocus();
    const box = screen.getByRole('textbox', { name: 'Ask a question' });
    await user.click(box);
    resize(false);
    resize(true);
    await user.keyboard('abc');
    expect(box).toHaveValue('abc');
    // Each conversation has its own press.
    await user.click(button('Talk d'));
    expect(screen.getByRole('listitem', { name: 'Passage 1' })).not.toHaveClass('is-lit');
    await user.click(button('Talk c'));
    expect(button('Talk c')).toHaveFocus();
    // The same number again is a new press.
    await user.click(button('Show passage 1'));
    expect(screen.getByRole('listitem', { name: 'Passage 1' })).toHaveFocus();
    await user.click(button('Show passage 1'));
    expect(screen.getByRole('listitem', { name: 'Passage 1' })).toHaveFocus();
  });

  it('does not scroll the text when it is closed', async () => {
    const user = userEvent.setup();
    save(question('q'), answer('a', 'Boxes are packed first'));
    render(<AskPage />);
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    await user.click(button('Close passages'));
    expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
    expect(button('Show passages')).toHaveFocus();
  });

  it('keeps the focus on the close button when the window gets narrow', async () => {
    const user = userEvent.setup();
    save(question('q'), answer('a', 'Boxes are packed first'));
    render(<AskPage />);
    await user.click(button('Open Paper a, p. 1'));
    expect(button('Back to passages')).toHaveFocus();
    resize(false);
    expect(button('Close source')).toHaveFocus();
  });

  it('shows the first passage of an answer that has no numbers', async () => {
    const user = userEvent.setup();
    window.localStorage.setItem('rca-passages-panel', 'closed');
    save(question('q'), { ...answer('a', 'Boxes are packed first'), content: 'Boxes come first.' });
    render(<AskPage />);
    await user.click(button('Show passages'));
    expect(screen.getByRole('listitem', { name: 'Passage 1' })).toHaveFocus();
    expect(panel()).toHaveTextContent('Boxes are packed first.');
  });

  it('shows a saved answer that has no id', () => {
    save(question('q'), { ...answer('a', 'Boxes are packed first'), id: undefined });
    render(<AskPage />);
    expect(panel()).toHaveTextContent('Boxes are packed first.');
  });

  it('draws only the draft again while it grows, not the answers above it', async () => {
    const user = userEvent.setup();
    const finish = holdQuestion();
    save(question('q'), answer('a', 'Boxes are packed first'), question('q2'), answer('b', 'Bags are packed last'));
    const { rerender } = render(<AskPage />);
    await ask(user, 'And cans?');
    chat.draft = 'Cans';
    rerender(<AskPage />);
    markdown.renders = 0;
    chat.draft = 'Cans go';
    rerender(<AskPage />);
    expect(markdown.renders).toBe(1);
    await finish();
  });

  it('closes an open paper when the passages are asked for', async () => {
    const user = userEvent.setup();
    save(question('q'), answer('a', 'Boxes are packed first'));
    const { unmount } = render(<AskPage />);
    await user.click(button('Open Paper a, p. 1'));
    resize(false);
    await user.click(button('Close source'));
    await user.click(button('Open Paper a, p. 1'));
    window.localStorage.setItem('rca-passages-panel', 'closed');
    unmount();
    expect(listeners.size).toBe(0);
    isWide = true;
    render(<AskPage />); // the paper is still open, the passages are closed
    expect(button('Close source')).toBeInTheDocument();
    await user.click(button('Show passages'));
    expect(screen.queryByRole('button', { name: /source|Back to passages/ })).not.toBeInTheDocument();
    expect(panel()).toHaveTextContent('Boxes are packed first.');
  });
});
