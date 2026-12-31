import { type DragEvent, type FormEvent, useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';
import {
  addSection,
  ApiError,
  type ApiLinked,
  type ApiOutline,
  type ApiSection,
  changeSection,
  errorText,
  getNotebook,
  getOutline,
  getSourceText,
  moveSection,
  placeItems,
  removeSection,
} from '../../api/client';
import { download } from '../../download';
import { newId } from '../../hooks/savedConversations';
import { useLabels } from '../../hooks/useLabels';
import { refreshNotebook } from '../../hooks/useSavedAnswers';
import { displayTitle } from '../chat/suggestions';
import { linkKind, useShowOutline } from '../entries/entries';
import { Linked } from '../entries/EntryItem';
import { Icon } from '../Icon';
import { NotesState } from '../paper/NotesState';
import { UnsavedNotes } from '../paper/UnsavedNotes';
import { draftOf, forgetNotes, useNotes, useUnsavedNotes } from '../paper/useNotes';
import { referencesIn } from '../references/reference';
import { AddThings } from './AddThings';
import { fileNameOf, toOutlineFile } from './outlineFile';
import {
  counted,
  type ItemPlace,
  LEVELS,
  numbersOf,
  outlineKey,
  OUTLINES_KEY,
  type SectionPlace,
  stepOfItem,
  stepsOf,
  textOfSection,
  withItem,
  withSection,
  withThoseIn,
} from './sections';

const ALL = 100_000; // the most the server gives at once

/** `show`: the outline as it will be, seen while the server does it. `focus`: what has the focus after it, the first
 * of these that is there. `failed`: gives back what was typed for it. */
type Change = { said: string; send: () => Promise<unknown>; show?: (outline: ApiOutline) => ApiOutline; focus?: string[]; failed?: () => void };
type Dragged = { item: ApiLinked; from: string };

type OutlinePageProps = {
  id: string;
  isOpen: boolean;
  onOpenLinked: (at: string, linked: ApiLinked) => void;
  problem: { itemId: string; text: string } | null;
};

/** One outline as the text it is for: its sections, what each is to say, and what stands in it. */
export function OutlinePage({ id, isOpen, onOpenLinked, problem }: OutlinePageProps) {
  const queryClient = useQueryClient();
  const showOutline = useShowOutline();
  const labels = useLabels();
  const { data, isError, error, refetch } = useQuery({
    queryKey: outlineKey(id),
    queryFn: () => getOutline(id),
    enabled: isOpen,
    staleTime: 0, // what stands in it is changed on other pages
  });
  const page = useRef<HTMLDivElement>(null);
  const [said, setSaid] = useState('');
  const [refused, setRefused] = useState(''); // why; also of the first of two quick changes

  // The focus stays with what was moved, which is drawn anew in another section.
  const focus = useRef<string[]>([]);
  useEffect(() => {
    const wanted = focus.current.map((selector) => page.current?.querySelector<HTMLElement>(selector)).find(Boolean);
    if (wanted) {
      focus.current = [];
      wanted.focus();
    }
  });
  // Opened at one of its sections, also when it is open already.
  const { hash } = useLocation();
  const shownAt = useRef('');
  useEffect(() => {
    if (data && hash !== shownAt.current) {
      shownAt.current = hash;
      const all = [...(page.current?.querySelectorAll<HTMLElement>('[data-section]') ?? [])];
      all.find(({ dataset }) => `#${dataset.section}` === hash)?.scrollIntoView();
    }
  });

  const change = useMutation({
    mutationKey: ['change outline', id],
    scope: { id: `outline ${id}` }, // one after the other, as they were pressed
    mutationFn: ({ send }: Change) => send(),
    onMutate: async ({ show, focus: next = [] }) => {
      setSaid('');
      setRefused('');
      await queryClient.cancelQueries({ queryKey: OUTLINES_KEY });
      queryClient.setQueryData<ApiOutline>(outlineKey(id), (now) => now && (show?.(now) ?? now));
      focus.current = next;
    },
    onSuccess: (_, { said: done }) => setSaid(done),
    onError: (reason, { failed }) => {
      setRefused(`Not changed: ${errorText(reason)}`);
      failed?.();
    },
    onSettled: () => {
      // An answer to the first of two changes does not have the second.
      if (queryClient.isMutating({ mutationKey: ['change outline', id] }) === 1) {
        return refreshNotebook(queryClient);
      }
    },
  });

  const [dragged, setDragged] = useState<Dragged | null>(null);
  const place = (item: ApiLinked, from: string, to: ItemPlace | undefined, isKey = true) => {
    const into = data?.sections.find((section) => section.id === to?.into);
    if (to && into) {
      change.mutate({
        said: `Moved ${into.id === from ? 'in' : 'to'} “${into.title}”.`,
        send: () => placeItems({ items: [item.id], out_of: from, ...to }),
        show: (now) => withItem(now, item, from, to),
        focus: isKey ? [`[data-section="${into.id}"] [data-item="${CSS.escape(item.id)}"] [data-open]`] : [],
      });
    }
  };
  const drop = (into: string, before?: string) => {
    if (dragged && before !== dragged.item.id) {
      place(dragged.item, dragged.from, { into, before }, false);
    }
    setDragged(null);
  };

  const save = useMutation({
    mutationFn: async ({ of, as }: { of: string; as: 'markdown' | 'latex' }) => {
      const [read, { items }] = await Promise.all([getOutline(of), getNotebook({ section: of }, ALL)]);
      // With what is typed and not saved yet.
      const outline = { ...read, sections: read.sections.map((section) => ({ ...section, text: draftOf(`section ${section.id}`) ?? section.text })) };
      const texts: Record<string, string> = {};
      const whole = outline.sections.flatMap((section) => section.items).filter(({ id: item, kind, gone }) => !gone && (item.startsWith('file:') || kind === 'experiment'));
      for (const source of new Set(whole.map(({ sources: [one] }) => one))) {
        texts[source] = (await getSourceText(source)).text;
      }
      const text = toOutlineFile(outline, { items: new Map(items.map((item) => [item.id, item])), texts, labels, referenceOf: referencesIn(queryClient) }, as);
      const [type, ending] = as === 'latex' ? ['application/x-tex', 'tex'] : ['text/markdown', 'md'];
      download(new Blob([text], { type }), `${fileNameOf(outline.title)}.${ending}`);
    },
  });

  const lost = useUnsavedNotes().filter(({ target }) => target.what === 'section' && (data ? data.sections.every((section) => target.sourceId !== `section/${section.id}`) : isError));
  if (!data) {
    const isGone = error instanceof ApiError && error.status === 404;
    return (
      <div className="library-list">
        <UnsavedNotes notes={lost} />
        <p className="library-empty" role={isError ? 'alert' : undefined}>
          {isGone ? 'This outline is no longer there. ' : isError ? `This outline could not be loaded: ${errorText(error)} ` : 'Loading this outline…'}
          {isError ? (
            <button className="plain-button" onClick={() => (isGone ? showOutline('') : void refetch())} type="button">
              {isGone ? 'All outlines' : 'Try again'}
            </button>
          ) : null}
        </p>
      </div>
    );
  }

  const { sections } = data;
  const numbers = numbersOf(sections);
  const failed = refused || (save.isError ? `Not exported: ${errorText(save.error)}` : '');
  return (
    <div className="library-list outline" ref={page}>
      <div className="outline-bar">
        <button className="text-button" onClick={() => showOutline('')} type="button">
          <Icon name="back" />
          All outlines
        </button>
        <p className="outline-state">
          <span role="status">{save.isPending ? 'Exporting…' : failed ? '' : said}</span>
          <span className="is-problem" role="alert">
            {failed}
          </span>
        </p>
      </div>
      <UnsavedNotes notes={lost} />
      {sections.map((section, index) => (
        <Section
          dragged={dragged}
          key={section.id}
          number={numbers[index]}
          onChange={(next) => change.mutate(next)}
          onDrag={setDragged}
          onDrop={drop}
          onExport={(as) => (save.isPending ? undefined : save.mutate({ of: section.id, as }))}
          onOpenLinked={(linked) => onOpenLinked(`${section.id} ${linked.id}`, linked)}
          onRemoved={() => (section.depth === 0 ? showOutline('') : undefined)}
          onStep={(item, by) => place(item, section.id, stepOfItem(sections, section.id, item.id, by))}
          outline={data}
          problemAt={(item) => (problem?.itemId === `${section.id} ${item}` ? problem.text : '')}
          section={section}
        />
      ))}
      <AddSection
        label={sections.length > 1 ? 'New section' : 'First section'}
        onAdd={(title, failed) => {
          const own = newId('section');
          change.mutate({ said: `“${title}” added.`, send: () => addSection({ id: own, title, parent: id }), failed });
        }}
      />
    </div>
  );
}

type SectionProps = {
  outline: ApiOutline;
  section: ApiSection;
  number: string;
  dragged: Dragged | null;
  onDrag: (dragged: Dragged | null) => void;
  onDrop: (into: string, before?: string) => void;
  onChange: (change: Change) => void;
  onExport: (as: 'markdown' | 'latex') => void;
  onOpenLinked: (linked: ApiLinked) => void;
  onRemoved: () => void;
  onStep: (item: ApiLinked, by: -1 | 1) => void;
  problemAt: (item: string) => string;
};

function Section({ outline, section, number, dragged, onDrag, onDrop, onChange, onExport, onOpenLinked, onRemoved, onStep, problemAt }: SectionProps) {
  const { id, title, depth, items } = section;
  const labels = useLabels();
  const notes = useNotes(textOfSection(useQueryClient(), outline.id, id));
  const [opened, setOpened] = useState<'more' | 'add' | 'closed' | null>(null);
  const [isWriting, setWriting] = useState(false);
  const [over, setOver] = useState<string | null>(null); // the thing it would come before; '' for the last
  const under = withThoseIn(outline.sections, id);
  const steps = stepsOf(outline.sections, id);
  const Heading = `h${depth + 2}` as 'h2' | 'h3' | 'h4' | 'h5' | 'h6';
  const isWritten = isWriting || notes.text !== '' || notes.state !== 'untouched';

  const step = (to: SectionPlace, label: string) =>
    onChange({
      said: `“${title}” moved.`,
      send: () => moveSection(id, to),
      show: (now) => withSection(now, id, to),
      focus: [`[data-section="${id}"] [data-step="${label}"]:enabled`, `[data-section="${id}"] [data-more]`],
    });
  const remove = () => {
    const goes = [under.length > 1 && `the ${counted(under.length - 1, 'section')} in it`, under.some((one) => (draftOf(`section ${one.id}`) ?? one.text).trim()) && 'what you wrote there'].filter(Boolean);
    const stays = under.some((one) => one.items.length > 0) ? ' What stands in it stays in your notebook and library.' : '';
    if ((goes.length === 0 && !stays && depth > 0) || window.confirm(`Remove “${title}”${goes.length > 0 ? `, with ${goes.join(' and ')}` : ''}?${stays}`)) {
      onChange({
        said: `“${title}” removed.`,
        send: async () => {
          await removeSection(id);
          under.forEach((one) => forgetNotes(`section/${one.id}`));
          onRemoved();
        },
      });
    }
  };
  const overOf = (event: DragEvent<HTMLElement>, index: number) => {
    const { top, height } = event.currentTarget.getBoundingClientRect();
    return (event.clientY < top + height / 2 ? items[index] : items[index + 1])?.id ?? '';
  };
  const dragOver = (event: DragEvent<HTMLElement>, before: string) => {
    if (dragged) {
      event.preventDefault();
      event.stopPropagation(); // the section around it would put it last
      setOver(before);
    }
  };
  const dropped = (event: DragEvent<HTMLElement>) => {
    if (dragged && over !== null) {
      event.preventDefault();
      onDrop(id, over || undefined);
    }
    setOver(null);
  };

  return (
    <section
      aria-label={title}
      className={`outline-section is-depth-${depth}${dragged && over === '' ? ' is-over' : ''}`}
      data-section={id}
      onDragLeave={(event) => (event.currentTarget.contains(event.relatedTarget as Node | null) ? undefined : setOver(null))}
      onDragOver={(event) => dragOver(event, '')}
      onDrop={dropped}
    >
      <div className="outline-head">
        <Heading>
          {number ? <span className="outline-number">{number}</span> : null}
          <SectionTitle onRename={(next, failed) => onChange({ failed, said: 'Renamed.', send: () => changeSection(id, { title: next }), show: (now) => ({ ...now, title: depth === 0 ? next : now.title, sections: now.sections.map((one) => (one.id === id ? { ...one, title: next } : one)) }) })} title={title} />
        </Heading>
        <button
          aria-expanded={opened === 'more'}
          aria-label={`Change or export ${title}`}
          className="text-button"
          data-more
          onClick={() => setOpened(opened === 'more' ? null : 'more')}
          title={depth === 0 ? 'Export or remove this outline' : 'Move, export or remove this section'}
          type="button"
        >
          {depth === 0 ? 'Export' : 'More'}
          <Icon name="down" />
        </button>
      </div>
      {opened === 'more' ? (
        <div className="outline-more">
          {depth > 0 ? (
            <div aria-label={`Move ${title}`} role="group">
              {(
                [
                  ['Up', steps.up],
                  ['Down', steps.down],
                  ['Into the one above', steps.in],
                  ['One level out', steps.out],
                ] as const
              ).map(([label, to]) => (
                <button className="chip-button" data-step={label} disabled={!to} key={label} onClick={() => to && step(to, label)} type="button">
                  {label}
                </button>
              ))}
            </div>
          ) : null}
          <div>
            <button className="chip-button" onClick={() => onExport('markdown')} title="With its quotes and sources, as a file" type="button">
              Export as Markdown
            </button>
            <button className="chip-button" onClick={() => onExport('latex')} title="With its quotes and sources, as a file" type="button">
              Export as LaTeX
            </button>
            <button className="chip-button" onClick={remove} type="button">
              Remove
            </button>
          </div>
          {depth > 0 && depth < LEVELS ? (
            <AddSection
              label={`New section in “${title}”`}
              onAdd={(next, failed) => {
                const own = newId('section');
                onChange({ said: `“${next}” added.`, send: () => addSection({ id: own, title: next, parent: id }), failed });
              }}
            />
          ) : null}
        </div>
      ) : null}
      {isWritten ? (
        <div className="outline-text">
          <textarea
            aria-label={`What ${title} is to say`}
            autoFocus={isWriting}
            maxLength={100_000}
            onBlur={() => {
              setWriting(false);
              if (!notes.problem) {
                notes.save();
              }
            }}
            onChange={(event) => notes.type(event.target.value)}
            placeholder="What this is to say, in a few words or in full"
            value={notes.text}
          />
          <NotesState {...notes} />
        </div>
      ) : null}
      {items.length > 0 ? (
        <ul aria-label={`In ${title}`} className="paper-questions entry-links outline-items">
          {items.map((item, index) => {
            const words = `${linkKind(labels, item).toLowerCase()} ${item.text || displayTitle(item.titles[0] ?? '')}`.slice(0, 100);
            return (
              <li
                className={dragged && over === item.id ? 'is-over' : undefined}
                data-item={item.id}
                draggable
                key={item.id}
                onDragEnd={() => onDrag(null)}
                onDragOver={(event) => dragOver(event, overOf(event, index))}
                onDragStart={(event) => {
                  event.dataTransfer.effectAllowed = 'move';
                  event.dataTransfer.setData('text/plain', item.text || displayTitle(item.titles[0] ?? ''));
                  onDrag({ item, from: id });
                }}
              >
                {item.gone ? (
                  <div data-open tabIndex={-1}>
                    <Linked linked={item} />
                  </div>
                ) : (
                  <button data-open onClick={() => onOpenLinked(item)} type="button">
                    <Linked linked={item} />
                  </button>
                )}
                {([-1, 1] as const).map((by) => (
                  <button
                    aria-label={`Move ${by < 0 ? 'up' : 'down'}: ${words}`}
                    className={by < 0 ? 'icon-button is-turned' : 'icon-button'}
                    disabled={!stepOfItem(outline.sections, id, item.id, by)}
                    key={by}
                    onClick={() => onStep(item, by)}
                    title={by < 0 ? 'Move up' : 'Move down'}
                    type="button"
                  >
                    <Icon name="down" />
                  </button>
                ))}
                <button
                  aria-label={`Take out ${words}`}
                  className="icon-button"
                  onClick={() => {
                    // What is gone cannot be put here again: these are the last of its words.
                    if (!item.gone || window.confirm('Take this out? It is no longer in your notebook or library, so its words go with it.')) {
                      const beside = items[index + 1] ?? items[index - 1];
                      onChange({
                        said: 'Taken out of this section.',
                        send: () => placeItems({ items: [item.id], out_of: id }),
                        show: (now) => withItem(now, item, id),
                        focus: [`[data-section="${id}"] ${beside ? `[data-item="${CSS.escape(beside.id)}"] [data-open]` : '[data-add]'}`],
                      });
                    }
                  }}
                  title="Take it out of this section"
                  type="button"
                >
                  <Icon name="close" />
                </button>
                {problemAt(item.id) ? (
                  <p className="notebook-problem" role="status">
                    {problemAt(item.id)}
                  </p>
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {opened === 'add' ? (
        <AddThings
          isThere={(item) => items.some((one) => one.id === item && !one.gone)}
          onAdd={(item) => onChange({ said: `Added to “${title}”.`, send: () => placeItems({ items: [item.id], into: id }), show: (now) => withItem(now, item, undefined, { into: id }) })}
          onClose={() => setOpened('closed')}
          there={items.length}
          title={title}
        />
      ) : (
        <div className="outline-foot">
          <button autoFocus={opened === 'closed'} className="text-button" data-add onClick={() => setOpened('add')} type="button">
            Add
          </button>
          {isWritten ? null : (
            <button className="text-button" onClick={() => setWriting(true)} type="button">
              Write
            </button>
          )}
        </div>
      )}
    </section>
  );
}

function SectionTitle({ title, onRename }: { title: string; onRename: (title: string, failed: () => void) => void }) {
  const [typed, setTyped] = useState<string | null>(null); // null: nothing typed
  const [refused, setRefused] = useState('');
  const last = useRef('');
  const rename = () => {
    const next = typed?.replace(/\s+/g, ' ').trim();
    if (next && next !== title) {
      last.current = next;
      onRename(next, () => {
        // Not over one that was sent after it.
        if (last.current === next) {
          setTyped((now) => now ?? next);
          setRefused(next);
        }
      });
    }
    setTyped(null);
  };
  return (
    <>
      <input
        aria-label={`Title: ${title}`}
        maxLength={500}
        onBlur={rename}
        onChange={(event) => setTyped(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
            rename();
          } else if (event.key === 'Escape') {
            setTyped(null);
          }
        }}
        value={typed ?? title}
      />
      {typed !== null && typed === refused ? <small className="is-problem">Not saved</small> : null}
    </>
  );
}

function AddSection({ label, onAdd }: { label: string; onAdd: (title: string, failed: () => void) => void }) {
  const [title, setTitle] = useState('');
  const add = (event: FormEvent) => {
    event.preventDefault();
    if (title.trim()) {
      onAdd(title.trim(), () => setTitle((now) => now || title));
      setTitle('');
    }
  };
  return (
    <form className="label-add" onSubmit={add}>
      <input aria-label={label} maxLength={500} onChange={(event) => setTitle(event.target.value)} placeholder={label} value={title} />
      <button className="chip-button" disabled={!title.trim()} type="submit">
        Add
      </button>
    </form>
  );
}
