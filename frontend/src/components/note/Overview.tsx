import { type ReactNode, type Ref, useState } from 'react';
import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  addEntry,
  ApiError,
  type ApiNoteHelp,
  type ApiNoteLine,
  askNoteHelp,
  errorText,
  getNoteHelp,
  type HelpKind,
  type LineKind,
  sayLineKind,
  stopNoteHelp,
} from '../../api/client';
import { newId } from '../../hooks/savedConversations';
import { refreshAfter } from '../../hooks/useSavedAnswers';
import { useEntriesOn, useShowInNotebook } from '../entries/entries';
import { toDay } from '../paper/paperWork';
import { saveNotes } from '../paper/useNotes';
import { MarkedNote } from '../viewer/MarkedNote';
import { LONGEST_NOTE } from '../viewer/SourceText';
import { Changes } from './Changes';
import { helpKey, keepNote, startNote } from './notes';

const KINDS: { kind: LineKind; name: string; title: string }[] = [
  { kind: 'result', name: 'Result', title: 'Results' },
  { kind: 'decision', name: 'Decision', title: 'Decisions' },
  { kind: 'todo', name: 'To-do', title: 'To-dos' },
  { kind: 'question', name: 'Question', title: 'Questions' },
];
const VIEWS = { main: 'Main lines', all: 'All lines', order: 'By topic', changes: 'Changes' };
type View = keyof typeof VIEWS;

const TITLE_LENGTH = 500; // of an entry of the notebook
const oneLine = (text: string) => text.replace(/\s+/g, ' ').trim();

/** What a line stood under in the note: a day, the point above it. */
const placeIn = ({ under, about }: ApiNoteLine) => oneLine([under, about].filter(Boolean).join(' · '));

/** The chosen lines as the text of a note. */
export function linesAsNote(lines: ApiNoteLine[], title: string): string {
  const groups = KINDS.map(({ kind, title: name }) => {
    const own = lines.filter((line) => line.kind === kind);
    return own.length > 0 ? `## ${name}\n\n${own.map((line) => `- ${oneLine(line.text)}${placeIn(line) ? ` (${placeIn(line)})` : ''}`).join('\n')}` : '';
  });
  return `${[`# ${title}, overview`, ...groups].filter(Boolean).join('\n\n')}\n`;
}

type OverviewProps = {
  id: string;
  title: string;
  isMarkdown: boolean;
  heading: Ref<HTMLHeadingElement>;
  /** Shows a line in the note; false when it is not there any more. */
  onShow: (line: ApiNoteLine) => boolean;
  onOpenNote: (id: string) => void;
};

/** What is in a note, beside it: its lines by kind and its pieces under topics, as the model sees them, and what
 * changed. The note stays as it is. */
