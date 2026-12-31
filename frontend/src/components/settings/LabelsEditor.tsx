import { type FormEvent, useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';
import { addLabel, type ApiLabel, changeLabel, type EntryStatus, errorText, getLabels, type LabelColour, type LabelList, removeLabel } from '../../api/client';
import { LABELS_KEY } from '../../hooks/useLabels';
import { MEANINGS } from '../entries/entries';
import { Icon } from '../Icon';

type ListAbout = { tab: string; one: string; about: string; used: (count: number) => string };

const countOf = (one: string, many = `${one}s`) => (count: number) => `${count} ${count === 1 ? one : many}`;
const ENTRY_ABOUT =
  'Whatever it is called, a status counts as open, done or dropped: that is how lists find it, and how answers say whether it holds.';

const LISTS: Record<LabelList, ListAbout> = {
  highlight: {
    tab: 'Highlights',
    one: 'category',
    about: 'What you can mark words in a paper as. A page shows the colour, and the first letter beside it.',
    used: countOf('highlight'),
  },
  reading: { tab: 'Reading', one: 'reading status', about: 'Where you are with a paper. The Library can show one of them alone.', used: countOf('paper') },
  question: { tab: 'Questions', one: 'status', about: ENTRY_ABOUT, used: countOf('question') },
  idea: { tab: 'Ideas', one: 'status', about: ENTRY_ABOUT, used: countOf('idea') },
  decision: { tab: 'Decisions', one: 'status', about: ENTRY_ABOUT, used: countOf('decision') },
};

const COLOURS: LabelColour[] = ['orange', 'purple', 'green', 'pink', 'teal', 'indigo', 'brown', 'grey'];

/** Where a list can be changed. */
export const toLabels = (of: LabelList) => `/settings?list=${of}`;

type Change = { said: string; send: () => Promise<unknown> };

/** The user's names for categories and statuses: one list at a time, each change saved at once. */
export function LabelsEditor({ isOpen }: { isOpen: boolean }) {
  const queryClient = useQueryClient();
  const { data, isError, refetch } = useQuery({ queryKey: LABELS_KEY, queryFn: getLabels, enabled: isOpen });
  const [of, setOf] = useState<LabelList>('highlight');
  const heading = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const [said, setSaid] = useState('');
  // A row that moves or goes takes the focus with it: it is given back when the list has changed.
  const focusNext = useRef<string | null>(null);

  const { search, key } = useLocation();
  useEffect(() => {
    const asked = new URLSearchParams(search).get('list');
    if (isOpen && asked && asked in LISTS) {
      setOf(asked as LabelList);
      heading.current?.scrollIntoView?.({ block: 'start' });
      heading.current?.focus({ preventScroll: true });
    }
  }, [isOpen, search, key]);

  const change = useMutation({
    scope: { id: 'labels' }, // one after the other: the last choice is the one kept
    mutationFn: ({ send }: Change) => send(),
    onMutate: () => setSaid(''),
    onSuccess: (_reply, { said: done }) => setSaid(done),
    onError: () => (focusNext.current = null),
    onSettled: () => {
      // What has a name shows it, or got another one.
      ['notebook', 'highlights', 'sources', 'paper-work'].forEach((name) => void queryClient.invalidateQueries({ queryKey: [name] }));
      return queryClient.invalidateQueries({ queryKey: LABELS_KEY });
    },
  });

  const rows = data?.[of];
  useEffect(() => {
    if (focusNext.current !== null) {
      const next = focusNext.current && list.current?.querySelector<HTMLElement>(focusNext.current);
      focusNext.current = null;
      (next || list.current)?.focus();
    }
  }, [rows]);

  const about = LISTS[of];
  return (
    <section aria-labelledby="labels-heading">
      <h2 id="labels-heading" ref={heading} tabIndex={-1}>
        Categories and statuses
      </h2>
      <div aria-label="List to change" className="library-tabs" role="group">
        {(Object.keys(LISTS) as LabelList[]).map((name) => (
          <button
            aria-pressed={name === of}
            key={name}
            onClick={() => {
              setOf(name);
              setSaid('');
              change.reset();
            }}
            type="button"
          >
            {LISTS[name].tab}
          </button>
        ))}
      </div>
      <p>{about.about}</p>
      {rows ? (
        <>
          <ul aria-label={`${about.tab}: what to choose from`} className="label-rows" ref={list} tabIndex={-1}>
            {rows.map((label, index) => (
              <LabelRow
                index={index}
                key={label.id}
                label={label}
                of={of}
                onChange={(next, focus) => {
                  if (!change.isPending) {
                    focusNext.current = focus ?? null;
                    change.mutate(next);
                  }
                }}
                rows={rows}
              />
            ))}
          </ul>
          <AddLabel key={of} of={of} onAdd={(next) => change.mutateAsync(next)} rows={rows} />
          <p className="label-state">
            <span role="status">{said}</span>
            {change.isError ? (
              <span className="is-problem" role="alert">
                {`Not saved: ${errorText(change.error)}`}
              </span>
            ) : null}
          </p>
        </>
      ) : isError ? (
        <p role="alert">
          They could not be loaded.{' '}
          <button className="plain-button" onClick={() => void refetch()} type="button">
            Try again
          </button>
        </p>
      ) : (
        <p>Loading them…</p>
      )}
    </section>
  );
}

type LabelRowProps = {
  of: LabelList;
  label: ApiLabel;
  rows: ApiLabel[];
  index: number;
  /** `focus`: what has the focus afterwards, when the button pressed moves or goes; '' is the list. */
  onChange: (change: Change, focus?: string) => void;
};

function LabelRow({ of, label, rows, index, onChange }: LabelRowProps) {
  const { id, name, used, colour, means } = label;
  const [text, setText] = useState<string | null>(null); // null: nothing typed
  const [opened, setOpened] = useState<'colour' | 'remove' | null>(null);
  const [to, setTo] = useState('');
  const others = rows.filter((other) => other.id !== id);
  const { one, used: inUse } = LISTS[of];

  const rename = () => {
    const typed = text?.trim();
    setText(null);
    if (typed && typed !== name) {
      onChange({ said: `Renamed to “${typed}”.`, send: () => changeLabel(of, id, { name: typed }) });
    }
  };
  const move = (by: 1 | -1) => {
    const place = index + by;
    if (place >= 0 && place < rows.length) {
      const focus = `[data-label="${id}"] [data-move="${by}"]`;
      onChange({ said: `“${name}” is ${place + 1} of ${rows.length} now.`, send: () => changeLabel(of, id, { place }) }, focus);
    }
  };
  const remove = (instead?: string) =>
    onChange({ said: `“${name}” removed.`, send: () => removeLabel(of, id, instead) }, '');

  return (
    <li data-label={id}>
      <div className="label-row">
        {colour ? (
          <button
            aria-expanded={opened === 'colour'}
            aria-label={`Colour of ${name}: ${colour}`}
            className="icon-button"
            onClick={() => setOpened(opened === 'colour' ? null : 'colour')}
            title="Change the colour"
            type="button"
          >
            <span className={`highlight-dot is-${colour}`} />
          </button>
        ) : null}
        <input
          aria-label={`Name of the ${one} ${name}`}
          maxLength={40}
          onBlur={rename}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              rename();
            } else if (event.key === 'Escape') {
              setText(null);
            }
          }}
          value={text ?? name}
        />
        {means ? <small>{`counts as ${MEANINGS[means].toLowerCase()}`}</small> : null}
        <small>{used > 0 ? inUse(used) : 'not used'}</small>
        {([-1, 1] as const).map((by) => (
          <button
            aria-disabled={rows[index + by] === undefined}
            aria-label={`Move ${name} ${by < 0 ? 'up' : 'down'}`}
            className={by < 0 ? 'icon-button is-turned' : 'icon-button'}
            data-move={by}
            key={by}
            onClick={() => move(by)}
            title={by < 0 ? 'Move up' : 'Move down'}
            type="button"
          >
            <Icon name="down" />
          </button>
        ))}
        <button
          aria-expanded={used > 0 ? opened === 'remove' : undefined}
          aria-label={`Remove ${name}`}
          className="icon-button is-removal"
          onClick={() => (used > 0 ? setOpened(opened === 'remove' ? null : 'remove') : remove())}
          title="Remove"
          type="button"
        >
          <Icon name="remove" />
        </button>
      </div>
      {opened === 'colour' ? (
        <div aria-label={`Colours for ${name}`} className="label-more" role="group">
          {COLOURS.map((next) => (
            <button
              aria-pressed={next === colour}
              className="text-button"
              key={next}
              onClick={() => next !== colour && onChange({ said: `“${name}” is ${next} now.`, send: () => changeLabel(of, id, { colour: next }) })}
              type="button"
            >
              <span className={`highlight-dot is-${next}`} />
              {next}
            </button>
          ))}
        </div>
      ) : null}
      {opened === 'remove' && used > 0 ? (
        <div className="label-more">
          <label className="library-find">
            {`${inUse(used)} ${used === 1 ? 'has' : 'have'} it. Move ${used === 1 ? 'it' : 'them'} to`}
            <span className="quiet-select">
              <select autoFocus onChange={(event) => setTo(event.target.value)} value={to}>
                <option value="">Choose…</option>
                {others.map((other) => (
                  <option key={other.id} value={other.id}>
                    {other.name}
                  </option>
                ))}
                {of === 'reading' ? <option value={NONE}>None</option> : null}
              </select>
              <Icon name="down" />
            </span>
          </label>
          <button className="chip-button" disabled={!to} onClick={() => remove(to === NONE ? '' : to)} type="button">
            Remove
          </button>
          <button className="chip-button" onClick={() => setOpened(null)} type="button">
            Cancel
          </button>
        </div>
      ) : null}
    </li>
  );
}

