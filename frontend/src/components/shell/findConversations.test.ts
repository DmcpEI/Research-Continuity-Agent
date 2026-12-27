import type { Conversation } from '../../hooks/useConversations';
import type { Message } from '../../hooks/useChat';
import { findConversations, toSaid } from './findConversations';

const at = new Date('2026-12-27T10:00:00Z');
const says = (id: string, content: string, more: Partial<Message> = {}): Message => ({
  id,
  role: id.startsWith('q') ? 'user' : 'assistant',
  content,
  timestamp: at,
  ...more,
});

/** What is found in one conversation: null when it is not, else the question it opens at. */
function find(search: string, messages: Message[], about: Partial<Conversation> = {}) {
  const conversation = { id: 'c', title: 'Which one', timestamp: at.toISOString(), messageCount: 1, ...about };
  const [found] = findConversations(search, [conversation], toSaid({ c: messages }));
  return found ? { at: found.said?.questionId, text: found.said?.text } : null;
}

describe('Finding conversations (step 72a-2)', () => {
  it('searches and shows what is read, not the marks of its citations', () => {
    const said = [says('q1', 'Is it?'), says('a1', 'It is **fast** [[chk:pdf/attention-is-all-1f3a:0003]] and small [[chk:pdf/attention-is-all-1f3a:0004]].')];
    expect(find('attention', said)).toBeNull();
    expect(find('0003', said)).toBeNull();
    expect(find('fast and', said)?.text).toMatch(/^It is fast ?and small ?\.$/);
  });

  it('finds names of code with their underscores and stars', () => {
    const said = [says('q1', 'How?'), says('a1', 'Call `__init__` with `a**b`, **not** __this__.\n\n```\n__main__\n```')];
    for (const search of ['__init__', 'a**b', '__main__', 'not this']) {
      expect(find(search, said)?.at).toBe('q1');
    }
    expect(find('**not', said)).toBeNull();
  });

  it('takes the words together from the name and what was said, and opens where most are', () => {
    const said = [says('q1', 'What of cups?'), says('a1', 'There are 3 robots.'), says('q2', 'And boxes?'), says('a2', 'Cups and boxes slip.')];
    expect(find('cups boxes slip', said)?.at).toBe('q2');
    expect(find('chapter slip', said, { name: 'Chapter 3' })?.at).toBe('q2');
    // All of it is in the name: "3" alone is no place to open at.
    expect(find('chapter 3', said, { name: 'Chapter 3' })).toEqual({ at: undefined, text: undefined });
    expect(find('chapter 4', said, { name: 'Chapter 3' })).toBeNull();
  });

  it('finds the words of a paper a question was about, but no failed request and no note of the app', () => {
    const about = { sourceId: 'src:pdf/x', text: 'the manipu- lation of bags', page: 1, around: '' };
    const said = [
      says('q1', 'Why?', { about }),
      says('msg-error-1', 'No connection', { outcome: 'error' }),
      says('s1', 'Switched to small:1b', { role: 'system' }),
    ];
    expect(find('manipulation why', said)?.at).toBe('q1');
    expect(find('connection', said)).toBeNull();
    expect(find('switched', said)).toBeNull();
  });
});
