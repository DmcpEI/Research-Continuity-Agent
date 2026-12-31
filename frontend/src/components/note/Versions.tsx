import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type ApiNoteText, errorText, getNoteVersion, getNoteVersions } from '../../api/client';
import { saveNotes, useIsDraft } from '../paper/useNotes';
import { keepNote, noteTextKey, versionsKey } from './notes';

const FIRST = 5;

export const toMoment = (value: string) =>
  new Date(value).toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });

/** The texts a note had before, and the way back to one of them. */
export function Versions({ id, onRestored }: { id: string; onRestored: () => void }) {
  const queryClient = useQueryClient();
  const { data, isError, refetch } = useQuery({ queryKey: versionsKey(id), queryFn: () => getNoteVersions(id) });
  const [openId, setOpenId] = useState<number | null>(null);
  const [isWhole, setWhole] = useState(false);
  const versions = data?.versions ?? [];
  if (versions.length === 0 && !isError) {
    return null;
  }
  return (
    <section aria-labelledby="note-versions">
      <h2 id="note-versions">Earlier versions</h2>
      {isError ? (
        <p className="library-problem" role="alert">
          They could not be loaded.{' '}
          <button className="plain-button" onClick={() => void refetch()} type="button">
            Try again
          </button>
        </p>
      ) : null}
      <ul className="paper-questions">
        {(isWhole ? versions : versions.slice(0, FIRST)).map(({ id: own, at, characters }) => (
          <li key={own}>
            <button aria-expanded={own === openId} onClick={() => setOpenId(own === openId ? null : own)} type="button">
              <span>{toMoment(at)}</span>
              <small>{`${characters.toLocaleString()} character${characters === 1 ? '' : 's'}`}</small>
            </button>
            {own === openId ? (
              <OpenVersion
                id={id}
                onRestored={() => {
                  setOpenId(null);
                  void queryClient.invalidateQueries({ queryKey: versionsKey(id) });
                  onRestored();
                }}
                version={own}
              />
            ) : null}
          </li>
        ))}
      </ul>
      {!isWhole && versions.length > FIRST ? (
        <button className="text-button" onClick={() => setWhole(true)} type="button">
          {`Show all ${versions.length}`}
        </button>
      ) : null}
    </section>
  );
}

function OpenVersion({ id, version, onRestored }: { id: string; version: number; onRestored: () => void }) {
  const queryClient = useQueryClient();
  const { data, error } = useQuery({
    queryKey: [...versionsKey(id), version],
    queryFn: () => getNoteVersion(id, version),
    staleTime: Infinity, // it does not change
  });
  const isDraft = useIsDraft(`whole ${id}`);
  const restore = useMutation({
    mutationFn: async (text: string) => {
      await saveNotes(`whole ${id}`); // what was typed last is kept as a version too
      const now = queryClient.getQueryData<ApiNoteText>(noteTextKey(id))?.text ?? '';
      await keepNote(queryClient, id, text, now, true);
    },
    onSuccess: onRestored,
    // Changed in another window: that text comes on the page, and can be gone back from.
    onError: () => queryClient.invalidateQueries({ queryKey: noteTextKey(id) }),
  });
  if (!data) {
    return <p className="paper-empty">{error ? `Not opened: ${errorText(error)}` : 'Loading…'}</p>;
  }
  return (
    <div className="note-version">
      <pre className="source-file">{data.text}</pre>
      <button
        className="plain-button"
        disabled={restore.isPending || isDraft} // until the page has saved what was typed
        onClick={() => restore.mutate(data.text)}
        type="button"
      >
        Go back to this version
      </button>
      <small>The text there is now stays in this list.</small>
      {restore.isError ? (
        <p className="library-problem" role="alert">{`Not changed: ${errorText(restore.error)}`}</p>
      ) : null}
    </div>
  );
}
