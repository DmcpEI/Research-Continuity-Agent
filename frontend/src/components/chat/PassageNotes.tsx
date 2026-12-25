import { useEffect, useMemo, useRef, useState } from 'react';
import { checkPassages, type PassageStatus } from '../../api/client';
import { closestSentence, type Marker, type Note, pagesLabel, sentences } from './citations';

type PassageNotesProps = {
  notes: Note[];
  markers: Marker[];
  shown: { marker: number; times: number } | null;
  markerId: (marker: number) => string;
  onOpenSource?: (sourceId: string) => void;
};

const STATUS_TEXT: Partial<Record<PassageStatus, string>> = {
  changed: 'This passage has changed since this answer: the source was read again.',
  removed: 'This passage is no longer in your library.',
};

const SHORT = 400;

/** PDF text without the line ends inside its sentences; rows of a table keep theirs. */
const joinLines = (text: string) =>
  text.replace(/(\p{L})-[^\S\n]*\n\s*(?=\p{Ll})/gu, '$1').replace(/[^\S\n]*\n(?=[\p{Ll}(])/gu, ' ');
const asLine = (text: string) => text.replace(/\s+/g, ' ').trim();
/** The start of a passage, which is often cut in the middle of a word. */
const opening = (text: string) => asLine(text).replace(/^\p{Ll}\S*(?= )/u, '…');

const cut = (text: string) => (text.length > SHORT ? `${text.slice(0, text.lastIndexOf(' ', SHORT))} …` : text);

function Quote({ stored, claim, whole }: { stored: string; claim: string; whole: boolean }) {
  const [before, closest, after] = useMemo(() => {
    const text = joinLines(stored);
    const parts = sentences(text);
    const index = closestSentence(claim, parts);
    const start = index < 0 ? -1 : text.indexOf(parts[index]);
    return start < 0
      ? [text, '', '']
      : [text.slice(0, start), parts[index], text.slice(start + parts[index].length)];
  }, [claim, stored]);
  const mark = closest ? (
    <mark title="The sentence of this passage closest to the statement">{whole ? closest : cut(asLine(closest))}</mark>
  ) : null;
  return (
    <blockquote className={whole ? 'note-quote is-whole' : 'note-quote'}>
      {whole ? (
        <>
          {before}
          {mark}
          {after}
        </>
      ) : (
        (mark ?? cut(opening(before)))
      )}
    </blockquote>
  );
}

/** The passages behind an answer's numbers, as the library stored them when it was written. */
export function PassageNotes({ notes, markers, shown, markerId, onOpenSource }: PassageNotesProps) {
  const [whole, setWhole] = useState<number[]>([]);
  const [statuses, setStatuses] = useState<Record<string, PassageStatus>>({});
  const [checkFailed, setCheckFailed] = useState(false);
  const check = useRef<'due' | 'running' | 'done'>('due');
  const items = useRef<Record<number, HTMLLIElement | null>>({});
  const lit = shown ? markers[shown.marker]?.note.number : undefined;

  useEffect(() => {
    if (lit !== undefined) {
      items.current[lit]?.focus({ preventScroll: true });
      items.current[lit]?.scrollIntoView({ block: 'nearest' });
    }
  }, [lit, shown]);

  // Whether the library still holds these passages: asked once, when the reader first turns to
  // them; a failed check is tried again the next time.
  const checkOnce = () => {
    const passages = notes.flatMap(({ passage }) =>
      passage ? [{ node_id: passage.node_id, text_sha256: passage.text_sha256 }] : [],
    );
    if (check.current !== 'due' || passages.length === 0) {
      return;
    }
    check.current = 'running';
    checkPassages(passages)
      .then((results) => {
        setStatuses(Object.fromEntries(results.map((result) => [result.node_id, result.status])));
        setCheckFailed(false);
        check.current = 'done';
      })
      .catch(() => {
        setCheckFailed(true);
        check.current = 'due';
      });
  };

  return (
    <aside aria-label="Passages cited" className="notes" onFocus={checkOnce} onPointerEnter={checkOnce}>
      <ol>
        {notes.map(({ number, sourceId, title, passage }) => {
          const isLit = number === lit;
          const marker = isLit && shown ? shown.marker : markers.findIndex(({ note }) => note.number === number);
          const isWhole = whole.includes(number);
          const status = passage ? STATUS_TEXT[statuses[passage.node_id]] : undefined;
          const place = [title, pagesLabel(passage)].filter(Boolean).join(', ');
          return (
            <li
              aria-label={`Passage ${number}`}
              className={isLit ? 'note is-lit' : 'note'}
              key={number}
              ref={(item) => {
                items.current[number] = item;
              }}
              tabIndex={-1}
            >
              {marker < 0 ? (
                <span className="note-number">{number}</span>
              ) : (
                <button
                  aria-label={`Back to the text from passage ${number}`}
                  className="note-number"
                  onClick={() => {
                    const button = document.getElementById(markerId(marker));
                    button?.focus({ preventScroll: true });
                    button?.scrollIntoView({ block: 'nearest' });
                  }}
                  type="button"
                >
                  {number}
                </button>
              )}
              <div className="note-body">
                {passage ? <Quote claim={markers[marker]?.claim ?? ''} stored={passage.text} whole={isWhole} /> : null}
                <p className="note-source">
                  {onOpenSource ? (
                    <button aria-label={`Open ${place}`} onClick={() => onOpenSource(sourceId)} type="button">
                      {place}
                    </button>
                  ) : (
                    place
                  )}
                </p>
                {status ? (
                  <p className="note-status" role="status">
                    {status}
                  </p>
                ) : null}
                {passage ? (
                  <button
                    aria-expanded={isWhole}
                    className="note-more"
                    onClick={() =>
                      setWhole((previous) =>
                        isWhole ? previous.filter((item) => item !== number) : [...previous, number],
                      )
                    }
                    type="button"
                  >
                    Whole passage
                  </button>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>
      {checkFailed ? <p className="note-status">Could not check whether these passages changed.</p> : null}
    </aside>
  );
}
