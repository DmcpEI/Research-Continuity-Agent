import type { ApiHome, ApiHomeEvent, ApiPlace, EntryKind } from '../../api/client';
import type { MessagesByConversation } from '../../hooks/useChat';
import { type Conversation, nameOf } from '../../hooks/useConversations';
import { displayTitle } from '../chat/suggestions';
import { ENTRY_KINDS, MEANINGS } from '../entries/entries';
import { isDay } from '../notebook/markdown';
import { toDay } from '../paper/paperWork';

/** Something that can be opened. `id`: as in the notebook, "source:", "outline:" or "conversation:", and its own.
 * `message`: the question in that conversation. */
export type Place = { id: string; name: string; message?: string };
type Line = { what: string; places: (Place & { count: number })[] };
export type Day = { day: string; lines: Line[] };

const two = (number: number) => String(number).padStart(2, '0');

/** The day it was where the reader is, as the field for a date has it. */
export const dayOf = (at: string | number | Date) => {
  const date = new Date(at);
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
};

/** When that day began where the reader is. */
export const startOf = (day: string) => new Date(`${day}T00:00:00`);

export const EARLIEST = '1990-01-01';

/** Whether it is a day that a period can start at: a field for a date has others while a year is typed. */
export const isPeriod = (day: string | null, today: string): day is string =>
  /^\d{4}-\d\d-\d\d$/.test(day ?? '') && !Number.isNaN(startOf(day!).getTime()) && dayOf(startOf(day!)) === day && day! >= EARLIEST && day! <= today;

/** Days before another, whatever the clocks did in between. */
export function daysBefore(day: string, count: number): string {
  const date = startOf(day);
  date.setDate(date.getDate() - count);
  return dayOf(date);
}

export function dayName(day: string, today: string): string {
  if (day === today) {
    return 'Today';
  }
  return day === daysBefore(today, 1) ? 'Yesterday' : toDay(startOf(day));
}

export const placeOfLinked = ({ id, text, titles, sources }: ApiPlace): Place => {
  const title = displayTitle(titles[0] ?? '');
  // The words of a highlight and the notes on a paper are on its page.
  return /^(?:highlight|note|file):/.test(id) ? { id: `source:${sources[0]}`, name: title } : { id, name: text.replace(/\s+/g, ' ').trim() || title };
};

/** What the lines of one day say, in this order. */
const ORDER = ['status', 'made', 'asked', 'saved', 'highlight', 'notes', 'changed', 'outline', 'added'];

/** What a status is called; without its name, what it means. */
export const calledNow = ({ name, status }: ApiHomeEvent & { what: 'status' }) => name ?? (status ? MEANINGS[status] : '');

function wordsFor(event: ApiHomeEvent): [string, string] {
  const { kind } = event.item;
  if (event.what === 'status') {
    return ['status', `${event.list === 'reading' ? 'Paper' : ENTRY_KINDS[event.list]} · ${calledNow(event)}`];
  }
  if (kind === 'outline') {
    return ['outline', event.what === 'made' ? 'New outline' : 'Worked on outline'];
  }
  switch (event.what) {
    case 'made':
      return ['made', `New ${ENTRY_KINDS[kind as EntryKind].toLowerCase()}`];
    case 'highlight':
      return ['highlight', 'Highlighted in'];
    case 'notes':
      return ['notes', 'Notes on'];
    case 'saved':
      return ['saved', 'Saved answer'];
    case 'changed':
      return ['changed', kind === 'experiment' ? 'New version of' : `Wrote in ${kind}`];
    default:
      return ['added', `Added ${kind}`];
  }
}

