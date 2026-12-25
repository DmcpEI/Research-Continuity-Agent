import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AskPage } from '../../test/AskPage';

vi.mock('../../hooks/useSources', () => ({ useSources: () => ({ data: [], isSuccess: true }) }));
vi.mock('../viewer/PaperPages', () => ({
  usePlace: () => null,
  PaperPages: ({ passage }: { passage: { text: string } }) => <p data-testid="page">{passage.text}</p>,
}));

const chat = vi.hoisted(() => ({ isLoading: false, send: vi.fn() }));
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

const save = (...messages: object[]) =>
  window.localStorage.setItem(
    'rca-conversations',
    JSON.stringify({
      conversations: [{ id: 'c', title: 'c', timestamp: new Date().toISOString(), messageCount: messages.length }],
      messagesByConversation: { c: messages },
      activeConversationId: 'c',
    }),
  );

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const panel = () => screen.queryByRole('complementary', { name: 'Passages cited' });

describe('The passages in a panel beside the page (step 63g)', () => {
  const matchMedia = window.matchMedia;
  let isWide = true;
  let onChange = () => undefined as void;
  beforeEach(() => {
    window.localStorage.clear();
    isWide = true;
    window.matchMedia = (() => ({
      get matches() {
        return isWide;
      },
      addEventListener: (_: string, listener: () => void) => {
        onChange = listener;
      },
      removeEventListener: () => undefined,
    })) as unknown as typeof window.matchMedia;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({ results: [] })));
  });
  afterEach(() => {
    window.matchMedia = matchMedia;
    chat.isLoading = false;
    chat.send.mockReset();
    vi.restoreAllMocks();
  });

  it('shows the last answer, and an earlier one when its number is pressed', async () => {
    const user = userEvent.setup();
    save(question('q1'), answer('old', 'Boxes are packed first'), question('q2'), answer('new', 'Bags are packed last'));
    render(<AskPage />);
    expect(panel()).toHaveTextContent('Bags are packed last.');
    await user.click(screen.getAllByRole('button', { name: 'Show passage 1' })[0]);
    expect(panel()).toHaveTextContent('Boxes are packed first.');
    expect(panel()).not.toHaveTextContent('Bags');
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
    act(() => {
      isWide = true;
      onChange();
    });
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

  it('is open while the answer is written, and gone after a refusal', async () => {
    const user = userEvent.setup();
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
    save(question('q'), answer('a', 'Boxes are packed first'), question('q2'), answer('b'));
    render(<AskPage />);
    expect(screen.queryByRole('button', { name: 'Close passages' })).not.toBeInTheDocument();
    await user.type(screen.getByRole('textbox', { name: 'Ask a question' }), 'And bags?{Enter}');
    expect(screen.getByText('The passages this answer cites will stand here.')).toBeInTheDocument();
    await act(async () => finish());
    expect(screen.queryByRole('button', { name: 'Close passages' })).not.toBeInTheDocument();
  });
});
