import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Icon } from '../Icon';
import type { AboutWords, AnswerLength, ApiCitation, ApiSourceSummary, ChatStage, RunsQuery } from '../../api/client';
import { Markdown } from '../text/Markdown';
import type { OpenSource } from '../viewer/openPassage';
import { startOf } from './aboutWords';
import { AnswerBubble } from './AnswerBubble';
import { stripCitationMarkers } from './citations';
import { QuestionBox } from './QuestionBox';
import { type Choice, choiceLabel, choiceNames, SourceChoice } from './SourceChoice';
import { ANSWER_LENGTH_LABELS, ANSWER_LENGTHS } from './answerLength';
import { isFailedRequest, type Message } from '../../hooks/useChat';

type MessageThreadProps = {
  conversationId: string;
  messages: Message[];
  isLoading: boolean;
  /** With every change of what is typed. */
  onType?: () => void;
  onSend: (query: string) => Promise<void>;
  onRetry?: (errorId: string) => void;
  onCitationClick?: OpenSource;
  // Set when the passages stand in the panel beside the page, and whose they are.
  onShowPassages?: (answerId: string, marker?: number) => void;
  answerInPanel?: string;
  showWelcomeEmptyState?: boolean;
  inputDisabledReason?: string | null;
  // Questions about papers in this library (see suggestions.ts); none while it is loading.
  suggestions?: string[];
  libraryEmpty?: boolean;
  onAddFiles?: () => void;
  onAddDemo?: () => void;
  // What a question can be asked of, and the ones chosen (none: all); not shown while unknown.
  sources?: ApiSourceSummary[];
  choice?: Choice;
  onChoiceChange?: (choice: Choice) => void;
  // Words of a paper the next question is about, and only of that paper.
  about?: AboutWords;
  onAboutRemove?: () => void;
  /** Asks a refused question again, of the whole library. */
  onSearchAll?: (question: string) => void;
  /** The answers that are in the notebook. */
  savedIds?: ReadonlySet<string>;
  onToggleSaved?: (answerId: string) => Promise<void>;
  onKeepAnswer?: (answerId: string) => Promise<string>;
  /** The questions that were not answered and are kept, by the message that says so. */
  openQuestions?: ReadonlyMap<string, string>;
  onKeepQuestion?: (answerId: string) => Promise<void>;
  /** Compares the runs of the last answer again, with what the user changed. */
  onCompareRuns?: (answerId: string, query: RunsQuery, isWanted: () => boolean) => Promise<string>;
  /** Goes into the question box, under what is typed there already. */
  toType?: string;
  onTyped?: () => void;
  // A problem the reader should know about, shown above the question box.
  notice?: string | null;
  // While a question runs: the server's current step, when it was sent, and how to stop it.
  stage?: ChatStage | null;
  startedAt?: number | null;
  onStop?: () => void;
  // The answer so far, as the model writes it; the final turn replaces it.
  draft?: string;
  // Step 34: how long the next answer should be; no picker without a handler.
  answerLength?: AnswerLength;
  onAnswerLengthChange?: (length: AnswerLength) => void;
};

// One empty list, so a memoised answer without citations is not re-rendered for a new [].
const NO_CITATIONS: ApiCitation[] = [];
const EVERYTHING: Choice = {};

const isNarrowed = ({ sourceIds, scope }: Choice) => sourceIds !== undefined || scope !== undefined;

const placeOf = ({ sourceId, page }: AboutWords, sources: ApiSourceSummary[]) =>
  `${choiceNames({ sourceIds: [sourceId] }, sources)}, p. ${page}`;

const STAGE_TEXT: Record<ChatStage, string> = {
  retrieving: 'Searching your library',
  generating: 'Writing the answer',
  checking: 'Checking the answer',
};

