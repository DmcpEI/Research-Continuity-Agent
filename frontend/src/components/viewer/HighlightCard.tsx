import { type ReactNode, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { type ApiHighlight, changeHighlight, errorText, removeHighlight } from '../../api/client';
import { useEntriesOn, useSectionsOf } from '../entries/entries';
import { StandsIn, UsedIn } from '../entries/UsedIn';
import { UseIn } from '../entries/UseIn';
import { NotesState } from '../paper/NotesState';
import { discardNotes, useNotes } from '../paper/useNotes';
import { Icon } from '../Icon';
import { toLabels } from '../settings/LabelsEditor';
import { LABELS_KEY, useLabels } from '../../hooks/useLabels';
import { mayRemove, noteOf, showHighlights, withChange, withoutHighlight } from './highlights';

type HighlightCardProps = {
  sourceId: string;
  highlight: ApiHighlight;
  onKind: (kind: string) => void;
  onRemove: () => void;
  /** What can be done with any selected words. */
  children: ReactNode;
};

/** A highlight: what kind it is, and the reader's note on it. */
export function HighlightCard({ sourceId, highlight, onKind, onRemove, children }: HighlightCardProps) {
  const { id } = highlight;
  const categories = useLabels().highlight;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const target = noteOf(queryClient, sourceId, highlight);
  const notes = useNotes(target);
  const [problem, setProblem] = useState('');
  const { data: entries = [] } = useEntriesOn(sourceId);
  const usedIn = entries.filter(({ rests_on: links }) => links?.some((linked) => linked.id === `highlight:${id}`));

  const sections = useSectionsOf(id, sourceId);

  const change = useMutation({
    scope: { id: `highlight-${id}` }, // one after the other: the last choice is the one kept
    mutationFn: (kind: string) => changeHighlight(id, { kind }),
    onMutate: () => setProblem(''),
    onSuccess: (_kept, kind) => {
      onKind(kind);
      return showHighlights(queryClient, sourceId, withChange(id, { kind }));
    },
    // It may have been removed in another window: then it is not offered any more.
    onSettled: () => void queryClient.invalidateQueries({ queryKey: LABELS_KEY }),
    onError: (error) => setProblem(`The category was not changed: ${errorText(error)}`),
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
      <div aria-label="Category of the highlight" className="highlight-kinds" role="group">
        {categories.map(({ id: of, name, colour }) => (
          <button
            aria-pressed={of === kind}
            className="text-button"
            key={of}
            onClick={() => of !== kind && change.mutate(of)}
            type="button"
          >
            <span className={`highlight-dot is-${colour}`} />
            {name}
          </button>
        ))}
        <button
          aria-label="Change the categories"
          className="icon-button"
          onClick={() => navigate(toLabels('highlight'))}
          title="Change the categories"
          type="button"
        >
          <Icon name="rename" />
        </button>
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
      <StandsIn sections={sections} />
      <div className="highlight-actions">
        {children}
        <UseIn item={`highlight:${id}`} />
        <button
          className="text-button"
          disabled={remove.isPending}
          onClick={() => {
            if (mayRemove(notes.text, usedIn.length + sections.length)) {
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
