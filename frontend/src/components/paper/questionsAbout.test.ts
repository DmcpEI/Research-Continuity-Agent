import type { Conversation } from '../../hooks/useConversations';
import type { Message } from '../../hooks/useChat';
import { questionsAbout } from './questionsAbout';

const PAPER = 'src:pdf/bags';
const at = (day: number) => new Date(Date.UTC(2026, 11, day));
const question = (id: string, day: number, extra: Partial<Message> = {}): Message => ({
  id,
  role: 'user',
  content: `Question ${id}`,
  timestamp: at(day),
  ...extra,
});
const answer = (cites: string[], extra: Partial<Message> = {}): Message => ({
  id: 'a',
  role: 'assistant',
  content: 'Answer',
  outcome: 'answered',
  citations: cites.map((source_id) => ({ source_id, title: 't', excerpt: 'x' })),
  timestamp: at(1),
  ...extra,
});
const ask = (messages: Message[]) => questionsAbout(PAPER, [{ id: 'c' } as Conversation], { c: messages });

describe('questionsAbout (step 66)', () => {
  it('lists what cites the paper, by source or by passage, newest first', () => {
    const found = ask([
      question('old', 2),
      answer([PAPER]),
      question('other', 3),
      answer(['src:pdf/crates', 'src:pdf/bags-2']),
      question('new', 4),
      { id: 'note', role: 'system', content: 'Changed model', timestamp: at(4) },
      answer(['chk:pdf/bags:0003']),
    ]);
    expect(found.map(({ messageId }) => messageId)).toEqual(['new', 'old']);
    expect(found[0]).toMatchObject({ conversationId: 'c', text: 'Question new', isRefused: false });
  });

  it('says which words a question was about', () => {
    const about = { sourceId: PAPER, text: 'Bags slip', page: 4, around: '' };
    expect(ask([question('one', 2, { sourceIds: [PAPER], about }), answer([])])[0].text).toBe(
      'Question one (about “Bags slip”)',
    );
  });

  it('lists a question asked only of the paper even when it was refused', () => {
    const refused = answer([], { outcome: 'not_found' });
    expect(ask([question('one', 2, { sourceIds: [PAPER] }), refused])).toMatchObject([{ messageId: 'one', isRefused: true }]);
    expect(ask([question('two', 2, { sourceIds: [PAPER, 'src:pdf/crates'] }), refused])).toEqual([]);
  });

  it('leaves out a refusal that only looked at a passage of the paper', () => {
    expect(ask([question('one', 2), answer([PAPER], { outcome: 'not_found' })])).toEqual([]);
  });

  it('leaves out what failed, was stopped or still waits', () => {
    const only = { sourceIds: [PAPER] };
    expect(ask([question('a', 2, only), answer([], { outcome: 'error' })])).toEqual([]);
    expect(ask([question('b', 2, only), answer([PAPER], { outcome: 'stopped' })])).toEqual([]);
    expect(ask([question('c', 2, only)])).toEqual([]);
    expect(questionsAbout(PAPER, [{ id: 'empty' } as Conversation], {})).toEqual([]);
  });

  it('survives what an older version saved', () => {
    const odd = answer([], { citations: [null, {}, { source_id: 7 }] as never });
    const undated = question('undated', 2, { sourceIds: [PAPER], timestamp: new Date('?') });
    expect(ask([undated, odd, question('dated', 3), answer([PAPER])]).map(({ messageId }) => messageId)).toEqual(['dated', 'undated']);
    expect(ask([question('x', 2), answer([], { citations: 'none' as never })])).toEqual([]);
  });
});
