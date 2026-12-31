import { useState } from 'react';
import { conflictLabel } from './NotesState';
import { askToDiscard, keepBoth, saveNotes, type Unsaved } from './useNotes';

type UnsavedNotesProps = {
  notes: readonly Unsaved[];
  /** Names the paper, where that is not clear from the page. */
  titleOf?: (sourceId: string) => string;
};

/** Notes that could not be saved and are not on the page, with the way out of it. */
export function UnsavedNotes({ notes, titleOf }: UnsavedNotesProps) {
  return notes.map((note) => <UnsavedNote key={note.target.key} note={note} titleOf={titleOf} />);
}

const ABOUT = {
  paper: (title: string) => `Your notes about ${title} are`,
  words: (title: string) => `Your note on a highlight in ${title} is`,
  note: (title: string) => `Your note ${title} is`,
  section: (title: string) => `What you wrote for the section ${title} is`,
  template: (title: string) => `The text of your template ${title} is`,
};

function UnsavedNote({ note: { target, text, reason, isConflict, isGone }, titleOf }: { note: Unsaved; titleOf?: UnsavedNotesProps['titleOf'] }) {
  const [copied, setCopied] = useState('');
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied('Copied');
    } catch {
      setCopied('Your browser did not allow copying.');
    }
  };
  const called = target.called?.(text) ?? titleOf?.(target.sourceId);
  const title = called ? `“${called}”` : 'this paper';
  return (
    <div className="library-problem unsaved-note" role="alert">
      {`${ABOUT[target.what](title)} not saved: ${reason} `}
      {isGone ? (
        <>
          <p>{text}</p>
          <button className="plain-button" onClick={() => void copy()} type="button">
            Copy it
          </button>{' '}
          <button className="plain-button" onClick={() => askToDiscard(target.key)} type="button">
            Discard it
          </button>{' '}
          {copied}
        </>
      ) : (
        <button className="plain-button" onClick={() => void (isConflict ? keepBoth(target) : saveNotes(target.key))} type="button">
          {isConflict ? conflictLabel(target.what) : 'Try again'}
        </button>
      )}
    </div>
  );
}