export function Overview({ id, title, isMarkdown, heading, onShow, onOpenNote }: OverviewProps) {
  const queryClient = useQueryClient();
  const [view, setView] = useState<View>('main');
  const what: HelpKind = view === 'order' ? 'order' : 'lines';
  const mutationKey = ['ask note help', id];
  // Asked of the cache, not of this component: the page can be left while the note is read.
  const runs = useMutationState({ filters: { mutationKey }, select: ({ state }) => state });
  const last = runs[runs.length - 1];
  const { data, error, refetch } = useQuery({
    queryKey: helpKey(id),
    queryFn: () => getNoteHelp(id),
    refetchInterval: ({ state }) => (state.data?.under_way ? 1000 : last?.status === 'pending' ? 300 : false), // how far it is
  });
  const show = (help: ApiNoteHelp) => queryClient.setQueryData(helpKey(id), help);
  const { mutate: ask } = useMutation({
    mutationKey,
    mutationFn: async (asked: HelpKind) => {
      await saveNotes(`whole ${id}`); // what was typed last is read too
      return askNoteHelp(id, asked);
    },
    onSuccess: async (help) => {
      await queryClient.cancelQueries({ queryKey: helpKey(id), exact: true }); // an older answer
      show(help);
    },
    onError: () => queryClient.invalidateQueries({ queryKey: helpKey(id), exact: true }),
  });
  const stop = useMutation({
    mutationFn: () => stopNoteHelp(id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: helpKey(id), exact: true }),
  });
  const [saved, setSaved] = useState<Record<string, string>>({}); // the note each text was saved as
  const underWay = data?.under_way ?? null;
  const isReading = last?.status === 'pending' || underWay !== null;
  const wasTaken = last?.error instanceof ApiError && last.error.status === 409; // read for another window
  const made = data?.[what] ?? null;
  const read = () => ask(what);
  const asNote =
    what === 'order'
      ? `# ${title}, in order\n\n${data?.order?.text ?? ''}`
      : linesAsNote((data?.lines?.lines ?? []).filter((line) => view === 'all' || line.is_main), title);

  return (
    <aside aria-labelledby="note-overview" className="note-overview">
      <h2 id="note-overview" ref={heading} tabIndex={-1}>
        Overview
      </h2>
      <div aria-label="What to show" className="note-modes" role="group">
        {(Object.keys(VIEWS) as View[]).map((name) => (
          <button aria-pressed={name === view} key={name} onClick={() => setView(name)} type="button">
            {VIEWS[name]}
          </button>
        ))}
      </div>
      {view === 'changes' ? (
        <Changes id={id} />
      ) : (
        <>
          <div aria-live="polite">
            {isReading ? (
              <p className="note-overview-state">
                <span>
                  {underWay?.is_stopped
                    ? 'Stopping…'
                    : underWay && underWay.of > 2
                      ? `Reading the note, step ${underWay.done + 1} of ${underWay.of}. You can go on writing.`
                      : 'Reading the note. You can go on writing.'}
                </span>
                <button className="plain-button" disabled={!underWay || underWay.is_stopped || stop.isPending} onClick={() => stop.mutate()} type="button">
                  Stop
                </button>
              </p>
            ) : null}
          </div>
          {!isReading && last?.status === 'error' && !wasTaken && last.variables === what ? (
            <p className="library-problem" role="alert">
              {errorText(last.error)}
            </p>
          ) : null}
          {error && !data ? (
            <p className="library-problem" role="alert">
              {`This could not be loaded: ${errorText(error)} `}
              <button className="plain-button" onClick={() => void refetch()} type="button">
                Try again
              </button>
            </p>
          ) : null}
          {data && !made && !isReading ? (
            <>
              <p className="paper-empty">
                {what === 'order'
                  ? 'The pieces of this note under a few topics, each as you wrote it and with the heading it stood under. RCA names the topics; the note stays as it is.'
                  : 'The results, decisions, to-dos and questions in this note, in your own words. RCA says which line is which; the note stays as it is.'}
              </p>
              <button className="plain-button" onClick={read} type="button">
                {what === 'order' ? 'Put in order' : 'Read this note'}
              </button>
            </>
          ) : null}
          {made ? (
            <>
              {!made.is_of_now && !isReading ? (
                <p className="note-overview-state">
                  <span>The note was changed since.</span>
                  <button className="plain-button" onClick={read} type="button">
                    Read it again
                  </button>
                </p>
              ) : null}
              {data?.lines && what === 'lines' ? (
                <Lines id={id} key={`${view} ${data.lines.created_at}`} lines={data.lines.lines} onShow={onShow} onlyMain={view === 'main'} onSaid={show} />
              ) : null}
              {data?.order && what === 'order' ? (
                <div className="answer-prose note-text note-in-order">
                  {isMarkdown && data.order.text.length <= LONGEST_NOTE ? (
                    <MarkedNote instead={<pre className="source-file">{data.order.text}</pre>} range={null} text={data.order.text} />
                  ) : (
                    <pre className="source-file">{data.order.text}</pre>
                  )}
                </div>
              ) : null}
              <p className="paper-empty">{`Read by ${made.model} on ${toDay(made.created_at)}. It can misjudge a line.`}</p>
              <SaveAsNote
                key={asNote}
                onOpenNote={onOpenNote}
                onSaved={(note) => setSaved((before) => ({ ...before, [asNote]: note }))}
                saved={saved[asNote]}
                text={asNote}
              >
                {made.is_of_now && !isReading ? (
                  <button className="text-button" onClick={read} type="button">
                    Read it again
                  </button>
                ) : null}
              </SaveAsNote>
            </>
          ) : null}
        </>
      )}
    </aside>
  );
}

type LinesProps = {
  id: string;
  lines: ApiNoteLine[];
  onlyMain: boolean;
  onShow: OverviewProps['onShow'];
  onSaid: (help: ApiNoteHelp) => void;
};

function Lines({ id, lines, onlyMain, onShow, onSaid }: LinesProps) {
  const [open, setOpen] = useState<number | null>(null);
  const row = (line: ApiNoteLine) => {
    const place = lines.indexOf(line);
    return (
      <Line
        id={id}
        isOpen={place === open}
        key={place}
        line={line}
        onOpen={() => setOpen(place === open ? null : place)}
        onSaid={onSaid}
        onShow={onShow}
      />
    );
  };
  const shown = lines.filter((line) => line.kind && (!onlyMain || line.is_main));
  const others = lines.filter((line) => !line.kind);
  return (
    <>
      {shown.length === 0 ? (
        <p className="paper-empty">RCA found no result, decision, to-do or question in this note.</p>
      ) : null}
      {KINDS.map(({ kind, title }) => {
        const own = shown.filter((line) => line.kind === kind);
        return own.length > 0 ? (
          <section aria-label={title} key={kind}>
            <h3>{title}</h3>
            <ul className="note-lines">{own.map(row)}</ul>
          </section>
        ) : null;
      })}
      {!onlyMain && others.length > 0 ? (
        <details>
          <summary>{`Other lines (${others.length})`}</summary>
          <ul className="note-lines">{others.map(row)}</ul>
        </details>
      ) : null}
    </>
  );
}

