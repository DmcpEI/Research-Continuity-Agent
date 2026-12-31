import { type FormEvent, useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation } from 'react-router-dom';
import { addLabel, type ApiLabel, changeLabel, type EntryStatus, errorText, getLabels, type LabelColour, type LabelList, removeLabel } from '../../api/client';
import { LABELS_KEY } from '../../hooks/useLabels';
import { MEANINGS } from '../entries/entries';
import { Icon } from '../Icon';
import { textOfTemplate } from '../note/notes';
import { NotesState } from '../paper/NotesState';
import { UnsavedNotes } from '../paper/UnsavedNotes';
import { forgetNotes, hasDraft, useNotes, useUnsavedNotes } from '../paper/useNotes';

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
  template: {
    tab: 'Templates',
    one: 'template',
    about: 'What a new note can start with. A first line that begins with # is its title, and {date} becomes the day.',
    used: countOf('note'),
  },
};

const COLOURS: LabelColour[] = ['orange', 'purple', 'green', 'pink', 'teal', 'indigo', 'brown', 'grey'];

/** Where a list can be changed. */
export const toLabels = (of: LabelList) => `/settings?list=${of}`;

/** `isMove`: its place is counted from the list as shown. `focus`: what has the focus afterwards, when the button
 * pressed moves or goes; '' is the list. */
type Change = { said: string; send: () => Promise<unknown>; isMove?: boolean; focus?: string };

/** The user's names for categories and statuses, and the templates for notes: one list at a time, each change saved at once. */
export function LabelsEditor({ isOpen }: { isOpen: boolean }) {
  const queryClient = useQueryClient();
  const { data, isError, refetch } = useQuery({ queryKey: LABELS_KEY, queryFn: getLabels, enabled: isOpen });
  const [of, setOf] = useState<LabelList>('highlight');
  const heading = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const [said, setSaid] = useState('');
  const [problem, setProblem] = useState('');
  const isMoving = useRef(false);
  // A row that moves or goes takes the focus with it: it is given back when the list has changed.
  const focusNext = useRef<string | null>(null);

  const { search, key } = useLocation();
  useEffect(() => {
    const asked = new URLSearchParams(search).get('list');
    if (isOpen && asked && Object.keys(LISTS).includes(asked)) {
      setOf(asked as LabelList);
      heading.current?.scrollIntoView?.({ block: 'start' });
      heading.current?.focus({ preventScroll: true });
    }
  }, [isOpen, search, key]);

  const change = useMutation({
    scope: { id: 'labels' }, // one after the other: the last choice is the one kept
    mutationFn: ({ send }: Change) => send(),
    onMutate: () => {
      setSaid('');
      setProblem('');
    },
    onSuccess: (_reply, { said: done, focus }) => {
      setSaid(done);
      focusNext.current = focus ?? null;
    },
    onError: (error) => setProblem(errorText(error)), // kept here: the next one in the queue has its own result
    onSettled: () => {
      // What has a name shows it, or got another one.
      ['notebook', 'highlights', 'sources', 'paper-work'].forEach((name) => void queryClient.invalidateQueries({ queryKey: [name] }));
      return queryClient.invalidateQueries({ queryKey: LABELS_KEY });
    },
  });

  /** Whether it was saved; when it was not, that is said under the list. */
  const save = (next: Change) =>
    change.mutateAsync(next).then(
      () => true,
      () => false,
    );
  const saveRow = async (next: Change) => {
    if (next.isMove && isMoving.current) {
      return false;
    }
    isMoving.current ||= Boolean(next.isMove);
    const isSaved = await save(next);
    if (next.isMove) {
      isMoving.current = false;
    }
    return isSaved;
  };

  const rows = data?.[of];
  useEffect(() => {
    if (focusNext.current !== null) {
      const next = focusNext.current && list.current?.querySelector<HTMLElement>(focusNext.current);
      focusNext.current = null;
      (next || list.current)?.focus();
    }
  }, [rows]);

  const about = LISTS[of];
  // Of a template that was removed in another window: its row went.
  const lost = useUnsavedNotes().filter(
    ({ target }) => target.what === 'template' && data && data.template.every(({ id }) => target.sourceId !== `template/${id}`),
  );
  return (
    <section aria-labelledby="labels-heading">
      <h2 id="labels-heading" ref={heading} tabIndex={-1}>
        Categories, statuses and templates
      </h2>
      <div aria-label="List to change" className="library-tabs" role="group">
        {(Object.keys(LISTS) as LabelList[]).map((name) => (
          <button
            aria-pressed={name === of}
            key={name}
            onClick={() => {
              setOf(name);
              setSaid('');
              setProblem(''); // a name that is being saved because its field was left can still be refused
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
                key={`${of}/${label.id}`} // the lists of questions, ideas and decisions share IDs
                label={label}
                of={of}
                onChange={saveRow}
                rows={rows}
              />
            ))}
          </ul>
          <UnsavedNotes notes={lost} />
          <AddLabel key={of} of={of} onAdd={save} rows={rows} />
          <p className="label-state">
            <span role="status">{said}</span>
            {problem ? (
              <span className="is-problem" role="alert">
                {`Not saved: ${problem}`}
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
  onChange: (change: Change) => Promise<boolean>;
};

function LabelRow({ of, label, rows, index, onChange }: LabelRowProps) {
  const { id, name, used, colour, means } = label;
  const [text, setText] = useState<string | null>(null); // null: nothing typed
  const sent = useRef<string | null>(null); // Enter sends it, and then leaving the field would again
  // The text of a template that could not be saved is shown, with the reason, wherever one went meanwhile.
  const [opened, setOpened] = useState<'colour' | 'remove' | 'text' | null>(of === 'template' && hasDraft(`template ${id}`) ? 'text' : null);
  const [to, setTo] = useState('');
  const others = rows.filter((other) => other.id !== id);
  const { one, used: inUse } = LISTS[of];

  const rename = async () => {
    const typed = text?.trim();
    if (!typed || typed === name) {
      setText(null);
    } else if (typed !== sent.current) {
      sent.current = typed;
      const isSaved = await onChange({ said: `Renamed to “${typed}”.`, send: () => changeLabel(of, id, { name: typed }) });
      sent.current = null;
      if (isSaved) {
        setText((now) => (now?.trim() === typed ? null : now)); // a refused name stays, to be corrected
      }
    }
  };
  const move = (by: 1 | -1) => {
    const place = index + by;
    if (place >= 0 && place < rows.length) {
      const focus = `[data-label="${id}"] [data-move="${by}"]`;
      void onChange({ said: `“${name}” is ${place + 1} of ${rows.length} now.`, send: () => changeLabel(of, id, { place }), isMove: true, focus });
    }
  };
  const remove = async (instead?: string) => {
    if ((await onChange({ said: `“${name}” removed.`, send: () => removeLabel(of, id, instead), focus: '' })) && of === 'template') {
      forgetNotes(`template/${id}`);
    }
  };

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
          onBlur={() => void rename()}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.nativeEvent.isComposing) {
              void rename();
            } else if (event.key === 'Escape') {
              setText(null);
            }
          }}
          value={text ?? name}
        />
        {means ? <small>{`counts as ${MEANINGS[means].toLowerCase()}`}</small> : null}
        {of === 'template' ? (
          <button
            aria-expanded={opened === 'text'}
            aria-label={`Text of ${name}`}
            className="text-button"
            onClick={() => setOpened(opened === 'text' ? null : 'text')}
            type="button"
          >
            Text
            <Icon name="down" />
          </button>
        ) : (
          <small>{used > 0 ? inUse(used) : 'not used'}</small>
        )}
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
          onClick={() => {
            if (used > 0) {
              setOpened(opened === 'remove' ? null : 'remove');
            } else if (of !== 'template' || window.confirm(`Remove the template “${name}”? Its text goes with it; the notes you made from it stay.`)) {
              void remove();
            }
          }}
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
              onClick={() => next !== colour && void onChange({ said: `“${name}” is ${next} now.`, send: () => changeLabel(of, id, { colour: next }) })}
              type="button"
            >
              <span className={`highlight-dot is-${next}`} />
              {next}
            </button>
          ))}
        </div>
      ) : null}
      {opened === 'text' ? <TemplateText id={id} name={name} /> : null}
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
          <button className="chip-button" disabled={!to} onClick={() => void remove(to === NONE ? '' : to)} type="button">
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

