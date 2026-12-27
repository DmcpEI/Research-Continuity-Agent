import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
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

  afterEach(async () => {
    vi.useRealTimers();
    cleanup(); // the windows first, and what they still wait for: they write to the storage
    await new Promise((resolve) => setTimeout(resolve, 10));
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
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
  /** The user comes back to the window, and it has read what is new. */
  const lookAgain = () =>
    act(async () => {
      window.dispatchEvent(new Event('focus'));
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
  /** The page is left: Undo is gone. */
  const leave = (window: Window) => {
    act(() => void globalThis.window.dispatchEvent(new Event('pagehide')));
    window.unmount();
  };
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
    expect(asked(one.result.current)).toEqual(library.ids()); // also in the same order
    expect(asked(two.result.current)).toEqual(library.ids());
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
    act(() => one.result.current.startNew());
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
    await waitFor(() => expect(inBrowser().messagesByConversation).toEqual({}));
    expect(library.ids()).toEqual({});
    expect(result.current.conversations).toHaveLength(1);
    expect(result.current.active.messageCount).toBe(0);
  });

  it('gives back a deleted one that was taken over a moment ago', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(1)));
    const { result } = await openWindow();
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-100': ['q0', 'a0'] }));
    act(() => result.current.remove('conv-100'));
    expect(asked(result.current)).toEqual({});
    expect(inBrowser().messagesByConversation).toEqual({});
    act(() => result.current.undoRemove());
    await lookAgain();
    expect(library.ids()).toEqual({ 'conv-100': ['q0', 'a0'] });
    expect(asked(result.current)).toEqual({ 'conv-100': ['q0', 'a0'] });
  });

  it('undoes with what another window asked meanwhile', async () => {
    await seed();
    const one = await openWindow();
    const two = await openWindow();
    act(() => one.result.current.remove('conv-100'));
    add(two, 'conv-100', question(9), answer(9));
    const all = { 'conv-100': ['q1', 'a1', 'q9', 'a9'] };
    await waitFor(() => expect(library.ids()).toEqual(all));
    act(() => one.result.current.undoRemove());
    await lookAgain();
    await waitFor(() => expect(asked(one.result.current)).toEqual(all));
    expect(library.ids()).toEqual(all);
    expect(one.result.current.conversations.filter(({ id }) => id === 'conv-100')).toHaveLength(1);
  });

  it.each(['another question', 'leaving the page'])('deletes only what was shown when Undo ends with %s', async (how) => {
    await seed();
    const one = await openWindow();
    const two = await openWindow();
    act(() => one.result.current.remove('conv-100'));
    add(two, 'conv-100', question(9), answer(9));
    await waitFor(() => expect(library.ids()['conv-100']).toHaveLength(4));
    await lookAgain();
    if (how === 'another question') {
      act(() => one.result.current.noteQuestion('Another?'));
    } else {
      leave(one);
    }
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-100': ['q9', 'a9'] }));
    if (how === 'another question') {
      await waitFor(() => expect(asked(one.result.current)).toEqual({ 'conv-100': ['q9', 'a9'] })); // by itself
    }
    await lookAgain();
    expect(asked(two.result.current)).toEqual({ 'conv-100': ['q9', 'a9'] });
  });

  it('does not delete again, after a reload, what was asked on elsewhere', async () => {
    await seed();
    const closing = await openWindow();
    const other = await openWindow();
    act(() => closing.result.current.remove('conv-100'));
    leave(closing); // it does not hear the reply
    await waitFor(() => expect(library.rows.get('conv-100')!.isDeleted).toBe(true));
    expect(inBrowser().deleted).toHaveLength(1);
    add(other, 'conv-100', question(9), answer(9));
    const all = { 'conv-100': ['q1', 'a1', 'q9', 'a9'] };
    await waitFor(() => expect(library.ids()).toEqual(all));
    leave(other);
    const again = await openWindow();
    await waitFor(() => expect(inBrowser().deleted).toEqual([]));
    await lookAgain();
    expect(library.ids()).toEqual(all);
    expect(asked(again.result.current)).toEqual(all);
  });

  it('deletes all of several, also when the page is left at once', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(3, 'conv-101')));
    const here = await openWindow();
    await waitFor(() => expect(Object.keys(library.ids())).toHaveLength(3));
    act(() => here.result.current.remove('conv-100'));
    act(() => here.result.current.remove('conv-101')); // the open one: not a deleted one opens instead
    expect(here.result.current.active.id).toBe('conv-102');
    act(() => here.result.current.remove('conv-102'));
    leave(here);
    await waitFor(() => expect(library.ids()).toEqual({}));
  });

  it('does not show again, after a reload, a failed question that was asked again', async () => {
    await seed();
    const first = await openWindow();
    add(first, 'conv-100', question(2), says('msg-error-2', 'assistant', { outcome: 'error' }));
    await waitFor(() => expect(library.ids()['conv-100']).toHaveLength(4));
    library.isStopped = true;
    act(() =>
      first.result.current.setMessagesByConversation((previous) => ({
        ...previous,
        'conv-100': [...previous['conv-100'].slice(0, 2), question(3)],
      })),
    );
    await waitFor(() => expect(first.result.current.notSaved).toBe('browser'));
    leave(first);
    library.isStopped = false;
    const again = await openWindow();
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-100': ['q1', 'a1', 'q3'] }));
    expect(asked(again.result.current)).toEqual(library.ids());
  });

  it('keeps what was asked in a window of an earlier version in a conversation deleted here', async () => {
    await seed();
    const here = await openWindow();
    act(() => here.result.current.remove('conv-100'));
    act(() => here.result.current.startNew());
    await waitFor(() => expect(library.ids()).toEqual({}));
    const old = oldCopy(1);
    old.messagesByConversation['conv-100'] = [question(1), answer(1), question(9)];
    window.localStorage.setItem(KEY, JSON.stringify(old));
    act(() => here.result.current.startNew());
    leave(here);
    await openWindow();
    await waitFor(() => expect(library.ids()['conv-100']).toContain('q9'));
  });

  it('offers no Undo for what another window deleted too', async () => {
    await seed();
    const { result } = await openWindow();
    act(() => result.current.remove('conv-100'));
    expect(result.current.lastDeleted?.id).toBe('conv-100');
    await library.fetch('/api/conversations/conv-100', { method: 'DELETE' });
    await lookAgain();
    await waitFor(() => expect(result.current.lastDeleted).toBeNull());
    act(() => result.current.undoRemove());
    expect(asked(result.current)).toEqual({});
  });

  it('deletes when the page is left with Undo still offered', async () => {
    await seed();
    const here = await openWindow();
    act(() => here.result.current.remove('conv-100'));
    leave(here);
    await waitFor(() => expect(library.rows.get('conv-100')!.isDeleted).toBe(true));
  });

  it('keeps what was asked on, while the library was stopped, in one deleted elsewhere', async () => {
    await seed();
    const first = await openWindow();
    await library.fetch('/api/conversations/conv-100', { method: 'DELETE' });
    library.isStopped = true;
    add(first, 'conv-100', question(2), answer(2));
    await waitFor(() => expect(first.result.current.notSaved).toBe('browser'));
    leave(first);
    library.isStopped = false;
    const again = await openWindow();
    const all = { 'conv-100': ['q1', 'a1', 'q2', 'a2'] };
    await waitFor(() => expect(library.ids()).toEqual(all));
    expect(asked(again.result.current)).toEqual(all);
  });

  it('keeps a question asked in an old copy while the library refuses that as deleted', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(1)));
    await library.fetch('/api/conversations/conv-100', { method: 'DELETE' });
    const real = library.fetch;
    let isAsked = false;
    vi.mocked(fetch).mockImplementation((async (url: string, init?: RequestInit) => {
      const reply = await real(url, init);
      if (init?.method === 'PUT' && !isAsked) {
        isAsked = true;
        add(here, 'conv-100', question(5));
      }
      return reply;
    }) as typeof fetch);
    const here = renderHook(() => useConversations());
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-100': ['q0', 'a0', 'q5'] }));
    expect(asked(here.result.current)).toEqual(library.ids());
  });

  it('still takes an old copy for one after taking over stopped', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(1)));
    library.isStopped = true;
    leave(await openWindow());
    library.isStopped = false;
    await library.fetch('/api/conversations/conv-100', { method: 'DELETE' });
    await openWindow();
    await waitFor(() => expect(inBrowser().messagesByConversation).toEqual({}));
    expect(library.ids()).toEqual({});
  });

  it('keeps an old copy that was asked on before the library could say it is deleted', async () => {
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(1)));
    await library.fetch('/api/conversations/conv-100', { method: 'DELETE' });
    library.isStopped = true;
    const here = await openWindow();
    add(here, 'conv-100', question(5));
    library.isStopped = false;
    await lookAgain();
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-100': ['q0', 'a0', 'q5'] }));
  });

  it('takes what a window of an earlier version writes for old copies', async () => {
    const here = await openWindow();
    await library.fetch('/api/conversations/conv-100', { method: 'DELETE' });
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(2))); // as it does with each change: all it has
    act(() => here.result.current.startNew());
    leave(here);
    const again = await openWindow();
    await waitFor(() => expect(library.ids()).toEqual({ 'conv-101': ['q1', 'a1'] }));
    await waitFor(() => expect(asked(again.result.current)).toEqual(library.ids()));
  });

  it('keeps in the browser what another window has not sent, whatever is done in this one', async () => {
    await seed('conv-100');
    await seed('conv-200');
    const one = await openWindow();
    const two = await openWindow();
    library.isStopped = true;
    add(one, 'conv-100', question(2), answer(2));
    act(() => one.result.current.remove('conv-200'));
    act(() => one.result.current.startNew());
    await waitFor(() => expect(one.result.current.notSaved).toBe('browser'));
    add(two, 'conv-100', question(3)); // the other window's stays also beside its own
    act(() => two.result.current.select('conv-200'));
    const held = inBrowser().messagesByConversation['conv-100'].map((message: Message) => message.id);
    expect(held).toEqual(['q1', 'a1', 'q3', 'q2', 'a2']);
    expect(inBrowser().deleted).toEqual([{ id: 'conv-200', seen: ['q1', 'a1'], key: expect.any(String) }]);
    one.unmount();
    two.unmount();
    library.isStopped = false;
    const again = await openWindow();
    const all = { 'conv-100': ['q1', 'a1', 'q3', 'q2', 'a2'] };
    await waitFor(() => expect(library.ids()).toEqual(all));
    await waitFor(() => expect(inBrowser().messagesByConversation).toEqual({}));
    expect(asked(again.result.current)).toEqual(all);
    expect(inBrowser().deleted).toEqual([]);
  });

  it('goes on after an ID that the library cannot have is deleted', async () => {
    const old = oldCopy(1);
    old.conversations[0].id = 'a/b';
    window.localStorage.setItem(KEY, JSON.stringify({ ...old, messagesByConversation: { 'a/b': [question(1)] } }));
    const here = await openWindow();
    act(() => here.result.current.remove('a/b'));
    act(() => here.result.current.startNew());
    const { id } = here.result.current.active;
    add(here, id, question(5));
    await waitFor(() => expect(library.ids()).toEqual({ [id]: ['q5'] }));
    await waitFor(() => expect(inBrowser().deleted).toEqual([]));
    expect(here.result.current.notSaved).toBeNull();
  });

  it('sends the others when the library fails at one, and tries that one again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.localStorage.setItem(KEY, JSON.stringify(oldCopy(3)));
    library.fails = 'conv-100';
    const { result } = await openWindow();
    await waitFor(() => expect(Object.keys(library.ids())).toEqual(['conv-101', 'conv-102']));
    await waitFor(() => expect(result.current.notSaved).toBe('browser'));
    library.fails = undefined;
    await act(async () => void (await vi.advanceTimersByTimeAsync(6000)));
    expect(Object.keys(library.ids())).toHaveLength(3);
    expect(result.current.notSaved).toBeNull();
  });

  it('sends a conversation that is listed twice once', async () => {
    const old = oldCopy(1);
    old.conversations.push({ ...old.conversations[0], title: 'Again' });
    window.localStorage.setItem(KEY, JSON.stringify(old));
    const { result } = await openWindow();
    await waitFor(() => expect(inBrowser().conversations).toEqual([]));
    await lookAgain();
    expect(library.sent).toHaveLength(1);
    expect(result.current.conversations).toHaveLength(1);
  });

  it('takes out a failed question that was sent without hearing so', async () => {
    await seed();
    const here = await openWindow();
    library.afterKeep = () => {
      library.isStopped = true;
      throw new TypeError('Failed to fetch');
    };
    add(here, 'conv-100', question(2), says('msg-error-2', 'assistant', { outcome: 'error' }));
    await waitFor(() => expect(here.result.current.notSaved).toBe('browser'));
    expect(library.ids()['conv-100']).toHaveLength(4);
    library.afterKeep = () => undefined;
    library.isStopped = false;
    act(() =>
      here.result.current.setMessagesByConversation((previous) => ({
        ...previous,
        'conv-100': [...previous['conv-100'].slice(0, 2), question(3)],
      })),
    );
    await waitFor(() => expect(library.ids()['conv-100']).toEqual(['q1', 'a1', 'q3']));
    expect(asked(here.result.current)).toEqual(library.ids());
  });

  it('keeps a title and choices changed here when it reads what others did', async () => {
    await seed();
    const { result } = await openWindow();
    library.fails = 'conv-100';
    act(() => result.current.select('conv-100'));
    act(() => result.current.pickAnswerLength('concise'));
    await library.fetch('/api/conversations/conv-300', { method: 'DELETE' });
    await lookAgain();
    expect(result.current.active.answerLength).toBe('concise');
  });

  it.each(['typed', 'chosen'])('does not open what was open here before over what is %s', async (how) => {
    await seed();
    window.localStorage.setItem(KEY, JSON.stringify({ ...oldCopy(0), activeConversationId: 'conv-100' }));
    const { result } = renderHook(() => useConversations());
    const { id } = result.current.active;
    act(() => (how === 'typed' ? result.current.stay() : result.current.pickChoice({ scope: 'notes' })));
    await waitFor(() => expect(result.current.reading).toBe('done'));
    expect(result.current.active.id).toBe(id);
  });

  it('keeps a name another window gave, also when this one asks before it has read it', async () => {
    await seed();
    const here = await openWindow();
    const there = await openWindow();
    act(() => there.result.current.rename('conv-100', 'Chapter 3'));
    await waitFor(() => expect(library.rows.get('conv-100')?.about.name).toBe('Chapter 3'));
    act(() => here.result.current.select('conv-100'));
    act(() => here.result.current.pickAnswerLength('detailed'));
    await waitFor(() => expect(library.rows.get('conv-100')?.about.answerLength).toBe('detailed'));
    const nameHere = () => here.result.current.conversations.find(({ id }) => id === 'conv-100')?.name;
    expect(library.rows.get('conv-100')?.about.name).toBe('Chapter 3');
    await lookAgain();
    await waitFor(() => expect(nameHere()).toBe('Chapter 3'));

    // Taken away again; what this window has to send meanwhile does not bring it back.
    act(() => there.result.current.rename('conv-100', ''));
    await waitFor(() => expect(library.rows.get('conv-100')?.about.name).toBeFalsy());
    act(() => here.result.current.pickAnswerLength('concise'));
    await lookAgain();
    await waitFor(() => expect(library.rows.get('conv-100')?.about.answerLength).toBe('concise'));
    await waitFor(() => expect(nameHere()).toBeUndefined());
  });

  it('puts together a name given there and a choice made here that was not sent', async () => {
    await seed();
    const { result } = await openWindow();
    library.fails = 'conv-100';
    act(() => result.current.select('conv-100'));
    act(() => result.current.pickAnswerLength('detailed'));
    const row = library.rows.get('conv-100')!;
    library.rows.set('conv-100', { ...row, about: { ...row.about, name: 'Chapter 3' } });
    await library.fetch('/api/conversations/conv-300', { method: 'DELETE' });
    await lookAgain();
    await waitFor(() => expect(result.current.active).toMatchObject({ name: 'Chapter 3', answerLength: 'detailed' }));
    act(() => result.current.rename('conv-100', 'Mine')); // the one given last counts
    await lookAgain();
    expect(result.current.active.name).toBe('Mine');
  });

  it.each([
    ['given', undefined, 'Mine'],
    ['taken away', 'Chapter 3', ''],
  ])('keeps a name %s while the library was stopped, over a reload', async (_, before, after) => {
    await seed();
    const row = library.rows.get('conv-100')!;
    library.rows.set('conv-100', { ...row, about: { ...row.about, name: before } });
    const first = await openWindow();
    library.isStopped = true;
    act(() => first.result.current.rename('conv-100', after));
    await waitFor(() => expect(first.result.current.notSaved).toBe('browser'));
    first.unmount();
    // Reloaded while it is still stopped, and again when it is back; the choices there are newer.
    renderHook(() => useConversations()).unmount();
    library.isStopped = false;
    library.rows.set('conv-100', { ...row, about: { ...row.about, name: before, scope: 'notes', answerLength: undefined } });
    const { result } = await openWindow();
    await waitFor(() => expect(library.rows.get('conv-100')?.about.name || '').toBe(after));
    expect(result.current.conversations.find(({ id }) => id === 'conv-100')?.name ?? '').toBe(after);
  });

  it('keeps a choice made while the library was stopped, over a reload', async () => {
    await seed();
    const first = await openWindow();
    act(() => first.result.current.select('conv-100'));
    library.isStopped = true;
    act(() => first.result.current.pickAnswerLength('detailed'));
    await waitFor(() => expect(first.result.current.notSaved).toBe('browser'));
    first.unmount();
    library.isStopped = false;
    await openWindow();
    await waitFor(() => expect(library.rows.get('conv-100')?.about.answerLength).toBe('detailed'));
  });

  it('asks no more once it is gone', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    library.isStopped = true;
    const { unmount } = renderHook(() => useConversations());
    unmount();
    await vi.advanceTimersByTimeAsync(100);
    const { length } = vi.mocked(fetch).mock.calls;
    await vi.advanceTimersByTimeAsync(20_000);
    expect(vi.mocked(fetch).mock.calls).toHaveLength(length);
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
    leave(first);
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
    deleted: [],
    hidden: [],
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
    expect(idsOf(merge(here, new Map(), before, 'c'))).toEqual(['q1']);
    // And when that window asked something new under the same ID.
    const other = merge(here, kept(question(7), answer(7)), before, 'c');
    expect(idsOf(other)).toEqual(['q7', 'a7', 'q1']);
    expect((changeOf(other, other.conversations[0], kept(question(7), answer(7))).messages as Message[])[0].id).toBe('q1');
    // Not on the way, it goes; the open one is a new, empty one then, with what is typed in it.
    const gone = merge(here, new Map(), before, null);
    expect(gone.conversations.map(({ id, title }) => [id, title])).toEqual([['c', 'New conversation']]);
    expect(gone.messagesByConversation).toEqual({});
    expect(merge({ ...here, activeConversationId: 'd' }, new Map(), before, null).conversations).toEqual([]);
  });
});
