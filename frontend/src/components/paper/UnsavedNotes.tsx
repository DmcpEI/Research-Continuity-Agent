import { useState } from 'react';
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
  const title = titleOf ? `“${titleOf(target.sourceId)}”` : 'this paper';
  return (
    <div className="library-problem unsaved-note" role="alert">
      {target.isOnWords ? `Your note on a highlight in ${title} is not saved: ${reason} ` : `Your notes about ${title} are not saved: ${reason} `}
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
          {isConflict ? 'Keep both' : 'Try again'}
        </button>
      )}
    </div>
  );
}
