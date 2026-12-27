import { useCallback, useMemo } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { getSavedAnswers, removeSavedAnswer, saveAnswer } from '../api/client';
import type { Message } from './useChat';

const KEY = ['saved-answers'];

/** Which answers of a conversation are in the notebook, and how to put one in or take it out. */
export function useSavedAnswers(conversationId: string, messages: readonly Message[] | undefined) {
  const queryClient = useQueryClient();
  const { data } = useQuery({ queryKey: KEY, queryFn: getSavedAnswers });
  const own = useMemo(() => data?.filter((answer) => answer.conversation_id === conversationId) ?? [], [conversationId, data]);
  const savedIds = useMemo(() => new Set(own.map(({ message_id }) => message_id)), [own]);

  const toggleSaved = useCallback(
    async (answerId: string) => {
      const saved = own.find(({ message_id }) => message_id === answerId);
      const at = messages?.findIndex(({ id }) => id === answerId) ?? -1;
      if (saved) {
        if (saved.has_tags && !window.confirm('Take this answer and its tags out of your notebook?')) {
          return;
        }
        await removeSavedAnswer(saved.id);
      } else if (messages && at >= 0) {
        const question = messages.slice(0, at).reverse().find(({ role }) => role !== 'system');
        await saveAnswer({
          conversation_id: conversationId,
          question: question?.role === 'user' ? question : null,
          answer: messages[at],
        });
      }
      await Promise.all([KEY, ['notebook']].map((queryKey) => queryClient.invalidateQueries({ queryKey })));
    },
    [conversationId, messages, own, queryClient],
  );
  return { savedIds, toggleSaved };
}
