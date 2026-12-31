import { useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { addEntry, changeLinks, type EntryKind, errorText, getNotebook, getOutlines, placeItems } from '../../api/client';
import { newId } from '../../hooks/savedConversations';
import { refreshAfter } from '../../hooks/useSavedAnswers';
import { toSearched, toWords } from '../notebook/matches';
import { OUTLINES_KEY } from '../outline/sections';
import { ENTRY_KINDS, type Entry, isEntry, useShowInNotebook, useShowOutline } from './entries';

type UseInProps = {
  /** What is linked, or what gives its ID: an answer is saved first. */
  item: string | (() => Promise<string>);
};

const SHOWN = 5;
const RECENT = 3; // sections, while nothing is typed

type SectionOf = { id: string; title: string; outline: string; from: string };

/** Links something to a question, an idea or a decision, one there is or a new one of what is typed, or puts it in a
 * section of an outline. */
export function UseIn({ item }: UseInProps) {
  const queryClient = useQueryClient();
  const show = useShowInNotebook();
  const showOutline = useShowOutline();
  const [typed, setTyped] = useState<string | null>(null); // null: closed
  const opener = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const group = useRef<HTMLDivElement>(null);
  const own = useRef(''); // the ID of a new one: sent again after a reply that was lost, it is the same one
  const words = typed?.trim() ?? '';
  const { data } = useQuery({
    queryKey: ['notebook', 'to use in', words],
    queryFn: () => getNotebook({ q: words, kind: 'entry' }, SHOWN + 1),
    enabled: typed !== null,
    gcTime: 10_000, // each letter typed is another list
    placeholderData: keepPreviousData,
  });
  const { data: outlines = [] } = useQuery({ queryKey: OUTLINES_KEY, queryFn: () => getOutlines(), enabled: typed !== null, staleTime: 0 });
  const wanted = toWords(words);
  const sections = outlines
    .flatMap(({ id: outline, title: of, sections: all }) =>
      all.map(({ id, title, used_at }) => ({ id, title, outline, from: id === outline ? 'Outline' : of, used_at: used_at ?? '' })),
    )
    .filter(({ title, from }) => wanted.every((word) => toSearched(`${title} ${from}`).includes(word)))
    .sort((a, b) => b.used_at.localeCompare(a.used_at)) // the one used last first
    .slice(0, words ? SHOWN : RECENT);
  const found = (data?.items.filter(isEntry) ?? []).filter(({ id }) => id !== item).slice(0, SHOWN);

  const close = () => {
    flushSync(() => setTyped(null));
    opener.current?.focus();
  };
  const use = useMutation({
    mutationFn: async (into: Entry | EntryKind | SectionOf) => {
      const id = typeof item === 'string' ? item : await item();
      if (typeof into === 'object' && 'outline' in into) {
        await placeItems({ items: [id], into: into.id });
        return into;
      }
      if (typeof into === 'string') {
        return { title: words, ...(await addEntry({ id: own.current, kind: into, title: words, links: [id] })) };
      }
      await changeLinks(into.id, { add: [id] });
      return into;
    },
    onSuccess: () => {
      const { activeElement } = document; // the reader may be typing somewhere else by now
      if (activeElement === document.body || group.current?.contains(activeElement)) {
        close();
      } else {
        setTyped(null);
      }
    },
    onSettled: refreshAfter(queryClient), // an answer may be saved though the rest failed
  });
  const press = (into: Entry | EntryKind | SectionOf) => (use.isPending ? undefined : use.mutate(into));

  if (typed === null) {
    return (
      <>
        <button
          className="text-button"
          onClick={() => {
            use.reset();
            own.current = newId('entry');
            flushSync(() => setTyped(''));
            field.current?.focus();
          }}
          ref={opener}
          title="Put this in a section of an outline, or link it to a question, an idea or a decision of yours"
          type="button"
        >
          Use in…
        </button>
        <span className="use-in-done" role="status">
          {use.data ? (
            <>
              {`${'outline' in use.data ? 'Put' : 'Used'} in “${use.data.title}”. `}
              <button
                className="chip-button"
                onClick={() => ('outline' in use.data ? showOutline(use.data.outline, use.data.id) : show(use.data.id))}
                type="button"
              >
                Open
              </button>
            </>
          ) : null}
        </span>
      </>
    );
  }
  return (
    <div
      aria-label="Use in"
      className="use-in"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation(); // the panel around it stays open
          close();
        }
      }}
      ref={group}
      role="group"
    >
      <input
        aria-label="Section, question, idea or decision"
        maxLength={500}
        onChange={(event) => setTyped(event.target.value)}
        placeholder="Find a section or an entry, or name a new entry"
        ref={field}
        value={typed}
      />
      {found.length + sections.length > 0 ? (
        <ul>
          {sections.map((section) => (
            <li key={section.id}>
              <button className="text-button" onClick={() => press(section)} title={`${section.title} (${section.from})`} type="button">
                <span className="use-in-kind">{section.id === section.outline ? 'Outline' : 'Section'}</span>
                <span className="use-in-title">{section.title}</span>
              </button>
            </li>
          ))}
          {found.map((entry) => (
            <li key={entry.id}>
              <button className="text-button" onClick={() => press(entry)} type="button">
                <span className="use-in-kind">{ENTRY_KINDS[entry.kind]}</span>
                <span className="use-in-title">{entry.title}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <div className="use-in-new">
        {(Object.keys(ENTRY_KINDS) as EntryKind[]).map((kind) => (
          <button className="chip-button" disabled={!words} key={kind} onClick={() => press(kind)} type="button">
            {`New ${ENTRY_KINDS[kind].toLowerCase()}`}
          </button>
        ))}
        <button className="text-button" onClick={close} type="button">
          Cancel
        </button>
      </div>
      <p className="is-problem" role="alert">
        {use.isError ? `${typeof use.variables === 'object' && 'outline' in use.variables ? 'Not put there' : 'Not linked'}: ${errorText(use.error)}` : ''}
      </p>
    </div>
  );
}
