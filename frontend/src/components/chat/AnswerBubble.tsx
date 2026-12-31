import { memo, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { QueryClientContext } from '@tanstack/react-query';
import { Icon } from '../Icon';
import { type AnswerOutcome, type ApiCitation, errorText, type NamedPaper, type RunsQuery } from '../../api/client';
import { useShowInNotebook } from '../entries/entries';
import { UseIn } from '../entries/UseIn';
import { referencesIn } from '../references/reference';
import type { OpenSource } from '../viewer/openPassage';
import { CitedAnswer } from './CitedAnswer';
import { type CitedText, citeText, type Note, withReferences } from './citations';
import { RunsFilter } from './RunsFilter';
import { QueryTrace } from './QueryTrace';
import type { Choice } from './SourceChoice';
import { displayTitle } from './suggestions';

type BubbleOutcome = AnswerOutcome | 'error' | 'stopped';

type AnswerBubbleProps = {
  id?: string;
  content: string;
  citations: ApiCitation[];
  // Messages saved before outcomes existed only have `grounded`.
  outcome?: BubbleOutcome;
  grounded: boolean;
  cutOff?: boolean;
  namedPaper?: NamedPaper | null;
  missingPapers?: string[];
  runsQuery?: RunsQuery | null;
  /** Compares the runs again, with what the user changed. */
  onCompareRuns?: (answerId: string, query: RunsQuery, isWanted: () => boolean) => Promise<string>;
  trace: Record<string, unknown> | null;
  onCitationClick?: OpenSource;
  /** Set when the passages stand in the panel beside the page: shows them, at one marker or not. */
  onShowPassages?: (answerId: string, marker?: number) => void;
  /** The panel shows this answer's passages now. */
  isInPanel?: boolean;
  onRetry?: () => void;
  /** It was asked of chosen sources only. */
  choice?: Choice;
  /** Asks the question again, of the whole library. */
  onSearchAll?: () => void;
  isSaved?: boolean;
  /** Puts the answer in the notebook, or takes it out. */
  onToggleSaved?: (answerId: string) => Promise<void>;
  /** Saves the answer when it is not yet, and gives its ID in the notebook. */
  onKeep?: (answerId: string) => Promise<string>;
  /** The question it did not answer, when that is kept in the notebook. */
  openQuestion?: string;
  onKeepQuestion?: (answerId: string) => Promise<void>;
};

const OUTCOMES: readonly BubbleOutcome[] = [
  'answered',
  'partial',
  'unverified',
  'not_found',
  'conversational',
  'error',
  'stopped',
];

// RCA's own refusals say what the line above them already says.
const PLAIN_REFUSALS = [
  "I couldn't find evidence for this in your knowledge base.",
  'No relevant context found in your knowledge base.',
];

const count = (total: number, noun: string) => `${total} ${noun}${total === 1 ? '' : 's'}`;

/** "Cites 3 passages from 2 papers": what was checked, and no more than that. */
function cites(notes: Note[]): string {
  const sources = [...new Set(notes.map(({ sourceId }) => sourceId))];
  const from = count(sources.length, sources.every((id) => id.startsWith('src:pdf/')) ? 'paper' : 'source');
  const passages = notes.filter(({ passage }) => passage).length;
  if (notes.length === 0) {
    return 'Cites your library';
  }
  return passages > 0 ? `Cites ${count(passages, 'passage')} from ${from}` : `Cites ${from}`;
}

function verdict(outcome: BubbleOutcome, notes: Note[], { sourceIds, scope }: Choice): { text: string; tone?: 'refusal' | 'warn' | 'bad' } | null {
  switch (outcome) {
    case 'answered':
      return { text: `${cites(notes)}.` };
    // Says what the reply says (it notes a gap), not that a reader would judge it incomplete.
    case 'partial':
      return { text: `${cites(notes)}, and says that part of what you asked is not in them.` };
    case 'unverified':
      return {
        text:
          notes.length > 0
            ? 'Not verified: a statement here cited a passage the model was not given.'
            : 'Not verified: this answer names no passage to check it against.',
        tone: 'warn',
      };
    case 'not_found':
      return {
        text: sourceIds
          ? 'The sources you chose do not answer this.'
          : `${scope === 'papers' ? 'Your papers do' : scope === 'notes' ? 'Your notes do' : 'Your library does'} not answer this.`,
        tone: 'refusal',
      };
    case 'error':
      return { text: 'The request failed.', tone: 'bad' };
    default: // a reply about the chat itself, or "You stopped this request."
      return null;
  }
}

function CopyButton({ cited }: { cited: CitedText }) {
  const queryClient = useContext(QueryClientContext); // an answer can be shown without a library
  const [result, setResult] = useState<'copied' | 'refused' | null>(null);
  const label = cited.notes.length > 0 ? 'Copy with references' : 'Copy';
  useEffect(() => {
    if (result === 'copied') {
      const timer = setTimeout(() => setResult(null), 2000);
      return () => clearTimeout(timer);
    }
  }, [result]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(withReferences(cited, referencesIn(queryClient))); // missing on plain http from another machine
      setResult('copied');
    } catch {
      setResult('refused');
    }
  };
  return (
    <>
      <button aria-label={label} className="icon-button" onClick={() => void copy()} title={label} type="button">
        <Icon name={result === 'copied' ? 'check' : 'copy'} />
      </button>
      {/* The tick says it to who sees it. */}
      <span className={result === 'refused' ? undefined : 'visually-hidden'} role="status">
        {result === 'copied' ? 'Copied.' : result === 'refused' ? 'Your browser did not allow copying.' : ''}
      </span>
    </>
  );
}

