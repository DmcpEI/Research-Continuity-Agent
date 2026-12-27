import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { ApiError, type ConversationStates, deleteConversation, getConversations, keepConversation } from '../api/client';
import { readFromStorage, saveToStorage } from '../storage';
import {
  changeOf,
  type Confirmed,
  emptied,
  isRecord,
  makeConversation,
  merge,
  messagesOf,
  type Saved,
  toConfirmed,
  toConversation,
  toMessages,
  unconfirmed,
  withAdded,
} from './savedConversations';
import type { Message, MessagesByConversation } from './useChat';
import type { Conversation, Deletion, State } from './useConversations';

// What the library has not confirmed yet, and what is only of this browser: which conversation is
// open, and the paper beside it. Versions before step 67a kept all conversations here, in the same
// form; those are not confirmed either, so they are sent like any other.
const STORAGE_KEY = 'rca-conversations';
const TRY_AGAIN_MS = 5000;

const isRefusal = (error: unknown): boolean => error instanceof ApiError && error.status >= 400 && error.status < 500;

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

type Kept = Pick<State, 'conversations' | 'messagesByConversation' | 'selectedSourceByConversation' | 'deleted'> & {
  activeConversationId?: string;
  /** Copies from before step 67a. The library may have deleted those since; the rest is unsent. */
  oldIds: string[];
  /** Messages taken out here (asked again) that the library may still have. */
  takenOut: Record<string, string[]>;
  /** What the library had of a conversation that was changed here: the rest is not a change. */
  bases: Conversation[];
};

const toIds = (value: unknown): string[] | undefined =>
  Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : undefined;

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
    const seen = new Set<string>();
    const listed = saved.conversations
      .filter((item): item is Record<string, unknown> & { id: string } => isRecord(item) && typeof item.id === 'string')
      .filter(({ id }) => !seen.has(id) && seen.add(id)) // twice in the list, it would be sent without end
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
      deleted: (Array.isArray(saved.deleted) ? saved.deleted : [])
        .filter((item): item is Deletion => isRecord(item) && typeof item.id === 'string' && typeof item.key === 'string')
        .map(({ id, seen, key }) => ({ id, seen: toIds(seen) ?? [], key })),
      takenOut: Object.fromEntries(
        Object.entries(isRecord(saved.takenOut) ? saved.takenOut : {}).map(([id, ids]) => [id, toIds(ids) ?? []]),
      ),
      bases: (Array.isArray(saved.bases) ? saved.bases : [])
        .filter((item): item is Record<string, unknown> & { id: string } => isRecord(item) && typeof item.id === 'string')
        .map((item) => toConversation(item.id, item)),
      oldIds: toIds(saved.oldIds) ?? conversations.map(({ id }) => id),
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

/** The messages and deletions this browser holds, each under a key of its own. */
const partsOf = (kept: Pick<Kept, 'messagesByConversation' | 'deleted'> | null): string[] => [
  ...Object.entries(kept?.messagesByConversation ?? {}).flatMap(([id, messages]) =>
    messages.map((message) => partOf(id, message.id)),
  ),
  ...(kept?.deleted ?? []).flatMap((item) => [JSON.stringify(item), ...item.seen.map((messageId) => partOf(item.id, messageId))]),
];

const partOf = (id: string, messageId: string): string => JSON.stringify([id, messageId]);

type Start = { state: State; oldCopies: Map<string, Message[]>; known: Set<string>; takenOut: Map<string, Set<string>>; bases: Map<string, Conversation> };