function PendingBlock({ stage, startedAt, draft }: { stage: ChatStage | null; startedAt: number | null; draft: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const seconds = startedAt === null ? 0 : Math.max(0, Math.floor((now - startedAt) / 1000));
  const shown = stripCitationMarkers(draft);
  return (
    <>
      {/* Only the stage is announced: not every second, and not every piece of the draft. */}
      <p className="thread-pending">
        <span aria-live="polite">{stage ? (STAGE_TEXT[stage] ?? 'Working') : 'Sending the question'}</span>
        <span className="thread-pending-elapsed">{seconds} s</span>
      </p>
      {shown ? (
        <div className="answer-prose thread-draft" data-testid="thread-draft">
          <Markdown>{shown}</Markdown>
        </div>
      ) : null}
    </>
  );
}

type Turn = { id: string; question: Message | null; replies: Message[] };

/** Each question with what follows it. */
function toTurns(messages: Message[]): Turn[] {
  const turns: Turn[] = [];
  for (const message of messages) {
    if (message.role === 'user') {
      turns.push({ id: message.id, question: message, replies: [] });
    } else if (turns.length === 0) {
      turns.push({ id: message.id, question: null, replies: [message] });
    } else {
      turns[turns.length - 1].replies.push(message);
    }
  }
  return turns;
}

export function MessageThread({
  conversationId,
  messages,
  isLoading,
  onType,
  onSend,
  onRetry,
  onCitationClick,
  onShowPassages,
  answerInPanel,
  showWelcomeEmptyState = false,
  inputDisabledReason = null,
  suggestions = [],
  libraryEmpty = false,
  onAddFiles,
  onAddDemo,
  sources = [],
  choice = EVERYTHING,
  onChoiceChange,
  about,
  onAboutRemove,
  onSearchAll,
  savedIds,
  onToggleSaved,
  onKeepAnswer,
  openQuestions,
  onKeepQuestion,
  onCompareRuns,
  toType,
  onTyped,
  notice = null,
  stage = null,
  startedAt = null,
  onStop,
  draft = '',
  answerLength = 'balanced',
  onAnswerLengthChange,
}: MessageThreadProps) {
  // What is typed and not sent, kept per conversation.
  const [typed, setTyped] = useState<Record<string, string>>({});
  const query = typed[conversationId] ?? '';
  const setQuery = (text: string) => {
    setTyped((previous) => ({ ...previous, [conversationId]: text }));
    onType?.();
  };
  const lastToType = useRef('');
  useEffect(() => {
    if (toType) {
      const before = lastToType.current;
      lastToType.current = toType;
      setTyped((previous) => {
        const now = previous[conversationId] ?? '';
        // In place of one put there before and not sent.
        const own = before && now.endsWith(before) ? now.slice(0, -before.length) : now;
        const text = [own.trim(), toType].filter(Boolean).join('\n');
        return { ...previous, [conversationId]: text };
      });
      onTyped?.();
    }
  }, [conversationId, toType]);
  const lastTurnRef = useRef<HTMLElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const [isChoosing, setIsChoosing] = useState(false);
  const choiceButton = useRef<HTMLButtonElement | null>(null);
  useEffect(() => setIsChoosing(false), [conversationId, about]);

  const turns = toTurns(messages);
  const lastTurnId = turns[turns.length - 1]?.id;

  // The question just asked, or the last one of a conversation just opened, goes to the top; the
  // answer then grows below it and the page stays where the reader is.
  useLayoutEffect(() => {
    lastTurnRef.current?.scrollIntoView({ block: 'start' });
  }, [conversationId, lastTurnId]);

  // Said once when the answer has replaced the draft; not when the reader looks at another
  // conversation, or stopped the question.
  const [announcement, setAnnouncement] = useState('');
  const waitingIn = useRef<string | null>(null);
  const last = messages[messages.length - 1];
  useEffect(() => {
    if (!isLoading && waitingIn.current === conversationId && last?.role === 'assistant' && last.outcome !== 'stopped') {
      setAnnouncement(isFailedRequest(last) ? 'The request failed.' : 'The answer is ready.');
    } else {
      setAnnouncement('');
    }
    waitingIn.current = isLoading ? conversationId : null;
    // `last` is left out on purpose: only the end of a question counts, not every new message.
  }, [conversationId, isLoading]);

  const handleSubmit = () => {
    const nextQuery = query;
    setQuery('');
    setIsChoosing(false);
    // Sending failures already append an assistant-side error bubble.
    onSend(nextQuery).catch(() => undefined);
  };

  const shouldShowEmptyState = showWelcomeEmptyState && messages.length === 0 && !isLoading;

  // Only the latest turn can be retried, so a retry never reorders the conversation.
  const latest = [...messages].reverse().find((message) => message.role !== 'system');
  const canRetry = onRetry && !isLoading && !inputDisabledReason;
  const retryId = canRetry && latest?.role === 'assistant' && isFailedRequest(latest) ? latest.id : null;

  const handleSuggestionClick = (suggestion: string) => {
    setQuery(suggestion);
    inputRef.current?.focus();
  };

  return (
    <div className="message-thread">
      <h1 className="visually-hidden">Ask</h1>
      <div className="thread-body">
        {shouldShowEmptyState ? (
          <div className="thread-empty-state">
            <h2 className="question">What do you want to know from your papers?</h2>
            {libraryEmpty ? (
              <>
                <p className="thread-empty-hint">Your library is empty. Add papers, then ask about them here.</p>
                <div className="thread-start">
                  <button className="main-button" onClick={onAddFiles} type="button">
                    Add papers
                  </button>
                  <button aria-describedby="demo-papers" className="plain-button" onClick={onAddDemo} type="button">
                    Try it with five demo papers
                  </button>
                </div>
                <p className="thread-start-note" id="demo-papers">
                  The demo papers are open access, on robot planning and structured output. RCA downloads them from
                  arXiv; you can remove them in the Library.
                </p>
              </>
            ) : (
              <p className="thread-empty-hint">
                RCA answers from your library, shows the passage behind each statement, and says when the library
                does not have the answer.
              </p>
            )}
            {suggestions.length > 0 && !about ? (
              <ul className="examples">
                {suggestions.map((suggestion) => (
                  <li key={suggestion}>
                    <button onClick={() => handleSuggestionClick(suggestion)} type="button">
                      {suggestion}
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        {turns.map(({ id, question, replies }, index) => (
          <section
            aria-label={question ? 'Question and answer' : undefined}
            className="turn"
            id={`turn-${id}`}
            key={id}
            ref={index === turns.length - 1 ? lastTurnRef : undefined}
          >
            {question?.about ? (
              <button
                className="question-words"
                onClick={() => {
                  const { sourceId, text, page, around } = question.about as AboutWords;
                  onCitationClick?.(sourceId, { text: around || text, quote: text, page });
                }}
                title="Show these words in the paper"
                type="button"
              >
                <span className="selected-words">{startOf(question.about.text, 300)}</span>
                <small>{placeOf(question.about, sources)}</small>
              </button>
            ) : null}
            {question ? <h2 className="question">{question.content}</h2> : null}
            {question && isNarrowed(question) && !question.about ? (
              <p className="question-scope">{`Asked only of: ${choiceNames(question, sources)}`}</p>
            ) : null}
            {replies.map((message) =>
              message.role === 'system' ? (
                <p className="thread-note" key={message.id}>
                  {message.content}
                </p>
              ) : (
                <AnswerBubble
                  citations={message.citations ?? NO_CITATIONS}
                  content={message.content}
                  grounded={Boolean(message.grounded)}
                  cutOff={message.cutOff === true}
                  namedPaper={message.namedPaper}
                  missingPapers={message.missingPapers}
                  onCompareRuns={!isLoading && message.id === latest?.id ? onCompareRuns : undefined}
                  runsQuery={message.runsQuery}
                  id={message.id}
                  isInPanel={message.id === answerInPanel}
                  key={message.id}
                  choice={question ?? undefined}
                  onSearchAll={
                    onSearchAll && canRetry && question && !question.about && message.id === latest?.id
                      ? () => onSearchAll(question.content)
                      : undefined
                  }
                  outcome={message.outcome}
                  onCitationClick={onCitationClick}
                  onShowPassages={onShowPassages}
                  isSaved={savedIds?.has(message.id)}
                  onKeep={onKeepAnswer}
                  onKeepQuestion={onKeepQuestion}
                  openQuestion={openQuestions?.get(message.id)}
                  onToggleSaved={onToggleSaved}
                  onRetry={message.id === retryId ? () => onRetry?.(message.id) : undefined}
                  trace={message.trace ?? null}
                />
              ),
            )}
            {isLoading && index === turns.length - 1 ? (
              <PendingBlock stage={stage} startedAt={startedAt} draft={draft} />
            ) : null}
          </section>
        ))}
        {isLoading && turns.length === 0 ? <PendingBlock stage={stage} startedAt={startedAt} draft={draft} /> : null}
        <p className="visually-hidden" role="status">
          {announcement}
        </p>
      </div>

      {notice ? (
        <p className="thread-notice" role="alert">
          {notice}
        </p>
      ) : null}

      <QuestionBox
        above={
          about ? (
            <div aria-label="About these words" className="about-words" id="about-words" role="group">
              <span className="selected-words">{startOf(about.text, 300)}</span>
              <small>{placeOf(about, sources)}</small>
              <button
                aria-label="Ask without these words"
                className="icon-button"
                onClick={() => {
                  onAboutRemove?.();
                  inputRef.current?.focus();
                }}
                title="Ask without these words"
                type="button"
              >
                <Icon name="close" />
              </button>
            </div>
          ) : isChoosing && onChoiceChange ? (
            <SourceChoice
              choice={choice}
              id="source-choice"
              onChange={onChoiceChange}
              onClose={() => {
                setIsChoosing(false);
                choiceButton.current?.focus();
              }}
              sources={sources}
            />
          ) : null
        }
        blocked={inputDisabledReason}
        describedBy={about ? 'about-words' : undefined}
        id="question"
        isLoading={isLoading}
        label="Ask a question"
        onChange={setQuery}
        onStop={onStop}
        onSubmit={handleSubmit}
        placeholder={about ? 'Ask about these words…' : 'Ask a question about your research…'}
        ref={inputRef}
        submitLabel="Ask"
        value={query}
      >
        {!about && (sources.length > 0 || isNarrowed(choice)) ? (
          <button
            aria-controls={isChoosing ? 'source-choice' : undefined}
            aria-expanded={isChoosing}
            className="text-button source-choice-button"
            onClick={() => setIsChoosing(!isChoosing)}
            ref={choiceButton}
            type="button"
          >
            <span className="visually-hidden">Choose sources, now </span>
            <span>{choiceLabel(choice, sources)}</span>
            <Icon name="down" />
          </button>
        ) : null}
        {onAnswerLengthChange ? (
          <label className="quiet-select">
            <span className="visually-hidden">Answer length</span>
            <select
              onChange={(event) => onAnswerLengthChange(event.target.value as AnswerLength)}
              value={answerLength}
            >
              {ANSWER_LENGTHS.map((length) => (
                <option key={length} value={length}>
                  {`${ANSWER_LENGTH_LABELS[length]} answer`}
                </option>
              ))}
            </select>
            <Icon name="down" />
          </label>
        ) : null}
      </QuestionBox>
    </div>
  );
}
