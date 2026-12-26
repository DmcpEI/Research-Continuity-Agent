import type { Conversation } from '../../hooks/useConversations';
import { isFailedRequest, type MessagesByConversation } from '../../hooks/useChat';
import { withWords } from '../chat/aboutWords';
import { toSourceId } from '../chat/citations';

export type AskedQuestion = { conversationId: string; messageId: string; text: string; at: Date; isRefused: boolean };

/** The questions about one paper, newest first: those whose answer cites it, or asked only of it.
 * A refusal names the passages it looked at, which does not make it a question about their paper. */
export function questionsAbout(
  sourceId: string,
  conversations: Conversation[],
  messagesByConversation: MessagesByConversation,
): AskedQuestion[] {
  return conversations
    .flatMap(({ id: conversationId }) => {
      const messages = (messagesByConversation[conversationId] ?? []).filter(({ role }) => role !== 'system');
      return messages.flatMap((question, index) => {
        const answer = messages[index + 1];
        if (question.role !== 'user' || answer?.role !== 'assistant' || isFailedRequest(answer)) {
          return [];
        }
        // Saved by this browser, perhaps by an older version: anything may be in the list.
        const citations = Array.isArray(answer.citations) ? answer.citations : [];
        const isRefused = answer.outcome === 'not_found';
        const isCited = !isRefused && citations.some(
          (citation) => typeof citation?.source_id === 'string' && toSourceId(citation.source_id) === sourceId,
        );
        const isAskedOfIt = question.sourceIds?.length === 1 && question.sourceIds[0] === sourceId;
        const { id: messageId, timestamp: at } = question;
        const text = withWords(question.content, question.about, 80);
        return isCited || isAskedOfIt
          ? [{ conversationId, messageId, text, at, isRefused }]
          : [];
      });
    })
    .sort((left, right) => (right.at.getTime() || 0) - (left.at.getTime() || 0));
}
