import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ChatView } from './ChatView';

vi.mock('./ConversationList', () => ({
  ConversationList: ({ conversations, onConversationSelect }: any) => (
    <div>
      {conversations.map((conversation: any) => (
        <button key={conversation.id} type="button" onClick={() => onConversationSelect(conversation.id)}>
          {conversation.id}
        </button>
      ))}
    </div>
  ),
}));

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

/** The document the side panel shows. */
const openSource = () => screen.getByTitle('PDF viewer').getAttribute('src');

describe('Conversation-scoped citation state', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('CIT-010: keeps selected source linkage scoped by conversation', async () => {
    const user = userEvent.setup();
    // Two saved conversations (the build used to seed conv-1..conv-3 itself).
    const stamp = new Date().toISOString();
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: ['conv-a', 'conv-b'].map((id) => ({ id, title: id, timestamp: stamp, messageCount: 0 })),
        messagesByConversation: {},
        activeConversationId: 'conv-a',
      }),
    );

    render(<ChatView />);

    await user.click(screen.getByRole('button', { name: 'cite-conv-a' }));
    expect(openSource()).toContain('/src:conv-a/pdf');

    await user.click(screen.getByRole('button', { name: 'conv-b' }));
    expect(screen.queryByTitle('PDF viewer')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'cite-conv-b' }));
    expect(openSource()).toContain('/src:conv-b/pdf');

    await user.click(screen.getByRole('button', { name: 'conv-a' }));
    expect(openSource()).toContain('/src:conv-a/pdf');
  });

  it('keeps a closed source closed, and the same citation opens it again', async () => {
    const user = userEvent.setup();
    const { unmount } = render(<ChatView />);
    expect(screen.queryByTitle('PDF viewer')).not.toBeInTheDocument();

    const citation = screen.getByRole('button', { name: /^cite-/ });
    await user.click(citation);
    await user.click(citation);
    expect(openSource()).toContain('/src:conv-');

    await user.click(screen.getByRole('button', { name: 'Close source' }));
    expect(screen.queryByTitle('PDF viewer')).not.toBeInTheDocument();
    await user.click(citation);
    expect(openSource()).toContain('/src:conv-');

    await user.click(screen.getByRole('button', { name: 'Close source' }));
    unmount();
    render(<ChatView />); // a reload
    expect(screen.queryByTitle('PDF viewer')).not.toBeInTheDocument();
  });

  it('closes a source removed in the Library in every conversation, and only that one', async () => {
    const user = userEvent.setup();
    const stamp = new Date().toISOString();
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: ['a', 'b', 'c'].map((id) => ({ id, title: id, timestamp: stamp, messageCount: 0 })),
        messagesByConversation: {},
        selectedSourceByConversation: { a: 'src:pdf/gone', b: 'src:pdf/kept', c: 'src:pdf/gone' },
        activeConversationId: 'a',
      }),
    );
    render(<ChatView />);
    expect(openSource()).toContain('/src:pdf/gone/pdf');

    act(() => {
      window.dispatchEvent(new CustomEvent('rca-source-removed', { detail: 'src:pdf/gone' }));
    });

    expect(screen.queryByTitle('PDF viewer')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'c' }));
    expect(screen.queryByTitle('PDF viewer')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'b' }));
    expect(openSource()).toContain('/src:pdf/kept/pdf');
  });
});