function TemplateText({ id, name }: { id: string; name: string }) {
  const notes = useNotes(textOfTemplate(useQueryClient(), id));
  return (
    <div className="label-text">
      <textarea
        aria-label={`Text of the template ${name}`}
        autoFocus
        maxLength={20_000}
        onBlur={() => (notes.problem ? undefined : notes.save())}
        onChange={(event) => notes.type(event.target.value)}
        placeholder="# Title&#10;&#10;Text"
        value={notes.text}
      />
      <div className="paper-notes-foot">
        <NotesState {...notes} />
      </div>
    </div>
  );
}

const NONE = 'none'; // no ID: those of the user are 32 characters

function AddLabel({ of, rows, onAdd }: { of: LabelList; rows: ApiLabel[]; onAdd: (change: Change) => Promise<boolean> }) {
  const [name, setName] = useState('');
  const [means, setMeans] = useState<EntryStatus>('open');
  const isAdding = useRef(false);
  const { one } = LISTS[of];
  const add = async (event: FormEvent) => {
    event.preventDefault();
    const typed = name.trim();
    const free = COLOURS.find((colour) => rows.every((row) => row.colour !== colour)) ?? COLOURS[rows.length % COLOURS.length];
    const more = of === 'highlight' ? { colour: free } : of === 'reading' ? {} : of === 'template' ? { text: `# ${typed} {date}\n\n` } : { means };
    if (typed && !isAdding.current) {
      isAdding.current = true;
      if (await onAdd({ said: `“${typed}” added.`, send: () => addLabel(of, { name: typed, ...more }) })) {
        setName('');
      }
      isAdding.current = false;
    }
  };
  return (
    <form className="label-add" onSubmit={(event) => void add(event)}>
      <input aria-label={`New ${one}`} maxLength={40} onChange={(event) => setName(event.target.value)} placeholder={`New ${one}`} value={name} />
      {of === 'highlight' || of === 'reading' || of === 'template' ? null : (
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
