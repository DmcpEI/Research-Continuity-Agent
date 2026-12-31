import type { NotesTarget, useNotes } from './useNotes';

/** What to do when another window saved meanwhile. The other text stays: before this one, or as an earlier version. */
export const conflictLabel = (what: NotesTarget['what']) => (what === 'note' ? 'Save mine' : 'Keep both');

/** Whether the notes are saved, and what to do when they are not. */
export function NotesState({ problem, state, what, save, keepBoth, discard }: ReturnType<typeof useNotes>) {
  const [label, act] = problem?.isConflict
    ? [conflictLabel(what), keepBoth]
    : problem?.isGone
      ? ['Discard it', discard]
      : ['Try again', save];
  return (
    <span role="status">
      {state === 'saved' ? 'Saved' : state === 'saving' ? 'Saving…' : ''}
      {problem ? (
        <span className="is-problem">
          {`Not saved: ${problem.reason} `}
          <button className="chip-button" onClick={act} type="button">
            {label}
          </button>
        </span>
      ) : null}
    </span>
  );
}
