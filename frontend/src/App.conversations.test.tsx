import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import App from './App';
import { useConversations } from './hooks/useConversations';

const FAST = 'fast:1b';
const DEFAULT = 'default:4b';
const stamp = new Date().toISOString();

const turn = (id: string) => [
  { id: `q-${id}`, role: 'user', content: `Question ${id}`, timestamp: stamp },
  { id: `a-${id}`, role: 'assistant', content: `Answer ${id}`, outcome: 'answered', timestamp: stamp },
];

function save(models: Record<string, string | undefined>) {
  const ids = Object.keys(models);
  window.localStorage.setItem(
    'rca-conversations',
    JSON.stringify({
      conversations: ids.map((id) => ({ id, title: `Question ${id}`, timestamp: stamp, messageCount: 2, pickedModel: models[id] })),
      messagesByConversation: Object.fromEntries(ids.map((id) => [id, turn(id)])),
      activeConversationId: ids[0],
    }),
  );
}

type Call = { url: string; body: Record<string, unknown> };

/** The app over a fake server; `answer` settles the question that is waiting. */
function openApp(path = '/', { slowSelect = false, modelsDown = false } = {}) {
  const calls: Call[] = [];
  let answer: (response: Response) => void = () => undefined;
  let finishSelect: (response: Response) => void = () => undefined;
  const option = (name: string) => ({ name, recommended: true, score: 1, reasons: [] });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        const body = JSON.parse(String(init.body));
        calls.push({ url, body });
        if (url === '/api/chat/stream') {
          return new Promise<Response>((resolve) => {
            answer = resolve;
          });
        }
        if (slowSelect) {
          return new Promise<Response>((resolve) => {
            finishSelect = resolve;
          });
        }
        return new Response(JSON.stringify({ model: body.model }));
      }
      if (modelsDown && url === '/api/models') {
        return new Response('down', { status: 503 });
      }
      const bodies: Record<string, unknown> = {
        '/api/agent/models': { models: [DEFAULT, FAST], current: DEFAULT, current_capable: true },
        '/api/sources': [],
        '/api/status': { papers: 0, chunks: 0, backend: 'ollama', model: DEFAULT, ollama_connected: true },
        '/api/models': { models: [], current: DEFAULT, recommended: [option(DEFAULT), option(FAST)], other: [] },
      };
      return new Response(JSON.stringify(bodies[url] ?? {}));
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const final = { answer: 'Done.', citations: [], outcome: 'answered', grounded: true, model: DEFAULT, trace: null };
  return {
    calls,
    finishSelect: (response = new Response(JSON.stringify({ model: FAST }))) => act(async () => finishSelect(response)),
    answer: () =>
      act(async () => answer(new Response(`event: final\ndata: ${JSON.stringify(final)}\n\n`))),
  };
}

const recent = () => screen.getByRole('region', { name: 'Recent questions' });
const row = (id: string) => within(recent()).getByRole('button', { name: `Question ${id}` });
const ask = async (user: ReturnType<typeof userEvent.setup>, question: string) =>
  user.type(await screen.findByRole('textbox', { name: 'Ask a question' }), `${question}{Enter}`);
const saved = () => JSON.parse(window.localStorage.getItem('rca-conversations') ?? '{}');

