import { useCallback, useState } from 'react';
import { MessageThread } from './MessageThread';
import { SourcePanel } from '../viewer/SourcePanel';
import { useChat } from '../../hooks/useChat';
import type { Conversations } from '../../hooks/useConversations';
import { useSources } from '../../hooks/useSources';
import type { OpenPassage, OpenSource } from '../viewer/openPassage';
import { chatSuggestions, displayTitle } from './suggestions';
import type { AnswerLength } from '../../api/client';

type ChatViewProps = {
  chats: Conversations;
  // The length set in Settings (from /status), shown until this conversation has one of its own.
  defaultAnswerLength?: AnswerLength;
};

export function ChatView({ chats, defaultAnswerLength }: ChatViewProps) {
  const { active, pendingConversationId, openSource, openSourceId } = chats;
  const { data: sources, isSuccess: sourcesLoaded } = useSources();

  // Which passage each conversation has open. Not saved: after a reload the paper opens as a whole.
  const [passages, setPassages] = useState<Record<string, { sourceId: string; passage?: OpenPassage }>>({});
  const openCited = useCallback<OpenSource>(
    (sourceId, passage) => {
      openSource(sourceId);
      setPassages((previous) => ({ ...previous, [active.id]: { sourceId, passage } }));
    },
    [active.id, openSource],
  );
  const cited = passages[active.id];
  const openTitle = sources?.find(({ id }) => id === openSourceId)?.title;

  const { send, stop, stage, startedAt, draft, takeFailedQuestion, isLoading } = useChat({
    conversationId: active.id,
    activeModel: active.model,
    answerLength: active.answerLength,
    messagesByConversation: chats.messagesByConversation,
    setMessagesByConversation: chats.setMessagesByConversation,
  });

  const waitingElsewhere = pendingConversationId !== null && pendingConversationId !== active.id;

  const handleSend = async (query: string) => {
    if (waitingElsewhere) {
      return;
    }
    const conversationId = active.id;
    chats.noteQuestion(query);
    chats.setPendingConversationId(conversationId);
    try {
      const response = await send(query);
      if (response?.model) {
        chats.noteModel(conversationId, response.model);
      }
    } finally {
      chats.setPendingConversationId((current) => (current === conversationId ? null : current));
    }
  };

  const handleRetry = (errorId: string) => {
    // Check the lock first: once taken out, the question would otherwise be lost.
    if (pendingConversationId !== null) {
      return;
    }
    const question = takeFailedQuestion(errorId);
    if (question) {
      // A second failure appends a new error bubble, so there is nothing more to do here.
      handleSend(question).catch(() => undefined);
    }
  };

  return (
    <section className="chat-view" aria-label="Ask">
      <MessageThread
        conversationId={active.id}
        // The pending block and Stop belong to the conversation that is waiting.
        isLoading={isLoading && pendingConversationId === active.id}
        messages={chats.messagesByConversation[active.id] ?? []}
        onCitationClick={openCited}
        onSend={handleSend}
        onRetry={handleRetry}
        stage={stage}
        startedAt={startedAt}
        draft={draft}
        onStop={stop}
        answerLength={active.answerLength ?? defaultAnswerLength ?? 'balanced'}
        onAnswerLengthChange={chats.pickAnswerLength}
        inputDisabledReason={waitingElsewhere ? 'Another question is still being answered. You can ask this one when it is done.' : null}
        showWelcomeEmptyState={active.messageCount === 0}
        suggestions={chatSuggestions(sources ?? [])}
        sourceCount={sources?.length}
        libraryEmpty={sourcesLoaded && (sources ?? []).length === 0}
        notice={
          chats.storageFull
            ? 'Chat history is full, so new messages will be lost when the page reloads. Delete old conversations to make room.'
            : null
        }
      />
      {openSourceId ? (
        <SourcePanel
          onClose={() => openSource(null)}
          passage={cited?.sourceId === openSourceId ? cited.passage : undefined}
          sourceId={openSourceId}
          title={openTitle && displayTitle(openTitle)}
        />
      ) : null}
    </section>
  );
}
