import { type FormEvent, type MutableRefObject, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { addSection, type ApiLinked, type ApiOutlineSummary, errorText, getOutlines } from '../../api/client';
import { newId } from '../../hooks/savedConversations';
import { useShowOutline } from '../entries/entries';
import { isDay } from '../notebook/markdown';
import { toDay } from '../paper/paperWork';
import { UnsavedNotes } from '../paper/UnsavedNotes';
import { useUnsavedNotes } from '../paper/useNotes';
import { OutlinePage } from './OutlinePage';
import { counted, OUTLINES_KEY, toLines } from './sections';

type OutlinesProps = {
  isOpen: boolean;
  /** The one to show; '' for the list of all, null for none. */
  id: string | null;
  onOpenLinked: (at: string, linked: ApiLinked) => void;
  /** Why something did not open, and where it was pressed. */
  problem: { itemId: string; text: string } | null;
};

/** The outlines of the user, or one of them. */
export function Outlines({ isOpen, id, onOpenLinked, problem }: OutlinesProps) {
  const show = useShowOutline();
  const { data, isError, error, refetch } = useQuery({ queryKey: OUTLINES_KEY, queryFn: getOutlines, enabled: isOpen, staleTime: 0 });
  const [isAdding, setAdding] = useState(false);
  const [written, setWritten] = useState(NOTHING); // here: it stays while another part of the notebook is looked at
  const sent = useRef<Sent | null>(null);
  const unsaved = useUnsavedNotes().filter(({ target }) => target.what === 'section');
  if (id === null) {
    return null;
  }
  if (id) {
    return <OutlinePage id={id} isOpen={isOpen} key={id} onOpenLinked={onOpenLinked} problem={problem} />;
  }
  return (
    <div className="library-list">
      <UnsavedNotes notes={unsaved} />
      {isError ? (
        <p className="library-empty" role="alert">
          {`Your outlines could not be loaded: ${errorText(error)}`}{' '}
          <button className="plain-button" onClick={() => void refetch()} type="button">
            Try again
          </button>
        </p>
      ) : !data ? (
        <p className="library-empty">Loading your outlines…</p>
      ) : (
        <>
          {data.length === 0 ? (
            <p className="library-empty">
              An outline puts what you found in the order of your text: a thesis, a paper, a talk. Give it a title and its
              sections. Then “Use in…” at a highlight, an answer or a note puts it in a section.
            </p>
          ) : (
            <ul className="paper-questions outline-list">
              {data.map((outline) => (
                <li key={outline.id}>
                  <button onClick={() => show(outline.id)} type="button">
                    <span className="notebook-question">{outline.title}</span>
                    <small>{sizeOf(outline)}</small>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {isAdding || data.length === 0 ? (
            <NewOutline
              onClose={() => {
                setAdding(false);
                setWritten(NOTHING);
                sent.current = null;
              }}
              onWrite={setWritten}
              sent={sent}
              written={written}
              canClose={data.length > 0}
            />
          ) : (
            <button className="plain-button" onClick={() => setAdding(true)} type="button">
              New outline
            </button>
          )}
        </>
      )}
    </div>
  );
}

function sizeOf({ sections }: ApiOutlineSummary): string {
  const used = sections.map(({ used_at: at }) => at ?? '').sort().pop();
  const count = sections.reduce((sum, section) => sum + section.count, 0);
  return [counted(sections.length - 1, 'section'), counted(count, 'thing'), isDay(used) && `last added ${toDay(used)}`].filter(Boolean).join(', ');
}

const NOTHING = { title: '', text: '' };
/** What was sent last, and the ID it was given. */
type Sent = { id: string; what: string };
type NewOutlineProps = { sent: MutableRefObject<Sent | null>; written: typeof NOTHING; onWrite: (written: typeof NOTHING) => void; onClose: () => void; canClose: boolean };

function NewOutline({ sent, written, onWrite, onClose, canClose }: NewOutlineProps) {
  const queryClient = useQueryClient();
  const show = useShowOutline();
  const { title, text } = written;
  const lines = toLines(text);
  const add = useMutation({
    mutationFn: () => {
      const what = title + '\n' + text;
      // Sent again as it was, it is the same one. With other words it is a new one: an earlier try of which only the
      // reply was lost is in the list, and may have been worked in, so it is the user who removes it.
      const id = sent.current?.what === what ? sent.current.id : newId('outline');
      sent.current = { id, what };
      return addSection({ id, title: title.trim(), sections: lines });
    },
    onSuccess: ({ id }) => {
      onClose();
      show(id);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: OUTLINES_KEY }),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (title.trim() && !add.isPending) {
      add.mutate();
    }
  };
  return (
    <form className="outline-new" onSubmit={submit}>
      <label>
        Title
        <input autoFocus={canClose} maxLength={500} onChange={(event) => onWrite({ title: event.target.value, text })} placeholder="Thesis" value={title} />
      </label>
      <label>
        Sections, one on each line
        <textarea
          maxLength={50_000}
          onChange={(event) => onWrite({ title, text: event.target.value })}
          placeholder={'Introduction\nMethod\n    Data\n    Model\nResults'}
          rows={6}
          value={text}
        />
        <small>Indent a line to put it in the one above. Lines with # or 2.1 can be pasted as they are. You can change it all later.</small>
      </label>
      <div className="outline-new-foot">
        <button className="main-button" disabled={!title.trim() || add.isPending} type="submit">
          {lines.length > 0 ? `Make it with ${counted(lines.length, 'section')}` : 'Make it'}
        </button>
        {canClose ? (
          <button
            className="plain-button"
            onClick={() => (!(title + text).trim() || window.confirm('Discard what you wrote?') ? onClose() : undefined)}
            type="button"
          >
            Cancel
          </button>
        ) : null}
        <span className="is-problem" role="alert">
          {add.isError ? `Not made: ${errorText(add.error)}` : ''}
        </span>
      </div>
    </form>
  );
}
