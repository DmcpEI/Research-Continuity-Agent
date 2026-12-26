import { useEffect, useRef, useState } from 'react';
import type { ApiSourceSummary } from '../../api/client';
import { displayTitle, shortTitle } from './suggestions';

const MOST_ROWS = 100; // a library can hold thousands; the rest is found by typing

const KIND_NAMES: Record<string, string> = { paper: '', experiment: 'experiment' };
const kindName = ({ kind }: ApiSourceSummary) => KIND_NAMES[kind] ?? 'note';
const titleOf = (source: ApiSourceSummary) => displayTitle(source.title ?? '') || source.id;

const chosenCount = (chosen: string[]) => `${chosen.length} chosen source${chosen.length === 1 ? '' : 's'}`;

/** What a question searches, in words: "All 25 sources", "AffordGrasp", "3 of 25 sources". */
export function choiceLabel(chosen: string[] | undefined, sources: ApiSourceSummary[]): string {
  if (!chosen) {
    return sources.length === 1 ? 'Your 1 source' : `All ${sources.length} sources`;
  }
  if (sources.length === 0) {
    return chosenCount(chosen); // the list is empty, or did not load
  }
  const here = sources.filter(({ id }) => chosen.includes(id));
  if (here.length === 1) {
    return shortTitle(titleOf(here[0]));
  }
  return here.length === 0 ? 'Removed sources' : `${here.length} of ${sources.length} sources`;
}

/** The chosen sources by name, for the question asked of them. */
export function choiceNames(chosen: string[], sources: ApiSourceSummary[]): string {
  if (sources.length === 0) {
    return chosenCount(chosen);
  }
  const names = sources.filter(({ id }) => chosen.includes(id)).map((source) => shortTitle(titleOf(source)));
  const more = names.length - 3;
  return names.length === 0 ? 'removed sources' : names.slice(0, 3).join(', ') + (more > 0 ? ` and ${more} more` : '');
}

type SourceChoiceProps = {
  id: string;
  sources: ApiSourceSummary[];
  chosen?: string[]; // none: all of them
  onChange: (chosen: string[] | undefined) => void;
  onClose: () => void;
};

/** The list of sources to ask, with a box to tick at each. */
export function SourceChoice({ id, sources, chosen, onChange, onClose }: SourceChoiceProps) {
  const [filter, setFilter] = useState('');
  const search = useRef<HTMLInputElement | null>(null);
  useEffect(() => search.current?.focus(), []);

  // What was chosen when the list opened stands first; ticking a row does not move it.
  const [first] = useState(() => new Set(chosen));
  const seen = new Map<string, number>();
  sources.forEach((source) => seen.set(titleOf(source), (seen.get(titleOf(source)) ?? 0) + 1));
  /** What tells it from the others: its kind, and its ID when another one has its title. */
  const detail = (source: ApiSourceSummary) =>
    [kindName(source), (seen.get(titleOf(source)) ?? 0) > 1 ? source.id.replace(/^src:[^/]*\//, '') : '']
      .filter(Boolean)
      .join(', ');
  const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
  const matches = sources
    .filter((source) => {
      const text = `${titleOf(source)} ${detail(source)}`.toLowerCase();
      return words.every((word) => text.includes(word));
    })
    .sort((a, b) => Number(first.has(b.id)) - Number(first.has(a.id)));
  const rows = matches.slice(0, MOST_ROWS);

  const toggle = (sourceId: string) => {
    // Sources that left the library go from the choice with the first change.
    const kept = sources.map((source) => source.id).filter((item) => chosen?.includes(item));
    const next = kept.includes(sourceId) ? kept.filter((item) => item !== sourceId) : [...kept, sourceId];
    onChange(next.length > 0 ? next : undefined);
  };

  return (
    <div
      aria-label="Sources to ask"
      className="source-choice"
      id={id}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          onClose();
        }
      }}
      role="group"
    >
      <div className="source-choice-head">
        <input
          aria-label="Find a source"
          onChange={(event) => setFilter(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault(); // it would send the question
            }
          }}
          placeholder="Find a source"
          ref={search}
          type="search"
          value={filter}
        />
        {chosen ? (
          <button
            className="text-button"
            onClick={() => {
              onChange(undefined);
              search.current?.focus(); // this button goes
            }}
            type="button"
          >
            Use all
          </button>
        ) : null}
        <button className="text-button" onClick={onClose} type="button">
          Done
        </button>
      </div>
      <ul>
        {rows.map((source) => (
          <li key={source.id}>
            <label title={titleOf(source)}>
              <input
                checked={chosen?.includes(source.id) ?? false}
                onChange={() => toggle(source.id)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault();
                  }
                }}
                type="checkbox"
              />
              <span>{titleOf(source)}</span>
              {detail(source) ? <small>{detail(source)}</small> : null}
            </label>
          </li>
        ))}
      </ul>
      <p role="status">
        {sources.length === 0
          ? 'There is no source to choose.'
          : matches.length === 0
            ? `No source matches “${filter.trim()}”.`
            : matches.length > MOST_ROWS
              ? `Showing ${MOST_ROWS} of ${matches.length}. Type to find the others.`
              : ''}
      </p>
    </div>
  );
}