function start(): Start {
  const kept = readKept();
  const oldCopies = new Map<string, Message[]>();
  const conversations: Conversation[] = [];
  const messagesByConversation: MessagesByConversation = { ...kept?.messagesByConversation };
  const selectedSourceByConversation = { ...kept?.selectedSourceByConversation };
  let activeId = kept?.activeConversationId;
  for (const conversation of kept?.conversations ?? []) {
    const messages = messagesByConversation[conversation.id] ?? [];
    const id = idToSend(conversation, messages);
    conversations.push({ ...conversation, id });
    if (kept?.oldIds.includes(conversation.id)) {
      oldCopies.set(id, messages);
    }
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
  const state = {
    conversations: first ? [first, ...conversations] : conversations,
    messagesByConversation,
    selectedSourceByConversation,
    activeConversationId: first?.id ?? (isHere ? activeId! : conversations[0].id),
    wantedId: isHere ? undefined : activeId,
    deleted: kept?.deleted ?? [],
    hidden: [],
  };
  const takenOut = new Map(Object.entries(kept?.takenOut ?? {}).map(([id, ids]) => [id, new Set(ids)]));
  const bases = new Map((kept?.bases ?? []).map((conversation) => [conversation.id, conversation]));
  return { state, oldCopies, known: new Set(partsOf(kept)), takenOut, bases };
}

/** Opens the conversation that was open here before, once the library has shown it. */
function withWantedOpen(state: State): State {
  const { conversations, activeConversationId, wantedId } = state;
  const isFound = messagesOf(state, activeConversationId).length === 0 && conversations.some(({ id }) => id === wantedId);
  return { ...state, wantedId: undefined, activeConversationId: isFound ? wantedId! : activeConversationId };
}

/** What this window has to keep in the browser. */
function ownPart(
  state: State,
  confirmed: Confirmed,
  oldCopies: ReadonlyMap<string, Message[]>,
  attempted: ReadonlyMap<string, ReadonlySet<string>>,
  bases: ReadonlyMap<string, Conversation>,
): Kept {
  const waiting = unconfirmed(state, confirmed);
  const saved = new Set(state.conversations.map(({ id }) => id));
  waiting.forEach(({ id }) => saved.delete(id));
  const empty = state.conversations.filter(
    ({ id }) => id === state.activeConversationId && messagesOf(state, id).length === 0 && !confirmed.has(id),
  );
  return {
    conversations: [...empty, ...waiting],
    messagesByConversation: Object.fromEntries(
      Object.entries(state.messagesByConversation).filter(([id]) => !saved.has(id)),
    ),
    selectedSourceByConversation: state.selectedSourceByConversation,
    activeConversationId: state.activeConversationId,
    deleted: state.deleted,
    takenOut: Object.fromEntries(
      waiting.flatMap(({ id }) => {
        const here = new Set(messagesOf(state, id).map((message) => message.id));
        const there = [...(confirmed.get(id)?.messages ?? []).map((message) => message.id), ...(attempted.get(id) ?? [])];
        const gone = there.filter((messageId) => !here.has(messageId));
        return gone.length > 0 ? [[id, gone]] : [];
      }),
    ),
    bases: waiting.flatMap(({ id }) => confirmed.get(id)?.conversation ?? bases.get(id) ?? []),
    oldIds: waiting.map(({ id }) => id).filter((id) => oldCopies.get(id) === messagesOf(state, id)),
  };
}

/** The own part, with what other windows of this browser put there meanwhile: all that is neither
 * in the library nor `known` to have been read or written by this window. It is theirs to take out,
 * or is sent the next time RCA is opened. */
function withOthers(own: Kept, state: State, confirmed: Confirmed, known: ReadonlySet<string>): Kept {
  const stored = readKept();
  const kept: Kept = { ...own, conversations: [...own.conversations], messagesByConversation: { ...own.messagesByConversation } };
  for (const conversation of stored?.conversations ?? []) {
    const { id } = conversation;
    const theirs = stored!.messagesByConversation[id] ?? [];
    const here = new Set([...messagesOf(state, id), ...(confirmed.get(id)?.messages ?? [])].map((message) => message.id));
    const added = theirs.filter((message) => !here.has(message.id) && !known.has(partOf(id, message.id)));
    if (added.length === 0) {
      continue;
    }
    const isMine = kept.conversations.some((item) => item.id === id);
    if (!isMine) {
      kept.conversations.push(conversation);
      kept.bases = [...kept.bases, ...stored!.bases.filter((item) => item.id === id)];
      // Asked on in a window of an earlier version, it is no old copy.
      if (stored!.oldIds.includes(id) && added.length === theirs.length) {
        kept.oldIds = [...kept.oldIds, id];
      }
    } else {
      kept.oldIds = kept.oldIds.filter((item) => item !== id);
    }
    kept.messagesByConversation[id] = isMine ? withAdded(kept.messagesByConversation[id] ?? [], added, theirs) : theirs;
  }
  kept.deleted = [...own.deleted, ...(stored?.deleted ?? []).filter((item) => !known.has(JSON.stringify(item)))];
  return kept;
}

/** The conversations of this window, kept in step with the library: what changes here is sent, and
 * what other windows did is read when this one is looked at again. */
export function useLibrary(pendingId: string | null) {
  const [{ state: first, oldCopies, known, takenOut, bases }] = useState(start);
  const [state, setState] = useState<State>(first);
  const [hasRead, setHasRead] = useState(false);
  const [isFailing, setFailing] = useState(false);
  const [isBrowserFull, setBrowserFull] = useState(false);
  const confirmed = useRef<Confirmed>(new Map());
  const [confirmations, setConfirmations] = useState(0);
  // What the library refused as it is: kept in the browser, and not sent again until it changes.
  const refused = useRef(new Map<string, Message[]>());
  // Messages sent whose reply never came: perhaps the library has them.
  const attempted = useRef(takenOut);
  // What the library could not take just now; the rest goes on, and it is tried again later.
  const skipped = useRef(new Set<string>());
  const now = useRef({ state, pendingId });
  now.current = { state, pendingId };
  const etag = useRef<string | null>(null);
  const isToRead = useRef(true);
  const isRunning = useRef(false);
  const timer = useRef<number>();
  const isGone = useRef(false);

  const look = useCallback(async () => {
    const found = await getConversations(etag.current);
    if (found) {
      const before = confirmed.current;
      const there = toConfirmed(found.conversations);
      confirmed.current = there;
      etag.current = found.etag;
      // At once: what is sent next is what the state then holds and the library does not.
      flushSync(() => setState((previous) => withWantedOpen(merge(previous, there, before, now.current.pendingId, attempted.current, bases))));
    }
  }, [bases]);

  const confirm = useCallback((id: string, saved?: Saved, states?: ConversationStates) => {
    const next = new Map(confirmed.current);
    if (saved) {
      next.set(id, saved);
    } else {
      next.delete(id);
    }
    confirmed.current = next;
    oldCopies.delete(id);
    attempted.current.delete(id);
    bases.delete(id);
    if (states && etag.current === states.before) {
      etag.current = states.after; // only this window changed anything: nothing to read again
    }
    setConfirmations((count) => count + 1);
  }, [oldCopies, bases]);

  const sendDeleted = useCallback(
    async (deletion: Deletion) => {
      const { id, ...what } = deletion;
      try {
        await deleteConversation(id, what);
      } catch (error) {
        if (!isRefusal(error)) {
          throw error;
        }
        // An ID the library cannot have, so there is nothing to delete.
      }
      confirm(id);
      // What another window asked since is still there, and was left out here until now.
      etag.current = null;
      isToRead.current = true;
      flushSync(() =>
        setState((previous) => ({ ...previous, deleted: previous.deleted.filter((item) => item !== deletion) })),
      );
    },
    [confirm],
  );

  const sendChanged = useCallback(
    async (current: State, conversation: Conversation) => {
      const { id } = conversation;
      const messages = messagesOf(current, id);
      const isNew = !confirmed.current.has(id);
      const change = changeOf(current, conversation, confirmed.current);
      const sent = change.messages as Message[];
      attempted.current.set(id, new Set([...(attempted.current.get(id) ?? []), ...sent.map((message) => message.id)]));
      try {
        const isOld = isNew && oldCopies.get(id) === messages;
        const states = await keepConversation(id, { ...change, is_old: isOld });
        // What was sent stands at the end there. When it does not here, the order is read again.
        const isInOrder = sent.every((message, index) => messages[messages.length - sent.length + index] === message);
        confirm(id, { conversation, messages }, isInOrder ? states : undefined);
      } catch (error) {
        const status = error instanceof ApiError ? error.status : 0;
        if (status === 404 && !isNew) {
          confirm(id); // deleted in another window, and asked on here: all of it is sent
        } else if (status === 410) {
          oldCopies.delete(id);
          // Asked on while this was sent, it is no old copy any more, and is sent again.
          flushSync(() => setState((previous) => (messagesOf(previous, id) === messages ? emptied(previous, id) : previous)));
        } else if (isRefusal(error)) {
          console.warn(`The library refused the conversation ${id}`, error);
          refused.current.set(id, messages);
          setConfirmations((count) => count + 1);
        } else {
          throw error;
        }
      }
    },
    [confirm, oldCopies],
  );

  /** Starts sending the next thing the library lacks; null when there is nothing. */
  const sendNext = useCallback((): Promise<void> | null => {
    const { state: current } = now.current;
    const isToSend = (id: string) => !skipped.current.has(id) && refused.current.get(id) !== messagesOf(current, id);
    const orSkip = (id: string, sending: Promise<void>) =>
      sending.catch((error) => {
        if (!(error instanceof ApiError)) {
          throw error; // the library cannot be reached at all
        }
        console.warn(`The library could not take the conversation ${id} now`, error);
        skipped.current.add(id);
      });
    const deleted = current.deleted.filter(({ id }) => !skipped.current.has(id));
    if (deleted.length > 0) {
      // All at once: a page that closes has no time for one after the other.
      return Promise.all(deleted.map((item) => orSkip(item.id, sendDeleted(item)))).then(() => undefined);
    }
    const next = unconfirmed(current, confirmed.current).find(({ id }) => isToSend(id));
    return next ? orSkip(next.id, sendChanged(current, next)) : null;
  }, [sendDeleted, sendChanged]);

  /** Reads the library when asked to, then sends what it lacks, one at a time. */
  const sync = useCallback(async () => {
    if (isRunning.current) {
      return; // what changed meanwhile is looked for again before it ends
    }
    isRunning.current = true;
    window.clearTimeout(timer.current);
    skipped.current.clear();
    try {
      for (let sending = null; !isGone.current && (isToRead.current || (sending = sendNext())); ) {
        if (isToRead.current) {
          isToRead.current = false;
          await look();
          setHasRead(true);
        } else {
          await sending;
        }
      }
      if (skipped.current.size > 0) {
        throw new Error(`${skipped.current.size} not taken`);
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
    isGone.current = false;
    window.addEventListener('focus', readAgain);
    document.addEventListener('visibilitychange', readAgain);
    return () => {
      isGone.current = true;
      window.removeEventListener('focus', readAgain);
      document.removeEventListener('visibilitychange', readAgain);
      window.clearTimeout(timer.current);
    };
  }, [sync]);

  useEffect(() => {
    const own = ownPart(state, confirmed.current, oldCopies, attempted.current, bases);
    setBrowserFull(!saveToStorage(STORAGE_KEY, JSON.stringify(withOthers(own, state, confirmed.current, known))));
    partsOf(own).forEach((part) => known.add(part));
  }, [state, confirmations, oldCopies, known, bases]);

  const isStuck = unconfirmed(state, confirmed.current).some(
    ({ id }) => isFailing || refused.current.get(id) === messagesOf(state, id),
  );
  const notSaved: 'browser' | 'nowhere' | null = !isStuck ? null : isBrowserFull ? 'nowhere' : 'browser';
  const reading: 'done' | 'failed' | 'running' = hasRead ? 'done' : isFailing ? 'failed' : 'running';
  return { state, setState, reading, notSaved };
}
