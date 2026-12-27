import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../../test/render';
import { AskPage } from '../../test/AskPage';

vi.mock('./MessageThread', () => ({
  MessageThread: ({ conversationId, onCitationClick }: any) => (
    <button type="button" onClick={() => onCitationClick?.(`src:${conversationId}`)}>
      cite-{conversationId}
    </button>
  ),
}));

// ChatView asks the library for suggestions; these tests do not render a QueryClient.
vi.mock('../../hooks/useSources', () => ({ useSources: () => ({ data: [], isSuccess: true }) }));

vi.mock('../../hooks/useChat', async () => {
  const actual = await vi.importActual('../../hooks/useChat');
  return {
    ...actual,
    useChat: () => ({
      send: vi.fn(),
      isLoading: false,
    }),
  };
});

// The list shows only conversations with a question in them.
const oneQuestionIn = (ids: string[]) =>
  Object.fromEntries(
    ids.map((id) => [id, [{ id: `q-${id}`, role: 'user', content: 'Q', timestamp: new Date().toISOString() }]]),
  );

/** The document the side panel shows. */
const openSource = () => screen.getByRole('link', { name: 'Open PDF' }).getAttribute('href');

describe('Conversation-scoped citation state', () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response('{"pages":[],"found":[]}'));
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('CIT-010: keeps selected source linkage scoped by conversation', async () => {
    const user = userEvent.setup();
    // Two saved conversations (the build used to seed conv-1..conv-3 itself).
    const stamp = new Date().toISOString();
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: ['conv-a', 'conv-b'].map((id) => ({ id, title: id, timestamp: stamp, messageCount: 0 })),
        messagesByConversation: oneQuestionIn(['conv-a', 'conv-b']),
        activeConversationId: 'conv-a',
      }),
    );

    render(<AskPage />, { hasRouter: true });

    await user.click(screen.getByRole('button', { name: 'cite-conv-a' }));
    expect(openSource()).toContain('/src:conv-a/pdf');

    await user.click(screen.getByRole('button', { name: 'conv-b' }));
    expect(screen.queryByRole('region', { name: 'Pages' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'cite-conv-b' }));
    expect(openSource()).toContain('/src:conv-b/pdf');

    await user.click(screen.getByRole('button', { name: 'conv-a' }));
    expect(openSource()).toContain('/src:conv-a/pdf');
  });

  it('opens another conversation beside its paper, not under it', async () => {
    const user = userEvent.setup();
    const stamp = new Date().toISOString();
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: ['a', 'b'].map((id) => ({ id, title: id, timestamp: stamp, messageCount: 0 })),
        messagesByConversation: oneQuestionIn(['a', 'b']),
        selectedSourceByConversation: { a: 'src:pdf/same', b: 'src:pdf/same' },
        activeConversationId: 'a',
      }),
    );
    render(<AskPage />, { hasRouter: true });
    await user.click(screen.getByRole('button', { name: 'Full width' }));
    await user.click(screen.getByRole('button', { name: 'b' }));
    expect(screen.getByRole('button', { name: 'Full width' })).toBeInTheDocument();
  });

  it('keeps a closed source closed, and the same citation opens it again', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<AskPage />, { hasRouter: true });
    expect(screen.queryByRole('region', { name: 'Pages' })).not.toBeInTheDocument();

    const citation = screen.getByRole('button', { name: /^cite-/ });
    await user.click(citation);
    await user.click(citation);
    expect(openSource()).toContain('/src:conv-');

    await user.click(screen.getByRole('button', { name: 'Close source' }));
    expect(screen.queryByRole('region', { name: 'Pages' })).not.toBeInTheDocument();
    await user.click(citation);
    expect(openSource()).toContain('/src:conv-');

    await user.click(screen.getByRole('button', { name: 'Close source' }));
    unmount();
    render(<AskPage />, { hasRouter: true }); // a reload
    expect(screen.queryByRole('region', { name: 'Pages' })).not.toBeInTheDocument();
  });

  it('closes a source removed in the Library in every conversation, and only that one', async () => {
    const user = userEvent.setup();
    const stamp = new Date().toISOString();
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: ['a', 'b', 'c'].map((id) => ({ id, title: id, timestamp: stamp, messageCount: 0 })),
        messagesByConversation: oneQuestionIn(['a', 'b', 'c']),
        selectedSourceByConversation: { a: 'src:pdf/gone', b: 'src:pdf/kept', c: 'src:pdf/gone' },
        activeConversationId: 'a',
      }),
    );
    render(<AskPage />, { hasRouter: true });
    expect(openSource()).toContain('/src:pdf/gone/pdf');

    await user.click(screen.getByRole('button', { name: 'gone from the library' }));

    expect(screen.queryByRole('region', { name: 'Pages' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'c' }));
    expect(screen.queryByRole('region', { name: 'Pages' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'b' }));
    expect(openSource()).toContain('/src:pdf/kept/pdf');
  });
});
