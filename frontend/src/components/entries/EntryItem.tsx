import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type ApiLinked, type ApiOffer, changeEntry, changeLinks, errorText, removeEntry, turnDownOffer } from '../../api/client';
import { refreshAfter } from '../../hooks/useSavedAnswers';
import { useChatLinks } from '../../hooks/useChatLinks';
import { labelOf, useLabels } from '../../hooks/useLabels';
import { useSources } from '../../hooks/useSources';
import { displayTitle } from '../chat/suggestions';
import { Icon } from '../Icon';
import { isDay } from '../notebook/markdown';
import { Marked } from '../notebook/Marked';
import { withoutMarks } from '../notebook/matches';
import { toDay } from '../paper/paperWork';
import { KindDot } from '../viewer/KindDot';
import { ENTRY_KINDS, type Entry, linkKind, statusName } from './entries';

type EntryItemProps = {
  entry: Entry;
  words: string;
  isWhole: boolean;
  onToggle: () => void;
  onEdit: () => void;
  onExport: () => void;
  onOpenLinked: (linked: ApiLinked) => void;
  /** Something new that may answer it. */
  offer?: ApiOffer;
};

/** A question, an idea or a decision; opened, with what it rests on. */
export function EntryItem({ entry, words, isWhole, onToggle, onEdit, onExport, onOpenLinked, offer }: EntryItemProps) {
  const { kind, status, title, text, titles, at } = entry;
  const labels = useLabels();
  const from = titles.length > 1 ? `${titles.length} sources` : displayTitle(titles[0] ?? '');
  return (
    <>
      <button aria-expanded={isWhole} className="notebook-open" onClick={onToggle} type="button">
        <span className="notebook-facts">
          <span className="highlight-kind">{ENTRY_KINDS[kind]}</span>
          <span className={`entry-status is-${status}`}>{statusName(labels, entry)}</span>
          <span className="notebook-from">
            <Marked length={200} text={from} words={words} />
          </span>
          <span>{isDay(at) && toDay(at)}</span>
        </span>
        <span className="notebook-question">
          <Marked length={500} text={title} words={words} />
        </span>
        {text.trim() ? (
          <span className={isWhole ? 'notebook-words entry-text' : 'notebook-words'}>
            <Marked length={isWhole ? text.length : 300} text={text.trim()} words={words} />
          </span>
        ) : null}
      </button>
      {offer ? <Offered offer={offer} onOpenLinked={onOpenLinked} /> : null}
      {isWhole ? <Opened entry={entry} onEdit={onEdit} onExport={onExport} onOpenLinked={onOpenLinked} /> : null}
    </>
  );
}

const NAMED = 3;

function Offered({ offer: { id, question, sources }, onOpenLinked }: { offer: ApiOffer } & Pick<EntryItemProps, 'onOpenLinked'>) {
  const queryClient = useQueryClient();
  const { askAgain } = useChatLinks();
  const turnDown = useMutation({
    mutationFn: () => turnDownOffer(id, sources.map((source) => source.id)),
    onSettled: refreshAfter(queryClient),
  });
  const more = sources.length - NAMED;
  return (
    <div className="entry-offer">
      <p>Added since, and may answer this:</p>
      <ul>
        {sources.slice(0, NAMED).map((source) => (
          <li key={source.id}>
            <button
              className="text-button"
              onClick={() => {
                const kind = source.id.startsWith('src:pdf/') ? 'paper' : 'experiment'; // the others open beside the list
                onOpenLinked({ id: `source:${source.id}`, kind, text: '', sources: [source.id], titles: [source.title] });
              }}
              type="button"
            >
              {displayTitle(source.title)}
            </button>
          </li>
        ))}
      </ul>
      {more > 0 ? <p>{`and ${more} more`}</p> : null}
      <div className="entry-add">
        <button className="chip-button" onClick={() => askAgain(question)} type="button">
          Ask again
        </button>
        <button className="chip-button" disabled={turnDown.isPending} onClick={() => turnDown.mutate()} type="button">
          Not now
        </button>
        <span role="alert">{turnDown.isError ? `Not changed: ${errorText(turnDown.error)}` : ''}</span>
      </div>
    </div>
  );
}

