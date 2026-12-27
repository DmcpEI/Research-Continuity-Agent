import { type FormEvent, useEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { addEntry, ApiError, changeEntry, type EntryKind, errorText } from '../../api/client';
import { refreshNotebook } from '../../hooks/useSavedAnswers';
import { ENTRY_KINDS, type Entry } from './entries';

type EntryDialogProps = {
  /** The one to change, as the notebook has it now; a new one without. */
  entry?: Entry;
  onClose: () => void;
  onSaved: (id: string) => void;
};

/** Writes a question, an idea or a decision, over the page: nothing in it can take the form away. */
export function EntryDialog({ entry, onClose, onSaved }: EntryDialogProps) {
  const queryClient = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const title = useRef<HTMLInputElement>(null);
  const [first] = useState({ kind: entry?.kind ?? 'question', title: entry?.title ?? '', text: entry?.text ?? '' });
  const [form, setForm] = useState(first);
  // When the words that are being changed were written: the server refuses to replace others.
  const [seen] = useState(entry?.updated_at);
  const isChanged = form.kind !== first.kind || form.title !== first.title || form.text !== first.text;

  useEffect(() => {
    dialog.current?.showModal();
    title.current?.focus(); // else the first button has it
  }, []);
  useEffect(() => {
    const keepWords = (event: BeforeUnloadEvent) => event.preventDefault();
    if (isChanged) {
      window.addEventListener('beforeunload', keepWords);
      return () => window.removeEventListener('beforeunload', keepWords);
    }
  }, [isChanged]);

  const save = useMutation({
    mutationFn: async (over: string | undefined) => {
      if (!entry) {
        return (await addEntry(form)).id;
      }
      // Only what was changed here, so that nothing else is set back.
      const change = Object.fromEntries(Object.entries(form).filter(([name, value]) => value !== first[name as keyof typeof first]));
      await changeEntry(entry.id, { ...change, seen: over });
      return entry.id;
    },
    onSuccess: onSaved,
    onSettled: () => refreshNotebook(queryClient),
  });
  const isConflict = save.error instanceof ApiError && save.error.status === 409;

  const close = () => {
    if (!save.isPending && (!isChanged || window.confirm('Discard what you wrote?'))) {
      dialog.current?.close(); // gives the focus back
      onClose();
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (form.title.trim() && !save.isPending) {
      save.mutate(isConflict ? entry?.updated_at : seen);
    }
  };

  return (
    <dialog
      aria-label={entry ? 'Change the entry' : 'New entry'}
      className="entry-dialog"
      onCancel={(event) => event.preventDefault()}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault(); // it would close without a question
          close();
        }
      }}
      ref={dialog}
    >
      <form onSubmit={submit}>
        <div aria-label="Kind" className="highlight-kinds" role="group">
          {(Object.keys(ENTRY_KINDS) as EntryKind[]).map((kind) => (
            <button aria-pressed={kind === form.kind} className="text-button" key={kind} onClick={() => setForm({ ...form, kind })} type="button">
              {ENTRY_KINDS[kind]}
            </button>
          ))}
        </div>
        <label>
          In one line
          <input
            maxLength={500}
            onChange={(event) => setForm({ ...form, title: event.target.value })}
            placeholder={PLACEHOLDERS[form.kind]}
            ref={title}
            value={form.title}
          />
        </label>
        <label>
          Details
          <textarea
            maxLength={20_000}
            onChange={(event) => setForm({ ...form, text: event.target.value })}
            placeholder="Why, what speaks against it, what to do next"
            rows={5}
            value={form.text}
          />
        </label>
        {save.isError ? (
          <div className="is-problem" role="alert">
            {isConflict ? 'Not saved: this was changed in another window. It now says:' : `Not saved: ${errorText(save.error)}`}
            {isConflict && entry ? (
              <blockquote>
                <strong>{entry.title}</strong>
                {entry.text ? `\n${entry.text}` : ''}
              </blockquote>
            ) : null}
          </div>
        ) : null}
        <div className="entry-dialog-foot">
          <button className="plain-button" onClick={close} type="button">
            Cancel
          </button>
          <button
            className="main-button"
            disabled={!form.title.trim()}
            type="submit"
          >
            {save.isPending ? 'Saving…' : isConflict ? 'Save mine instead' : 'Save'}
          </button>
        </div>
      </form>
    </dialog>
  );
}

const PLACEHOLDERS: Record<EntryKind, string> = {
  question: 'What do you want to know?',
  idea: 'What could be tried?',
  decision: 'What was chosen?',
};
