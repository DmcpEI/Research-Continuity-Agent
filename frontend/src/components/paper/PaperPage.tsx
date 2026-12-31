import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  type ApiHighlight,
  type ApiSourceSummary,
  changePaperWork,
  errorText,
  getPaperWork,
} from '../../api/client';
import { ENTRY_KINDS, statusName, useEntriesOn, useShowInNotebook } from '../entries/entries';
import { UseIn } from '../entries/UseIn';
import { useChatLinks } from '../../hooks/useChatLinks';
import { useIsWide } from '../../hooks/useIsWide';
import { Icon } from '../Icon';
import { labelOf, LABELS_KEY, useLabels } from '../../hooks/useLabels';
import { sourceTitle } from '../library/SourceRow';
import { shortCitation } from '../references/reference';
import { ReferenceSection } from '../references/ReferenceSection';
import type { OpenPassage } from '../viewer/openPassage';
import { SourcePanel } from '../viewer/SourcePanel';
import { PaperSummary } from './PaperSummary';
import { paperWorkKey, showKept, toDay } from './paperWork';
import { MyHighlights } from './MyHighlights';
import { NotesState } from './NotesState';
import { type AskedQuestion, questionsAbout } from './questionsAbout';
import { notesOfPaper, useNotes } from './useNotes';

type PaperPageProps = {
  /** Not there when the library has no such paper, or is still loading. */
  paper?: ApiSourceSummary;
  isLoading: boolean;
  /** Asks for the library again, when it could not be loaded. */
  onRetry?: () => void;
  onBack: () => void;
  onAddFiles: () => void;
};

/** A paper of the library: what is kept about it, with the paper itself beside it. */
export function PaperPage({ paper, isLoading, onRetry, onBack, onAddFiles }: PaperPageProps) {
  if (paper) {
    return <OpenPaper onAddFiles={onAddFiles} onBack={onBack} paper={paper} />;
  }
  return (
    <section aria-label="Paper" className="paper">
      <BackButton onBack={onBack} />
      {onRetry ? (
        <p className="library-problem" role="alert">
          <span>Your library could not be loaded.</span>{' '}
          <button className="plain-button" onClick={onRetry} type="button">
            Try again
          </button>
        </p>
      ) : (
        <p className="library-empty">{isLoading ? 'Loading…' : 'This paper is not in your library.'}</p>
      )}
    </section>
  );
}

function BackButton({ onBack }: { onBack: () => void }) {
  return (
    <button className="text-button paper-back" onClick={onBack} type="button">
      <Icon name="back" />
      Library
    </button>
  );
}

function OpenPaper({ paper, onBack, onAddFiles }: { paper: ApiSourceSummary; onBack: () => void; onAddFiles: () => void }) {
  const { id } = paper;
  const title = sourceTitle(paper);
  const { chats, ask, openQuestion } = useChatLinks();
  const queryClient = useQueryClient();
  const isWide = useIsWide();
  // Beside the page where there is room, until it is opened or closed by hand.
  const [readerChoice, setReaderOpen] = useState<boolean>();
  const isReaderOpen = readerChoice ?? isWide;
  const [passage, setPassage] = useState<OpenPassage>();
  const [mark, setMark] = useState<ApiHighlight | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), []);

  const { data: work, isError, refetch } = useQuery({
    queryKey: paperWorkKey(id),
    queryFn: () => getPaperWork(id),
    // Being summarised for another window, or for this one before it was reloaded.
    refetchInterval: ({ state }) => (state.data?.is_being_summarised ? 2000 : false),
  });

  const labels = useLabels();
  const statusChange = useMutation({
    scope: { id: `status-${id}` }, // one after the other: the last choice is the one kept
    mutationFn: (reading_status: string) => changePaperWork(id, { reading_status }),
    onSuccess: (_kept, reading_status) => showKept(queryClient, id, { reading_status }),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: LABELS_KEY }), // one can be gone
  });
  const status = statusChange.isPending ? statusChange.variables : work?.reading_status;

  const facts = [
    shortCitation(paper.reference),
    paper.page_count ? `${paper.page_count} page${paper.page_count === 1 ? '' : 's'}` : '',
    paper.added_at && !Number.isNaN(Date.parse(paper.added_at)) ? `added ${toDay(paper.added_at)}` : '',
  ].filter(Boolean);

  return (
    <>
      <section aria-label="Paper" className="paper">
        <div className="paper-column">
          <BackButton onBack={onBack} />
          <h1 ref={heading} tabIndex={-1}>
            {title}
          </h1>
          {facts.length > 0 ? <p className="paper-facts">{facts.join(', ')}</p> : null}
          {paper.file_missing ? (
            <p className="library-warning">
              The PDF is not where RCA read it. Answers still use its text.{' '}
              <button className="chip-button" onClick={onAddFiles} type="button">
                Add the PDF again
              </button>
            </p>
          ) : null}
          <div className="paper-actions">
            <button className="main-button" onClick={() => ask(id)} type="button">
              Ask about this paper
            </button>
            {isReaderOpen ? null : (
              <button className="plain-button" onClick={() => setReaderOpen(true)} type="button">
                Read the paper
              </button>
            )}
            {work && labels.reading.length > 0 ? (
              <label className="library-find">
                Reading status
                <span className="quiet-select">
                  <select
                    onChange={(event) => statusChange.mutate(event.target.value)}
                    value={status ?? ''}
                  >
                    <option value="">None</option>
                    {status && !labelOf(labels, 'reading', status) ? <option value={status}>…</option> : null}
                    {labels.reading.map(({ id: value, name }) => (
                      <option key={value} value={value}>
                        {name}
                      </option>
                    ))}
                  </select>
                  <Icon name="down" />
                </span>
              </label>
            ) : null}
          </div>
          {statusChange.isError ? (
            <p className="library-problem" role="alert">
              {`The reading status was not saved: ${errorText(statusChange.error)}`}
            </p>
          ) : null}

          {isError ? (
            <p className="library-problem" role="alert">
              Your notes and the summary could not be loaded.{' '}
              <button className="plain-button" onClick={() => void refetch()} type="button">
                Try again
              </button>
            </p>
          ) : null}
          {work ? (
            <>
              <PaperSummary
                onOpenPassage={(next) => {
                  setPassage(next);
                  setMark(null);
                  setReaderOpen(true);
                }}
                sourceId={id}
                isBeingWritten={work.is_being_summarised}
                summary={work.summary}
              />
              <Notes sourceId={id} />
            </>
          ) : null}
          <MyHighlights
            onOpen={(highlight) => {
              setMark({ ...highlight }); // a new one: the same highlight can be opened again
              setReaderOpen(true);
            }}
            sourceId={id}
            title={title}
          />
          <ReferenceSection paper={paper} />
          <Entries sourceId={id} />
          <Questions
            onOpen={({ conversationId, messageId }) => openQuestion(conversationId, messageId)}
            questions={questionsAbout(id, chats.conversations, chats.messagesByConversation)}
          />
        </div>
      </section>
      {isReaderOpen ? (
        <SourcePanel
          fileMissing={paper.file_missing}
          mark={mark}
          onAsk={(about) => ask(id, about)}
          onClose={() => {
            setReaderOpen(false);
            setPassage(undefined);
            setMark(null);
          }}
          passage={passage}
          sourceId={id}
          title={title}
        />
      ) : null}
    </>
  );
}

