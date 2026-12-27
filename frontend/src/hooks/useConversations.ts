import { createContext, type SetStateAction, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { Message, MessagesByConversation } from './useChat';
import { type AboutWords, type AnswerLength, type Scope } from '../api/client';
import { MAX_AROUND, MAX_SELECTED, withWords } from '../components/chat/aboutWords';
import type { Choice } from '../components/chat/SourceChoice';
import { ANSWER_LENGTHS } from '../components/chat/answerLength';
import { saveToStorage } from '../storage';

export type Conversation = {
  id: string;
  title: string;
  timestamp: string;
  messageCount: number;
  // Picked for this conversation and sent with its questions; what Settings says without them.
  // Not `model`: earlier versions wrote there the model that answered, picked or not.
  pickedModel?: string;
  answerLength?: AnswerLength;
  // The only sources its questions are asked of; none means the whole library.
  sourceIds?: string[];
  // Or only papers, or only the user's notes.
  scope?: Scope;
  // Words selected in a paper that its next question is about.
  about?: AboutWords;
};

type State = {
  conversations: Conversation[];
  messagesByConversation: MessagesByConversation;
  selectedSourceByConversation: Record<string, string>;
  activeConversationId: string;
};

type Deleted = { conversation: Conversation; messages: Message[]; sourceId?: string; wasOpen: boolean };

const STORAGE_KEY = 'rca-conversations';

const NEW_TITLE = 'New conversation';

function makeConversation(): Conversation {
  const now = new Date();
  return {
    id: `conv-${now.getTime()}`,
    title: NEW_TITLE,
    timestamp: now.toISOString(),
    messageCount: 0,
  };
}

function titleFromQuestion(question: string): string {
  const trimmed = question.replace(/\s+/g, ' ').trim().replace(/[.!?]+$/, '');
  if (!trimmed) {
    return NEW_TITLE;
  }
  return trimmed.length > 56 ? `${trimmed.slice(0, 56)}...` : trimmed;
}

// Earlier builds seeded three made-up conversations and saved them like real ones. Drop exactly
// those (same id and title) while they are still empty; anything with messages stays.
const LEGACY_SEEDS: Record<string, string> = {
  'conv-1': 'Bin packing retrieval quality checks',
  'conv-2': 'Abstention calibration notes',
  'conv-3': 'Agent loop follow-up actions',
};

function dropLegacySeeds(
  conversations: Conversation[],
  messagesByConversation: Record<string, unknown[]>,
): Conversation[] {
  return conversations.filter(
    (conversation) =>
      LEGACY_SEEDS[conversation.id] !== conversation.title ||
      (messagesByConversation[conversation.id]?.length ?? 0) > 0,
  );
}

/** A saved choice of sources. One that names none is not "all": it stays a choice, and Ask says so. */
const toChoice = (value: unknown): string[] | undefined =>
  Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : undefined;

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/** Saved words of a paper; nothing when a part is missing or too long: the server would refuse the question. */
function toAbout(value: unknown): AboutWords | undefined {
  if (!isRecord(value)) {
    return undefined;
  }
  const { sourceId, text, page, around } = value;
  return typeof sourceId === 'string' &&
    typeof text === 'string' &&
    text.trim() &&
    text.length <= MAX_SELECTED &&
    Number.isInteger(page) &&
    (page as number) >= 1 &&
    typeof around === 'string' &&
    around.length <= MAX_AROUND
    ? { sourceId, text, page: page as number, around }
    : undefined;
}

const toScope = (value: unknown): Scope | undefined => (value === 'papers' || value === 'notes' ? value : undefined);

/** What this browser saved, or one empty conversation. Never throws: stored data is outside data. */
function loadState(): State {
  const first = makeConversation();
  const empty: State = {
    conversations: [first],
    messagesByConversation: {},
    selectedSourceByConversation: {},
    activeConversationId: first.id,
  };
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null');
    if (!isRecord(saved) || !Array.isArray(saved.conversations) || !isRecord(saved.messagesByConversation)) {
      return empty;
    }
    // Loading never deletes messages: they are kept even when no listed conversation is left.
    const messagesByConversation = Object.fromEntries(
      Object.entries(saved.messagesByConversation).map(([id, messages]) => [
        id,
        (Array.isArray(messages) ? messages : [])
          .filter((message): message is Message => isRecord(message) && typeof message.content === 'string')
          .map((message) => ({
            ...message,
            sourceIds: toChoice(message.sourceIds),
            scope: toChoice(message.sourceIds) ? undefined : toScope(message.scope), // never both: the server refuses that
            about: toAbout(message.about),
            timestamp: new Date(message.timestamp),
          })),
      ]),
    );
    const listed = saved.conversations
      .filter((item): item is Conversation => isRecord(item) && typeof item.id === 'string')
      .map((item) => ({
        ...item,
        title: typeof item.title === 'string' ? item.title : NEW_TITLE,
        pickedModel: typeof item.pickedModel === 'string' ? item.pickedModel : undefined,
        answerLength: ANSWER_LENGTHS.find((length) => length === item.answerLength),
        sourceIds: toChoice(item.sourceIds),
        scope: toChoice(item.sourceIds) ? undefined : toScope(item.scope), // never both: the server refuses that
        about: toAbout(item.about),
      }));
    const kept = dropLegacySeeds(listed, messagesByConversation);
    const conversations = kept.length > 0 ? kept : [first];
    const active = conversations.find(({ id }) => id === saved.activeConversationId) ?? conversations[0];
    return {
      conversations,
      messagesByConversation,
      selectedSourceByConversation: isRecord(saved.selectedSourceByConversation)
        ? (saved.selectedSourceByConversation as Record<string, string>)
        : {},
      activeConversationId: active.id,
    };
  } catch {
    return empty; // malformed JSON
  }
}

