import { useEffect, useRef, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { type ApiLinked, type ApiNotebookItem, errorText, getNotebook } from '../../api/client';
import { useSources } from '../../hooks/useSources';
import { displayTitle } from '../chat/suggestions';
import { Linked } from '../entries/EntryItem';
import { toSearched, toWords } from '../notebook/matches';

type AddThingsProps = {
  title: string;
  /** How many things are in the section: so many more are asked for, as they are not shown. */
  there: number;
  isThere: (item: string) => boolean;
  onAdd: (item: ApiLinked) => void;
  onClose: () => void;
};

const SHOWN = 8;
const SOURCES = 4;

const linkedOf = ({ id, kind, title, question, text, sources, titles, page, highlight_kind, status, label }: ApiNotebookItem): ApiLinked => ({
  id,
  kind,
  text: id.startsWith('file:') ? '' : (title || question || text).slice(0, 300),
  sources,
  titles,
  page,
  highlight_kind,
  status,
  label,
});

/** Finds what is in the notebook, a paper or an experiment, and puts it in a section; it stays open for the next. */
export function AddThings({ title, there, isThere, onAdd, onClose }: AddThingsProps) {
  const [typed, setTyped] = useState('');
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.focus(), []);
  const { data, isError, error } = useQuery({
    queryKey: ['notebook', 'to put in', typed.trim(), there],
    queryFn: () => getNotebook({ q: typed.trim() }, there + SHOWN),
    gcTime: 10_000, // each letter typed is another list
    placeholderData: keepPreviousData,
  });
  const { data: sources = [] } = useSources();
  const words = toWords(typed);
  const whole = sources
    .filter(({ kind, title: of }) => kind !== 'note' && words.length > 0 && words.every((word) => toSearched(displayTitle(of)).includes(word)))
    .map(({ id, kind, title: of }): ApiLinked => ({ id: `source:${id}`, kind: kind as 'paper' | 'experiment', text: '', sources: [id], titles: [of] }))
    .filter(({ id }) => !isThere(id))
    .slice(0, SOURCES);
  const kept = (data?.items.map(linkedOf) ?? []).filter(({ id }) => !isThere(id)).slice(0, SHOWN);
  const found = [...whole, ...kept];
  return (
    <div
      aria-label={`Add to ${title}`}
      className="use-in outline-add"
      onKeyDown={(event) => (event.key === 'Escape' ? onClose() : undefined)}
      role="group"
    >
      <input
        aria-label="Find something to add"
        maxLength={1000}
        onChange={(event) => setTyped(event.target.value)}
        placeholder="Find a highlight, note, answer, decision, paper or run"
        ref={field}
        value={typed}
      />
      <ul className="paper-questions entry-links">
        {found.map((item) => (
          <li key={item.id}>
            <button
              onClick={() => {
                onAdd(item);
                field.current?.focus(); // this button goes
              }}
              type="button"
            >
              <Linked linked={item} />
            </button>
          </li>
        ))}
      </ul>
      {found.length === 0 && data ? <p>{typed.trim() ? 'Nothing else matches.' : 'Your notebook has nothing else yet. Type to find a paper or a run.'}</p> : null}
      {isError ? <p className="is-problem" role="alert">{`Your notebook could not be searched: ${errorText(error)}`}</p> : null}
      <div className="use-in-new">
        <button className="text-button" onClick={onClose} type="button">
          Close
        </button>
      </div>
    </div>
  );
}
