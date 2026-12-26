import { useEffect, useRef, useState } from 'react';
import type { ApiSourceSummary, Scope } from '../../api/client';
import { displayTitle, shortTitle } from './suggestions';

const MOST_ROWS = 100; // a library can hold thousands; the rest is found by typing

const KIND_NAMES: Record<string, string> = { paper: '', experiment: 'experiment' };
const kindName = ({ kind }: ApiSourceSummary) => KIND_NAMES[kind] ?? 'note';
const titleOf = (source: ApiSourceSummary) => displayTitle(source.title ?? '') || source.id;

const chosenCount = (chosen: string[]) => `${chosen.length} chosen source${chosen.length === 1 ? '' : 's'}`;

/** What a question is asked of: chosen sources, or a scope, or neither (everything). */
export type Choice = { sourceIds?: string[]; scope?: Scope };

const SCOPES: [Scope | undefined, string][] = [
  [undefined, 'Everything'],
  ['papers', 'Papers'],
  ['notes', 'My notes'],
];

/** What a question searches, in words: "All 25 sources", "Papers", "AffordGrasp", "3 of 25 sources". */
export function choiceLabel({ sourceIds: chosen, scope }: Choice, sources: ApiSourceSummary[]): string {
  if (scope) {
    return scope === 'papers' ? 'Only papers' : 'Only my notes';
  }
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

/** The chosen sources by name, for the question asked of them; nothing when it was asked of all. */
export function choiceNames({ sourceIds: chosen, scope }: Choice, sources: ApiSourceSummary[]): string {
  if (scope) {
    return scope === 'papers' ? 'papers' : 'your notes and highlights';
  }
  if (!chosen) {
    return '';
  }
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
  choice: Choice;
  onChange: (choice: Choice) => void;
  onClose: () => void;
};

/** Everything, papers or notes; or the list of sources to ask, with a box to tick at each. */
export function SourceChoice({ id, sources, choice, onChange, onClose }: SourceChoiceProps) {
  const chosen = choice.sourceIds;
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
    onChange(next.length > 0 ? { sourceIds: next } : {});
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
        <div aria-label="Where to look" className="scope-choice" role="group">
          {SCOPES.map(([scope, name]) => (
            <button
              aria-pressed={!chosen && choice.scope === scope}
              key={name}
              onClick={() => onChange(scope ? { scope } : {})}
              type="button"
            >
              {name}
            </button>
          ))}
        </div>
        <button className="text-button" onClick={onClose} type="button">
          Done
        </button>
        <input
          aria-label="Find a source"
          onChange={(event) => setFilter(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault(); // it would send the question
            }
          }}
          placeholder="Or choose sources: find one"
          ref={search}
          type="search"
          value={filter}
        />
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
