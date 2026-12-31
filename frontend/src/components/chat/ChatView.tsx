import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { citeText } from './citations';
import { MessageThread } from './MessageThread';
import { toOpenPassage } from './PassageNotes';
import { PassagesPanel } from './PassagesPanel';
import type { Choice } from './SourceChoice';
import { toEntryId, useShowInNotebook } from '../entries/entries';
import { SourcePanel } from '../viewer/SourcePanel';
import { useChat } from '../../hooks/useChat';
import type { Conversations } from '../../hooks/useConversations';
import { useIsWide } from '../../hooks/useIsWide';
import { useSavedAnswers } from '../../hooks/useSavedAnswers';
import { useSources } from '../../hooks/useSources';
import { readFromStorage, saveToStorage } from '../../storage';
import type { OpenPassage, OpenSource } from '../viewer/openPassage';
import { chatSuggestions, displayTitle } from './suggestions';
import type { AboutWords, AnswerLength } from '../../api/client';

const PANEL_KEY = 'rca-passages-panel';

type ChatViewProps = {
  chats: Conversations;
  // The length set in Settings (from /status), shown until this conversation has one of its own.
  defaultAnswerLength?: AnswerLength;
  /** The two ways to start an empty library. */
  onAddFiles?: () => void;
  onAddDemo?: () => void;
  onOpenPaper?: (sourceId: string) => void;
};

