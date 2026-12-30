import { useEffect, useMemo, useRef, useState } from 'react';
import { type ApiCitedPassage, checkPassages, type PassageStatus } from '../../api/client';
import { toEntryId } from '../entries/entries';
import { Icon } from '../Icon';
import type { OpenPassage, OpenSource } from '../viewer/openPassage';
import { closestPart, type Marker, type Note, ownLabel, pagesLabel } from './citations';
import { shortTitle } from './suggestions';

type PassageNotesProps = {
  notes: Note[];
  markers: Marker[];
  shown: { marker: number; times: number } | null;
  markerId: (marker: number) => string;
  onOpenSource?: OpenSource;
};

const STATUS_TEXT: Partial<Record<PassageStatus, string>> = {
  changed: 'This passage has changed since this answer: the source was read again.',
  removed: 'This passage is no longer in your library.',
};

const ENTRY_STATUS_TEXT: typeof STATUS_TEXT = {
  changed: 'You changed this entry since this answer. Open it to see how it stands now.',
  removed: 'This entry is no longer in your notebook.',
};

// The presses that have had the focus: the notes are drawn again on a resize or another
// conversation, and an old press must not take the focus from what is being typed then.
const focused = new WeakSet<object>();

const SHORT = 400;

/** PDF text without the line ends inside its sentences; rows of a table keep theirs. */
const joinLines = (text: string) =>
  text.replace(/(\p{L})-[^\S\n]*\n\s*(?=\p{Ll})/gu, '$1').replace(/[^\S\n]*\n(?=[\p{Ll}(])/gu, ' ');
const asLine = (text: string) => text.replace(/\s+/g, ' ').trim();
/** The start of a passage, which is often cut in a sentence or a word. No word goes: it can be "not". */
const opening = (text: string) => `…${asLine(text)}`;

const cut = (text: string) => (text.length > SHORT ? `${text.slice(0, text.lastIndexOf(' ', SHORT))} …` : text);

const isHighlight = (id: string) => id.includes('#highlight-');
const isEntry = (id: string) => id.startsWith('chk:entry/');
/** An entry's own title and details, without the lines on what it rests on and where it is used. */
const ownWords = (text: string) => text.split(/\n(?=It (?:rests on|is used in):\n)/)[0];

/** A passage split at the sentence closest to a statement; that is empty when none is close, and for
 * a highlight or an entry, whose words are all meant. */
function splitAtClosest({ node_id, text: stored }: ApiCitedPassage, claim: string): [string, string, string] {
  const text = joinLines(stored);
  const [start, end] = (isHighlight(node_id) || isEntry(node_id) ? null : closestPart(claim, text)) ?? [text.length, text.length];
  return [text.slice(0, start), text.slice(start, end), text.slice(end)];
}

/** What to open of the passage behind a marker: its text, the words to mark, and its page. */
export const toOpenPassage = (passage: ApiCitedPassage | null, claim: string): OpenPassage | undefined =>
  // Notes on a paper are not in the paper.
  passage && !passage.node_id.includes('#notes-')
    ? { text: passage.text, quote: splitAtClosest(passage, claim)[1], page: passage.page_start ?? null }
    : undefined;

type QuoteProps = { passage: ApiCitedPassage; claim: string; whole: boolean };

function Quote({ passage, claim, whole }: QuoteProps) {
  const { node_id } = passage;
  const [before, closest, after] = useMemo(() => splitAtClosest(passage, claim), [claim, passage]);
  // The first passage of a source, or one that is the source itself, starts where the source does.
  const start = /^src:|:0+$/.test(node_id) ? asLine : opening;
  if (isEntry(node_id)) {
    return <blockquote className="note-quote is-whole">{whole ? passage.text : cut(ownWords(passage.text))}</blockquote>;
  }
  const mark = closest ? (
    <mark title="The sentence of this passage closest to the statement">
      {whole ? closest : cut(before.trim() ? asLine(closest) : start(closest))}
    </mark>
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
        (mark ?? cut(start(before)))
      )}
    </blockquote>
  );
}