const NONE = 'none'; // no ID: those of the user are 32 characters

function AddLabel({ of, rows, onAdd }: { of: LabelList; rows: ApiLabel[]; onAdd: (change: Change) => Promise<unknown> }) {
  const [name, setName] = useState('');
  const [means, setMeans] = useState<EntryStatus>('open');
  const { one } = LISTS[of];
  const add = (event: FormEvent) => {
    event.preventDefault();
    const typed = name.trim();
    const free = COLOURS.find((colour) => rows.every((row) => row.colour !== colour)) ?? COLOURS[rows.length % COLOURS.length];
    const more = of === 'highlight' ? { colour: free } : of === 'reading' ? {} : { means };
    if (typed) {
      onAdd({ said: `“${typed}” added.`, send: () => addLabel(of, { name: typed, ...more }) }).then(
        () => setName(''),
        () => undefined, // said under the list; what was typed stays
      );
    }
  };
  return (
    <form className="label-add" onSubmit={add}>
      <input aria-label={`New ${one}`} maxLength={40} onChange={(event) => setName(event.target.value)} placeholder={`New ${one}`} value={name} />
      {of === 'highlight' || of === 'reading' ? null : (
        <label className="library-find">
          Counts as
          <span className="quiet-select">
            <select onChange={(event) => setMeans(event.target.value as EntryStatus)} value={means}>
              {Object.entries(MEANINGS).map(([value, word]) => (
                <option key={value} value={value}>
                  {word}
                </option>
              ))}
            </select>
            <Icon name="down" />
          </span>
        </label>
      )}
      <button className="chip-button" disabled={!name.trim()} type="submit">
        Add
      </button>
    </form>
  );
}
