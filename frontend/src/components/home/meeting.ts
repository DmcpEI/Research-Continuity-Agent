import type { ApiHome, ApiLabels, ApiNotebookItem, ApiRuns, EntryKind } from '../../api/client';
import { displayTitle } from '../chat/suggestions';
import { type Entry, ENTRY_KINDS, isEntry, statusName } from '../entries/entries';
import { asQuote, asWords, citeShort, closed, isDay, linkText, listOf, papersOf } from '../notebook/markdown';
import { together } from '../notebook/readMarkdown';
import { toDay } from '../paper/paperWork';
import type { ReferenceOf } from '../references/reference';
import { labelOf } from '../../hooks/useLabels';
import { calledNow, settled, startOf } from './days';

export const PARTS = {
  settled: 'Decided and answered',
  open: 'Open',
  experiments: 'Experiments',
  papers: 'Papers',
  highlights: 'Highlights',
  notes: 'Notes',
};
export type Part = keyof typeof PARTS;

export type Kept = {
  /** What happened since the first day, and what is open. */
  home: ApiHome;
  /** Of the notebook, whole: the questions, ideas and decisions, and the highlights. */
  items: ApiNotebookItem[];
  runs: ApiRuns['runs'];
  labels: ApiLabels;
  referenceOf: ReferenceOf;
};

const MOST_VALUES = 8; // of a run, in its line

