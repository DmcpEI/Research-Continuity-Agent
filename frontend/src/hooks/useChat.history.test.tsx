import { useState, type ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { sendChat } from '../api/client';
import { type Message, type MessagesByConversation, toApiHistory, useChat } from './useChat';

vi.mock('../api/client', () => ({ sendChat: vi.fn() }));

const at = new Date('2026-11-10T12:00:00Z');
const user = (id: string, content: string): Message => ({ id, role: 'user', content, timestamp: at });
const reply = (id: string, content: string, outcome: Message['outcome']): Message => ({
  id,
  role: 'assistant',
  content,
  outcome,
  timestamp: at,
});

describe('toApiHistory', () => {
  it('for chosen sources, sends only the turns asked of those', () => {
    // Step 64: an earlier answer can hold facts of a paper that is not chosen now.
    const of = (id: string, content: string, sourceIds?: string[]): Message => ({ ...user(id, content), sourceIds });
    const messages = [
      of('u1', 'All?'),
      reply('a1', 'From everything.', 'answered'),
      of('u2', 'Bag?', ['bag']),
      reply('a2', 'From the bag.', 'answered'),
      of('u3', 'Both?', ['bag', 'box']),
      reply('a3', 'From both.', 'answered'),
    ];
    const sent = (from?: string[]) => toApiHistory(messages, from).map(({ content }) => content);
    expect(sent()).toHaveLength(6);
    expect(sent(['bag'])).toEqual(['Bag?', 'From the bag.']);
    expect(sent(['box', 'bag'])).toEqual(['Bag?', 'From the bag.', 'Both?', 'From both.']);
    expect(sent(['box'])).toEqual([]);
  });

  it('leaves out failed requests and the question they failed on', () => {
    const history = toApiHistory([
      user('u1', 'What is JamPacker?'),
      reply('a1', 'A bin-packing planner.', 'answered'),
      user('u2', 'And its recovery module?'),
      reply('e1', 'I could not complete the request. Error: API 502', 'error'),
      { id: 's1', role: 'system', content: 'Switched to qwen3.5:4b', timestamp: at },
      user('u3', 'What is the capital of France?'),
      reply('a3', "I couldn't find evidence for this in your knowledge base.", 'not_found'),
    ]);

    expect(history).toEqual([
      { role: 'user', content: 'What is JamPacker?' },
      { role: 'assistant', content: 'A bin-packing planner.' },
      { role: 'user', content: 'What is the capital of France?' },
      { role: 'assistant', content: "I couldn't find evidence for this in your knowledge base." },
    ]);
  });

  it('says how a question was read, when its answer holds that', () => {
    const answered = (id: string, trace: Message['trace']): Message => ({ ...reply(id, 'It fails.', 'answered'), trace });

    expect(
      toApiHistory([
        user('u1', 'Shorter please'),
        { id: 's1', role: 'system', content: 'Switched to qwen3.5:4b', timestamp: at },
        answered('a1', { read_as: 'What are the limits of SayPlan?' }),
        user('u2', 'What is SayPlan?'),
        answered('a2', null),
        user('u3', 'Why?'),
        answered('a3', { read_as: ['damaged'] }),
      ]).map((turn) => turn.read_as),
    ).toEqual(['What are the limits of SayPlan?', undefined, undefined, undefined, undefined, undefined]);
  });

  it('keeps messages saved before outcomes existed', () => {
    const old: Message = { id: 'a0', role: 'assistant', content: 'Old answer.', grounded: true, timestamp: at };

    expect(toApiHistory([user('u0', 'Old question?'), old])).toHaveLength(2);
  });

  it('also leaves out failed requests saved before outcomes existed', () => {
    // Older builds stored error bubbles with no outcome; their id prefix has always marked them.
    const oldError: Message = {
      id: 'msg-error-1700000000000',
      role: 'assistant',
      content: 'I could not complete the request. Error: API 502',
      grounded: false,
      timestamp: at,
    };

    expect(toApiHistory([user('u1', 'Old question?'), oldError, user('u2', 'New question?')])).toEqual([
      { role: 'user', content: 'New question?' },
    ]);
  });
});

function renderChat(initial: MessagesByConversation = {}) {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(
    () => {
      const [messagesByConversation, setMessagesByConversation] = useState<MessagesByConversation>(initial);
      return useChat({ conversationId: 'c1', messagesByConversation, setMessagesByConversation });
    },
    { wrapper },
  );
}

describe('useChat after a failed request', () => {
  afterEach(() => {
    vi.mocked(sendChat).mockReset();
  });

  it('does not send the failed turn as history with the next question', async () => {
    vi.mocked(sendChat).mockRejectedValueOnce(new Error('API 502')).mockResolvedValue({
      answer: 'It recovers from failed placements. [[src:pdf/jampacker]]',
      citations: [],
      outcome: 'answered',
      grounded: true,
      trace: null,
    });
    const { result } = renderChat();

    await act(async () => {
      await result.current.send('What does JamPacker recover from?').catch(() => undefined);
    });
    await act(async () => {
      await result.current.send('What does JamPacker recover from, briefly?');
    });

    // Nor the question itself: it goes as the query, and the model would read it twice.
    expect(vi.mocked(sendChat).mock.calls[1][3]).toEqual([]);

    await act(async () => {
      await result.current.send('Why?');
    });
    // Without passage ids, which the model would copy for passages it is not shown this time.
    expect(vi.mocked(sendChat).mock.calls[2][3]).toEqual([
      { role: 'user', content: 'What does JamPacker recover from, briefly?' },
      { role: 'assistant', content: 'It recovers from failed placements.' },
    ]);
  });

  it('takes the failed question back out of the thread so it can be sent again', () => {
    const { result } = renderChat({
      c1: [
        user('u1', 'What is JamPacker?'),
        reply('a1', 'A bin-packing planner.', 'answered'),
        user('u2', 'And its recovery module?'),
        reply('e1', 'I could not complete the request.', 'error'),
      ],
    });

    let question: Message | undefined;
    act(() => {
      question = result.current.takeFailedQuestion('e1');
    });

    expect(question?.content).toBe('And its recovery module?');
    expect(result.current.messages.map((message) => message.id)).toEqual(['u1', 'a1']);
  });

  it('takes nothing for a message that is not a failed request', () => {
    const { result } = renderChat({ c1: [user('u1', 'Q?'), reply('a1', 'A.', 'answered')] });

    let question: Message | undefined;
    act(() => {
      question = result.current.takeFailedQuestion('a1');
    });

    expect(question).toBeUndefined();
    expect(result.current.messages).toHaveLength(2);
  });
});

describe('useChat beside another window', () => {
  it.each(['answers', 'fails'])('puts an answer under its question when it %s after another one was asked', async (how) => {
    let settle = () => {};
    vi.mocked(sendChat).mockReturnValueOnce(
      new Promise((resolve, reject) => {
        const answer = { answer: 'Mine.', citations: [], outcome: 'answered', grounded: true, trace: null };
        settle = () => (how === 'answers' ? resolve(answer as never) : reject(new Error('gone')));
      }),
    );
    const client = new QueryClient();
    const { result } = renderHook(
      () => {
        const [messagesByConversation, setMessagesByConversation] = useState<MessagesByConversation>({});
        const chat = useChat({ conversationId: 'c', messagesByConversation, setMessagesByConversation });
        return { ...chat, setMessagesByConversation };
      },
      { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> },
    );
    let sending: Promise<unknown> = Promise.resolve();
    act(() => void (sending = result.current.send('My question?').catch(() => undefined)));
    act(() =>
      result.current.setMessagesByConversation((previous) => ({
        c: [...previous.c, user('u9', 'Theirs?'), reply('a9', 'Theirs.', 'answered')],
      })),
    );
    await act(async () => {
      settle();
      await sending;
    });
    const mine = how === 'answers' ? 'Mine.' : 'I could not complete the request. Error: gone';
    expect(result.current.messages.map(({ content }) => content)).toEqual(['My question?', mine, 'Theirs?', 'Theirs.']);
  });
});
