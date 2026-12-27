import { useCallback, useMemo } from 'react';
import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query';
import { getSavedAnswers, removeSavedAnswer, saveAnswer } from '../api/client';
import type { Message } from './useChat';

const KEY = ['saved-answers'];

/** Reads again what is in the notebook, on its page and under the answers in Ask. */
export const refreshNotebook = (queryClient: QueryClient) =>
  Promise.all([KEY, ['notebook']].map((queryKey) => queryClient.invalidateQueries({ queryKey })));

/** Which answers of a conversation are in the notebook, and how to put one in or take it out. */
export function useSavedAnswers(conversationId: string, messages: readonly Message[] | undefined) {
  const queryClient = useQueryClient();
  const { data } = useQuery({ queryKey: KEY, queryFn: getSavedAnswers });
  const own = useMemo(() => data?.filter((answer) => answer.conversation_id === conversationId) ?? [], [conversationId, data]);
  const savedIds = useMemo(() => new Set(own.map(({ message_id }) => message_id)), [own]);

  /** Its ID in the notebook; saved before or not. */
  const keep = useCallback(
    async (answerId: string): Promise<string> => {
      const at = messages?.findIndex(({ id }) => id === answerId) ?? -1;
      if (!messages || at < 0) {
        throw new Error('This answer is no longer here.');
      }
      const question = messages.slice(0, at).reverse().find(({ role }) => role !== 'system');
      const { id } = await saveAnswer({
        conversation_id: conversationId,
        question: question?.role === 'user' ? question : null,
        answer: messages[at],
      });
      return id;
    },
    [conversationId, messages],
  );

  const toggleSaved = useCallback(
    async (answerId: string) => {
      const isShownSaved = own.some(({ message_id }) => message_id === answerId);
      // As it is now: another window may have given it tags, or taken it out.
      const saved = isShownSaved
        ? (await queryClient.fetchQuery({ queryKey: KEY, queryFn: getSavedAnswers })).find(
            (one) => one.conversation_id === conversationId && one.message_id === answerId,
          )
        : undefined;
      if (saved) {
        const question = saved.has_tags ? 'Take this answer and its tags out of your notebook?' : 'Take this answer out of your notebook?';
        const lost = saved.is_used ? ' What you use it in keeps only its question.' : '';
        if ((saved.has_tags || lost) && !window.confirm(question + lost)) {
          return;
        }
        await removeSavedAnswer(saved.id);
      } else if (!isShownSaved) {
        await keep(answerId);
      }
      await refreshNotebook(queryClient);
    },
    [conversationId, keep, own, queryClient],
  );
  return { savedIds, toggleSaved, keep };
}
