import type { ApiHomeEvent, ApiNotebookItem, ApiPlace } from '../../api/client';
import type { Message, MessagesByConversation } from '../../hooks/useChat';
import type { Conversation } from '../../hooks/useConversations';
import { DEFAULT_LABELS } from '../../hooks/useLabels';
import { askedSince, dayName, dayOf, daysBefore, daysOf, isPeriod, placesToGoOn, startOf } from './days';
import { type Kept, type Part, toMeeting } from './meeting';

const at = (month: number, day: number, hour = 12, minute = 0) => new Date(2026, month - 1, day, hour, minute).toISOString();
const source = (kind: 'paper' | 'note' | 'experiment', name: string): ApiPlace => ({ id: `source:src:${kind === 'paper' ? 'pdf' : kind}/${name}`, kind, text: '', sources: [`src:${kind === 'paper' ? 'pdf' : kind}/${name}`], titles: [name] });
const entry = (kind: 'question' | 'idea' | 'decision', name: string): ApiPlace => ({ id: `entry:${name}`, kind, text: name, sources: [], titles: [] });
const marked = (paper: string, id: string): ApiPlace => ({ id: `highlight:${id}`, kind: 'highlight', text: 'Words', sources: [`src:pdf/${paper}`], titles: [paper] });
const outline: ApiPlace = { id: 'outline:o', kind: 'outline', text: 'Thesis', sources: [], titles: [] };
const status = (when: string, item: ApiPlace, before: string, label: string, name: string | null = label): ApiHomeEvent => ({ at: when, item, what: 'status', list: item.kind === 'paper' ? 'reading' : (item.kind as 'idea'), before, label, status: item.kind === 'paper' ? '' : label === 'open' ? 'open' : 'done', name });
const newestFirst = (events: ApiHomeEvent[]) => [...events].sort((a, b) => (a.at < b.at ? 1 : -1));
const conversation = (id: string, timestamp: string, messageCount = 2): Conversation => ({ id, title: `About ${id}`, timestamp, messageCount }) as Conversation;
const question = (id: string, timestamp: string, role: Message['role'] = 'user') => ({ id, role, content: id, timestamp: new Date(timestamp) }) as Message;

const said = (events: ApiHomeEvent[], asked: Parameters<typeof daysOf>[1] = []) =>
  daysOf(newestFirst(events), asked).map(({ day, lines }) => [day, ...lines.map(({ what, places }) => `${what}: ${places.map(({ name, count }) => `${name} ${count}`).join(', ')}`)]);