describe('Conversations in the sidebar (step 58)', () => {
  const original = Element.prototype.scrollIntoView;
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    Element.prototype.scrollIntoView = original;
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it('opens a question from another page', async () => {
    save({ a: undefined, b: undefined });
    openApp('/library');
    expect(row('a')).not.toHaveAttribute('aria-current'); // it is open, but not on screen
    await userEvent.setup().click(row('b'));
    expect(screen.getByRole('link', { name: 'Ask' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByText('Answer b')).toBeVisible();
    expect(row('b')).toHaveAttribute('aria-current', 'true');
  });

  it('asks each conversation with its own model and leaves the server on its default', async () => {
    save({ a: FAST, b: undefined });
    const user = userEvent.setup();
    const { calls, answer } = openApp();
    await screen.findByRole('button', { name: `Choose model, now ${FAST}` });
    await user.click(row('b'));
    await screen.findByRole('button', { name: `Choose model, now ${DEFAULT}` });
    await user.click(row('a'));
    await ask(user, 'And now?');
    expect(calls.map(({ url, body }) => [url, body.model])).toEqual([['/api/chat/stream', FAST]]);
    await answer();
  });

  it('goes on with the model of Settings after an answer, unless one was picked', async () => {
    save({ a: undefined });
    // Earlier versions kept the model that answered as if it had been picked.
    const kept = window.localStorage.getItem('rca-conversations')!;
    window.localStorage.setItem('rca-conversations', kept.replace('"messageCount":2', `"messageCount":2,"model":"${FAST}"`));
    const user = userEvent.setup();
    const { calls, answer } = openApp();
    await ask(user, 'And now?');
    await answer();
    await ask(user, 'And then?');
    await answer();
    expect(calls.map(({ url, body }) => [url, body.model])).toEqual([
      ['/api/chat/stream', null], // the server's own
      ['/api/chat/stream', null], // the server's own
    ]);
  });

  it('changes the model of this conversation and says so in it', async () => {
    save({ a: undefined, b: undefined });
    const user = userEvent.setup();
    const { calls, answer } = openApp();
    await user.click(await screen.findByRole('button', { name: `Choose model, now ${DEFAULT}` }));
    await user.click(await screen.findByRole('button', { name: FAST }));
    expect(await screen.findByText(`Switched to ${FAST}`)).toBeVisible();
    expect(screen.getByRole('button', { name: `Choose model, now ${FAST}` })).toHaveFocus();
    await ask(user, 'And now?');
    // Only the question goes out: the server's default stays what it was.
    expect(calls.map(({ url, body }) => [url, body.model])).toEqual([['/api/chat/stream', FAST]]);
    await answer();
    await user.click(row('b'));
    expect(screen.getByRole('button', { name: `Choose model, now ${DEFAULT}` })).toBeVisible();
  });

  it('closes the model list with Escape and gives the focus back', async () => {
    const user = userEvent.setup();
    openApp();
    const button = await screen.findByRole('button', { name: `Choose model, now ${DEFAULT}` });
    await user.click(button);
    await user.click(screen.getByRole('button', { name: `Choose model, now ${DEFAULT}` }));
    await user.click(button);
    (await screen.findByRole('button', { name: FAST })).focus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('button', { name: FAST })).not.toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it('gives back a deleted conversation', async () => {
    save({ a: undefined, b: undefined });
    const user = userEvent.setup();
    openApp();
    await user.click(screen.getByRole('button', { name: 'Delete “Question a”' }));
    expect(screen.queryByText('Answer a')).not.toBeInTheDocument();
    expect(Object.keys(saved().messagesByConversation)).toEqual(['b']);

    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(screen.getByText('Answer a')).toBeVisible();
    expect(saved().messagesByConversation.a).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument();
  });

  it('gives back every conversation deleted in a row, without leaving the open one', async () => {
    save({ a: undefined, b: undefined, c: undefined });
    const user = userEvent.setup();
    openApp();
    for (const id of ['b', 'c']) {
      await user.click(screen.getByRole('button', { name: `Delete “Question ${id}”` }));
    }
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(row('c')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus(); // for the other one
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(row('b')).toHaveFocus();
    expect(screen.getByText('Answer a')).toBeVisible();
    expect(Object.keys(saved().messagesByConversation).sort()).toEqual(['a', 'b', 'c']);
  });

  it('deletes one conversation on a double-click, not the one that moves up', async () => {
    save({ a: undefined, b: undefined });
    openApp();
    fireEvent.click(screen.getByRole('button', { name: 'Delete “Question a”' }), { detail: 1 });
    fireEvent.click(screen.getByRole('button', { name: 'Delete “Question b”' }), { detail: 2 });
    expect(row('b')).toBeInTheDocument();
  });

  it('keeps every readable message when one saved message or title is damaged', async () => {
    save({ a: undefined, b: undefined });
    const state = saved();
    state.messagesByConversation.b = [null, 7, { id: 'x', role: 'user' }, ...turn('b')];
    state.conversations[1].title = { not: 'text' };
    window.localStorage.setItem('rca-conversations', JSON.stringify(state));
    openApp();
    expect(await screen.findByText('Answer a')).toBeVisible();
    expect(saved().messagesByConversation.a).toHaveLength(2);
    expect(saved().messagesByConversation.b).toHaveLength(2);
  });

  it('keeps the task model on the Tasks page when it is chosen just before leaving', async () => {
    save({ a: undefined });
    const user = userEvent.setup();
    const { calls, finishSelect } = openApp('/agent', { slowSelect: true });
    await user.click(await screen.findByRole('button', { name: /^Choose model/ }));
    await user.click(await screen.findByRole('button', { name: FAST }));
    await waitFor(() => expect(calls.map(({ url }) => url)).toEqual(['/api/agent/models/select']));
    await user.click(screen.getByRole('link', { name: 'Ask' }));
    await finishSelect();
    expect(screen.getByRole('button', { name: `Choose model, now ${DEFAULT}` })).toBeVisible();
    expect(screen.queryByText(`Switched to ${FAST}`)).not.toBeInTheDocument();
  });

  it('does not open the list for answers when a task is refused after leaving', async () => {
    const user = userEvent.setup();
    const { finishSelect } = openApp('/agent', { slowSelect: true });
    await user.type(screen.getByRole('textbox', { name: 'Describe a task' }), 'Compare them{Enter}');
    await user.click(screen.getByRole('link', { name: 'Ask' }));
    await finishSelect(new Response(JSON.stringify({ detail: 'cannot call tools' }), { status: 409 }));
    expect(screen.queryByRole('heading', { name: 'Recommended for RCA' })).not.toBeInTheDocument();
  });

  it('says that the models could not be loaded, not that there are none', async () => {
    const user = userEvent.setup();
    openApp('/', { modelsDown: true });
    await user.click(await screen.findByRole('button', { name: 'Choose model, now unknown' }));
    expect(await screen.findByText('The list of models could not be loaded.')).toBeVisible();
  });

  it('does not open a removed source again with the conversation it was open in', () => {
    save({ a: undefined, b: undefined });
    const { result } = renderHook(() => useConversations());
    act(() => result.current.openSource('src:pdf/gone'));
    act(() => result.current.remove('a'));
    act(() => result.current.forgetSource('src:pdf/gone'));
    act(() => result.current.undoRemove());
    expect(result.current.active.id).toBe('a');
    expect(result.current.openSourceId).toBeNull();
  });

  it('drops the offer to undo once something else is opened', async () => {
    save({ a: undefined, b: undefined });
    const user = userEvent.setup();
    openApp();
    await user.click(screen.getByRole('button', { name: 'Delete “Question a”' }));
    await user.click(row('b'));
    expect(screen.queryByRole('button', { name: 'Undo' })).not.toBeInTheDocument();
  });

  it('does not delete the conversation that waits for an answer', async () => {
    save({ a: undefined });
    const user = userEvent.setup();
    const { answer } = openApp();
    await ask(user, 'Slow one');
    const button = screen.getByRole('button', { name: 'Delete “Question a”' });
    expect(button).toBeDisabled();
    await answer();
    expect(button).toBeEnabled();
  });

  it('reuses an empty conversation for a new question', async () => {
    save({ a: undefined });
    const user = userEvent.setup();
    openApp('/library');
    const button = screen.getByRole('button', { name: 'New question' });
    await user.click(button);
    await user.click(button);
    await user.click(row('a'));
    await user.click(button);
    expect(saved().conversations).toHaveLength(2);
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toHaveFocus();
  });

  it.each([
    ['no JSON', '{oops'],
    ['a list', '[]'],
    ['conversations that are not objects', '{"conversations":[null,7,{"title":"x"}],"messagesByConversation":{}}'],
    ['messages that are not a list', '{"conversations":[{"id":"x","title":"x"}],"messagesByConversation":{"x":5}}'],
  ])('starts when the browser saved %s', async (_, raw) => {
    window.localStorage.setItem('rca-conversations', raw);
    openApp();
    expect(await screen.findByRole('textbox', { name: 'Ask a question' })).toBeEnabled();
    expect(saved().conversations).toHaveLength(1);
  });

  it('keeps the chosen papers when an older version also left a scope: the server refuses both together', () => {
    save({ a: undefined });
    const state = saved();
    const both = { sourceIds: ['src:pdf/a'], scope: 'papers' };
    Object.assign(state.conversations[0], both);
    Object.assign(state.messagesByConversation.a[0], both);
    window.localStorage.setItem('rca-conversations', JSON.stringify(state));
    const { result } = renderHook(() => useConversations());
    for (const kept of [result.current.active, result.current.messagesByConversation.a[0]]) {
      expect(kept).toMatchObject({ sourceIds: ['src:pdf/a'], scope: undefined });
    }
  });
});
