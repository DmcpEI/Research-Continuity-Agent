import { type ReactNode, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type ApiHighlight, changeHighlight, errorText, type HighlightKind, removeHighlight } from '../../api/client';
import { useEntriesOn } from '../entries/entries';
import { UsedIn } from '../entries/UsedIn';
import { UseIn } from '../entries/UseIn';
import { NotesState } from '../paper/NotesState';
import { discardNotes, useNotes } from '../paper/useNotes';
import { Icon } from '../Icon';
import { KINDS, mayRemove, noteOf, showHighlights, withChange, withoutHighlight } from './highlights';

type HighlightCardProps = {
  sourceId: string;
  highlight: ApiHighlight;
  onKind: (kind: HighlightKind) => void;
  onRemove: () => void;
  /** What can be done with any selected words. */
  children: ReactNode;
};

/** A highlight: what kind it is, and the reader's note on it. */
export function HighlightCard({ sourceId, highlight, onKind, onRemove, children }: HighlightCardProps) {
  const { id } = highlight;
  const queryClient = useQueryClient();
  const target = noteOf(queryClient, sourceId, highlight);
  const notes = useNotes(target);
  const [problem, setProblem] = useState('');
  const { data: entries = [] } = useEntriesOn(sourceId);
  const usedIn = entries.filter(({ rests_on: links }) => links?.some((linked) => linked.id === `highlight:${id}`));

  const change = useMutation({
    scope: { id: `highlight-${id}` }, // one after the other: the last choice is the one kept
    mutationFn: (kind: HighlightKind) => changeHighlight(id, { kind }),
    onMutate: () => setProblem(''),
    onSuccess: (_kept, kind) => {
      onKind(kind);
      return showHighlights(queryClient, sourceId, withChange(id, { kind }));
    },
    onError: (error) => setProblem(`The kind was not changed: ${errorText(error)}`),
  });
  const remove = useMutation({
    mutationFn: () => removeHighlight(id),
    onMutate: () => setProblem(''),
    onSuccess: () => {
      discardNotes(target.key);
      onRemove();
      return showHighlights(queryClient, sourceId, withoutHighlight(id));
    },
    onError: (error) => setProblem(`Not removed: ${errorText(error)}`),
  });
  const kind = change.isPending ? change.variables : highlight.kind;

  return (
    <div className="highlight-card">
      <div aria-label="Kind of highlight" className="highlight-kinds" role="group">
        {(Object.keys(KINDS) as HighlightKind[]).map((name) => (
          <button
            aria-pressed={name === kind}
            className="text-button"
            key={name}
            onClick={() => name !== kind && change.mutate(name)}
            type="button"
          >
            <span className={`highlight-dot is-${name}`} />
            {KINDS[name]}
          </button>
        ))}
      </div>
      <textarea
        aria-label="Note on these words"
        maxLength={10_000}
        // Not after a failure: the button pressed under the note would go before the press ends.
        onBlur={() => (notes.problem ? undefined : notes.save())}
        onChange={(event) => notes.type(event.target.value)}
        placeholder="Add a note"
        rows={2}
        value={notes.text}
      />
      <div className="paper-notes-foot">
        <NotesState {...notes} />
        {problem ? (
          <span className="is-problem" role="alert">
            {problem}
          </span>
        ) : null}
      </div>
      <UsedIn entries={usedIn.map(({ id: entry, title }) => ({ id: entry, text: title }))} />
      <div className="highlight-actions">
        {children}
        <UseIn item={`highlight:${id}`} usedIn={usedIn.map((entry) => entry.id)} />
        <button
          className="text-button"
          disabled={remove.isPending}
          onClick={() => {
            if (mayRemove(notes.text, usedIn.length)) {
              remove.mutate();
            }
          }}
          type="button"
        >
          <Icon name="remove" />
          Remove
        </button>
      </div>
    </div>
  );
}
