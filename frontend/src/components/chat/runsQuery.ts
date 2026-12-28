import type { RunsQuery } from '../../api/client';

export const KINDS: [RunsQuery['kind'], string][] = [
  ['best', 'The top run'],
  ['list', 'All that match'],
  ['compare', 'Side by side'],
  ['average', 'The average'],
  ['count', 'How many'],
];
export const OPS: [RunsQuery['where'][number]['op'], string][] = [
  ['=', 'is'],
  ['!=', 'is not'],
  ['>', 'above'],
  ['>=', 'at least'],
  ['<', 'below'],
  ['<=', 'at most'],
];

const has = (list: [string, string][], value: unknown): boolean => list.some(([known]) => known === value);
const isTexts = (value: unknown): value is string[] => Array.isArray(value) && value.every((item) => typeof item === 'string');

/** What was asked of the runs, from a saved answer; nothing when it is not whole. */
export function toRunsQuery(value: unknown): RunsQuery | undefined {
  const query = value as RunsQuery | null | undefined;
  return query &&
    has(KINDS, query.kind) &&
    (query.measure === null || typeof query.measure === 'string') &&
    [null, 'highest', 'lowest'].includes(query.order) &&
    Array.isArray(query.where) &&
    query.where.every((one) => typeof one?.field === 'string' && has(OPS, one.op) && typeof one.value === 'string') &&
    isTexts(query.runs) &&
    isTexts(query.show) &&
    typeof query.unfinished === 'boolean'
    ? query
    : undefined;
}

/** Whether a condition stands beside an earlier one: "seed is 1, or seed is 2", as no run has both. */
export const isEither = (where: RunsQuery['where'], at: number): boolean =>
  where[at].op === '=' && where.slice(0, at).some(({ field, op }) => op === '=' && field === where[at].field);

/** "highest grasp_success, split is unseen_mugs": what the question was read as. */
export function describeQuery({ kind, measure, order, where, runs, unfinished }: RunsQuery, nameOf: (id: string) => string): string {
  const value = measure ?? 'a value that no run has';
  const what = {
    best: `${order ?? 'highest'} ${value}`,
    list: measure ? `${measure} of the runs that match` : 'the runs that match',
    compare: measure ? `${measure}, side by side` : 'runs side by side',
    average: `average ${value}`,
    count: 'how many runs match',
  }[kind];
  const conditions = where.map(
    ({ field, op, value: limit }, at) => `${isEither(where, at) ? 'or ' : ''}${field} ${OPS.find(([known]) => known === op)?.[1]} ${limit}`,
  );
  const names = runs.slice(0, 5).map(nameOf).join(', ') + (runs.length > 5 ? ` and ${runs.length - 5} more` : '');
  return [what, ...conditions, runs.length > 0 ? `only ${names}` : '', unfinished ? 'also failed and running runs' : '']
    .filter(Boolean)
    .join(', ');
}
