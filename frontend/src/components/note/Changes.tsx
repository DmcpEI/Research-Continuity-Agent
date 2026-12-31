import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { type ApiNoteChange, errorText, getNoteChanges, getNoteVersions } from '../../api/client';
import { Icon } from '../Icon';
import { useIsDraft } from '../paper/useNotes';
import { helpKey, versionsKey } from './notes';
import { toMoment } from './Versions';

const SAID = { added: 'Added', removed: 'Removed', moved: 'Moved', changed: 'Changed' };

/** What changed in a note since an earlier version, line by line. Compared, not asked of a model. */
export function Changes({ id }: { id: string }) {
  const { data } = useQuery({ queryKey: versionsKey(id), queryFn: () => getNoteVersions(id) });
  const [chosen, setChosen] = useState<number | null>(null);
  const isDraft = useIsDraft(`whole ${id}`);
  const versions = data?.versions ?? [];
  const since = versions.find((version) => version.id === chosen) ?? versions[0];
  const { data: found, error } = useQuery({
    queryKey: [...helpKey(id), 'changes', since?.id],
    queryFn: () => getNoteChanges(id, since.id),
    enabled: since !== undefined && !isDraft, // what is typed is compared once it is saved
  });
  if (!since) {
    return <p className="paper-empty">{data ? 'This note has no earlier version yet. RCA keeps one now and then while you write.' : 'Loading…'}</p>;
  }
  return (
    <>
      <label className="library-find note-since">
        Since
        <span className="quiet-select">
          <select onChange={(event) => setChosen(Number(event.target.value))} value={since.id}>
            {versions.map((version) => (
              <option key={version.id} value={version.id}>
                {toMoment(version.at)}
              </option>
            ))}
          </select>
          <Icon name="down" />
        </span>
      </label>
      {error ? (
        <p className="library-problem" role="alert">{`Not compared: ${errorText(error)}`}</p>
      ) : !found ? (
        <p className="paper-empty">Loading…</p>
      ) : found.changes.every(({ what }) => what === 'same') ? (
        <p className="paper-empty">No line is different.</p>
      ) : (
        <ul className="note-changes">
          {inRuns(found.changes).map((row, index) =>
            typeof row === 'number' ? (
              <li className="is-same" key={index}>{`${row} line${row === 1 ? '' : 's'} as before`}</li>
            ) : (
              <li className={`is-${row.what}`} key={index}>
                <small>{SAID[row.what as keyof typeof SAID]}</small>
                {row.was === undefined ? null : <del>{row.was.trim()}</del>}
                {row.what === 'removed' ? <del>{row.text.trim()}</del> : <span>{row.text.trim()}</span>}
              </li>
            ),
          )}
        </ul>
      )}
    </>
  );
}

/** The changes, with how many lines stayed the same between them. */
function inRuns(changes: ApiNoteChange[]): (ApiNoteChange | number)[] {
  const rows: (ApiNoteChange | number)[] = [];
  for (const change of changes) {
    const last = rows[rows.length - 1];
    if (change.what !== 'same') {
      rows.push(change);
    } else if (typeof last === 'number') {
      rows[rows.length - 1] = last + 1;
    } else {
      rows.push(1);
    }
  }
  return rows;
}