type LineProps = { id: string; line: ApiNoteLine; isOpen: boolean; onOpen: () => void; onShow: OverviewProps['onShow']; onSaid: LinesProps['onSaid'] };

function Line({ id, line, isOpen, onOpen, onShow, onSaid }: LineProps) {
  const [isLost, setLost] = useState(false);
  const from = placeIn(line);
  const say = useMutation({ mutationFn: (kind: LineKind | null) => sayLineKind(id, line.text, kind), onSuccess: onSaid });
  return (
    <li>
      <button
        aria-expanded={isOpen}
        onClick={() => {
          onOpen();
          setLost(!isOpen && !onShow(line));
        }}
        type="button"
      >
        <span>{oneLine(line.text)}</span>
        {from ? <small>{from}</small> : null}
      </button>
      {isOpen ? (
        <div className="note-line-more">
          {isLost ? <small role="status">This line is no longer in the note.</small> : null}
          <div aria-label="What it is" role="group">
            {[...KINDS, { kind: null, name: 'None of these' }].map(({ kind, name }) => (
              <button
                aria-pressed={kind === line.kind}
                className="chip-button"
                disabled={say.isPending}
                key={name}
                onClick={() => (kind === line.kind ? undefined : say.mutate(kind))}
                type="button"
              >
                {name}
              </button>
            ))}
          </div>
          {say.isError ? <p className="library-problem" role="alert">{`Not changed: ${errorText(say.error)}`}</p> : null}
          {line.kind === 'decision' || line.kind === 'question' ? <ToNotebook id={id} kind={line.kind} text={oneLine(line.text)} /> : null}
        </div>
      ) : null}
    </li>
  );
}

/** Keeps a line as a decision or a question of the notebook, linked to the note. */
function ToNotebook({ id, kind, text }: { id: string; kind: 'decision' | 'question'; text: string }) {
  const queryClient = useQueryClient();
  const show = useShowInNotebook();
  const [own] = useState(() => newId('entry')); // sent again after a reply that was lost, it is the same one
  const title = text.slice(0, TITLE_LENGTH);
  const { data: entries } = useEntriesOn(id);
  const add = useMutation({
    mutationFn: () => addEntry({ id: own, kind, title, text: text.length > TITLE_LENGTH ? text.slice(0, 20_000) : '', links: [`file:${id}`] }),
    onSettled: refreshAfter(queryClient),
  });
  const there = add.data?.id ?? entries?.find((entry) => entry.title === title)?.id;
  return (
    <div>
      {there ? (
        <span role="status">
          {'In your Notebook. '}
          <button className="chip-button" onClick={() => show(there)} type="button">
            Open
          </button>
        </span>
      ) : (
        <button className="plain-button" disabled={add.isPending || !entries} onClick={() => add.mutate()} type="button">
          Add to Notebook
        </button>
      )}
      {add.isError ? <p className="library-problem" role="alert">{`Not added: ${errorText(add.error)}`}</p> : null}
    </div>
  );
}

/** Keeps what is shown as a note of its own. */
type SaveAsNoteProps = { text: string; saved?: string; onSaved: (id: string) => void; onOpenNote: (id: string) => void; children: ReactNode };

function SaveAsNote({ text, saved, onSaved, onOpenNote, children }: SaveAsNoteProps) {
  const queryClient = useQueryClient();
  const [own] = useState(() => startNote());
  const save = useMutation({
    mutationFn: async () => {
      await keepNote(queryClient, own, text, '');
    },
    onSuccess: () => {
      onSaved(own);
      return queryClient.invalidateQueries({ queryKey: ['sources'] });
    },
  });
  return (
    <div className="paper-actions">
      {saved ? (
        <span role="status">
          {'Saved as a new note. '}
          <button className="chip-button" onClick={() => onOpenNote(saved)} type="button">
            Open
          </button>
        </span>
      ) : (
        <button className="plain-button" disabled={save.isPending} onClick={() => save.mutate()} type="button">
          Save as a new note
        </button>
      )}
      {children}
      {save.isError ? <p className="library-problem" role="alert">{`Not saved: ${errorText(save.error)}`}</p> : null}
    </div>
  );
}