/** What happened on each day, the newest first: one line for what belongs together, and each thing in it once. */
export function daysOf(events: readonly ApiHomeEvent[], asked: readonly (Place & { at: string })[]): Day[] {
  const days = new Map<string, Map<string, Line & { order: number }>>();
  const add = (at: string, order: string, what: string, place: Place) => {
    const day = dayOf(at);
    const lines = days.get(day) ?? days.set(day, new Map()).get(day)!;
    const line = lines.get(what) ?? lines.set(what, { what, places: [], order: ORDER.indexOf(order) }).get(what)!;
    const known = line.places.find(({ id }) => id === place.id);
    if (known) {
      known.count += order === 'highlight' || order === 'asked' ? 1 : 0; // how often a text was saved says nothing
    } else {
      line.places.push({ ...place, count: 1 });
    }
  };
  const made = new Set(events.filter(({ what }) => what === 'made' || what === 'added').map(({ at, item }) => `${dayOf(at)} ${item.id}`));
  for (const event of settled(events)) {
    const isPart = event.what === 'changed' || event.what === 'placed';
    if ((isPart && made.has(`${dayOf(event.at)} ${event.item.id}`)) || (event.what === 'status' && !event.label)) {
      continue; // writing it is part of making it; and a paper that has no status any more says nothing
    }
    add(event.at, ...wordsFor(event), placeOfLinked(event.item));
  }
  for (const { at, ...place } of asked) {
    add(at, 'asked', 'Asked in', place);
  }
  return [...days]
    .sort(([one], [other]) => (one < other ? 1 : -1))
    .map(([day, lines]) => ({ day, lines: [...lines.values()].sort((a, b) => a.order - b.order).map(({ what, places }) => ({ what, places })) }));
}

/** Of the changes of one status on one day only the last; none when it ended as it began, which was a wrong press. */
export function settled(events: readonly ApiHomeEvent[]): ApiHomeEvent[] {
  const last = new Map<string, { event: ApiHomeEvent; before: string }>();
  const others: ApiHomeEvent[] = [];
  for (const event of events) {
    if (event.what !== 'status') {
      others.push(event);
      continue;
    }
    const key = `${dayOf(event.at)} ${event.item.id}`;
    const known = last.get(key); // the newest comes first
    last.set(key, { event: known?.event ?? event, before: event.before });
  }
  // Made with a status (`before` is empty) and open again is as good as made open.
  const kept = [...last.values()].filter(({ event, before }) => event.what === 'status' && event.label !== before && (before || event.status !== 'open'));
  return [...others, ...kept.map(({ event }) => event)].sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0));
}

/** The questions asked since, each as the conversation it stands in. */
export const askedSince = (conversations: readonly Conversation[], messages: MessagesByConversation, since: Date) =>
  conversations.flatMap((conversation) =>
    (messages[conversation.id] ?? [])
      .filter(({ role, timestamp }) => role === 'user' && new Date(timestamp) >= since) // no date is never since
      .map(({ timestamp, id: message }) => ({ id: `conversation:${conversation.id}`, message, name: nameOf(conversation), at: new Date(timestamp).toISOString() })),
  );

export type Recent = Place & { at: string; where: string };

const KINDS = { paper: 'Paper', note: 'Note', experiment: 'Experiment', outline: 'Outline', ...ENTRY_KINDS };

/** Where the user was last, the newest first: each place once, at its last date. */
export function placesToGoOn(
  recent: ApiHome['recent'],
  conversations: readonly Conversation[],
  reading: readonly (Place & { at: string; page: number })[],
  most = 5,
): Recent[] {
  const all: Recent[] = [
    ...reading.map(({ page, ...place }) => ({ ...place, where: `Paper, page ${page}` })),
    ...recent.map(({ at, item }) => ({ ...placeOfLinked(item), at, where: KINDS[item.kind as keyof typeof KINDS] ?? '' })),
    ...conversations.filter(({ messageCount, timestamp }) => messageCount > 0 && isDay(timestamp)).map((one) => ({ id: `conversation:${one.id}`, name: nameOf(one), at: one.timestamp, where: 'Asked' })),
  ];
  const places = new Map<string, Recent>();
  for (const place of all) {
    const known = places.get(place.id);
    // The page where reading stopped stays when a highlight was made after it.
    places.set(place.id, known ? { ...known, at: new Date(known.at) > new Date(place.at) ? known.at : place.at } : place);
  }
  return [...places.values()].sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime()).slice(0, most);
}

/** "AutoBag" or "AutoBag (4)". */
export const withCount = (name: string, count: number) => (count > 1 ? `${name} (${count})` : name);
