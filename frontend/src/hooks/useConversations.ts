import { createContext, type SetStateAction, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { flushSync } from 'react-dom';
import type { Message, MessagesByConversation } from './useChat';
import type { AboutWords, AnswerLength, Scope } from '../api/client';
import { withWords } from '../components/chat/aboutWords';
import type { Choice } from '../components/chat/SourceChoice';
import { makeConversation, NEW_TITLE, newId } from './savedConversations';
import { useLibrary } from './useLibrary';

export type Conversation = {
  id: string;
  // Made from its first question.
  title: string;
  // What the user calls it instead.
  name?: string;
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
  // Put in the question box when it is opened, to be sent from there.
  toType?: string;
};

export type State = {
  conversations: Conversation[];
  messagesByConversation: MessagesByConversation;
  selectedSourceByConversation: Record<string, string>;
  activeConversationId: string;
  // The one that was open here before, until the library has been read.
  wantedId?: string;
  // Deleted here, until the library knows.
  deleted: Deletion[];
  // Deleted a moment ago, oldest first, and still kept whole: Undo shows them again.
  hidden: (Deletion & { wasOpen: boolean })[];
};

/** A conversation, and the messages it showed when it was deleted. */
export type Deletion = { id: string; seen: string[]; key: string };

function titleFromQuestion(question: string): string {
  const trimmed = question.replace(/\s+/g, ' ').trim().replace(/[.!?]+$/, '');
  if (!trimmed) {
    return NEW_TITLE;
  }
  return trimmed.length > 56 ? `${trimmed.slice(0, 56)}...` : trimmed;
}

export const nameOf = ({ name, title }: Conversation): string => name ?? title;

const without = <T>(record: Record<string, T>, key: string): Record<string, T> =>
  Object.fromEntries(Object.entries(record).filter(([id]) => id !== key));

const isHidden = (state: State, id: string): boolean => state.hidden.some((item) => item.id === id);

/** What was deleted is, now that Undo is no longer offered. */
function withHiddenDeleted(state: State): State {
  if (state.hidden.length === 0) {
    return state;
  }
  const ids = state.hidden.map(({ id }) => id);
  return {
    ...state,
    conversations: state.conversations.filter(({ id }) => !ids.includes(id)),
    messagesByConversation: ids.reduce(without, state.messagesByConversation),
    selectedSourceByConversation: ids.reduce(without, state.selectedSourceByConversation),
    deleted: [...state.deleted, ...state.hidden.map(({ wasOpen: _, ...deletion }) => deletion)],
    hidden: [],
  };
}

/** Every conversation and which one is open. */
export function useConversations() {
  // The conversation waiting for an answer; one question runs at a time.
  const [pendingConversationId, setPendingConversationId] = useState<string | null>(null);
  const { state, setState, reading, notSaved } = useLibrary(pendingConversationId);

  // The window closes or reloads: Undo is gone. What is deleted is sent, or kept for the next time.
  useEffect(() => {
    const leave = () => flushSync(() => setState(withHiddenDeleted));
    window.addEventListener('pagehide', leave);
    return () => window.removeEventListener('pagehide', leave);
  }, [setState]);

  const conversations = useMemo(
    () =>
      state.conversations
        .filter(({ id }) => !state.hidden.some((item) => item.id === id))
        .map((conversation) => ({
          ...conversation,
          messageCount: state.messagesByConversation[conversation.id]?.length ?? 0,
        })),
    [state.conversations, state.messagesByConversation, state.hidden],
  );

  const { activeConversationId } = state;
  const active = conversations.find(({ id }) => id === activeConversationId) ?? conversations[0];

  const updateConversation = (id: string, change: Partial<Conversation>) =>
    setState((previous) => ({
      ...previous,
      wantedId: undefined,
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
    [setState],
  );

  const select = (id: string) => {
    setState((previous) => ({ ...withHiddenDeleted(previous), activeConversationId: id, wantedId: undefined }));
  };

  /** Opens an empty conversation, reusing one that has no messages yet; asked only of `sourceIds`,
   * the first question about the words `about`; `toType` stands in the question box. */
  const startNew = (sourceIds?: string[], about?: AboutWords, toType?: string) => {
    const fresh = { ...makeConversation(), sourceIds, about, toType };
    const empty = conversations.find(({ messageCount }) => messageCount === 0);
    setState(withHiddenDeleted);
    setState((previous) => ({
      ...previous,
      conversations: [
        empty ? { ...fresh, id: empty.id } : fresh,
        ...previous.conversations.filter(({ id }) => id !== empty?.id),
      ],
      activeConversationId: empty?.id ?? fresh.id,
      wantedId: undefined,
    }));
  };

  const remove = (id: string) =>
    setState((previous) => {
      if (isHidden(previous, id) || !previous.conversations.some((item) => item.id === id)) {
        return previous;
      }
      const wasOpen = id === previous.activeConversationId;
      const seen = (previous.messagesByConversation[id] ?? []).map((message) => message.id);
      const next = { ...previous, hidden: [...previous.hidden, { id, seen, key: newId('deletion'), wasOpen }] };
      if (!wasOpen) {
        return next;
      }
      // Never zero conversations: new messages would land in one that no list shows.
      const open = next.conversations.find((item) => !isHidden(next, item.id));
      const fresh = makeConversation();
      return open
        ? { ...next, activeConversationId: open.id }
        : { ...next, conversations: [fresh, ...next.conversations], activeConversationId: fresh.id };
    });

  // Not one that another window deleted too: there is nothing to give back.
  const lastHidden = state.hidden.filter(({ id }) => state.conversations.some((item) => item.id === id)).pop();

  /** Gives back the conversation deleted last; the one being read stays open. */
  const undoRemove = () => {
    if (lastHidden) {
      setState((previous) => ({
        ...previous,
        hidden: previous.hidden.filter(({ id }) => id !== lastHidden.id),
        activeConversationId: lastHidden.wasOpen ? lastHidden.id : previous.activeConversationId,
      }));
    }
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
      const note: Message = { id: newId('msg-system'), role: 'system', content, timestamp: new Date() };
      return { ...previous, [activeConversationId]: [...current, note] };
    });
  };

  /** Names a conversation after its first question and moves it to the top of the list. */
  const noteQuestion = (question: string, about?: AboutWords) => {
    setState(withHiddenDeleted);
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
    [activeConversationId, setState],
  );

  /** Closes a source that left the library in every conversation that had it open. */
  const forgetSource = useCallback(
    (removed: string) => {
      setState((previous) => ({
        ...previous,
        selectedSourceByConversation: Object.fromEntries(
          Object.entries(previous.selectedSourceByConversation).filter(([, sourceId]) => sourceId !== removed),
        ),
      }));
    },
    [setState],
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
    reading,
    notSaved,
    lastDeleted: state.conversations.find(({ id }) => id === lastHidden?.id) ?? null,
    /** Something is being typed: what was open here before is not opened over it. */
    stay: () => setState((previous) => (previous.wantedId ? { ...previous, wantedId: undefined } : previous)),
    select,
    startNew,
    remove,
    undoRemove,
    pickModel,
    pickAnswerLength: (answerLength: AnswerLength) => updateConversation(activeConversationId, { answerLength }),
    pickChoice: ({ sourceIds, scope }: Choice) => updateConversation(activeConversationId, { sourceIds, scope }),
    /** What the next question is about; nothing: the words are taken out again. */
    pickWords: (about: AboutWords | undefined) => updateConversation(activeConversationId, { about }),
    noteTyped: () => updateConversation(activeConversationId, { toType: undefined }),
    noteQuestion,
    /** Under a name of the user's own from now on; an empty one gives its first question back. */
    rename: (id: string, to: string) => {
      const conversation = conversations.find((item) => item.id === id);
      const typed = to.replace(/\s+/g, ' ').trim();
      const name = !typed || typed === conversation?.title ? undefined : typed;
      if (name !== conversation?.name) {
        updateConversation(id, { name });
      }
    },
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