function SaveButton({ isSaved, onToggle }: { isSaved: boolean; onToggle: () => Promise<void> }) {
  const [isSending, setIsSending] = useState(false);
  const [result, setResult] = useState<{ text: string; isProblem?: boolean }>({ text: '' });
  const toggle = async () => {
    setIsSending(true);
    try {
      await onToggle();
      setResult({ text: '' });
    } catch (error) {
      setResult({ text: `${isSaved ? 'Not taken out' : 'Not saved'}: ${errorText(error)}`, isProblem: true });
    } finally {
      setIsSending(false);
    }
  };
  return (
    <>
      <button
        aria-label="Save in the notebook"
        aria-pressed={isSaved}
        className="icon-button save-button"
        // Not `disabled`: that would take the focus from it.
        onClick={() => (isSending ? undefined : void toggle())}
        title={isSaved ? 'Saved in your notebook. Press to take it out.' : 'Save in your notebook'}
        type="button"
      >
        <Icon name="save" />
      </button>
      <span className={result.isProblem ? 'is-problem' : undefined} role="status">
        {result.text}
      </span>
    </>
  );
}

/** For a question that nothing here answers yet: it comes back when a new source may. */
function KeepQuestion({ entry, onKeep }: { entry?: string; onKeep: () => Promise<void> }) {
  const show = useShowInNotebook();
  const [isSending, setIsSending] = useState(false);
  const [problem, setProblem] = useState('');
  const open = useRef<HTMLButtonElement>(null);
  const isPressed = useRef(false);
  useEffect(() => {
    // The button pressed has gone, and the focus with it.
    if (entry && isPressed.current && document.activeElement === document.body) {
      open.current?.focus();
    }
    isPressed.current = false;
  }, [entry]);
  const keep = async () => {
    isPressed.current = true;
    setIsSending(true);
    try {
      await onKeep();
      setProblem('');
    } catch (error) {
      setProblem(`Not kept: ${errorText(error)}`);
    } finally {
      setIsSending(false);
    }
  };
  return (
    <div className="keep-question">
      {entry ? null : (
        <button className="answer-retry" onClick={() => (isSending ? undefined : void keep())} type="button">
          Keep as open question
        </button>
      )}
      <span className={problem ? 'is-problem' : undefined} role="status">
        {problem || (entry ? 'Kept as an open question. Your notebook tells you when something you add may answer it. ' : '')}
        {entry && !problem ? (
          <button className="chip-button" onClick={() => show(entry)} ref={open} type="button">
            Open
          </button>
        ) : null}
      </span>
    </div>
  );
}

