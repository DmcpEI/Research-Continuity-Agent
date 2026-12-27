import { type Conversation, nameOf } from '../../hooks/useConversations';
import { isFailedRequest, type Message, type MessagesByConversation } from '../../hooks/useChat';
import { withWords } from '../chat/aboutWords';
import { stripCitationMarkers } from '../chat/citations';
import { toSearched, toWords, withoutMarks } from '../notebook/matches';

/** Something said in a conversation, and the question it stands under. */
type Said = { questionId: string; text: string; searched: string };
export type SaidByConversation = Record<string, Said[]>;

export type Found = {
  conversation: Conversation;
  /** Where the words were said; nothing when only its name has them. */
  said?: Said;
};

const textOf = (message: Message): string =>
  message.role === 'user' ? withWords(message.content, message.about, Infinity) : withoutMarks(stripCitationMarkers(message.content));

type Prepared = Pick<Said, 'text' | 'searched'>;

// Preparing takes most of the time of a search, and a message never changes: a changed one is new.
const prepared = new WeakMap<Message, Prepared>();

function prepare(message: Message): Prepared {
  let found = prepared.get(message);
  if (!found) {
    const text = textOf(message);
    found = { text, searched: toSearched(text) };
    prepared.set(message, found);
  }
  return found;
}

/** The questions and answers of every conversation, ready to be searched. */
export function toSaid(messagesByConversation: MessagesByConversation): SaidByConversation {
  return Object.fromEntries(
    Object.entries(messagesByConversation).map(([id, messages]) => {
      let questionId = messages[0]?.id;
      return [
        id,
        messages.flatMap((message) => {
          if (message.role === 'user') {
            questionId = message.id;
          }
          if (message.role === 'system' || isFailedRequest(message)) {
            return [];
          }
          return [{ questionId, ...prepare(message) }];
        }),
      ];
    }),
  );
}

/** The conversations with every word in their name, questions or answers, each with the place that
 * has most of them. */
export function findConversations(search: string, conversations: Conversation[], said: SaidByConversation): Found[] {
  const words = toWords(search);
  return conversations.flatMap((conversation) => {
    const name = toSearched(nameOf(conversation));
    const missing = new Set(words.filter((word) => !name.includes(word)));
    let best: Said | undefined;
    let most = 0;
    for (const item of said[conversation.id] ?? []) {
      const found = words.filter((word) => item.searched.includes(word));
      found.forEach((word) => missing.delete(word));
      if (found.length > most) {
        best = item;
        most = found.length;
      }
    }
    // Found by its name: a place with only some of the words is not what was looked for.
    const isPlace = most === words.length || words.some((word) => !name.includes(word));
    return missing.size === 0 ? [{ conversation, said: isPlace ? best : undefined }] : [];
  });
}
