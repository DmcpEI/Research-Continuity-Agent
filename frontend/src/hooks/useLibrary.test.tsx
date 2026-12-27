import { act, renderHook, waitFor } from '@testing-library/react';
import { FakeLibrary } from '../test/fakeLibrary';
import { changeOf, merge, toConfirmed, withAnswer } from './savedConversations';
import type { Message } from './useChat';
import { type State, useConversations } from './useConversations';

const KEY = 'rca-conversations';
const STAMP = '2026-12-27T10:00:00.000Z';

const says = (id: string, role: Message['role'], more: Partial<Message> = {}): Message => ({
  id,
  role,
  content: `Words of ${id}`,
  timestamp: new Date(STAMP),
  ...more,
});
const question = (n: number) => says(`q${n}`, 'user');
const answer = (n: number) =>
  says(`a${n}`, 'assistant', {
    outcome: 'answered' as Message['outcome'],
    citations: [{ source_id: 'src:pdf/ä', marker: n }] as unknown as Message['citations'],
    trace: { read_as: 'x', total_latency_ms: 1.5 },
  });

/** What a version before step 67a kept: `count` conversations of a question and an answer. */
const oldCopy = (count: number, open = 'conv-100') => ({
  conversations: Array.from({ length: count }, (_, at) => ({
    id: `conv-${100 + at}`,
    title: `Title ${at}`,
    timestamp: STAMP,
    messageCount: 2,
    answerLength: 'concise',
  })),
  messagesByConversation: Object.fromEntries(
    Array.from({ length: count }, (_, at) => [`conv-${100 + at}`, [question(at), answer(at)]]),
  ),
  selectedSourceByConversation: { 'conv-100': 'src:pdf/open' },
  activeConversationId: open,
});

const inBrowser = () => JSON.parse(window.localStorage.getItem(KEY) ?? '{}');
const asked = (chats: ReturnType<typeof useConversations>) =>
  Object.fromEntries(
    chats.conversations
      .filter(({ messageCount }) => messageCount > 0)
      .map(({ id }) => [id, chats.messagesByConversation[id].map((message) => message.id)]),
  );