/** What there is for each part since that day, as Markdown: nothing is said that was not kept. */
export function meetingParts(since: string, { home, items, runs, labels, referenceOf }: Kept): Record<Part, string[]> & { rests: Partial<Record<Part, ApiNotebookItem[]>> } {
  const begin = startOf(since);
  const isSince = (at: string | null | undefined) => isDay(at) && new Date(at) >= begin;
  const events = settled(home.events).filter(({ at }) => isSince(at));
  const entries = items.filter(isEntry);
  const marked = items
    .filter(({ kind, at }) => kind === 'highlight' && isSince(at))
    .sort((a, b) => (a.titles[0] ?? '').localeCompare(b.titles[0] ?? '') || a.sources[0].localeCompare(b.sources[0]) || (a.page ?? 0) - (b.page ?? 0));
  const shown = entries.filter((entry) => entry.status !== 'open' && (isSince(entry.at) || events.some(({ what, item }) => what === 'status' && item.id === entry.id)));
  const papers = papersOf([...shown, ...marked]);
  const cite = citeShort(papers, referenceOf);

  const settledOnes = shown.map((entry) => {
    const last = events.find(({ what, item }) => what === 'status' && item.id === entry.id);
    const facts = `${ENTRY_KINDS[entry.kind]}: ${asWords(statusName(labels, entry))}${last ? `, ${toDay(last.at)}` : ''}`;
    const rests = (entry.rests_on ?? []).map((linked) => linkText(linked, labels, cite)).join('\n');
    return [`### ${asWords(entry.title)}`, facts, closed(entry.text), rests && `Rests on:\n\n${rests}`].filter(Boolean).join('\n\n');
  });

  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const open = home.open.flatMap(({ item, at }) => {
    const entry: Entry | undefined = byId.get(item.id);
    const kind = ENTRY_KINDS[item.kind as EntryKind];
    const status = entry ? statusName(labels, entry) : '';
    return kind ? [`- ${kind}${status && status !== 'Open' ? ` (${asWords(status)})` : ''}: ${asWords(item.text)}${isDay(at) ? `, since ${toDay(at)}` : ''}`] : [];
  });

  const ofKind = (kind: string, ...whats: string[]) => {
    const found = new Map<string, { id: string; title: string; at: string; what: string }>();
    for (const { what, item, at } of events) {
      if (item.kind === kind && whats.includes(what) && !found.has(item.sources[0])) {
        found.set(item.sources[0], { id: item.sources[0], title: displayTitle(item.titles[0] ?? ''), at, what });
      }
    }
    return [...found.values()];
  };

  const isNew = new Set(ofKind('experiment', 'added').map(({ id }) => id)); // read again since or not
  const experiments = [...ofKind('experiment', 'added'), ...ofKind('experiment', 'changed').filter(({ id }) => !isNew.has(id))].map(({ id, title, at, what }) => {
    const values = Object.entries(runs.find((run) => run.id === id)?.measures ?? {});
    const said = values.slice(0, MOST_VALUES).map(([name, value]) => asWords(`${name} ${value}`));
    const rest = values.length > MOST_VALUES ? [`and ${values.length - MOST_VALUES} more`] : [];
    return `- ${asWords(title)}, ${what === 'added' ? 'added' : 'new version'} ${toDay(at)}${said.length > 0 ? `: ${[...said, ...rest].join(', ')}` : ''}`;
  });

  const inFull = (id: string, title: string) => listOf([{ id, title }], referenceOf).slice(2);
  const read = events.flatMap((event) =>
    event.what === 'status' && event.item.kind === 'paper' ? [{ event, name: calledNow(event) }] : [],
  );
  const seen = new Set<string>();
  const named = new Set<string>();
  const statuses = read.flatMap(({ event: { item, at }, name }) => {
    if (seen.has(item.sources[0])) {
      return [];
    }
    seen.add(item.sources[0]); // the last one is what it is now
    if (!name) {
      return [];
    }
    named.add(item.sources[0]);
    return [`- ${asWords(name)}, ${toDay(at)}: ${inFull(item.sources[0], displayTitle(item.titles[0] ?? ''))}`];
  });
  const added = ofKind('paper', 'added')
    .filter(({ id }) => !named.has(id))
    .map(({ id, title, at }) => `- Added, ${toDay(at)}: ${inFull(id, title)}`);

  const highlights = marked.map((item) => {
    const name = displayTitle(item.titles[0] ?? '');
    return [
      asQuote(item.text),
      `${cite(item.sources[0], name, item.page ? `p. ${item.page}` : null)}. ${asWords(labelOf(labels, 'highlight', item.highlight_kind)?.name ?? '')}`.trim(),
      item.note?.trim() ? `My note:\n\n${closed(item.note)}` : '',
    ]
      .filter(Boolean)
      .join('\n\n');
  });

  const notes = [
    ...ofKind('note', 'added', 'changed')
      .filter(({ id }) => id.startsWith('src:note/'))
      .map(({ title, at }) => `- ${asWords(title)}, ${toDay(at)}`),
    ...ofKind('note', 'notes').map(({ title, at }) => `- On ${asWords(title)}, ${toDay(at)}`),
  ];
  return { settled: settledOnes, open, experiments, papers: [...statuses, ...added], highlights, notes, rests: { settled: shown, highlights: marked } };
}

/** One page for a meeting, as Markdown. `left`: the parts that are not wanted. */
export function toMeeting(since: string, today: string, kept: Kept, left: ReadonlySet<Part>): string {
  const parts = meetingParts(since, kept);
  const shown = (Object.keys(PARTS) as Part[]).filter((part) => !left.has(part) && parts[part].length > 0);
  const cited = papersOf(shown.flatMap((part) => parts.rests[part] ?? [])).filter(({ id }) => kept.referenceOf(id));
  const isList = (part: Part) => part !== 'settled' && part !== 'highlights';
  return `${together([
    `# Meeting, ${toDay(startOf(today))}`,
    `Since ${toDay(startOf(since))}.`,
    ...shown.flatMap((part) => [`## ${PARTS[part]}`, ...(isList(part) ? [parts[part].join('\n')] : parts[part])]),
    ...(shown.length === 0 ? ['Nothing was kept in RCA in this time.'] : []),
    ...(cited.length > 0 ? ['## References', listOf(cited, kept.referenceOf)] : []),
  ])}\n`;
}
