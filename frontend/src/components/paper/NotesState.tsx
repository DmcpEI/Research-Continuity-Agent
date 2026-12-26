import type { useNotes } from './useNotes';

/** Whether the notes are saved, and what to do when they are not. */
export function NotesState({ problem, state, save, keepBoth, discard }: ReturnType<typeof useNotes>) {
  const [label, act] = problem?.isConflict
    ? ['Keep both', keepBoth]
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
