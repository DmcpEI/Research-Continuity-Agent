import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { ApiError, type ConversationStates, deleteConversation, getConversations, keepConversation } from '../api/client';
import { readFromStorage, saveToStorage } from '../storage';
import {
  changeOf,
  type Confirmed,
  isRecord,
  merge,
  messagesOf,
  NEW_TITLE,
  type Saved,
  toConfirmed,
  toConversation,
  toMessages,
  unconfirmed,
} from './savedConversations';
import type { Message, MessagesByConversation } from './useChat';
import type { Conversation, State } from './useConversations';

// What the library has not confirmed yet, and what is only of this browser: which conversation is
// open, and the paper beside it. Versions before step 67a kept all conversations here, in the same
// form; those are not confirmed either, so they are sent like any other.
const STORAGE_KEY = 'rca-conversations';
const TRY_AGAIN_MS = 5000;

export function makeConversation(): Conversation {
  const now = new Date();
  return {
    // Two windows opened together make theirs in the same millisecond.
    id: `conv-${now.getTime()}-${Math.random().toString(36).slice(2, 8)}`,
    title: NEW_TITLE,
    timestamp: now.toISOString(),
    messageCount: 0,
  };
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

type Kept = Pick<State, 'conversations' | 'messagesByConversation' | 'selectedSourceByConversation' | 'deletedIds'> & {
  activeConversationId?: string;
};

/** What this browser holds. Never throws: stored data is outside data. */
function readKept(): Kept | null {
  try {
    const saved: unknown = JSON.parse(readFromStorage(STORAGE_KEY) ?? 'null');
    if (!isRecord(saved) || !Array.isArray(saved.conversations) || !isRecord(saved.messagesByConversation)) {
      return null;
    }
    // Reading never deletes messages: they are kept even when no listed conversation is left.
    const messagesByConversation = Object.fromEntries(
      Object.entries(saved.messagesByConversation).map(([id, messages]) => [id, toMessages(messages)]),
    );
    const listed = saved.conversations
      .filter((item): item is Record<string, unknown> & { id: string } => isRecord(item) && typeof item.id === 'string')
      .map((item) => toConversation(item.id, item));
    const conversations = dropLegacySeeds(listed, messagesByConversation);
    const activeId = saved.activeConversationId;
    const isListed = conversations.some(({ id }) => id === activeId);
    return {
      conversations,
      messagesByConversation,
      selectedSourceByConversation: isRecord(saved.selectedSourceByConversation)
        ? (saved.selectedSourceByConversation as Record<string, string>)
        : {},
      activeConversationId: typeof activeId === 'string' && !(activeId in LEGACY_SEEDS && !isListed) ? activeId : undefined,
      deletedIds: Array.isArray(saved.deletedIds) ? saved.deletedIds.filter((id) => typeof id === 'string') : [],
    };
  } catch {
    return null; // malformed JSON
  }
}

/** The id under which a conversation of this browser goes to the library. An empty one gets a new
 * one, or two windows would ask in the same; the ids of the seeds are the same in every browser. */
function idToSend({ id }: Conversation, messages: Message[]): string {
  if (messages.length === 0) {
    return makeConversation().id;
  }
  return id in LEGACY_SEEDS ? `${id}-${messages[0].id}` : id;
}

function loadState(): State {
  const kept = readKept();
  const conversations: Conversation[] = [];
  const messagesByConversation: MessagesByConversation = { ...kept?.messagesByConversation };
  const selectedSourceByConversation = { ...kept?.selectedSourceByConversation };
  let activeId = kept?.activeConversationId;
  for (const conversation of kept?.conversations ?? []) {
    const messages = messagesByConversation[conversation.id] ?? [];
    const id = idToSend(conversation, messages);
    conversations.push({ ...conversation, id });
    if (id !== conversation.id) {
      delete messagesByConversation[conversation.id];
      messagesByConversation[id] = messages;
      if (selectedSourceByConversation[conversation.id]) {
        selectedSourceByConversation[id] = selectedSourceByConversation[conversation.id];
      }
      activeId = activeId === conversation.id ? id : activeId;
    }
  }
  const isHere = conversations.some(({ id }) => id === activeId);
  // The open one is in the library: an empty one stands in its place until that has been read.
  const first = isHere || (conversations.length > 0 && !activeId) ? undefined : makeConversation();
  return {
    conversations: first ? [first, ...conversations] : conversations,
    messagesByConversation,
    selectedSourceByConversation,
    activeConversationId: first?.id ?? (isHere ? activeId! : conversations[0].id),
    wantedId: isHere ? undefined : activeId,
    deletedIds: kept?.deletedIds ?? [],
  };
}

/** The state with a conversation open that exists. */
function withOneOpen(state: State): State {
  const { conversations, messagesByConversation, activeConversationId, wantedId } = state;
  const isAsked = (messagesByConversation[activeConversationId]?.length ?? 0) > 0;
  const next = { ...state, wantedId: undefined };
  if (wantedId && !isAsked && conversations.some(({ id }) => id === wantedId)) {
    return { ...next, activeConversationId: wantedId };
  }
  if (conversations.some(({ id }) => id === activeConversationId)) {
    return next;
  }
  const first = makeConversation();
  return { ...next, conversations: [first, ...conversations], activeConversationId: first.id };
}

/** What this browser has to hold. What another window put there and this one never saw stays.
 * ponytail: two windows that both ask on in one conversation while the server is stopped keep only
 * the last one's; one key a window if that matters. */
function toKeep(state: State, confirmed: Confirmed): Kept {
  const known = new Set([...state.conversations.map(({ id }) => id), ...confirmed.keys(), ...state.deletedIds]);
  const other = readKept();
  const others = (other?.conversations ?? []).filter(
    ({ id }) => !known.has(id) && (other?.messagesByConversation[id]?.length ?? 0) > 0,
  );
  const sent = new Set(state.conversations.map(({ id }) => id));
  const mine = unconfirmed(state, confirmed);
  mine.forEach(({ id }) => sent.delete(id));
  const messagesByConversation = Object.fromEntries([
    ...others.map(({ id }) => [id, other!.messagesByConversation[id]] as const),
    ...Object.entries(state.messagesByConversation).filter(([id]) => !sent.has(id)),
  ]);
  const empty = state.conversations.filter(
    ({ id }) => id === state.activeConversationId && !state.messagesByConversation[id]?.length,
  );
  return {
    conversations: [...new Set([...empty, ...mine, ...others])],
    messagesByConversation,
    selectedSourceByConversation: state.selectedSourceByConversation,
    activeConversationId: state.activeConversationId,
    deletedIds: state.deletedIds,
  };
}

/** The conversations of this window, kept in step with the library: what changes here is sent, and
 * what other windows did is read when this one is looked at again. */
export function useLibrary(pendingId: string | null) {
  const [state, setState] = useState<State>(loadState);
  const [hasRead, setHasRead] = useState(false);
  const [isFailing, setFailing] = useState(false);
  const [isBrowserFull, setBrowserFull] = useState(false);
  const confirmed = useRef<Confirmed>(new Map());
  const [confirmations, setConfirmations] = useState(0);
  // What the library refused as it is: kept in the browser, and not sent again until it changes.
  const refused = useRef(new Map<string, Message[]>());
  // What the browser held at the start and nothing has happened to yet: copies from before.
  const loaded = useRef(new Map(Object.entries(state.messagesByConversation)));
  const now = useRef({ state, pendingId });
  now.current = { state, pendingId };
  const etag = useRef<string | null>(null);
  const isToRead = useRef(true);
  const isRunning = useRef(false);
  const timer = useRef<number>();

  const look = useCallback(async () => {
    const found = await getConversations(etag.current);
    if (found) {
      const before = confirmed.current;
      const there = toConfirmed(found.conversations);
      confirmed.current = there;
      etag.current = found.etag;
      // At once: what is sent next is what the state then holds and the library does not.
      flushSync(() => setState((previous) => withOneOpen(merge(previous, there, before, now.current.pendingId))));
    }
  }, []);

  const confirm = useCallback((states: ConversationStates, id: string, saved?: Saved) => {
    const next = new Map(confirmed.current);
    if (saved) {
      next.set(id, saved);
    } else {
      next.delete(id);
    }
    confirmed.current = next;
    loaded.current.delete(id);
    if (etag.current === states.before) {
      etag.current = states.after; // only this window changed anything: nothing to read again
    }
    setConfirmations((count) => count + 1);
  }, []);

  const sendDeleted = useCallback(
    async (id: string) => {
      confirm(await deleteConversation(id), id);
      flushSync(() =>
        setState((previous) => ({ ...previous, deletedIds: previous.deletedIds.filter((item) => item !== id) })),
      );
    },
    [confirm],
  );

  const sendChanged = useCallback(
    async (current: State, conversation: Conversation) => {
      const { id } = conversation;
      const messages = messagesOf(current, id);
      const isNew = !confirmed.current.has(id);
      try {
        const change = changeOf(current, conversation, confirmed.current);
        const isOld = isNew && loaded.current.get(id) === messages;
        confirm(await keepConversation(id, { ...change, is_old: isOld }), id, { conversation, messages });
      } catch (error) {
        const status = error instanceof ApiError ? error.status : 0;
        if (status === 404 && !isNew) {
          // Deleted in another window, and asked on here: all of it is sent.
          const next = new Map(confirmed.current);
          next.delete(id);
          confirmed.current = next;
        } else if (status === 410) {
          flushSync(() =>
            setState((previous) =>
              withOneOpen({
                ...previous,
                conversations: previous.conversations.filter((item) => item.id !== id),
                messagesByConversation: { ...previous.messagesByConversation, [id]: [] },
              }),
            ),
          );
        } else if (status >= 400 && status < 500) {
          console.warn(`The library refused the conversation ${id}`, error);
          refused.current.set(id, messages);
          setConfirmations((count) => count + 1);
        } else {
          throw error;
        }
      }
    },
    [confirm],
  );

  /** Starts sending the next thing the library lacks; null when there is nothing. */
  const sendNext = useCallback((): Promise<void> | null => {
    const { state: current } = now.current;
    if (current.deletedIds.length > 0) {
      return sendDeleted(current.deletedIds[0]);
    }
    const next = unconfirmed(current, confirmed.current).find(
      ({ id }) => refused.current.get(id) !== messagesOf(current, id),
    );
    return next ? sendChanged(current, next) : null;
  }, [sendDeleted, sendChanged]);

  /** Reads the library when asked to, then sends what it lacks, one at a time. */
  const sync = useCallback(async () => {
    if (isRunning.current) {
      return; // what changed meanwhile is looked for again before it ends
    }
    isRunning.current = true;
    window.clearTimeout(timer.current);
    try {
      for (let sending = null; isToRead.current || (sending = sendNext()); ) {
        if (isToRead.current) {
          isToRead.current = false;
          await look();
          setHasRead(true);
        } else {
          await sending;
        }
      }
      setFailing(false);
    } catch (error) {
      console.warn('The conversations are not in step with the library; trying again', error);
      isToRead.current = true;
      setFailing(true);
      // Not when the library is back: the user may be writing in the empty one by then.
      setState((previous) => (previous.wantedId ? { ...previous, wantedId: undefined } : previous));
      timer.current = window.setTimeout(() => void sync(), TRY_AGAIN_MS);
    } finally {
      isRunning.current = false;
    }
  }, [look, sendNext]);

  useEffect(() => {
    void sync();
  }, [state, sync]);

  useEffect(() => {
    const readAgain = () => {
      if (document.visibilityState !== 'hidden') {
        isToRead.current = true;
        void sync();
      }
    };
    window.addEventListener('focus', readAgain);
    document.addEventListener('visibilitychange', readAgain);
    return () => {
      window.removeEventListener('focus', readAgain);
      document.removeEventListener('visibilitychange', readAgain);
      window.clearTimeout(timer.current);
    };
  }, [sync]);

  useEffect(() => {
    setBrowserFull(!saveToStorage(STORAGE_KEY, JSON.stringify(toKeep(state, confirmed.current))));
  }, [state, confirmations]);

  const isStuck = unconfirmed(state, confirmed.current).some(
    ({ id }) => isFailing || refused.current.get(id) === messagesOf(state, id),
  );
  const notSaved: 'browser' | 'nowhere' | null = !isStuck ? null : isBrowserFull ? 'nowhere' : 'browser';
  const reading: 'done' | 'failed' | 'running' = hasRead ? 'done' : isFailing ? 'failed' : 'running';
  return { state, setState, reading, notSaved };
}