export const AnswerBubble = memo(function AnswerBubble({
  id = '',
  content,
  citations,
  outcome,
  grounded,
  cutOff = false,
  namedPaper,
  missingPapers,
  runsQuery,
  onCompareRuns,
  trace,
  onCitationClick,
  onShowPassages,
  isInPanel = false,
  onRetry,
  choice,
  onSearchAll,
  isSaved = false,
  onToggleSaved,
  onKeep,
  openQuestion,
  onKeepQuestion,
}: AnswerBubbleProps) {
  const cited = useMemo(() => citeText(content, citations), [citations, content]);
  // An outcome this build does not know (newer server) falls back to the grounded flag too.
  const known = outcome !== undefined && OUTCOMES.includes(outcome);
  const shown = known ? outcome : grounded ? 'answered' : 'unverified';
  const line =
    runsQuery && shown === 'answered'
      ? { text: 'Worked out by RCA from the files of your runs, not by the model.', tone: undefined }
      : verdict(shown, cited.notes, choice ?? {});
  const nameOf = (runId: string) =>
    cited.notes.find(({ sourceId }) => sourceId === runId)?.title ?? runId.replace(/^src:[^/]*\//, '');
  // A follow-up as RCA searched for it, so that a wrong reading can be seen.
  const readAs = typeof trace?.read_as === 'string' ? trace.read_as.trim() : '';
  const isAnswer = shown === 'answered' || shown === 'partial' || shown === 'unverified';
  const body =
    shown === 'not_found' && PLAIN_REFUSALS.includes(cited.text)
      ? { ...cited, text: '' }
      : cited;

  return (
    <article aria-label="Answer">
      <CitedAnswer
        cited={body}
        footer={
          <>
            {cutOff ? (
              <p className="answer-cut-off">
                This answer was cut off at the length limit, so it may be incomplete.
              </p>
            ) : null}
            {(choice?.sourceIds || choice?.scope) && shown === 'not_found' && onSearchAll ? (
              <button className="answer-retry" onClick={onSearchAll} type="button">
                Search everything
              </button>
            ) : null}
            {shown === 'not_found' && onKeepQuestion ? <KeepQuestion entry={openQuestion} onKeep={() => onKeepQuestion(id)} /> : null}
            {onRetry ? (
              <button className="answer-retry" onClick={onRetry} type="button">
                Retry
              </button>
            ) : null}
            <div className="answer-foot">
              {isAnswer ? <CopyButton cited={cited} /> : null}
              {isAnswer && onToggleSaved ? <SaveButton isSaved={isSaved} onToggle={() => onToggleSaved(id)} /> : null}
              {isAnswer && onKeep ? <UseIn item={() => onKeep(id)} /> : null}
              {onShowPassages && !isInPanel && cited.notes.length > 0 ? (
                <button
                  className="text-button"
                  id={`passages-of-${id}`}
                  onClick={() => onShowPassages(id)}
                  type="button"
                >
                  <Icon name="panel" />
                  Show passages
                </button>
              ) : null}
              <QueryTrace trace={trace} />
            </div>
          </>
        }
        id={id || undefined}
        onOpenSource={onCitationClick}
        onShowPassage={onShowPassages && ((marker) => onShowPassages(id, marker))}
      >
        {line ? <p className={line.tone ? `verdict is-${line.tone}` : 'verdict'}>{line.text}</p> : null}
        {readAs ? <p className="answer-read-as">{`Read as: “${readAs}”`}</p> : null}
        {runsQuery ? <RunsFilter answerId={id} nameOf={nameOf} onCompare={onCompareRuns} query={runsQuery} /> : null}
        {namedPaper?.title ? (
          <p className="answer-named-paper">
            {`“${namedPaper.description}” read as: ${displayTitle(namedPaper.title)}`}
          </p>
        ) : null}
        {Array.isArray(missingPapers) && missingPapers.length > 0 ? (
          <p className="answer-missing-paper">
            {`No paper title ${choice?.sourceIds ? 'among the sources you chose' : 'in your library'} matches ${missingPapers.map((name) => `“${name}”`).join(' or ')}.`}
          </p>
        ) : null}
      </CitedAnswer>
    </article>
  );
});