describe('Conversations kept in the library', () => {
  let library: FakeLibrary;

  beforeEach(() => {
    library = new FakeLibrary();
    vi.stubGlobal('fetch', vi.fn(library.fetch));
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    vi.useRealTimers();
    window.localStorage.clear();
  });

  const openWindow = async () => {
    const opened = renderHook(() => useConversations());
    await waitFor(() => expect(opened.result.current.reading).not.toBe('running'));
    return opened;
  };
  type Window = Awaited<ReturnType<typeof openWindow>>;
  const add = (window: Window, id: string, ...messages: Message[]) =>
    act(() =>
      window.result.current.setMessagesByConversation((previous) => ({
        ...previous,
        [id]: [...(previous[id] ?? []), ...messages],
      })),
    );
  const lookAgain = () => act(async () => void window.dispatchEvent(new Event('focus')));
  const seed = async (id = 'conv-100') => {
    await library.fetch(`/api/conversations/${id}`, {
      method: 'PUT',
      body: JSON.stringify({ about: { title: 'Kept', timestamp: STAMP }, messages: [question(1), answer(1)], is_whole: true }),
    });
    library.sent = [];
  };

  it('takes over what the browser kept, whole, and another browser shows the same', async () => {
    const old = oldCopy(4);
    window.localStorage.setItem(KEY, JSON.stringify(old));
    const first = await openWindow();
    await waitFor(() => expect(library.list()).toHaveLength(4));
    const { conversations, messagesByConversation } = JSON.parse(JSON.stringify(old));
    for (const { id, about, messages } of library.list()) {
      const { messageCount: _, id: __, ...kept } = conversations.find((item: { id: string }) => item.id === id);
      expect(about).toEqual(kept);
      expect(messages).toEqual(messagesByConversation[id]);
    }
    expect(first.result.current.active.id).toBe('conv-100');
    await waitFor(() => expect(inBrowser().conversations).toEqual([]));
    expect(inBrowser().messagesByConversation).toEqual({});
    first.unmount();

    window.localStorage.clear(); // another browser
    const second = await openWindow();
    expect(asked(second.result.current)).toEqual(library.ids());
    expect(second.result.current.messagesByConversation['conv-103'][1]).toEqual(answer(3));
  });

  it('opens what was open here before', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(3, 'conv-102')));
    const first = await openWindow();
    await waitFor(() => expect(inBrowser().conversations).toEqual([]));
    first.unmount();
    const again = await openWindow();
    expect(again.result.current.active.id).toBe('conv-102');
    expect(again.result.current.openSourceId).toBeNull();
    act(() => again.result.current.select('conv-100'));
    expect(again.result.current.openSourceId).toBe('src:pdf/open');
  });

  it('loses nothing when taking over stops in the middle', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(5)));
    // The second one is kept, but its reply never arrives.
    library.afterKeep = () => {
      if (library.list().length === 2) {
        library.isStopped = true;
        throw new TypeError('Failed to fetch');
      }
    };
    const first = await openWindow();
    await waitFor(() => expect(first.result.current.notSaved).toBe('browser'));
    const left = inBrowser().conversations.map((item: { id: string }) => item.id);
    expect(left).toEqual(['conv-101', 'conv-102', 'conv-103', 'conv-104']);
    first.unmount();
    library.afterKeep = () => undefined;
    library.isStopped = false;
    const again = await openWindow();
    await waitFor(() => expect(Object.keys(library.ids())).toHaveLength(5));
    expect(library.ids()['conv-101']).toEqual(['q1', 'a1']);
    await waitFor(() => expect(inBrowser().conversations).toEqual([]));
    expect(asked(again.result.current)).toEqual(library.ids());
  });

  it('gives a conversation of the old examples an id of its own', async () => {
    const real = { id: 'conv-1', title: 'Mine', timestamp: STAMP, messageCount: 1 };
    const old = { conversations: [real], messagesByConversation: { 'conv-1': [question(7)] }, activeConversationId: 'conv-1' };
    window.localStorage.setItem(KEY, JSON.stringify(old));
    const { result } = await openWindow();
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-1-q7': ['q7'] }));
    expect(result.current.active.id).toBe('conv-1-q7');
  });

  it('sends only what is new', async () => {
    await seed();
    const { result, ...rest } = await openWindow();
    const here = { result, ...rest };
    act(() => result.current.select('conv-100'));
    act(() => result.current.noteQuestion('Second?'));
    add(here, 'conv-100', question(2));
    await waitFor(() => expect(library.ids()['conv-100']).toEqual(['q1', 'a1', 'q2']));
    add(here, 'conv-100', answer(2));
    await waitFor(() => expect(library.ids()['conv-100']).toEqual(['q1', 'a1', 'q2', 'a2']));
    const ids = library.sent.map(({ change }) => (change.messages as Message[]).map((message) => message.id));
    expect(ids.flat()).not.toContain('q1');
    expect(ids[ids.length - 1]).toEqual(['q2', 'a2']);
    // Its own changes are not read back.
    const reads = () => vi.mocked(fetch).mock.results.length;
    const before = reads();
    await lookAgain();
    expect(reads()).toBe(before + 1);
    expect((await vi.mocked(fetch).mock.results[before].value).status).toBe(304);
  });

  it('keeps what two windows ask, each answer under its question', async () => {
    await seed();
    const one = await openWindow();
    const two = await openWindow();
    add(one, 'conv-100', question(2));
    await waitFor(() => expect(library.ids()['conv-100']).toContain('q2'));
    add(two, 'conv-100', question(3), answer(3));
    await waitFor(() => expect(library.ids()['conv-100']).toContain('a3'));
    await lookAgain(); // while the first one waits for its answer
    act(() =>
      one.result.current.setMessagesByConversation((previous) => ({
        ...previous,
        'conv-100': withAnswer(previous['conv-100'], answer(2), 'q2'),
      })),
    );
    await waitFor(() => expect(library.ids()['conv-100']).toContain('a2'));
    await lookAgain();
    for (const ids of [library.ids(), asked(one.result.current), asked(two.result.current)]) {
      expect(ids['conv-100']).toHaveLength(6);
      for (const n of [1, 2, 3]) {
        expect(ids['conv-100'][ids['conv-100'].indexOf(`q${n}`) + 1]).toBe(`a${n}`);
      }
    }
  });

  it('shows no more what another window deleted, and brings it back only when it is asked on', async () => {
    await seed('conv-100');
    await seed('conv-200');
    const one = await openWindow();
    const two = await openWindow();
    act(() => two.result.current.select('conv-200'));
    act(() => one.result.current.remove('conv-100'));
    act(() => one.result.current.remove('conv-200'));
    await waitFor(() => expect(library.ids()).toEqual({}));
    add(two, 'conv-200', question(9));
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-200': ['q1', 'a1', 'q9'] }));
    await lookAgain();
    expect(asked(two.result.current)).toEqual({ 'conv-200': ['q1', 'a1', 'q9'] });
    expect(two.result.current.active.id).toBe('conv-200');
  });

  it('does not take a deleted one over again from an old copy', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(1)));
    await library.fetch('/api/conversations/conv-100', { method: 'DELETE' });
    const { result } = await openWindow();
    await waitFor(() => expect(inBrowser().messagesByConversation).toEqual({ 'conv-100': [] }));
    expect(library.ids()).toEqual({});
    expect(result.current.conversations).toHaveLength(1);
    expect(result.current.active.messageCount).toBe(0);
  });

  it('gives back a deleted one that was taken over a moment ago', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(1)));
    const { result } = await openWindow();
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-100': ['q0', 'a0'] }));
    act(() => result.current.remove('conv-100'));
    await waitFor(() => expect(library.ids()).toEqual({}));
    act(() => result.current.undoRemove());
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-100': ['q0', 'a0'] }));
    expect(asked(result.current)).toEqual({ 'conv-100': ['q0', 'a0'] });
  });

  it('takes out a question that is asked again', async () => {
    await seed();
    const { result } = await openWindow();
    act(() =>
      result.current.setMessagesByConversation((previous) => ({ ...previous, 'conv-100': previous['conv-100'].slice(0, 0) })),
    );
    await waitFor(() => expect(library.rows.get('conv-100')!.messages).toEqual([]));
    const { length } = library.sent;
    await lookAgain();
    expect(library.sent).toHaveLength(length); // sent once
  });

  it('works on while the library is stopped, also over a reload, and says so', async () => {
    await seed();
    const first = await openWindow();
    library.isStopped = true;
    add(first, 'conv-100', question(2), answer(2));
    await waitFor(() => expect(first.result.current.notSaved).toBe('browser'));
    act(() => first.result.current.startNew());
    first.unmount();

    const again = await openWindow();
    expect(again.result.current.reading).toBe('failed');
    expect(asked(again.result.current)).toEqual({ 'conv-100': ['q1', 'a1', 'q2', 'a2'] });
    library.isStopped = false;
    await lookAgain();
    await waitFor(() => expect(library.ids()['conv-100']).toEqual(['q1', 'a1', 'q2', 'a2']));
    await waitFor(() => expect(again.result.current.notSaved).toBeNull());
    expect(again.result.current.reading).toBe('done');
  });

  it('tries again by itself', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    library.isStopped = true;
    const here = await openWindow();
    const { id } = here.result.current.active;
    add(here, id, question(1));
    library.isStopped = false;
    await act(async () => void (await vi.advanceTimersByTimeAsync(6000)));
    expect(library.ids()).toEqual({ [id]: ['q1'] });
    expect(here.result.current.reading).toBe('done');
  });

  it('stays in the new question when the library is back late', async () => {
    await seed();
    window.localStorage.setItem(KEY, JSON.stringify({ ...oldCopy(0), activeConversationId: 'conv-100' }));
    library.isStopped = true;
    const { result } = await openWindow();
    const { id } = result.current.active;
    library.isStopped = false;
    await lookAgain();
    await waitFor(() => expect(asked(result.current)).toEqual({ 'conv-100': ['q1', 'a1'] }));
    expect(result.current.active.id).toBe(id);
  });

  it('deletes later what was deleted while the library was stopped, unless it was undone', async () => {
    await seed('conv-100');
    await seed('conv-200');
    const first = await openWindow();
    library.isStopped = true;
    act(() => first.result.current.remove('conv-100'));
    act(() => first.result.current.remove('conv-200'));
    act(() => first.result.current.undoRemove());
    first.unmount();
    library.isStopped = false;
    const again = await openWindow();
    await waitFor(() => expect(library.rows.get('conv-100')!.isDeleted).toBe(true));
    await lookAgain();
    expect(library.ids()).toEqual({ 'conv-200': ['q1', 'a1'] });
    expect(asked(again.result.current)).toEqual({ 'conv-200': ['q1', 'a1'] });
    const deleted = vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'DELETE').map(([url]) => url);
    expect(deleted).not.toContain('/api/conversations/conv-200'); // not even for a moment
  });

  it('keeps in the browser what the library refuses, and sends the rest', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(3)));
    library.refuses = 'conv-101';
    const { result } = await openWindow();
    await waitFor(() => expect(Object.keys(library.ids())).toEqual(['conv-100', 'conv-102']));
    await waitFor(() => expect(inBrowser().conversations).toHaveLength(1));
    expect(inBrowser().messagesByConversation['conv-101']).toHaveLength(2);
    expect(result.current.notSaved).toBe('browser');
    expect(library.sent.filter(({ id }) => id === 'conv-101')).toHaveLength(1);
  });

  it('does not throw away what another window of this browser still has to send', async () => {
    library.isStopped = true;
    const one = await openWindow();
    const two = await openWindow();
    const ids = [one, two].map((opened, n) => {
      const { id } = opened.result.current.active;
      add(opened, id, question(n));
      return id;
    });
    expect(ids[0]).not.toBe(ids[1]);
    expect(Object.keys(inBrowser().messagesByConversation).sort()).toEqual([...ids].sort());
  });
});

