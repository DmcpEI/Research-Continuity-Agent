import { useCallback, useEffect, useMemo, useState } from 'react';
import { ConversationList } from './ConversationList';
import { MessageThread } from './MessageThread';
import { ANSWER_LENGTHS } from './answerLength';
import { type Message, type MessagesByConversation, useChat } from '../../hooks/useChat';
import { useSources } from '../../hooks/useSources';
import { chatSuggestions } from './suggestions';
import { saveToStorage } from '../../storage';
import type { AnswerLength } from '../../api/client';

// What the status bar needs to follow the active conversation's model.
export type ConversationModels = {
  activeConversationId?: string;
  conversations?: Array<{ id: string; model?: string }>;
};

export type Conversation = {
  id: string;
  title: string;
  timestamp: string;
  messageCount: number;
  model?: string;
};

type ChatViewProps = {
  onCitationClick?: (sourceId: string | null) => void;
  onGraphFocusChange?: (sourceIds: string[]) => void;
  // The server's RCA_ANSWER_LENGTH (from /status), shown until the reader picks a length.
  defaultAnswerLength?: AnswerLength;
};

const STORAGE_KEY = 'rca-conversations';
const ANSWER_LENGTH_STORAGE_KEY = 'rca-answer-length';

// Null until the reader picks one: then questions carry no length and the server's default applies.
function storedAnswerLength(): AnswerLength | null {
  const stored = window.localStorage.getItem(ANSWER_LENGTH_STORAGE_KEY);
  return ANSWER_LENGTHS.find((length) => length === stored) ?? null;
}
const CHAT_MODEL_STORAGE_KEY = 'rca-current-chat-model';

type PersistedMessage = Omit<Message, 'timestamp'> & {
  timestamp: string;
};

type PersistedState = {
  conversations: Conversation[];
  messagesByConversation: Record<string, PersistedMessage[]>;
  selectedSourceByConversation?: Record<string, string>;
  activeConversationId: string;
};

type ChatModelSelectedEventDetail = {
  model: string;
};

type ChatModelActiveEventDetail = {
  model: string;
};

function makeConversationTitleFromQuery(query: string): string {
  const normalized = query.replace(/\s+/g, ' ').trim();
  if (!normalized) {
    return 'New conversation';
  }

  const trimmed = normalized.replace(/[.!?]+$/, '');
  return trimmed.length > 56 ? `${trimmed.slice(0, 56)}...` : trimmed;
}

function toPaperSourceId(sourceId: string): string {
  if (sourceId.startsWith('src:')) {
    return sourceId;
  }
  if (!sourceId.startsWith('chk:')) {
    return sourceId;
  }
  return sourceId.replace(/^chk:/, 'src:').replace(/:\d+$/, '');
}

function makeConversation(model?: string): Conversation {
  const now = new Date();
  return {
    id: `conv-${now.getTime()}`,
    title: 'New conversation',
    timestamp: now.toISOString(),
    messageCount: 0,
    model,
  };
}

// Earlier builds seeded three made-up conversations and saved them like real ones. Drop exactly
// those (same id and title) while they are still empty; anything with messages stays.
const LEGACY_SEEDS: Record<string, string> = {
  'conv-1': 'Bin packing retrieval quality checks',
  'conv-2': 'Abstention calibration notes',
  'conv-3': 'Agent loop follow-up actions',
};

export function dropLegacySeeds(
  conversations: Conversation[],
  messagesByConversation: Record<string, unknown[]>,
): Conversation[] {
  return conversations.filter(
    (conversation) =>
      LEGACY_SEEDS[conversation.id] !== conversation.title ||
      (messagesByConversation[conversation.id]?.length ?? 0) > 0,
  );
}