/** What stands under each passage as its source: a short name, or the title when another source of the
 * same answer would read the same. */
function labelsOf(notes: Note[]): Map<string, string> {
  const titles = new Map(notes.map(({ sourceId, title }) => [sourceId, title]));
  return new Map(
    [...titles].map(([sourceId, title]) => {
      const label = shortTitle(title);
      const isShared = [...titles.values()].some((other) => other !== title && shortTitle(other) === label);
      return [sourceId, isShared ? title : label];
    }),
  );
}

/** The passages behind an answer's numbers, as the library stored them when it was written. */
export function PassageNotes({ notes, markers, shown, markerId, onOpenSource }: PassageNotesProps) {
  const [whole, setWhole] = useState<number[]>([]);
  const [statuses, setStatuses] = useState<Record<string, PassageStatus>>({});
  const [checkFailed, setCheckFailed] = useState(false);
  const check = useRef<'due' | 'running' | 'done'>('due');
  const items = useRef<Record<number, HTMLLIElement | null>>({});
  const labels = useMemo(() => labelsOf(notes), [notes]);
  // An older answer can have passages and no numbers: then the first one.
  const lit = shown ? (markers[shown.marker]?.note ?? notes[0])?.number : undefined;

  useEffect(() => {
    if (shown && lit !== undefined) {
      if (!focused.has(shown)) {
        focused.add(shown);
        items.current[lit]?.focus({ preventScroll: true });
      }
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

  const open = (number: number, sourceId: string, passage: ApiCitedPassage | null, claim: string) => {
    onOpenSource?.(sourceId, toOpenPassage(passage, claim));
    // The panel takes room, so the notes can move below the answer: keep this one in sight.
    requestAnimationFrame(() => items.current[number]?.scrollIntoView({ block: 'nearest' }));
  };

  return (
    <aside aria-label="Passages cited" className="notes" onFocus={checkOnce} onPointerEnter={checkOnce}>
      <ol>
        {notes.map(({ number, sourceId, title, passage }) => {
          const isLit = number === lit;
          const marker = isLit && shown && markers[shown.marker] ? shown.marker : markers.findIndex(({ note }) => note.number === number);
          const isWhole = whole.includes(number);
          const status = passage ? (toEntryId(sourceId) ? ENTRY_STATUS_TEXT : STATUS_TEXT)[statuses[passage.node_id]] : undefined;
          const place = [labels.get(sourceId), pagesLabel(passage)].filter(Boolean).join(', ');
          const own = passage ? ownLabel(passage) : '';
          const placeShown = place.replace(/ (?=[\d–]+$)/, '\u00a0'); // "p. 6" stays on one line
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
                {own ? <p className="note-own">{own}</p> : null}
                {passage ? <Quote claim={markers[marker]?.claim ?? ''} passage={passage} whole={isWhole} /> : null}
                {passage?.note ? <p className="note-said">{isWhole ? passage.note : cut(passage.note)}</p> : null}
                <div className="note-actions">
                  {onOpenSource ? (
                    <button
                      aria-label={`Open ${place}`}
                      className="chip-button"
                      onClick={() => open(number, sourceId, passage, markers[marker]?.claim ?? '')}
                      title={title}
                      type="button"
                    >
                      {placeShown}
                    </button>
                  ) : (
                    <span title={title}>{placeShown}</span>
                  )}
                  {passage ? (
                    <button
                      aria-expanded={isWhole}
                      className="text-button"
                      onClick={() =>
                        setWhole((previous) =>
                          isWhole ? previous.filter((item) => item !== number) : [...previous, number],
                        )
                      }
                      type="button"
                    >
                      Whole passage
                      <Icon name="down" />
                    </button>
                  ) : null}
                </div>
                {status ? (
                  <p className="note-status" role="status">
                    {status}
                  </p>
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
