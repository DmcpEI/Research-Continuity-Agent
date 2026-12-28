import { type FormEvent, type ReactNode, useEffect, useId, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { errorText, getRuns, type RunsQuery } from '../../api/client';
import { Icon } from '../Icon';
import { describeQuery, isEither, KINDS, OPS } from './runsQuery';

type RunsFilterProps = {
  answerId: string;
  query: RunsQuery;
  nameOf: (runId: string) => string;
  /** Compares again, and gives the ID of the answer that stands in place of this one; when it is no
   * longer wanted by then, this one stays. */
  onCompare?: (answerId: string, query: RunsQuery, isWanted: () => boolean) => Promise<string>;
};

const changeId = (answerId: string) => `change-runs-${answerId}`;

function Pick({ label, value, onChange, children }: { label: string; value: string; onChange: (value: string) => void; children: ReactNode }) {
  return (
    <label className="quiet-select">
      <span className="visually-hidden">{label}</span>
      <select onChange={(event) => onChange(event.target.value)} value={value}>
        {children}
      </select>
      <Icon name="down" />
    </label>
  );
}

const options = (list: [string, string][]) =>
  list.map(([value, name]) => (
    <option key={value} value={value}>
      {name}
    </option>
  ));
/** The names to pick from; one that is no longer in the runs stays, so that it can be seen. */
const names = (known: string[], now: string | null) =>
  options([...new Set([...known, ...(now ? [now] : [])])].map((name) => [name, name]));

/** What a question about runs was read as, and a way to change it (step 68). */
export function RunsFilter({ answerId, query, nameOf, onCompare }: RunsFilterProps) {
  const [isOpen, setIsOpen] = useState(false);
  const readAsId = useId();
  const close = () => {
    setIsOpen(false);
    requestAnimationFrame(() => document.getElementById(changeId(answerId))?.focus());
  };
  return (
    <div className="runs-filter">
      <p className="answer-read-as">
        <span id={readAsId}>{`Looked for: ${describeQuery(query, nameOf)}`}</span>
        {onCompare && !isOpen ? (
          <button aria-describedby={readAsId} className="text-button" id={changeId(answerId)} onClick={() => setIsOpen(true)} type="button">
            <Icon name="rename" />
            Change
          </button>
        ) : null}
      </p>
      {onCompare && isOpen ? (
        <Form nameOf={nameOf} onClose={close} onCompare={(changed, isWanted) => onCompare(answerId, changed, isWanted)} query={query} />
      ) : null}
    </div>
  );
}

type FormProps = Omit<RunsFilterProps, 'answerId' | 'onCompare'> & {
  onCompare: (query: RunsQuery, isWanted: () => boolean) => Promise<string>;
  onClose: () => void;
};

function Form({ query, nameOf, onCompare, onClose }: FormProps) {
  const id = useId();
  const { data, error, isPending } = useQuery({ queryKey: ['runs'], queryFn: getRuns, staleTime: 0 });
  const [draft, setDraft] = useState(query);
  const [isSending, setIsSending] = useState(false);
  const [problem, setProblem] = useState('');
  const form = useRef<HTMLFormElement>(null);
  useEffect(() => form.current?.querySelector('select')?.focus(), [data]);
  const isOpen = useRef(true); // "Cancel" also stops what was already sent
  useEffect(() => {
    isOpen.current = true;
    return () => {
      isOpen.current = false;
    };
  }, []);

  const change = (part: Partial<RunsQuery>) => setDraft((previous) => ({ ...previous, ...part }));
  const fields = data?.fields ?? [];
  const measures = fields.filter(({ is_measure }) => is_measure).map(({ name }) => name);
  const setCondition = (at: number, part: Partial<RunsQuery['where'][number]>) =>
    change({ where: draft.where.map((one, index) => (index === at ? { ...one, ...part } : one)) });
  const needsMeasure = draft.kind === 'best' || draft.kind === 'average';
  const missing =
    needsMeasure && !draft.measure ? 'Choose a value to go by.' : draft.where.some(({ value }) => !value.trim()) ? 'Fill in each condition, or take it out.' : '';

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (missing || isSending) {
      setProblem(missing);
      return;
    }
    setIsSending(true);
    setProblem('');
    try {
      const next = await onCompare(draft, () => isOpen.current);
      // This answer has gone, and the focus with it.
      requestAnimationFrame(() => document.getElementById(changeId(next))?.focus());
    } catch (reason) {
      setProblem(`Not compared: ${errorText(reason)}`);
      setIsSending(false);
    }
  };

  if (isPending || error) {
    return (
      <p role="status">
        {error ? `Your runs cannot be read: ${errorText(error)}` : 'Reading your runs…'}
        <button className="text-button" onClick={onClose} type="button">
          Close
        </button>
      </p>
    );
  }
  return (
    <form
      aria-label="What to compare"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          onClose();
        }
      }}
      onSubmit={(event) => void submit(event)}
      ref={form}
    >
      <div className="runs-filter-row">
        <span>Show</span>
        <Pick label="What to show" onChange={(kind) => change({ kind: kind as RunsQuery['kind'] })} value={draft.kind}>
          {options(KINDS)}
        </Pick>
        {draft.kind === 'count' ? null : (
          <>
            <span>by</span>
            <Pick label="Value to go by" onChange={(measure) => change({ measure: measure || null })} value={draft.measure ?? ''}>
              <option value="">{needsMeasure ? 'Choose a value' : 'No value'}</option>
              {names(measures, draft.measure)}
            </Pick>
          </>
        )}
        {draft.measure && draft.kind !== 'count' && draft.kind !== 'average' ? (
          <Pick
            label="Order"
            onChange={(order) => change({ order: (order || null) as RunsQuery['order'] })}
            value={draft.order ?? (draft.kind === 'list' ? '' : 'highest')}
          >
            {options([
              ...(draft.kind === 'list' ? [['', 'newest run first'] as [string, string]] : []),
              ['highest', 'highest first'],
              ['lowest', 'lowest first'],
            ])}
          </Pick>
        ) : null}
      </div>
      {draft.where.map(({ field, op, value }, at) => (
        // The place is what tells two conditions on one value apart.
        <div className="runs-filter-row" key={at}>
          <span>{at === 0 ? 'where' : isEither(draft.where, at) ? 'or' : 'and'}</span>
          <Pick label={`Value of condition ${at + 1}`} onChange={(name) => setCondition(at, { field: name, value: '' })} value={field}>
            {names(fields.map(({ name }) => name), field)}
          </Pick>
          <Pick label={`Relation of condition ${at + 1}`} onChange={(name) => setCondition(at, { op: name as (typeof OPS)[number][0] })} value={op}>
            {options(OPS)}
          </Pick>
          <input
            aria-label={`${field}, limit of condition ${at + 1}`}
            list={`${id}-${at}`}
            maxLength={300}
            onChange={(event) => setCondition(at, { value: event.target.value })}
            type="text"
            value={value}
          />
          <datalist id={`${id}-${at}`}>
            {fields.find(({ name }) => name === field)?.values.map((known) => <option key={known} value={known} />)}
          </datalist>
          <button
            aria-label={`Take out condition ${at + 1}`}
            className="icon-button"
            onClick={() => change({ where: draft.where.filter((_, index) => index !== at) })}
            title="Take out"
            type="button"
          >
            <Icon name="close" />
          </button>
        </div>
      ))}
      {draft.runs.length > 0 ? (
        <div className="runs-filter-row">
          <span>only</span>
          {draft.runs.map((run) => (
            <button
              aria-label={`Take out ${nameOf(run)}`}
              className="text-button"
              key={run}
              onClick={() => change({ runs: draft.runs.filter((other) => other !== run) })}
              title="Take out"
              type="button"
            >
              {data.runs.find((known) => known.id === run)?.name ?? nameOf(run)}
              <Icon name="close" />
            </button>
          ))}
        </div>
      ) : null}
      <div className="runs-filter-row">
        {fields.length > 0 && draft.where.length < 20 ? (
          <button
            className="text-button"
            onClick={() => change({ where: [...draft.where, { field: fields[0].name, op: '=', value: '' }] })}
            type="button"
          >
            Add a condition
          </button>
        ) : null}
        <Pick label="Add a run to compare" onChange={(run) => change({ runs: [...draft.runs, run] })} value="">
          <option value="">{draft.runs.length > 0 ? 'Add a run' : 'Only some runs'}</option>
          {options(data.runs.filter((run) => !draft.runs.includes(run.id)).map((run) => [run.id, run.name]))}
        </Pick>
        <label className="runs-filter-tick">
          <input checked={draft.unfinished} onChange={(event) => change({ unfinished: event.target.checked })} type="checkbox" />
          Also failed and running runs
        </label>
      </div>
      <div className="runs-filter-row">
        <button className="plain-button" type="submit">
          {isSending ? 'Comparing…' : 'Compare again'}
        </button>
        <button className="text-button" onClick={onClose} type="button">
          Cancel
        </button>
        <span className="is-problem" role="alert">
          {problem}
        </span>
      </div>
    </form>
  );
}