function Opened({ entry, onEdit, onExport, onOpenLinked }: Pick<EntryItemProps, 'entry' | 'onEdit' | 'onExport' | 'onOpenLinked'>) {
  const { id, kind, status, label, rests_on: restsOn = [] } = entry;
  const queryClient = useQueryClient();
  const labels = useLabels();
  const onSettled = refreshAfter(queryClient);
  const setStatus = useMutation({
    scope: { id: `status-${id}` }, // one after the other: the last choice is the one kept
    mutationFn: (next: string) => changeEntry(id, { status: next }),
    onSettled,
  });
  const remove = useMutation({ mutationFn: () => removeEntry(id), onSettled });
  const links = useMutation({ mutationFn: (change: { add?: string[]; remove?: string[] }) => changeLinks(id, change), onSettled });
  const failed = [setStatus, remove, links].find(({ isError }) => isError);
  return (
    <div className="entry-opened">
      <h3>Rests on</h3>
      {restsOn.length === 0 ? (
        <p>Nothing yet. Add a source here, or press “Use in…” at a highlight, an answer or another entry.</p>
      ) : (
        <ul className="paper-questions entry-links">
          {restsOn.map((linked) => (
            <li key={linked.id}>
              {linked.gone ? (
                <div>
                  <Linked linked={linked} />
                </div>
              ) : (
                <button onClick={() => onOpenLinked(linked)} type="button">
                  <Linked linked={linked} />
                </button>
              )}
              <button
                aria-label={`Take off ${linkKind(labels, linked).toLowerCase()} ${linked.text || displayTitle(linked.titles[0] ?? '')}`.slice(0, 120)}
                className="icon-button"
                onClick={() => {
                  // What is gone cannot be linked again: these are the last of its words.
                  if (!linked.gone || window.confirm('Take this off? It is no longer in your library, so its words go with it.')) {
                    links.mutate({ remove: [linked.id] });
                  }
                }}
                title="No longer rests on this"
                type="button"
              >
                <Icon name="close" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <AddSource isLinked={(item) => restsOn.some((linked) => linked.id === item && !linked.gone)} onAdd={(item) => links.mutate({ add: [item] })} />
      <div className="notebook-made">
        <label className="library-find">
          Status
          <span className="quiet-select">
            <select
              onChange={(event) => setStatus.mutate(event.target.value)}
              value={setStatus.isPending ? setStatus.variables : (label ?? status)}
            >
              {/* Its own, when the list is not loaded: else another would be shown as chosen. */}
              {labelOf(labels, kind, label ?? status) ? null : <option value={label ?? status}>{statusName(labels, entry)}</option>}
              {labels[kind].map(({ id: value, name }) => (
                <option key={value} value={value}>
                  {name}
                </option>
              ))}
            </select>
            <Icon name="down" />
          </span>
        </label>
        <button className="chip-button" onClick={onEdit} type="button">
          Edit
        </button>
        <button className="chip-button" onClick={onExport} title="As one Markdown file, with all it rests on" type="button">
          Export
        </button>
        <button
          className="chip-button"
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(`Remove this ${ENTRY_KINDS[kind].toLowerCase()}? What it rests on stays.`)) {
              remove.mutate();
            }
          }}
          type="button"
        >
          Remove
        </button>
        <span role="alert">{failed ? `Not changed: ${errorText(failed.error)}` : ''}</span>
      </div>
    </div>
  );
}

/** What stands at the other end of a link, in a line or two. */
export function Linked({ linked }: { linked: ApiLinked }) {
  const labels = useLabels();
  const { text, titles, page, gone, kind } = linked;
  const title = displayTitle(titles[0] ?? '');
  const from = [titles.length > 1 ? `${titles.length} sources` : text && title, page && `p. ${page}`].filter(Boolean).join(', ');
  return (
    <>
      <span>
        <span className="highlight-kind">
          <KindDot kind={linked.highlight_kind} />
          {[linkKind(labels, linked), from].filter(Boolean).join(' · ')}
        </span>
        <span className={kind === 'highlight' ? 'highlight-words' : 'entry-link-text'}>{(kind === 'note' ? withoutMarks(text) : text) || title}</span>
      </span>
      {gone ? <small>no longer there</small> : null}
    </>
  );
}

const SOURCE_KINDS = [
  ['paper', 'Papers'],
  ['experiment', 'Experiments'],
  ['note', 'Notes'],
] as const;

/** For what has no "Use in…" of its own at hand: whole sources. */
function AddSource({ isLinked, onAdd }: { isLinked: (item: string) => boolean; onAdd: (item: string) => void }) {
  const { data: sources = [] } = useSources();
  const [chosen, setChosen] = useState('');
  const options = sources
    .map(({ id, kind, title }) => ({ kind, item: `${kind === 'note' ? 'file' : 'source'}:${id}`, title: displayTitle(title) }))
    .filter(({ item }) => !isLinked(item));
  if (options.length === 0) {
    return null;
  }
  return (
    <div className="entry-add">
      <span className="quiet-select">
        <select aria-label="Source to add" onChange={(event) => setChosen(event.target.value)} value={chosen}>
          <option value="">Choose a source…</option>
          {SOURCE_KINDS.map(([kind, label]) => {
            const own = options.filter((option) => option.kind === kind);
            return own.length > 0 ? (
              <optgroup key={kind} label={label}>
                {own.map(({ item, title }) => (
                  <option key={item} value={item}>
                    {title}
                  </option>
                ))}
              </optgroup>
            ) : null;
          })}
        </select>
        <Icon name="down" />
      </span>
      <button
        className="chip-button"
        disabled={!chosen}
        onClick={() => {
          onAdd(chosen);
          setChosen('');
        }}
        type="button"
      >
        Add
      </button>
    </div>
  );
}
