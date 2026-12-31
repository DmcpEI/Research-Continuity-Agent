import { useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, type ApiNoteLine, type ApiNoteText, errorText, getNoteText } from '../../api/client';
import { download } from '../../download';
import { useChatLinks } from '../../hooks/useChatLinks';
import { UseIn } from '../entries/UseIn';
import { Icon } from '../Icon';
import { NotesState } from '../paper/NotesState';
import { hasDraft, useNotes } from '../paper/useNotes';
import { MarkedNote, type Range } from '../viewer/MarkedNote';
import { LONGEST_NOTE, PlainText } from '../viewer/SourceText';
import { fileName, joinNote, placeOf, splitNote } from './noteText';
import { isStarted, isWrittenHere, noteTextKey, startWith, wholeNote } from './notes';
import { Overview } from './Overview';
import { SaveAsTemplate, StartFrom } from './Templates';
import { Versions } from './Versions';

type NotePageProps = { id: string; onBack: () => void; onOpenNote: (id: string) => void };

/** A note of the reader's own: written here, or added as a file. */
export function NotePage({ id, onBack, onOpenNote }: NotePageProps) {
  const queryClient = useQueryClient();
  const isNew = isStarted(id) && queryClient.getQueryData(noteTextKey(id)) === undefined;
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: noteTextKey(id),
    queryFn: () => getNoteText(id),
    enabled: !isNew, // the server does not have it before its first save
    retry: false,
  });
  const isGone = error instanceof ApiError && error.status === 404;
  // Removed in another window while it was written: what was typed is still here.
  if (data || isNew || hasDraft(`whole ${id}`)) {
    return <OpenNote id={id} isNew={isNew} note={data} onBack={onBack} onOpenNote={onOpenNote} />;
  }
  return (
    <section aria-label="Note" className="paper">
      <Back onBack={onBack} />
      {isLoading ? (
        <p className="library-empty">Loading…</p>
      ) : isGone ? (
        <p className="library-empty">This note is not in your library.</p>
      ) : (
        <p className="library-problem" role="alert">
          {`This note could not be loaded: ${errorText(error)} `}
          <button className="plain-button" onClick={() => void refetch()} type="button">
            Try again
          </button>
        </p>
      )}
    </section>
  );
}

function Back({ onBack }: { onBack: () => void }) {
  return (
    <button className="text-button paper-back" onClick={onBack} type="button">
      <Icon name="back" />
      Library
    </button>
  );
}

type OpenNoteProps = { id: string; isNew: boolean; note?: ApiNoteText } & Omit<NotePageProps, 'id'>;