function Notes({ sourceId }: { sourceId: string }) {
  const notes = useNotes(notesOfPaper(useQueryClient(), sourceId));
  return (
    <section aria-labelledby="paper-notes">
      <h2 id="paper-notes">My notes</h2>
      <textarea
        aria-describedby="paper-notes-help"
        aria-labelledby="paper-notes"
        maxLength={100_000}
        // Not after a failure: the button pressed under the notes would go before the press ends.
        onBlur={() => (notes.problem ? undefined : notes.save())}
        onChange={(event) => notes.type(event.target.value)}
        placeholder="What matters in this paper for your work?"
        rows={5}
        value={notes.text}
      />
      <div className="paper-notes-foot" id="paper-notes-help">
        <span>Kept in your library. Answers can use them, marked as yours.</span>
        <NotesState {...notes} />
      </div>
    </section>
  );
}

/** The way back from a paper: what rests on it, on words of it or on what cites it. */
function Entries({ sourceId }: { sourceId: string }) {
  const labels = useLabels();
  const show = useShowInNotebook();
  const { data: entries, isError, refetch } = useEntriesOn(sourceId);
  const item = `source:${sourceId}`;
  return (
    <section aria-labelledby="paper-entries">
      <h2 id="paper-entries">Used in</h2>
      {isError ? (
        <p className="library-problem" role="alert">
          What you use this paper in could not be loaded.{' '}
          <button className="plain-button" onClick={() => void refetch()} type="button">
            Try again
          </button>
        </p>
      ) : null}
      {entries?.length === 0 ? (
        <p className="paper-empty">Nothing yet. Questions, ideas and decisions of yours that rest on this paper are listed here.</p>
      ) : null}
      {entries && entries.length > 0 ? (
        <ul className="paper-questions">
          {entries.map((entry) => (
            <li key={entry.id}>
              <button onClick={() => show(entry.id)} type="button">
                <span>{entry.title}</span>
                <small>{`${ENTRY_KINDS[entry.kind]}: ${statusName(labels, entry)}`}</small>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <div className="paper-use">
        <UseIn item={item} />
      </div>
    </section>
  );
}

const FIRST = 5;

function Questions({ questions, onOpen }: { questions: AskedQuestion[]; onOpen: (question: AskedQuestion) => void }) {
  const [isWhole, setWhole] = useState(false);
  return (
    <section aria-labelledby="paper-questions">
      <h2 id="paper-questions">Questions about it</h2>
      {questions.length === 0 ? (
        <p className="paper-empty">
          None yet. Questions asked of this paper, or answered with a passage of it, are listed here.
        </p>
      ) : (
        <ul className="paper-questions">
          {(isWhole ? questions : questions.slice(0, FIRST)).map((question) => (
            <li key={`${question.conversationId} ${question.messageId}`}>
              <button onClick={() => onOpen(question)} type="button">
                <span>{question.text}</span>
                <small>
                  {[question.isRefused ? 'not answered' : '', Number.isNaN(question.at.getTime()) ? '' : toDay(question.at)]
                    .filter(Boolean)
                    .join(', ')}
                </small>
              </button>
            </li>
          ))}
        </ul>
      )}
      {!isWhole && questions.length > FIRST ? (
        <button className="text-button" onClick={() => setWhole(true)} type="button">
          {`Show all ${questions.length}`}
        </button>
      ) : null}
    </section>
  );
}