describe('What happened (step 73)', () => {
  it('two weeks, each thing on the day it was here, none missing and none made up', () => {
    const events: ApiHomeEvent[] = [
      { at: at(12, 14, 0, 0), item: source('paper', 'Bags'), what: 'added' },
      { at: at(12, 14, 9), item: source('paper', 'Boxes'), what: 'added' },
      { at: at(12, 14, 23, 59), item: marked('Bags', '1'), what: 'highlight' },
      { at: at(12, 15, 0, 1), item: marked('Bags', '2'), what: 'highlight' },
      { at: at(12, 15, 10), item: marked('Bags', '3'), what: 'highlight' },
      { at: at(12, 15, 11), item: { ...marked('Boxes', '4'), id: 'note:src:pdf/Boxes', kind: 'note' }, what: 'notes' },
      status(at(12, 16), source('paper', 'Bags'), 'reading', 'read', 'Read'),
      { at: at(12, 17), item: entry('question', 'Which size?'), what: 'made' },
      { at: at(12, 18), item: source('note', 'Week 1'), what: 'added' },
      { at: at(12, 20), item: source('note', 'Week 1'), what: 'changed' },
      { at: at(12, 20, 13), item: source('experiment', 'Otter'), what: 'added' },
      { at: at(12, 21), item: source('experiment', 'Otter'), what: 'changed' },
      { at: at(12, 22), item: outline, what: 'made' },
      { at: at(12, 23), item: outline, what: 'placed' },
      { at: at(12, 23, 13), item: outline, what: 'changed' },
      { at: at(12, 26), item: { ...entry('question', 'Does it slip?'), id: 'answer:1', kind: 'answer' }, what: 'saved' },
      status(at(12, 27, 23, 58), entry('question', 'Which size?'), 'open', 'done', 'Answered'),
    ];
    expect(said(events, [{ id: 'conversation:c', name: 'About c', at: at(12, 26, 11) }])).toEqual([
      ['2026-12-27', 'Question · Answered: Which size? 1'],
      ['2026-12-26', 'Asked in: About c 1', 'Saved answer: Does it slip? 1'],
      ['2026-12-23', 'Worked on outline: Thesis 1'],
      ['2026-12-22', 'New outline: Thesis 1'],
      ['2026-12-21', 'New version of: Otter 1'],
      ['2026-12-20', 'Wrote in note: Week 1 1', 'Added experiment: Otter 1'],
      ['2026-12-18', 'Added note: Week 1 1'],
      ['2026-12-17', 'New question: Which size? 1'],
      ['2026-12-16', 'Paper · Read: Bags 1'],
      ['2026-12-15', 'Highlighted in: Bags 2', 'Notes on: Boxes 1'],
      ['2026-12-14', 'Highlighted in: Bags 1', 'Added paper: Boxes 1, Bags 1'],
    ]);
  });

  it('of the changes of a status on one day only what came out of them', () => {
    const size = entry('decision', 'Size');
    expect(
      said([
        status(at(12, 1, 9), size, 'open', 'done', 'Decided'),
        status(at(12, 1, 10), size, 'done', 'open', 'To decide'), // a wrong press
        status(at(12, 2, 9), size, 'open', 'done', 'Decided'),
        status(at(12, 2, 10), size, 'done', 'dropped', 'Taken back'),
        status(at(12, 3), size, 'dropped', 'done', null),
        status(at(12, 4), source('paper', 'Bags'), 'read', '', null), // has none now
      ]),
    ).toEqual([
      ['2026-12-03', 'Decision · Done: Size 1'],
      ['2026-12-02', 'Decision · Taken back: Size 1'],
    ]);
  });

  it('a thing made that day is told once, and by the name its status had for what it was', () => {
    const size = entry('decision', 'Size'); // it was a question once
    expect(
      said([
        { at: at(12, 1, 9), item: outline, what: 'made' },
        { at: at(12, 1, 10), item: outline, what: 'changed' },
        { at: at(12, 1, 11), item: outline, what: 'placed' },
        { at: at(12, 2), item: outline, what: 'changed' },
        { at: at(12, 2, 13), item: entry('idea', 'Rubber'), what: 'changed' },
        { at: at(12, 3), item: size, what: 'status', list: 'question', before: 'open', label: 'done', status: 'done', name: 'Answered' },
        { at: at(12, 4, 9), item: size, what: 'made' },
        status(at(12, 4, 9), size, '', 'done', 'Decided'),
        status(at(12, 4, 10), size, 'done', 'open', 'To decide'),
      ]),
    ).toEqual([
      ['2026-12-04', 'New decision: Size 1'],
      ['2026-12-03', 'Question · Answered: Size 1'],
      ['2026-12-02', 'Wrote in idea: Rubber 1', 'Worked on outline: Thesis 1'],
      ['2026-12-01', 'New outline: Thesis 1'],
    ]);
  });

  it('knows the days where the reader is', () => {
    expect(dayOf(new Date(2026, 0, 1, 0, 0))).toBe('2026-01-01');
    expect(dayOf(new Date(2026, 0, 1, 23, 59))).toBe('2026-01-01');
    expect(daysBefore('2026-03-01', 1)).toBe('2026-02-28');
    // Over the nights that are an hour longer or shorter.
    expect(daysBefore('2026-04-01', 7)).toBe('2026-03-25');
    expect(daysBefore('2026-11-02', 30)).toBe('2026-10-03');
    expect([dayName('2027-01-01', '2027-01-01'), dayName('2026-12-31', '2027-01-01')]).toEqual(['Today', 'Yesterday']);
    expect(['2026-12-31', '2027-01-02', '0002-01-01', '2026-02-30', '', 'soon', null].map((day) => isPeriod(day, '2027-01-01'))).toEqual([true, false, false, false, false, false, false]);
  });

  it('the questions asked, by their own dates', () => {
    const messages = { a: [question('1', at(12, 1)), question('2', at(12, 1), 'assistant'), question('3', at(12, 9))], b: [] } as unknown as MessagesByConversation;
    expect(askedSince([conversation('a', at(12, 9)), conversation('b', at(12, 9), 0)], messages, startOf('2026-12-05'))).toEqual([{ id: 'conversation:a', message: '3', name: 'About a', at: at(12, 9) }]);
  });
});