describe('Putting two windows together', () => {
  const stateOf = (messages: Message[], timestamp = STAMP): State => ({
    conversations: [{ id: 'c', title: 'Mine', timestamp, messageCount: 0 }],
    messagesByConversation: { c: messages },
    selectedSourceByConversation: {},
    activeConversationId: 'c',
    deletedIds: [],
  });
  const kept = (...messages: Message[]) =>
    toConfirmed([{ id: 'c', about: { title: 'Theirs', timestamp: '2026-12-27T11:00:00.000Z' }, messages }]);
  const idsOf = (state: State) => state.messagesByConversation.c.map(({ id }) => id);

  it('puts an answer not sent yet under its question', () => {
    const before = kept(question(1));
    const here = { ...stateOf([...before.get('c')!.messages, answer(1)]), conversations: [before.get('c')!.conversation] };
    const merged = merge(here, kept(question(1), question(2), answer(2)), before, null);
    expect(idsOf(merged)).toEqual(['q1', 'a1', 'q2', 'a2']);
    // And the question goes with it, or it would stand under the other window's.
    const { messages } = changeOf(merged, merged.conversations[0], kept(question(1), question(2), answer(2)));
    expect((messages as Message[]).map(({ id }) => id)).toEqual(['q1', 'a1']);
  });

  it('does not show again what was taken out here', () => {
    const before = kept(question(1), answer(1));
    const merged = merge(stateOf([question(1)]), kept(question(1), answer(1), question(2)), before, null);
    expect(idsOf(merged)).toEqual(['q1', 'q2']);
  });

  it.each([
    [STAMP, 'Theirs'],
    ['2026-12-27T12:00:00.000Z', 'Mine'],
  ])('of an old copy asked at %s the title is %s', (timestamp, title) => {
    const merged = merge(stateOf([question(1)], timestamp), kept(question(1)), new Map(), null);
    expect(merged.conversations.map((item) => item.title)).toEqual([title]);
  });

  it('keeps a conversation deleted elsewhere while its answer is on the way', () => {
    const before = kept(question(1));
    const { conversation, messages } = before.get('c')!;
    const here = { ...stateOf(messages), conversations: [conversation] };
    expect(merge(here, new Map(), before, 'c').conversations).toHaveLength(1);
    expect(merge(here, new Map(), before, null).conversations).toHaveLength(0);
  });
});
