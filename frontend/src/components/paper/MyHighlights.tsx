import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type ApiHighlight, errorText, removeHighlight } from '../../api/client';
import { useEntriesOn, useSectionsOf } from '../entries/entries';
import { labelOf, useLabels } from '../../hooks/useLabels';
import { referencesIn, shortCitation } from '../references/reference';
import { KindDot } from '../viewer/KindDot';
import { mayRemove, noteOf, showHighlights, useHighlights, withoutHighlight } from '../viewer/highlights';
import { discardNotes } from './useNotes';

const FIRST = 5;

type MyHighlightsProps = { sourceId: string; title: string; onOpen: (highlight: ApiHighlight) => void };

/** What the reader marked in a paper, in reading order; a click opens the paper there. */
export function MyHighlights({ sourceId, title, onOpen }: MyHighlightsProps) {
  const { data, isError, refetch } = useHighlights(sourceId);
  const [isWhole, setWhole] = useState(false);
  const highlights = data?.highlights ?? [];
  const isLost = data?.is_pdf_read && highlights.some(({ place }) => !place);
  return (
    <section aria-labelledby="paper-highlights">
      <h2 id="paper-highlights">My highlights</h2>
      {isError ? (
        <p className="library-problem" role="alert">
          Your highlights could not be loaded.{' '}
          <button className="plain-button" onClick={() => void refetch()} type="button">
            Try again
          </button>
        </p>
      ) : null}
      {data && highlights.length === 0 ? (
        <p className="paper-empty">None yet. Select words in the paper and press Highlight.</p>
      ) : null}
      {highlights.length > 0 && data?.is_pdf_read === false ? (
        <p className="paper-empty">The PDF of this paper cannot be read, so they cannot be shown in it.</p>
      ) : null}
      {isLost ? (
        <p className="paper-empty">
          The PDF has changed since. Words that are not found in it any more, or stand in it more than once now, are kept
          here but not marked in the paper.
        </p>
      ) : null}
      {highlights.length > 0 ? (
        <>
          <ul className="paper-questions paper-highlights">
            {(isWhole ? highlights : highlights.slice(0, FIRST)).map((highlight) => {
              const { id, place } = highlight;
              return (
                <li key={id}>
                  {place ? (
                    <button onClick={() => onOpen(highlight)} type="button">
                      <Marked highlight={highlight} />
                    </button>
                  ) : (
                    <Unplaced highlight={highlight} isLost={data?.is_pdf_read === true} sourceId={sourceId} title={title} />
                  )}
                </li>
              );
            })}
          </ul>
          {!isWhole && highlights.length > FIRST ? (
            <button className="text-button" onClick={() => setWhole(true)} type="button">
              {`Show all ${highlights.length}`}
            </button>
          ) : null}
          <div className="paper-notes-foot">Kept in your library. Answers can use them, marked as yours.</div>
        </>
      ) : null}
    </section>
  );
}

function Marked({ highlight: { kind, text, note, page }, state }: { highlight: ApiHighlight; state?: string }) {
  const label = labelOf(useLabels(), 'highlight', kind);
  return (
    <>
      <span>
        <span className="highlight-kind">
          <KindDot kind={kind} />
          {label?.name ?? 'Highlight'}
        </span>
        <q className="highlight-words">{text}</q>
        {note.trim() ? <span className="highlight-note">{note}</span> : null}
      </span>
      <small>{state ?? `p. ${page}`}</small>
    </>
  );
}

function Unplaced({ highlight, isLost, sourceId, title }: { highlight: ApiHighlight; isLost: boolean; sourceId: string; title: string }) {
  const queryClient = useQueryClient();
  const { id, text, note, page } = highlight;
  const [result, setResult] = useState('');
  const { data: entries = [] } = useEntriesOn(sourceId);
  const usedIn = entries.filter(({ rests_on: links }) => links?.some((linked) => linked.id === `highlight:${id}`)).length;
  const sections = useSectionsOf(id, sourceId);
  const remove = useMutation({
    mutationFn: () => removeHighlight(id),
    onSuccess: () => {
      discardNotes(noteOf(queryClient, sourceId, highlight).key);
      return showHighlights(queryClient, sourceId, withoutHighlight(id));
    },
    onError: (error) => setResult(`Not removed: ${errorText(error)}`),
  });
  const copy = async () => {
    try {
      await navigator.clipboard.writeText([`“${text}” (${shortCitation(referencesIn(queryClient)(sourceId)) || title}, p. ${page})`, note.trim()].filter(Boolean).join('\n\n'));
      setResult('Copied');
    } catch {
      setResult('Your browser did not allow copying.');
    }
  };
  return (
    <div className="highlight-unplaced">
      <div>
        <Marked highlight={highlight} state={isLost ? `not found, was p. ${page}` : undefined} />
      </div>
      <button className="chip-button" onClick={() => void copy()} type="button">
        Copy
      </button>{' '}
      <button
        className="chip-button"
        disabled={remove.isPending}
        onClick={() => {
          if (mayRemove(note, usedIn + sections.length)) {
            remove.mutate();
          }
        }}
        type="button"
      >
        Remove
      </button>{' '}
      <span role="status">{result}</span>
    </div>
  );
}