const without = <T>(record: Record<string, T>, key: string): Record<string, T> =>
  Object.fromEntries(Object.entries(record).filter(([id]) => id !== key));

/** Every conversation, which one is open, and the only place that saves them. */
export function useConversations() {
  const [state, setState] = useState<State>(loadState);
  // Set when the last save failed (browser storage full or blocked).
  const [storageFull, setStorageFull] = useState(false);
  // The conversation waiting for an answer; one question runs at a time.
  const [pendingConversationId, setPendingConversationId] = useState<string | null>(null);
  // What was deleted, oldest first, until something else is opened or asked.
  const [deleted, setDeleted] = useState<Deleted[]>([]);

  const conversations = useMemo(
    () =>
      state.conversations.map((conversation) => ({
        ...conversation,
        messageCount: state.messagesByConversation[conversation.id]?.length ?? 0,
      })),
    [state.conversations, state.messagesByConversation],
  );

  useEffect(() => {
    setStorageFull(!saveToStorage(STORAGE_KEY, JSON.stringify({ ...state, conversations })));
  }, [state, conversations]);

  const { activeConversationId } = state;
  const active = conversations.find(({ id }) => id === activeConversationId) ?? conversations[0];

  const updateConversation = (id: string, change: Partial<Conversation>) =>
    setState((previous) => ({
      ...previous,
      conversations: previous.conversations.map((conversation) =>
        conversation.id === id ? { ...conversation, ...change } : conversation,
      ),
    }));

  const setMessagesByConversation = useCallback(
    (action: SetStateAction<MessagesByConversation>) =>
      setState((previous) => ({
        ...previous,
        messagesByConversation: typeof action === 'function' ? action(previous.messagesByConversation) : action,
      })),
    [],
  );

  const select = (id: string) => {
    setDeleted([]);
    setState((previous) => ({ ...previous, activeConversationId: id }));
  };

  /** Opens an empty conversation, reusing one that has no messages yet; asked only of `sourceIds`,
   * the first question about the words `about`. */
  const startNew = (sourceIds?: string[], about?: AboutWords) => {
    setDeleted([]);
    const fresh = { ...makeConversation(), sourceIds, about };
    const empty = conversations.find(({ messageCount }) => messageCount === 0);
    setState((previous) => ({
      ...previous,
      conversations: [
        empty ? { ...fresh, id: empty.id } : fresh,
        ...previous.conversations.filter(({ id }) => id !== empty?.id),
      ],
      activeConversationId: empty?.id ?? fresh.id,
    }));
  };

  const remove = (id: string) => {
    const conversation = conversations.find((item) => item.id === id);
    if (!conversation) {
      return;
    }
    setDeleted((previous) => [
      ...previous,
      {
        conversation,
        messages: state.messagesByConversation[id] ?? [],
        sourceId: state.selectedSourceByConversation[id],
        wasOpen: id === activeConversationId,
      },
    ]);
    setState((previous) => {
      const left = previous.conversations.filter((item) => item.id !== id);
      // Never zero conversations: new messages would land in one that no list shows.
      const next = left.length > 0 ? left : [makeConversation()];
      return {
        conversations: next,
        messagesByConversation: without(previous.messagesByConversation, id),
        selectedSourceByConversation: without(previous.selectedSourceByConversation, id),
        activeConversationId: previous.activeConversationId === id ? next[0].id : previous.activeConversationId,
      };
    });
  };

  /** Gives back the conversation deleted last; the one being read stays open. */
  const undoRemove = () => {
    const last = deleted[deleted.length - 1];
    if (!last) {
      return;
    }
    const { conversation, messages, sourceId, wasOpen } = last;
    setDeleted((previous) => previous.slice(0, -1));
    setState((previous) => ({
      conversations: [conversation, ...previous.conversations],
      messagesByConversation: { ...previous.messagesByConversation, [conversation.id]: messages },
      selectedSourceByConversation: sourceId
        ? { ...previous.selectedSourceByConversation, [conversation.id]: sourceId }
        : previous.selectedSourceByConversation,
      activeConversationId: wasOpen ? conversation.id : previous.activeConversationId,
    }));
  };

  /** The model for this conversation from now on; Settings has the one for new ones. */
  const pickModel = (model: string) => {
    updateConversation(activeConversationId, { pickedModel: model });
    setMessagesByConversation((previous) => {
      const current = previous[activeConversationId] ?? [];
      const content = `Switched to ${model}`;
      const last = current[current.length - 1];
      if (current.length === 0 || (last.role === 'system' && last.content === content)) {
        return previous;
      }
      const note: Message = { id: `msg-system-${Date.now()}`, role: 'system', content, timestamp: new Date() };
      return { ...previous, [activeConversationId]: [...current, note] };
    });
  };

  /** Names a conversation after its first question and moves it to the top of the list. */
  const noteQuestion = (question: string, about?: AboutWords) => {
    setDeleted([]);
    updateConversation(activeConversationId, {
      timestamp: new Date().toISOString(),
      ...(active.messageCount === 0 ? { title: titleFromQuestion(withWords(question, about)) } : {}),
    });
  };

  const openSource = useCallback(
    (sourceId: string | null) =>
      setState((previous) => ({
        ...previous,
        selectedSourceByConversation: sourceId
          ? { ...previous.selectedSourceByConversation, [activeConversationId]: sourceId }
          : without(previous.selectedSourceByConversation, activeConversationId),
      })),
    [activeConversationId],
  );

  /** Closes a source that left the library in every conversation that had it open. */
  const forgetSource = useCallback(
    (removed: string) => {
      setDeleted((previous) =>
        previous.map((item) => (item.sourceId === removed ? { ...item, sourceId: undefined } : item)),
      );
      setState((previous) => ({
        ...previous,
        selectedSourceByConversation: Object.fromEntries(
          Object.entries(previous.selectedSourceByConversation).filter(([, sourceId]) => sourceId !== removed),
        ),
      }));
    },
    [],
  );

  return {
    conversations,
    active,
    messagesByConversation: state.messagesByConversation,
    setMessagesByConversation,
    openSourceId: state.selectedSourceByConversation[activeConversationId] ?? null,
    openSource,
    forgetSource,
    pendingConversationId,
    setPendingConversationId,
    storageFull,
    lastDeleted: deleted[deleted.length - 1]?.conversation ?? null,
    select,
    startNew,
    remove,
    undoRemove,
    pickModel,
    pickAnswerLength: (answerLength: AnswerLength) => updateConversation(activeConversationId, { answerLength }),
    pickChoice: ({ sourceIds, scope }: Choice) => updateConversation(activeConversationId, { sourceIds, scope }),
    /** What the next question is about; nothing: the words are taken out again. */
    pickWords: (about: AboutWords | undefined) => updateConversation(activeConversationId, { about }),
    noteQuestion,
  };
}

export type Conversations = ReturnType<typeof useConversations>;

/** For a page that is not drawn again with every answer (App.tsx), and still lists questions. */
export const ConversationsContext = createContext<Conversations | null>(null);

export function useSharedConversations(): Conversations {
  const chats = useContext(ConversationsContext);
  if (!chats) {
    throw new Error('No conversations are shared here');
  }
  return chats;
}
