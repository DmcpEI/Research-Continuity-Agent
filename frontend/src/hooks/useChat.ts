import { type Dispatch, type SetStateAction, useRef, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import {
  type AboutWords,
  type AnswerLength,
  type AnswerOutcome,
  type ApiCitation,
  type ApiChatMessage,
  type ChatStage,
  compareRuns,
  type NamedPaper,
  type RunsQuery,
  sendChat,
  type Scope,
} from '../api/client';
import { withWords } from '../components/chat/aboutWords';
import type { Choice } from '../components/chat/SourceChoice';
import { stripCitationMarkers } from '../components/chat/citations';
import { newId, withAnswer } from './savedConversations';

export type Message = {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  citations?: ApiCitation[];
  // Client-only: 'error' (the request failed) and 'stopped' (the user stopped it) carry no answer.
  outcome?: AnswerOutcome | 'error' | 'stopped';
  grounded?: boolean;
  // The model stopped at the token limit, so the answer may be incomplete.
  cutOff?: boolean;
  // The stored paper that a description in the question was read as.
  namedPaper?: NamedPaper | null;
  // Papers the question names that no stored title matches ("the GPT-4 paper").
  missingPapers?: string[];
  // What was asked of the user's runs, when code answered and not the model.
  runsQuery?: RunsQuery | null;
  // On a question: the only sources it was asked of. None: the whole library.
  sourceIds?: string[];
  // On a question: only papers, or only the user's notes.
  scope?: Scope;
  // On a question: the words of that one source it is about.
  about?: AboutWords;
  model?: string;
  trace?: Record<string, unknown> | null;
  timestamp: Date;
};

export type MessagesByConversation = Record<string, Message[]>;

// Builds before outcomes existed saved error bubbles with no outcome; their id prefix has always
// marked them, so it identifies them without guessing from the text.
export function isFailedRequest(message: Message): boolean {
  return (
    message.outcome === 'error' ||
    message.outcome === 'stopped' ||
    (message.outcome === undefined && message.id.startsWith('msg-error-'))
  );
}

// The turns the model sees as history. A failed request is not an answer, so neither it nor the
// question it failed on is sent; refusals are answers and stay. For a question asked `from` chosen
// sources, only turns asked of those: another one can hold facts of a paper that is not chosen.
export function toApiHistory(messages: Message[], from?: string[]): ApiChatMessage[] {
  let isInside = true;
  return messages
    .filter((message) => {
      if (from && message.role === 'user') {
        isInside = message.sourceIds !== undefined && message.sourceIds.every((id) => from.includes(id));
      }
      return isInside;
    })
    .filter((message, index, turns) => {
      if (message.role === 'system' || isFailedRequest(message)) {
        return false;
      }
      const next = turns.slice(index + 1).find((later) => later.role !== 'system');
      return !(message.role === 'user' && next !== undefined && isFailedRequest(next));
    })
    // Without passage ids: the model would copy them for passages it is not shown this time.
    // With how a question was read: "Shorter please" alone does not say what "it" is next.
    .map(({ role, content, about }, index, turns) => {
      const readAs = role === 'user' ? turns[index + 1]?.trace?.read_as : undefined;
      return {
        role: role as 'user' | 'assistant',
        content: withWords(stripCitationMarkers(content), about),
        ...(typeof readAs === 'string' && readAs.trim() ? { read_as: readAs } : {}),
      };
    });
}

type UseChatArgs = {
  conversationId?: string;
  activeModel?: string;
  answerLength?: AnswerLength;
  choice?: Choice;
  messagesByConversation: MessagesByConversation;
  setMessagesByConversation: Dispatch<SetStateAction<MessagesByConversation>>;
};

export function useChat({
  conversationId,
  activeModel,
  answerLength,
  choice = {},
  messagesByConversation,
  setMessagesByConversation,
}: UseChatArgs) {
  const key = conversationId ?? '__default__';
  const messages = messagesByConversation[key] ?? [];
  // The step the server is on and when the question was sent, for the pending block.
  const [stage, setStage] = useState<ChatStage | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  // The answer so far while the model writes it; dropped when the request ends.
  const [draft, setDraft] = useState('');
  const abortRef = useRef<AbortController | null>(null);

  const mutation = useMutation({
    mutationFn: ({
      query,
      cid,
      model,
      history,
      signal,
      length,
      from,
      scope,
      about,
    }: {
      query: string;
      cid?: string;
      model?: string;
      history: ApiChatMessage[];
      signal: AbortSignal;
      length?: AnswerLength;
      from?: string[];
      scope?: Scope;
      about?: AboutWords;
    }) =>
      sendChat(query, cid, model, history, {
        answerLength: length,
        sourceIds: from,
        scope,
        selection: about && { text: about.text, page: about.page, around: about.around },
        onStage: setStage,
        onToken: (text) => setDraft((previous) => previous + text),
        signal,
      }),
  });

  // Aborts the request in flight; the server stops at its next step.
  const stop = () => abortRef.current?.abort();

  /** `about`: words of a paper it is about; it is then asked of that paper only. */
  const send = async (query: string, of: Choice = choice, about?: AboutWords) => {
    const { sourceIds: from, scope }: Choice = about ? { sourceIds: [about.sourceId] } : of;
    const trimmed = query.trim();
    if (!trimmed) {
      return;
    }
    const model = activeModel;

    const now = new Date();
    const userMessage: Message = {
      id: newId('msg-user'),
      role: 'user',
      content: trimmed,
      ...(from ? { sourceIds: from } : {}),
      ...(scope ? { scope } : {}),
      ...(about ? { about } : {}),
      timestamp: now,
    };
    // Not the new question: the server gets it as the query, and the model would read it twice.
    const outboundHistory = toApiHistory(messages, from);

    setMessagesByConversation((previous) => ({
      ...previous,
      [key]: [...(previous[key] ?? []), userMessage],
    }));

    const controller = new AbortController();
    abortRef.current = controller;
    setStage(null);
    setDraft('');
    setStartedAt(Date.now());
    try {
      const response = await mutation.mutateAsync({
        query: trimmed,
        cid: conversationId,
        model,
        history: outboundHistory,
        signal: controller.signal,
        length: answerLength,
        from,
        scope,
        about,
      });
      const assistantMessage: Message = {
        id: newId('msg-assistant'),
        role: 'assistant',
        content: response.answer,
        citations: response.citations,
        outcome: response.outcome,
        grounded: response.grounded,
        cutOff: response.cut_off === true,
        namedPaper: response.named_paper,
        missingPapers: response.missing_papers,
        runsQuery: response.runs_query,
        model: response.model ?? model,
        trace: response.trace,
        timestamp: new Date(),
      };

      setMessagesByConversation((previous) => ({
        ...previous,
        [key]: withAnswer(previous[key] ?? [], assistantMessage, userMessage.id),
      }));

      return response;
    } catch (error) {
      const stopped = controller.signal.aborted;
      const errorMessage: Message = {
        id: newId('msg-error'),
        role: 'assistant',
        content: stopped ? 'You stopped this request.' : `I could not complete the request. ${String(error)}`,
        outcome: stopped ? 'stopped' : 'error',
        grounded: false,
        citations: [],
        model,
        trace: null,
        timestamp: new Date(),
      };

      setMessagesByConversation((previous) => ({
        ...previous,
        [key]: withAnswer(previous[key] ?? [], errorMessage, userMessage.id),
      }));
      throw error;
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
      setStage(null);
      setDraft('');
      setStartedAt(null);
    }
  };

  // Compares the runs again with what the user changed; the new answer takes the place of the old one.
  // Only of the last question: the library puts a changed turn at the end of the conversation.
  const compareAgain = async (answerId: string, query: RunsQuery, isWanted: () => boolean): Promise<string> => {
    const at = messages.findIndex((message) => message.id === answerId);
    const question = messages.slice(0, Math.max(at, 0)).reverse().find((message) => message.role === 'user');
    // A run picked by hand counts, also when the question was asked of other sources.
    const sourceIds = question?.sourceIds && [...new Set([...question.sourceIds, ...query.runs])];
    const response = await compareRuns(query, sourceIds);
    if (!isWanted()) {
      return answerId;
    }
    const readAs = messages[at]?.trace?.read_as;
    const answer: Message = {
      id: newId('msg-assistant'),
      role: 'assistant',
      content: response.answer,
      citations: response.citations,
      outcome: response.outcome,
      grounded: response.grounded,
      runsQuery: response.runs_query,
      trace: readAs ? { read_as: readAs } : null,
      timestamp: new Date(),
    };
    setMessagesByConversation((previous) => {
      const now = previous[key] ?? [];
      const isLast = [...now].reverse().find((message) => message.role !== 'system')?.id === answerId;
      return isLast ? { ...previous, [key]: now.map((message) => (message.id === answerId ? answer : message)) } : previous;
    });
    return answer.id;
  };

  // Removes a failed request and the question it failed on, and returns that question so the
  // caller can send it again. Returns undefined for anything that is not a failed request.
  const takeFailedQuestion = (errorId: string): Message | undefined => {
    const errorIndex = messages.findIndex((message) => message.id === errorId);
    if (errorIndex < 0 || !isFailedRequest(messages[errorIndex])) {
      return undefined;
    }
    const question = messages
      .slice(0, errorIndex)
      .reverse()
      .find((message) => message.role !== 'system');
    if (question?.role !== 'user') {
      return undefined;
    }
    const drop = new Set([errorId, question.id]);
    setMessagesByConversation((previous) => ({
      ...previous,
      [key]: (previous[key] ?? []).filter((message) => !drop.has(message.id)),
    }));
    return question;
  };

  return {
    messagesByConversation,
    messages,
    send,
    stop,
    stage,
    startedAt,
    draft,
    takeFailedQuestion,
    compareAgain,
    isLoading: mutation.isPending,
    error: mutation.error,
  };
}
