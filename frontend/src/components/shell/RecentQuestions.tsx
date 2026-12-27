import { useRef } from 'react';
import { Icon } from '../Icon';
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
  const restoredId = useRef<string | null>(null);
  const asked = chats.conversations
    .filter((conversation) => conversation.messageCount > 0)
    .sort((left, right) => new Date(right.timestamp).getTime() - new Date(left.timestamp).getTime());

  const undo = () => {
    restoredId.current = chats.lastDeleted?.id ?? null;
    chats.undoRemove();
  };

  return (
    <section aria-labelledby="recent-questions" className="recent">
      <h2 id="recent-questions">Recent questions</h2>
      {chats.reading === 'failed' ? (
        <p className="recent-empty" role="status">
          Your earlier questions cannot be read. Trying again…
        </p>
      ) : asked.length === 0 && chats.reading === 'done' ? (
        <p className="recent-empty">Questions you ask appear here.</p>
      ) : null}
      <ul>
        {asked.map((conversation) => (
          <li key={conversation.id}>
            <button
              aria-current={onAskPage && conversation.id === chats.active.id ? 'true' : undefined}
              className="recent-open"
              // The Undo button that had the focus is gone; go to what it gave back.
              ref={(button) => {
                if (button && restoredId.current === conversation.id) {
                  restoredId.current = null;
                  button.focus();
                }
              }}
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
              // The second click of a double-click lands on the row that moved up.
              onClick={(event) => {
                if (event.detail <= 1) {
                  chats.remove(conversation.id);
                }
              }}
              title="Delete"
              type="button"
            >
              <Icon name="close" />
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
            <button autoFocus key={chats.lastDeleted.id} onClick={undo} type="button">
              Undo
            </button>
          </>
        ) : null}
      </div>
    </section>
  );
}