export function ChatView({ onCitationClick, onGraphFocusChange, defaultAnswerLength }: ChatViewProps) {
  const [conversations, setConversations] = useState<Conversation[]>(() => [makeConversation()]);
  // Set when the last save of the chat history failed (browser storage full or blocked).
  const [storageFull, setStorageFull] = useState(false);
  const [activeConversationId, setActiveConversationId] = useState<string>(() => conversations[0].id);
  const { data: sources, isSuccess: sourcesLoaded } = useSources();
  const [messagesByConversation, setMessagesByConversation] = useState<MessagesByConversation>({});
  const [answerLength, setAnswerLength] = useState<AnswerLength | null>(storedAnswerLength);
  const changeAnswerLength = (length: AnswerLength) => {
    setAnswerLength(length);
    saveToStorage(ANSWER_LENGTH_STORAGE_KEY, length);
  };
  const [selectedSourceByConversation, setSelectedSourceByConversation] = useState<
    Record<string, string>
  >({});
  const [isHydrated, setIsHydrated] = useState(false);
  const [pendingConversationId, setPendingConversationId] = useState<string | null>(null);

  const computedConversations = useMemo(
    () =>
      conversations.map((conversation) => ({
        ...conversation,
        messageCount: messagesByConversation[conversation.id]?.length ?? 0,
      })),
    [conversations, messagesByConversation],
  );

  const activeMessages = messagesByConversation[activeConversationId] ?? [];

  const activeConversation = computedConversations.find(
    (conversation) => conversation.id === activeConversationId,
  );
  const activeConversationModel =
    activeConversation?.model ?? window.localStorage.getItem(CHAT_MODEL_STORAGE_KEY) ?? undefined;

  const { send, stop, stage, startedAt, draft, takeFailedQuestion, isLoading } = useChat({
    conversationId: activeConversationId,
    activeModel: activeConversationModel,
    answerLength: answerLength ?? undefined,
    messagesByConversation,
    setMessagesByConversation,
  });

  const hasGlobalPending = pendingConversationId !== null;
  const isWaitingOnOtherConversation =
    pendingConversationId !== null && pendingConversationId !== activeConversationId;

  const activeSelectedSourceId = selectedSourceByConversation[activeConversationId] ?? null;

  const handleNewConversation = () => {
    const nextConversation = makeConversation(
      window.localStorage.getItem(CHAT_MODEL_STORAGE_KEY) ?? undefined,
    );
    setConversations((previous) => [nextConversation, ...previous]);
    setActiveConversationId(nextConversation.id);
  };

  const handleDeleteConversation = (conversationId: string) => {
    setConversations((previous) => previous.filter((conversation) => conversation.id !== conversationId));
    setMessagesByConversation((previous) => {
      const next = { ...previous };
      delete next[conversationId];
      return next;
    });
    setSelectedSourceByConversation((previous) => {
      const next = { ...previous };
      delete next[conversationId];
      return next;
    });

    const remaining = computedConversations.filter((conversation) => conversation.id !== conversationId);
    if (remaining.length === 0) {
      // Never leave zero conversations: the deleted one would stay active and new messages would
      // land in a conversation no list shows.
      handleNewConversation();
    } else if (conversationId === activeConversationId) {
      setActiveConversationId(remaining[0].id);
    }
  };

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) {
        return;
      }

      const parsed = JSON.parse(raw) as PersistedState;
      if (
        !Array.isArray(parsed.conversations) ||
        typeof parsed.messagesByConversation !== 'object' ||
        parsed.messagesByConversation === null
      ) {
        return;
      }

      // Loading never deletes messages: they are hydrated even when no listed conversation is left.
      const kept = dropLegacySeeds(parsed.conversations, parsed.messagesByConversation);
      if (kept.length > 0) {
        setConversations(kept);
      }

      const hydratedMessages = Object.fromEntries(
        Object.entries(parsed.messagesByConversation).map(([conversationKey, storedMessages]) => [
          conversationKey,
          (storedMessages ?? []).map((message) => ({
            ...message,
            timestamp: new Date(message.timestamp),
          })),
        ]),
      ) as MessagesByConversation;

      setMessagesByConversation(hydratedMessages);
      setSelectedSourceByConversation(parsed.selectedSourceByConversation ?? {});

      const nextActiveId = parsed.activeConversationId;
      if (kept.length > 0) {
        const hasActiveConversation = kept.some((conversation) => conversation.id === nextActiveId);
        setActiveConversationId(hasActiveConversation ? nextActiveId : kept[0].id);
      }
    } catch {
      // Ignore malformed localStorage payloads.
    } finally {
      setIsHydrated(true);
    }
  }, []);

  useEffect(() => {
    if (!isHydrated) {
      return;
    }

    const serializedMessages: Record<string, PersistedMessage[]> = Object.fromEntries(
      Object.entries(messagesByConversation).map(([conversationKey, messageList]) => [
        conversationKey,
        messageList.map((message) => ({
          ...message,
          timestamp: message.timestamp.toISOString(),
        })),
      ]),
    );

    const persistedState: PersistedState = {
      conversations: computedConversations,
      messagesByConversation: serializedMessages,
      selectedSourceByConversation,
      activeConversationId,
    };

    setStorageFull(!saveToStorage(STORAGE_KEY, JSON.stringify(persistedState)));
    // The event carries the conversations' models: after a failed save the stored copy is stale.
    window.dispatchEvent(
      new CustomEvent<ConversationModels>('rca-conversations-updated', {
        detail: {
          activeConversationId,
          conversations: computedConversations.map(({ id, model }) => ({ id, model })),
        },
      }),
    );
  }, [
    activeConversationId,
    computedConversations,
    isHydrated,
    messagesByConversation,
    selectedSourceByConversation,
  ]);

  useEffect(() => {
    if (!activeConversationId) {
      return;
    }

    const activeModel = computedConversations.find(
      (conversation) => conversation.id === activeConversationId,
    )?.model;

    if (!activeModel) {
      return;
    }

    saveToStorage(CHAT_MODEL_STORAGE_KEY, activeModel);
    window.dispatchEvent(
      new CustomEvent<ChatModelActiveEventDetail>('rca-chat-active-model', {
        detail: { model: activeModel },
      }),
    );
  }, [activeConversationId, computedConversations]);

  useEffect(() => {
    onCitationClick?.(activeSelectedSourceId);
  }, [activeSelectedSourceId, onCitationClick]);

  useEffect(() => {
    const citedSourceIds = activeMessages
      .filter((message) => message.role === 'assistant')
      .flatMap((message) => [
        ...(message.activeSourceIds ?? []),
        ...(message.citations?.map((citation) => citation.source_id) ?? []),
      ]);

    const focusSourceIds = Array.from(
      new Set(
        [activeSelectedSourceId, ...citedSourceIds].filter(
          (sourceId): sourceId is string => Boolean(sourceId),
        ),
      ),
    );

    onGraphFocusChange?.(focusSourceIds);
  }, [activeMessages, activeSelectedSourceId, onGraphFocusChange]);

  // Stable between renders, so the memoised answers do not re-render for every draft token.
  const handleCitationClick = useCallback(
    (sourceId: string) => {
      const normalizedSourceId = toPaperSourceId(sourceId);
      setSelectedSourceByConversation((previous) => ({
        ...previous,
        [activeConversationId]: normalizedSourceId,
      }));
      onCitationClick?.(normalizedSourceId);
    },
    [activeConversationId, onCitationClick],
  );

  const handleSend = async (query: string) => {
    if (hasGlobalPending && isWaitingOnOtherConversation) {
      return;
    }

    const now = new Date();
    const currentModel = window.localStorage.getItem(CHAT_MODEL_STORAGE_KEY) ?? undefined;

    setConversations((previous) =>
      previous.map((conversation) =>
        conversation.id === activeConversationId
          ? {
              ...conversation,
              model: currentModel,
            }
          : conversation,
      ),
    );

    if (activeConversation && activeConversation.messageCount === 0) {
      setConversations((previous) =>
        previous.map((conversation) =>
          conversation.id === activeConversationId
            ? {
                ...conversation,
                title: makeConversationTitleFromQuery(query),
                timestamp: now.toISOString(),
              }
            : conversation,
        ),
      );
    } else {
      setConversations((previous) =>
        previous.map((conversation) =>
          conversation.id === activeConversationId
            ? {
                ...conversation,
                timestamp: now.toISOString(),
              }
            : conversation,
        ),
      );
    }

    setPendingConversationId(activeConversationId);
    try {
      const response = await send(query, currentModel);
      if (response?.model) {
        saveToStorage(CHAT_MODEL_STORAGE_KEY, response.model);
        setConversations((previous) =>
          previous.map((conversation) =>
            conversation.id === activeConversationId
              ? {
                  ...conversation,
                  model: response.model,
                }
              : conversation,
          ),
        );
      }
    } finally {
      setPendingConversationId((current) =>
        current === activeConversationId ? null : current,
      );
    }
  };

  const handleRetry = (errorId: string) => {
    // Check the lock first: once taken out, the question would otherwise be lost.
    if (hasGlobalPending) {
      return;
    }
    const question = takeFailedQuestion(errorId);
    if (question) {
      // A second failure appends a new error bubble, so there is nothing more to do here.
      handleSend(question).catch(() => undefined);
    }
  };

  useEffect(() => {
    const handler = (event: Event) => {
      const customEvent = event as CustomEvent<ChatModelSelectedEventDetail>;
      const model = customEvent.detail?.model;
      if (!model || !activeConversationId) {
        return;
      }

      setConversations((previous) =>
        previous.map((conversation) =>
          conversation.id === activeConversationId ? { ...conversation, model } : conversation,
        ),
      );

      setMessagesByConversation((previous) => {
        const current = previous[activeConversationId] ?? [];
        const last = current[current.length - 1];
        if (last?.role === 'system' && last.content === `Switched to ${model}`) {
          return previous;
        }

        if (current.length === 0) {
          return previous;
        }

        return {
          ...previous,
          [activeConversationId]: [
            ...current,
            {
              id: `msg-system-${Date.now()}`,
              role: 'system',
              content: `Switched to ${model}`,
              timestamp: new Date(),
            },
          ],
        };
      });
    };

    window.addEventListener('rca-chat-model-selected', handler as EventListener);
    return () => window.removeEventListener('rca-chat-model-selected', handler as EventListener);
  }, [activeConversationId]);

  useEffect(() => {
    if (!isHydrated || computedConversations.length === 0) {
      return;
    }

    const hasActiveConversation = computedConversations.some(
      (conversation) => conversation.id === activeConversationId,
    );
    if (!hasActiveConversation) {
      setActiveConversationId(computedConversations[0].id);
    }
  }, [activeConversationId, computedConversations, isHydrated]);

  useEffect(() => {
    window.dispatchEvent(
      new CustomEvent('rca-chat-loading', {
        detail: { isLoading: hasGlobalPending },
      }),
    );
  }, [hasGlobalPending]);

  return (
    <section className="chat-view" aria-label="Chat workspace">
      <ConversationList
        activeConversationId={activeConversationId}
        conversations={computedConversations}
        onConversationDelete={handleDeleteConversation}
        onConversationSelect={setActiveConversationId}
        onNewConversation={handleNewConversation}
      />
      <MessageThread
        conversationId={activeConversationId}
        // The pending block and Stop belong to the conversation that is waiting.
        isLoading={isLoading && pendingConversationId === activeConversationId}
        messages={activeMessages}
        onCitationClick={handleCitationClick}
        onSend={handleSend}
        onRetry={handleRetry}
        stage={stage}
        startedAt={startedAt}
        draft={draft}
        onStop={stop}
        answerLength={answerLength ?? defaultAnswerLength ?? 'balanced'}
        onAnswerLengthChange={changeAnswerLength}
        inputDisabledReason={
          isWaitingOnOtherConversation
            ? 'Waiting for response in another conversation.'
            : null
        }
        showWelcomeEmptyState={Boolean(activeConversation && activeConversation.messageCount === 0)}
        suggestions={chatSuggestions(sources ?? [])}
        libraryEmpty={sourcesLoaded && (sources ?? []).length === 0}
        notice={
          storageFull
            ? 'Chat history is full, so new messages will be lost when the page reloads. Delete old conversations to make room.'
            : null
        }
      />
    </section>
  );
}
