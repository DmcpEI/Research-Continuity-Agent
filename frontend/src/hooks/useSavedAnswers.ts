import { useCallback, useMemo } from 'react';
import { type QueryClient, useQuery, useQueryClient } from '@tanstack/react-query';
import { addEntry, getSavedAnswers, removeSavedAnswer, saveAnswer } from '../api/client';
import type { Message } from './useChat';
import { LABELS_KEY } from './useLabels';

const KEY = ['saved-answers'];
/** Said before a saved answer goes that something rests on. */
export const USED_ANSWER = ' What you use it in keeps only its question.';
const LONGEST = 500; // the most the server takes in one line

/** Reads again what is in the notebook, on its page and under the answers in Ask. */
export const refreshNotebook = (queryClient: QueryClient) =>
  Promise.all([KEY, ['notebook'], ['offers'], ['outlines'], LABELS_KEY].map((queryKey) => queryClient.invalidateQueries({ queryKey })));

/** The same after a change, as `onSettled`: a change that worked is done when it can be seen, and one that
 * failed is told at once, not when the list has been tried three times. */
export const refreshAfter = (queryClient: QueryClient) => (_: unknown, error: unknown) => {
  const read = refreshNotebook(queryClient);
  return error ? undefined : read;
};

/** The question that a message did not answer, in one line that can be searched and asked by itself. */
function toKeep(messages: readonly Message[], answerId: string) {
  const at = messages.findIndex(({ id }) => id === answerId);
  const question = messages.slice(0, Math.max(at, 0)).reverse().find(({ role }) => role !== 'system');
  if (question?.role !== 'user') {
    return undefined;
  }
  const readAs = messages[at].trace?.read_as;
  const asked = (typeof readAs === 'string' && readAs.trim()) || question.content.trim();
  const words = question.about ? `${asked} (about “${question.about.text}”)` : asked;
  return { title: words.slice(0, LONGEST).trim(), text: words.length > LONGEST ? words : '', askedAt: new Date(question.timestamp) };
}

/** Which answers of a conversation are in the notebook, and how to put one in or take it out. */
export function useSavedAnswers(conversationId: string, messages: readonly Message[] | undefined) {
  const queryClient = useQueryClient();
  const { data } = useQuery({ queryKey: KEY, queryFn: getSavedAnswers });
  const own = useMemo(() => data?.answers.filter((answer) => answer.conversation_id === conversationId) ?? [], [conversationId, data]);
  const savedIds = useMemo(() => new Set(own.map(({ message_id }) => message_id)), [own]);

  // Under each message that answered nothing: its question, when that is kept, from there or in the same words.
  const openQuestions = useMemo(() => {
    const kept = data?.questions ?? [];
    const found = new Map<string, string>();
    for (const { id, outcome } of kept.length > 0 ? messages ?? [] : []) {
      const words = outcome === 'not_found' ? toKeep(messages ?? [], id)?.title.replace(/\s+/g, ' ') : undefined;
      const one =
        kept.find(({ conversation_id, message_id }) => conversation_id === conversationId && message_id === id) ??
        kept.find(({ title }) => title === words);
      if (one) {
        found.set(id, one.id);
      }
    }
    return found;
  }, [conversationId, data, messages]);

  /** Keeps the question that this message did not answer, as RCA read it. */
  const keepQuestion = useCallback(
    async (answerId: string) => {
      const question = toKeep(messages ?? [], answerId);
      if (!question) {
        throw new Error('This question is no longer here.');
      }
      const { title, text, askedAt } = question;
      await addEntry({
        kind: 'question',
        title,
        text,
        asked_in: {
          conversation_id: conversationId,
          message_id: answerId,
          asked_at: Number.isNaN(askedAt.getTime()) ? undefined : askedAt.toISOString(),
        },
      });
      await refreshNotebook(queryClient);
    },
    [conversationId, messages, queryClient],
  );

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
        ? (await queryClient.fetchQuery({ queryKey: KEY, queryFn: getSavedAnswers })).answers.find(
            (one) => one.conversation_id === conversationId && one.message_id === answerId,
          )
        : undefined;
      if (saved) {
        const question = saved.has_tags ? 'Take this answer and its tags out of your notebook?' : 'Take this answer out of your notebook?';
        const lost = saved.is_used ? USED_ANSWER : '';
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
  return { savedIds, toggleSaved, keep, openQuestions, keepQuestion };
}
