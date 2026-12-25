import type { Conversation, Conversations } from '../../hooks/useConversations';

type RecentQuestionsProps = {
  chats: Conversations;
  // The open conversation is marked only while its page is on screen.
  onAskPage: boolean;
  onOpen: () => void;
};

const askedAt = (conversation: Conversation) =>
  new Date(conversation.timestamp).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

/** The conversations, newest first, each under its first question. */
export function RecentQuestions({ chats, onAskPage, onOpen }: RecentQuestionsProps) {
  const asked = chats.conversations
    .filter((conversation) => conversation.messageCount > 0)
    .sort((left, right) => new Date(right.timestamp).getTime() - new Date(left.timestamp).getTime());

  return (
    <section aria-labelledby="recent-questions" className="recent">
      <h2 id="recent-questions">Recent questions</h2>
      {asked.length === 0 ? <p className="recent-empty">Questions you ask appear here.</p> : null}
      <ul>
        {asked.map((conversation) => (
          <li key={conversation.id}>
            <button
              aria-current={onAskPage && conversation.id === chats.active.id ? 'true' : undefined}
              className="recent-open"
              onClick={() => {
                chats.select(conversation.id);
                onOpen();
              }}
              title={`${conversation.title}\n${askedAt(conversation)}`}
              type="button"
            >
              {conversation.title}
            </button>
            <button
              aria-label={`Delete “${conversation.title}”`}
              className="recent-delete"
              // The answer on its way would have nowhere to go.
              disabled={conversation.id === chats.pendingConversationId}
              onClick={() => chats.remove(conversation.id)}
              title="Delete"
              type="button"
            >
              ×
            </button>
          </li>
        ))}
      </ul>
      {/* Always mounted, so a screen reader hears the change. */}
      <div className="recent-undo" role="status">
        {chats.lastDeleted ? (
          <>
            <span>Deleted “{chats.lastDeleted.title}”.</span>
            {/* The row that had the focus is gone. */}
            <button autoFocus key={chats.lastDeleted.id} onClick={chats.undoRemove} type="button">
              Undo
            </button>
          </>
        ) : null}
      </div>
    </section>
  );
}