export function ChatView({ chats, defaultAnswerLength, onAddFiles, onAddDemo, onOpenPaper }: ChatViewProps) {
  const { active, pendingConversationId, openSource, openSourceId } = chats;
  const { data: sources, isSuccess: sourcesLoaded } = useSources();

  // Which passage each conversation has open. Not saved: after a reload the paper opens as a whole.
  const [passages, setPassages] = useState<Record<string, { sourceId: string; passage?: OpenPassage }>>({});
  const show = useShowInNotebook();
  const showInNotebook = useRef(show); // passed on as it is, it would draw every answer again
  showInNotebook.current = show;
  const openCited = useCallback<OpenSource>(
    (sourceId, passage) => {
      const entryId = toEntryId(sourceId);
      if (entryId) {
        showInNotebook.current(entryId);
        return;
      }
      openSource(sourceId);
      setPassages((previous) => ({ ...previous, [active.id]: { sourceId, passage } }));
    },
    [active.id, openSource],
  );
  const cited = passages[active.id];
  const openTitle = sources?.find(({ id }) => id === openSourceId)?.title;

  const { send, stop, stage, startedAt, draft, takeFailedQuestion, compareAgain, isLoading } = useChat({
    conversationId: active.id,
    activeModel: active.pickedModel,
    answerLength: active.answerLength,
    choice: active,
    messagesByConversation: chats.messagesByConversation,
    setMessagesByConversation: chats.setMessagesByConversation,
  });

  // The passages stand in a panel beside the page where there is room. It shows the last answer,
  // or the one a number was pressed in, and stays closed once closed.
  const isWide = useIsWide();
  const [isPanelClosed, setIsPanelClosed] = useState(() => readFromStorage(PANEL_KEY) === 'closed');
  const setPanel = useCallback((state: 'open' | 'closed') => {
    setIsPanelClosed(state === 'closed');
    saveToStorage(PANEL_KEY, state);
  }, []);
  const [picked, setPicked] = useState<Record<string, { answerId: string; shown: { marker: number; times: number } }>>({});
  const messages = chats.messagesByConversation[active.id];
  const { savedIds, toggleSaved, keep, openQuestions, keepQuestion } = useSavedAnswers(active.id, messages);
  const isWaiting = isLoading && pendingConversationId === active.id;
  const pick = picked[active.id];
  const answers = messages?.filter(({ role }) => role === 'assistant') ?? [];
  const shownAnswer =
    (pick && answers.find(({ id }) => id === pick.answerId)) ?? (isWaiting ? undefined : answers[answers.length - 1]);
  const answer = useMemo(
    () => (shownAnswer ? { id: shownAnswer.id, cited: citeText(shownAnswer.content, shownAnswer.citations ?? []) } : null),
    [shownAnswer],
  );
  // Opened for a question, the panel stays when the answer cites nothing: without it the text would
  // move under the reader's eyes. It goes with the conversation.
  const [askedIn, setAskedIn] = useState<string | null>(null);
  useEffect(() => {
    setAskedIn((previous) => (isWaiting || previous === active.id ? active.id : null));
  }, [active.id, isWaiting]);
  const hasPassages = answer !== null && answer.cited.notes.length > 0;
  const hasPanel = isWide && !isPanelClosed && (hasPassages || isWaiting || askedIn === active.id);

  // Kept between renders, or every answer above would go through React for each piece of a draft.
  const showPassages = useCallback(
    (answerId: string, marker?: number) => {
      setPanel('open');
      setPicked((previous) => ({
        ...previous,
        [active.id]: {
          answerId,
          shown: { marker: marker ?? 0, times: (previous[active.id]?.shown?.times ?? 0) + 1 },
        },
      }));
      // With a paper open the reader is comparing: go to this passage's page.
      const message = openSourceId && marker !== undefined ? messages?.find(({ id }) => id === answerId) : undefined;
      const cite = message && citeText(message.content, message.citations ?? []).markers[marker ?? -1];
      if (cite && toEntryId(cite.note.sourceId)) {
        return; // it is not beside the paper that is open, but on a page of its own
      }
      if (cite) {
        openCited(cite.note.sourceId, toOpenPassage(cite.note.passage, cite.claim));
      } else {
        openSource(null);
      }
    },
    [active.id, messages, openCited, openSource, openSourceId, setPanel],
  );

  // Not widened to the whole library: the choice was the user's.
  const chosen = active.about ? [active.about.sourceId] : active.sourceIds;
  const hasLostSources = sourcesLoaded && chosen !== undefined && !sources.some(({ id }) => chosen.includes(id));
  const waitingElsewhere = pendingConversationId !== null && pendingConversationId !== active.id;

  const handleSend = async (query: string, of?: Choice, about?: AboutWords) => {
    if (waitingElsewhere) {
      return;
    }
    const conversationId = active.id;
    setPicked(({ [conversationId]: _, ...others }) => others); // the panel goes on to the new answer
    chats.noteQuestion(query, about);
    chats.setPendingConversationId(conversationId);
    try {
      await send(query, of, about);
    } finally {
      chats.setPendingConversationId((current) => (current === conversationId ? null : current));
    }
  };

  const handleRetry = (errorId: string) => {
    // Check the lock first: once taken out, the question would otherwise be lost.
    if (pendingConversationId !== null) {
      return;
    }
    const question = takeFailedQuestion(errorId);
    if (question) {
      // A second failure appends a new error bubble, so there is nothing more to do here.
      handleSend(question.content, question, question.about).catch(() => undefined);
    }
  };

  return (
    <section className="chat-view" aria-label="Ask">
      <MessageThread
        conversationId={active.id}
        // The pending block and Stop belong to the conversation that is waiting.
        isLoading={isWaiting}
        messages={messages ?? []}
        onAddDemo={onAddDemo}
        onAddFiles={onAddFiles}
        onCitationClick={openCited}
        onShowPassages={isWide ? showPassages : undefined}
        answerInPanel={hasPanel ? answer?.id : undefined}
        onType={chats.stay}
        onSend={(query) => {
          chats.pickWords(undefined); // they are for one question, and stand above it from now on
          return handleSend(query, undefined, active.about);
        }}
        onRetry={handleRetry}
        stage={stage}
        startedAt={startedAt}
        draft={draft}
        onStop={stop}
        answerLength={active.answerLength ?? defaultAnswerLength ?? 'balanced'}
        onAnswerLengthChange={chats.pickAnswerLength}
        inputDisabledReason={
          waitingElsewhere
            ? 'Another question is still being answered. You can ask this one when it is done.'
            : hasLostSources
              ? active.about
                ? 'The paper you selected these words in is no longer in the library.'
                : 'The sources you chose are no longer in the library. Choose others, or Everything.'
              : null
        }
        showWelcomeEmptyState={active.messageCount === 0}
        suggestions={chatSuggestions(
          (sources ?? []).filter(
            ({ id, kind }) =>
              active.sourceIds?.includes(id) ?? (!active.scope || (kind === 'paper') === (active.scope === 'papers')),
          ),
        )}
        sources={sources}
        choice={active}
        onChoiceChange={chats.pickChoice}
        about={active.about}
        onAboutRemove={() => chats.pickWords(undefined)}
        onSearchAll={(question) => {
          chats.pickChoice({});
          handleSend(question, {}).catch(() => undefined);
        }}
        savedIds={savedIds}
        onCompareRuns={compareAgain}
        onKeepAnswer={keep}
        onKeepQuestion={keepQuestion}
        openQuestions={openQuestions}
        toType={active.toType}
        onTyped={chats.noteTyped}
        onToggleSaved={toggleSaved}
        libraryEmpty={sourcesLoaded && (sources ?? []).length === 0}
        notice={
          chats.notSaved === 'nowhere'
            ? 'Not saved: your library cannot be reached, and this browser has no room left. New messages will be lost when the page reloads.'
            : chats.notSaved === 'browser'
              ? 'Not saved in your library yet. It is kept in this browser, and RCA tries again.'
              : null
        }
      />
      {hasPanel ? (
        <PassagesPanel
          answer={answer}
          hidden={openSourceId !== null}
          isWaiting={isWaiting}
          onClose={() => setPanel('closed')}
          onOpenSource={openCited}
          shown={pick && answer?.id === pick.answerId ? pick.shown : null}
        />
      ) : null}
      {openSourceId ? (
        <SourcePanel
          canBeEdited={sources?.find(({ id }) => id === openSourceId)?.can_be_edited}
          isOverPassages={hasPanel}
          key={active.id} // each conversation opens beside its paper, not under it
          onAsk={(about) => {
            flushSync(() => chats.pickWords(about));
            document.getElementById('question')?.focus();
          }}
          onClose={() => openSource(null)}
          onOpenPage={openTitle && onOpenPaper ? () => onOpenPaper(openSourceId) : undefined}
          passage={cited?.sourceId === openSourceId ? cited.passage : undefined}
          sourceId={openSourceId}
          title={openTitle && displayTitle(openTitle)}
        />
      ) : null}
    </section>
  );
}