function OpenNote({ id, isNew, note, onBack, onOpenNote }: OpenNoteProps) {
  const { ask } = useChatLinks();
  const notes = useNotes(wholeNote(useQueryClient(), id));
  const { title, body } = splitNote(notes.text);
  const [isReading, setReading] = useState(!isNew);
  const [, setStart] = useState(''); // what a new note starts with is kept outside: this shows it
  // A note that was added is called after its file when it says no title.
  const called = (!isWrittenHere(id) && note?.title) || '';
  const titleField = useRef<HTMLInputElement>(null);
  const bodyField = useRef<HTMLTextAreaElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const overview = useRef<HTMLHeadingElement>(null);
  const [isOverviewOpen, setOverviewOpen] = useState(false);
  const [marked, setMarked] = useState<ApiNoteLine | null>(null); // a line of the overview
  const range = useMemo((): Range | null => {
    const place = marked && placeOf(notes.text, marked); // in the text of now: that can be replaced
    const head = notes.text.length - body.length; // the title stands apart
    return place && place[0] >= head ? [place[0] - head, place[1] - head] : null;
  }, [marked, notes.text, body]);
  const shown = useRef<HTMLDivElement>(null);
  useEffect(() => {
    shown.current?.querySelector('mark')?.scrollIntoView({ block: 'center' });
  }, [marked]);
  useEffect(() => (isNew ? titleField : heading).current?.focus(), []); // once, when it opens

  const showLine = (line: ApiNoteLine) => {
    setMarked({ ...line }); // a new one each time, so that it is scrolled to again
    setReading(true);
    return placeOf(notes.text, line) !== null;
  };

  const write = () => {
    setMarked(null);
    flushSync(() => setReading(false));
    const field = bodyField.current;
    field?.focus({ preventScroll: true });
    field?.setSelectionRange(field.value.length, field.value.length); // a note is mostly added to
  };

  const startFrom = (text: string) => {
    startWith(id, text);
    flushSync(() => setStart(text));
    const start = splitNote(text);
    const firstLine = start.body.split('\n', 1)[0].length;
    bodyField.current?.setSelectionRange(firstLine, firstLine);
    // To the first thing to fill in: the title, when it is empty or ends open, as "Notes on ".
    (!start.title || start.title.endsWith(' ') ? titleField : bodyField).current?.focus();
  };

  const asTyped = <PlainText isData={false} range={range} text={body} />;
  // Not after a failure: the button pressed for it would go before the press ends.
  const leave = () => (notes.problem ? undefined : notes.save());
  return (
    <section aria-label="Note" className={isOverviewOpen ? 'paper has-overview' : 'paper'}>
      <div className="note-columns">
        <div className="paper-column">
          <div className="note-bar">
            <Back onBack={onBack} />
            <div aria-label="Show the note" className="note-modes" role="group">
              <button aria-pressed={!isReading} onClick={write} type="button">
                Write
              </button>
              <button aria-pressed={isReading} onClick={() => setReading(true)} type="button">
                Read
              </button>
            </div>
            {isNew ? null : (
              <button
                aria-expanded={isOverviewOpen}
                className="text-button"
                onClick={() => {
                  flushSync(() => setOverviewOpen(!isOverviewOpen));
                  setMarked(null);
                  overview.current?.focus();
                }}
                title="The main lines, the topics and the changes of this note"
                type="button"
              >
                <Icon name="panel" />
                Overview
              </button>
            )}
            <div className="paper-notes-foot">
              <NotesState {...notes} />
            </div>
          </div>
          {isReading ? (
            <>
              <h1 className="note-title" ref={heading} tabIndex={-1}>
                {title || called || 'Untitled note'}
              </h1>
              <div className="answer-prose note-text" ref={shown}>
                {!body.trim() ? (
                  <p className="paper-empty">Nothing written yet.</p>
                ) : note?.is_markdown !== false && body.length <= LONGEST_NOTE ? (
                  <MarkedNote instead={asTyped} range={range} text={body} />
                ) : (
                  asTyped
                )}
              </div>
            </>
          ) : (
            <>
              <input
                aria-label="Title"
                className="note-title"
                maxLength={300}
                onBlur={leave}
                onChange={(event) => notes.type(joinNote(event.target.value, body))}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    bodyField.current?.focus();
                  }
                }}
                placeholder={called || 'Title'}
                ref={titleField}
                value={title}
              />
              <textarea
                aria-label="Text of the note"
                className="note-writing"
                onBlur={leave}
                onChange={(event) => notes.type(joinNote(title, event.target.value))}
                placeholder="Write here. It is saved as you type; Markdown works, such as ## for a heading and - for a list."
                ref={bodyField}
                value={body}
              />
            </>
          )}
          {isNew ? (
            notes.state === 'untouched' && !isReading ? (
              <StartFrom onStart={startFrom} />
            ) : null
          ) : (
            <>
              <div className="paper-actions">
                <button className="plain-button" onClick={() => ask(id)} type="button">
                  Ask about this note
                </button>
                <UseIn item={`file:${id}`} />
                <button
                  className="text-button"
                  onClick={() => download(new Blob([notes.text], { type: 'text/markdown' }), fileName(title || called))}
                  type="button"
                >
                  Download
                </button>
                <SaveAsTemplate text={notes.text} title={title || called} />
              </div>
              <Versions id={id} onRestored={() => {
                flushSync(() => setReading(true));
                heading.current?.focus();
              }} />
            </>
          )}
        </div>
        {isOverviewOpen ? (
          <Overview
            heading={overview}
            id={id}
            isMarkdown={note?.is_markdown !== false}
            onOpenNote={onOpenNote}
            onShow={showLine}
            title={title || called || 'Untitled note'}
          />
        ) : null}
      </div>
    </section>
  );
}
