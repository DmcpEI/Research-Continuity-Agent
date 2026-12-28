import type { KeptConversation, ConversationChange, AboutWords, Scope } from '../api/client';
import { ANSWER_LENGTHS } from '../components/chat/answerLength';
import { MAX_AROUND, MAX_SELECTED } from '../components/chat/aboutWords';
import { toRunsQuery } from '../components/chat/runsQuery';
import type { Message, MessagesByConversation } from './useChat';
import type { Conversation, State } from './useConversations';

// Conversations are kept in the library. This compares what a window shows with what the library
// confirmed, says what to send, and puts together what two windows did.

/** A conversation as the library confirmed it. The same objects are in the state until it changes. */
export type Saved = { conversation: Conversation; messages: Message[] };
export type Confirmed = ReadonlyMap<string, Saved>;

export const NEW_TITLE = 'New conversation';

/** A saved choice of sources. One that names none is not "all": it stays a choice, and Ask says so. */
const toChoice = (value: unknown): string[] | undefined =>
  Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : undefined;

export const isRecord = (value: unknown): value is Record<string, unknown> =>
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

/** Two windows opened together make theirs in the same millisecond. */
export const newId = (kind: string): string => `${kind}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

export function makeConversation(): Conversation {
  const now = new Date();
  return {
    id: newId('conv'),
    title: NEW_TITLE,
    timestamp: now.toISOString(),
    messageCount: 0,
  };
}

/** Messages from outside, as the app needs them: each with an id of its own. */
export function toMessages(value: unknown): Message[] {
  const seen = new Set<string>();
  return (Array.isArray(value) ? value : [])
    .filter((message): message is Message => isRecord(message) && typeof message.content === 'string')
    .map((message, index) => {
      const id = typeof message.id === 'string' && message.id && !seen.has(message.id) ? message.id : `${message.id}-${index}`;
      seen.add(id);
      return {
        ...message,
        id,
        sourceIds: toChoice(message.sourceIds),
        scope: toChoice(message.sourceIds) ? undefined : toScope(message.scope), // never both: the server refuses that
        about: toAbout(message.about),
        runsQuery: toRunsQuery(message.runsQuery),
        timestamp: new Date(message.timestamp),
      };
    });
}

export function toConversation(id: string, about: Record<string, unknown>): Conversation {
  return {
    ...about,
    id,
    title: typeof about.title === 'string' ? about.title : NEW_TITLE,
    name: typeof about.name === 'string' && about.name.trim() ? about.name : undefined,
    timestamp: typeof about.timestamp === 'string' ? about.timestamp : new Date(0).toISOString(),
    messageCount: 0, // counted when shown
    pickedModel: typeof about.pickedModel === 'string' ? about.pickedModel : undefined,
    answerLength: ANSWER_LENGTHS.find((length) => length === about.answerLength),
    sourceIds: toChoice(about.sourceIds),
    scope: toChoice(about.sourceIds) ? undefined : toScope(about.scope), // never both: the server refuses that
    about: toAbout(about.about),
  };
}

/** What the library sent. */
export const toConfirmed = (found: KeptConversation[]): Confirmed =>
  new Map(
    found.map(({ id, about, messages }) => [
      id,
      { conversation: toConversation(id, about), messages: toMessages(messages) },
    ]),
  );

const NONE: Message[] = []; // the same one each time: confirmed is told by identity

export const messagesOf = (state: State, id: string): Message[] => state.messagesByConversation[id] ?? NONE;

/** The question a message of the assistant answers. */
const questionOf = (messages: Message[], answer: Message): Message | undefined =>
  messages
    .slice(0, messages.indexOf(answer))
    .reverse()
    .find((message) => message.role === 'user');

/** With the answer under its question, also when another window asked something meanwhile. */
export function withAnswer(messages: Message[], answer: Message, questionId?: string): Message[] {
  const question = messages.findIndex((message) => message.id === questionId);
  const next = messages.findIndex((message, index) => index > question && message.role === 'user');
  const at = question < 0 || next < 0 ? messages.length : next;
  return [...messages.slice(0, at), answer, ...messages.slice(at)];
}

function isConfirmed(state: State, conversation: Conversation, confirmed: Confirmed): boolean {
  const before = confirmed.get(conversation.id);
  return before?.conversation === conversation && before.messages === messagesOf(state, conversation.id);
}

/** The conversations that hold something the library has not confirmed. One without a question is
 * none yet, but one whose only question was taken back is. One just deleted is not waited for. */
export const unconfirmed = (state: State, confirmed: Confirmed): Conversation[] =>
  state.conversations.filter(
    (conversation) =>
      !state.hidden.some(({ id }) => id === conversation.id) &&
      !isConfirmed(state, conversation, confirmed) &&
      (messagesOf(state, conversation.id).length > 0 || confirmed.has(conversation.id)),
  );

/** What the library has to know of a conversation: all of it, or only what changed since. */
export function changeOf(state: State, conversation: Conversation, confirmed: Confirmed): ConversationChange {
  const { id, messageCount: _, ...about } = conversation;
  const messages = messagesOf(state, id);
  const before = confirmed.get(id);
  if (!before) {
    return { about, messages, is_whole: true };
  }
  const known = new Set(before.messages.map((message) => message.id));
  const now = new Set(messages.map((message) => message.id));
  // An answer brings its question along, so they stay together when another window asked meanwhile.
  const sent = new Set(
    messages
      .filter((message) => !known.has(message.id))
      .flatMap((message) => [message.role === 'assistant' ? questionOf(messages, message) : undefined, message]),
  );
  return {
    // The name only when it was changed here: another window may have given one since.
    ...(before.conversation === conversation
      ? {}
      : { about: { ...about, name: before.conversation.name === about.name ? undefined : about.name ?? '' } }),
    messages: messages.filter((message) => sent.has(message)),
    removed: [...known].filter((messageId) => !now.has(messageId)),
  };
}

/** Without a conversation that another window deleted. The open one stays, empty, so what is being
 * typed in it does. */
export function emptied(state: State, id: string): State {
  const { [id]: _, ...messagesByConversation } = state.messagesByConversation;
  const { [id]: __, ...selectedSourceByConversation } = state.selectedSourceByConversation;
  return {
    ...state,
    conversations: state.conversations.flatMap((conversation) =>
      conversation.id !== id ? [conversation] : id === state.activeConversationId ? [{ ...makeConversation(), id }] : [],
    ),
    messagesByConversation,
    selectedSourceByConversation,
  };
}

/** The list with messages added that stand in `from`, each answer under its question. */
export const withAdded = (list: Message[], added: Message[], from: Message[]): Message[] =>
  added.reduce(
    (all, message) =>
      message.role === 'assistant' ? withAnswer(all, message, questionOf(from, message)?.id) : [...all, message],
    list,
  );

/** Whether two are called the same and have the same choices; one may come from the browser. */
const isSame = (one: Conversation, other: Conversation): boolean => {
  const asKept = (conversation: Conversation) =>
    JSON.stringify(
      Object.entries(conversation)
        .filter(([key, value]) => key !== 'messageCount' && value !== undefined)
        .sort(([a], [b]) => (a < b ? -1 : 1)),
    );
  return one === other || asKept(one) === asKept(other);
};

/** What a window shows after it looked at the library: what others did, and what of its own the
 * library does not have yet. `before` is what the library had confirmed until now, `attempted` the
 * messages it may have got without this window hearing so, `bases` what a conversation was in the
 * library before it was changed here, from before a reload. */
export function merge(
  state: State,
  found: Confirmed,
  before: Confirmed,
  pendingId: string | null,
  attempted: ReadonlyMap<string, ReadonlySet<string>> = new Map(),
  bases: ReadonlyMap<string, Conversation> = new Map(),
): State {
  let next = state;
  const messagesByConversation: MessagesByConversation = { ...state.messagesByConversation };
  const conversations: Conversation[] = [];
  for (const conversation of state.conversations) {
    const { id } = conversation;
    const mine = messagesOf(state, id);
    const was = before.get(id);
    const there = found.get(id);
    if (!there) {
      // Deleted elsewhere, unless there is something new in it, or an answer on its way.
      if (!was || !isConfirmed(state, conversation, before) || id === pendingId) {
        conversations.push(conversation);
      } else {
        next = emptied(next, id);
        delete messagesByConversation[id];
        conversations.push(...next.conversations.filter((item) => item.id === id));
      }
      continue;
    }
    // The question whose answer is on the way stays, also when it was deleted elsewhere meanwhile.
    const waiting = id === pendingId ? mine.filter((message) => message.role === 'user').pop() : undefined;
    const isTaken = waiting !== undefined && !there.messages.some((message) => message.id === waiting.id);
    if (isConfirmed(state, conversation, before) && !isTaken) {
      conversations.push(there.conversation);
      messagesByConversation[id] = there.messages;
      continue;
    }
    const known = new Set(was?.messages.map((message) => message.id));
    const now = new Set(mine.map((message) => message.id));
    const theirs = new Set(there.messages.map((message) => message.id));
    const kept = there.messages.filter(
      (message) => now.has(message.id) || !(known.has(message.id) || attempted.get(id)?.has(message.id)),
    );
    const added = mine.filter(
      (message) => !theirs.has(message.id) && (!known.has(message.id) || message === waiting),
    );
    // Of a copy this browser kept from before, the title and choices count when it was asked later.
    const base = was?.conversation ?? bases.get(id);
    const isMine = base ? !isSame(base, conversation) : conversation.timestamp > there.conversation.timestamp;
    const told = isMine ? conversation : there.conversation;
    const { name } = base && base.name !== conversation.name ? conversation : there.conversation;
    conversations.push(told.name === name ? told : { ...told, name });
    messagesByConversation[id] =
      kept.length === there.messages.length && added.length === 0
        ? there.messages
        : withAdded(kept, added, mine);
  }
  const listed = new Set(conversations.map(({ id }) => id));
  for (const [id, { conversation, messages }] of found) {
    if (!listed.has(id) && !state.deleted.some((item) => item.id === id)) {
      conversations.push(conversation);
      messagesByConversation[id] = messages;
      listed.add(id);
    }
  }
  return { ...next, conversations, messagesByConversation };
}