describe('Where to go on', () => {
  it('each place once, at its last date, with the page where reading stopped', () => {
    const bags = source('paper', 'Bags');
    const places = placesToGoOn(
      [
        { at: at(12, 9), item: bags },
        { at: at(12, 8), item: outline },
        { at: at(12, 7), item: entry('idea', 'Rubber') },
        { at: at(12, 2), item: source('note', 'Week 1') },
      ],
      [conversation('a', at(12, 10)), conversation('new', at(12, 11), 0), conversation('old', at(12, 1)), conversation('broken', 'soon')],
      [{ id: bags.id, name: 'Bags', at: at(12, 6), page: 4 }],
    );
    expect(places.map(({ name, where, at: when }) => [name, where, dayOf(when)])).toEqual([
      ['About a', 'Asked', '2026-12-10'],
      ['Bags', 'Paper, page 4', '2026-12-09'],
      ['Thesis', 'Outline', '2026-12-08'],
      ['Rubber', 'Idea', '2026-12-07'],
      ['Week 1', 'Note', '2026-12-02'],
    ]);
    expect(placesToGoOn([], [conversation('broken', 'soon')], [])).toEqual([]);
  });
});

describe('The page for a meeting', () => {
  const item = (own: Partial<ApiNotebookItem>): ApiNotebookItem => ({ id: 'entry:x', kind: 'decision', at: at(12, 20), sources: [], titles: [], tags: [], text: '', ...own });
  const bags = { sources: ['src:pdf/Bags'], titles: ['Bags'] };
  const kept: Kept = {
    labels: DEFAULT_LABELS,
    referenceOf: (id) => (id === 'src:pdf/Bags' ? { type: 'misc', title: 'Bags', authors: ['Chen, Ann', 'Li, Bo'], year: '2022', venue: '', volume: '', number: '', pages: '', publisher: '', doi: '', arxiv: '', url: '', key: 'chen2022bags' } : null),
    runs: [{ id: 'src:experiment/Otter', name: 'Otter', measures: { accuracy: '0.84', 'f1_score': '0.8' } }],
    items: [
      item({ id: 'entry:Size', title: 'Use 512 *px*', status: 'done', label: 'done', text: 'Less noise.', rests_on: [{ ...bags, id: 'highlight:1', kind: 'highlight', highlight_kind: 'result', text: 'It works', page: 3 }] }),
      item({ id: 'entry:Old', title: 'An old one', status: 'done', label: 'done', at: at(11, 1) }),
      item({ id: 'entry:Late', title: 'Kept in November', status: 'done', label: 'done', at: at(11, 1) }),
      item({ id: 'entry:Which', kind: 'question', title: 'Which camera?', status: 'open', label: 'open', at: at(11, 2) }),
      item({ ...bags, id: 'highlight:1', kind: 'highlight', highlight_kind: 'result', text: 'It works', page: 3, note: 'See too **this**.' }),
      item({ ...bags, id: 'highlight:0', kind: 'highlight', highlight_kind: 'result', text: 'Long ago', page: 3, at: at(11, 1) }),
    ],
    home: {
      recent: [],
      open: [{ at: at(11, 2), item: { ...entry('question', 'Which camera?'), id: 'entry:Which' } }],
      events: newestFirst([
        status(at(12, 21), { ...entry('decision', 'Kept in November'), id: 'entry:Late' }, 'open', 'done', 'Decided'),
        { at: at(12, 20), item: source('experiment', 'Otter'), what: 'added' },
        { at: at(12, 20), item: source('paper', 'Bags'), what: 'added' },
        status(at(12, 22), source('paper', 'Bags'), '', 'reading', 'Reading'),
        status(at(12, 23), source('paper', 'Bags'), 'reading', 'read', 'Read'),
        { at: at(12, 20), item: source('paper', 'Boxes'), what: 'added' },
        { at: at(12, 24), item: source('note', 'Week 1'), what: 'changed' },
      ]),
    },
  };
  const day = (number: number, month = 11) => new Date(2026, month, number).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

  it('has what was kept in that time, and what is still open', () => {
    expect(toMeeting('2026-12-18', '2026-12-25', kept, new Set())).toBe(`# Meeting, ${day(25)}

Since ${day(18)}.

## Decided and answered

### Use 512 \\*px\\*

Decision: Decided

Less noise.

Rests on:

- Result: “It works” (Chen and Li, 2022, p. 3)

### Kept in November

Decision: Decided, ${day(21)}

## Open

- Question: Which camera?, since ${day(2, 10)}

## Experiments

- Otter, added ${day(20)}: accuracy 0.84, f1_score 0.8

## Papers

- Read, ${day(23)}: Chen, A., & Li, B. (2022). Bags.
- Added, ${day(20)}: Boxes

## Highlights

> It works

Chen and Li, 2022, p. 3. Result

My note:

See too **this**.

## Notes

- Week 1, ${day(24)}

## References

- Chen, A., & Li, B. (2022). Bags.
`);
  });

  it('says of a paper what it is now, also when that is nothing', () => {
    const events = newestFirst([status(at(12, 20), source('paper', 'Bags'), '', 'read', 'Read'), status(at(12, 21), source('paper', 'Bags'), 'read', '', null), { at: at(12, 19), item: source('paper', 'Bags'), what: 'added' }]);
    const text = toMeeting('2026-12-18', '2026-12-25', { ...kept, items: [], home: { recent: [], open: [], events } }, new Set());
    expect(text.match(/^- .*/gm)).toEqual([`- Added, ${day(19)}: Chen, A., & Li, B. (2022). Bags.`]);
  });

  it('lists the papers of what is on it, not of another entry with the same title', () => {
    const size = { title: 'Use 512 px', status: 'done', label: 'done' } as const;
    const items = [item({ id: 'entry:1', ...size }), item({ id: 'entry:2', ...size, at: at(11, 1), rests_on: [{ ...bags, id: 'source:src:pdf/Bags', kind: 'paper', text: '' }] })];
    const nothing = { recent: [], open: [], events: [] };
    expect(toMeeting('2026-12-18', '2026-12-25', { ...kept, items, home: nothing }, new Set())).not.toContain('## References');
    // The decision rests on words of this paper, and they are a highlight too: either one is enough.
    for (const [left, has] of [[['highlights'], true], [['settled'], true], [['settled', 'highlights'], false]] as const) {
      expect(toMeeting('2026-12-18', '2026-12-25', kept, new Set<Part>(left)).includes('## References')).toBe(has);
    }
  });

  it('keeps the footnotes of two entries apart, and notes written on two days in one line', () => {
    const noted = (name: string) => item({ id: `entry:${name}`, title: name, status: 'done', label: 'done', text: `See[^1].\n\n[^1]: ${name}` });
    const on = (when: string) => ({ at: when, item: { ...bags, id: 'note:src:pdf/Bags', kind: 'note' as const, text: 'Mine' }, what: 'notes' as const });
    const home = { recent: [], open: [], events: [on(at(12, 21)), on(at(12, 19))] };
    const text = toMeeting('2026-12-18', '2026-12-25', { ...kept, items: [noted('One'), noted('Two')], home }, new Set());
    const names = [...text.matchAll(/^\[(\^[^\]]+)\]:/gm)].map(([, name]) => name);
    expect(new Set(names).size).toBe(2);
    expect(text.match(/^- On .*/gm)).toEqual([`- On Bags, ${day(21)}`]);
  });

  it('says of a run that was read again the same day that it was added', () => {
    const events = newestFirst([{ at: at(12, 20, 9), item: source('experiment', 'Otter'), what: 'added' }, { at: at(12, 20, 13), item: source('experiment', 'Otter'), what: 'changed' }]);
    const text = toMeeting('2026-12-18', '2026-12-25', { ...kept, items: [], home: { recent: [], open: [], events } }, new Set());
    expect(text.match(/^- .*/gm)).toEqual([expect.stringMatching(`^- Otter, added ${day(20)}`)]);
  });

  it('tells an open question only as open, and a run that came again as that', () => {
    const items = [item({ id: 'entry:New', kind: 'question', title: 'New one?', status: 'open', label: 'open' })];
    const home = { recent: [], open: [{ at: at(12, 20), item: { ...entry('question', 'New one?'), id: 'entry:New' } }], events: [{ at: at(12, 20), item: source('experiment', 'Otter'), what: 'changed' as const }] };
    const text = toMeeting('2026-12-18', '2026-12-25', { ...kept, items, home }, new Set());
    expect(text.match(/^## .*/gm)).toEqual(['## Open', '## Experiments']);
    expect(text).toContain(`- Otter, new version ${day(20)}: `);
  });

  it('has the highlights by paper, in the order of its pages', () => {
    const on = (name: string, page: number) => item({ id: `highlight:${name}${page}`, kind: 'highlight', text: `${name} ${page}`, page, sources: [`src:pdf/${name}`], titles: [name] });
    const items = [on('Boxes', 2), on('Bags', 9), on('Boxes', 1), on('Bags', 10)];
    expect(toMeeting('2026-12-18', '2026-12-25', { ...kept, items }, new Set()).match(/^> .*/gm)).toEqual(['> Bags 9', '> Bags 10', '> Boxes 1', '> Boxes 2']);
  });

  it('leaves out what is not wanted, and the references with it', () => {
    const text = toMeeting('2026-12-18', '2026-12-25', kept, new Set<Part>(['settled', 'highlights', 'papers']));
    expect(text.match(/^## .*/gm)).toEqual(['## Open', '## Experiments', '## Notes']);
  });

  it('says so when there is nothing', () => {
    const nothing = { ...kept, items: [], home: { recent: [], open: [], events: [] } };
    expect(toMeeting('2026-12-18', '2026-12-25', nothing, new Set())).toContain('Nothing was kept in RCA in this time.');
  });
});
