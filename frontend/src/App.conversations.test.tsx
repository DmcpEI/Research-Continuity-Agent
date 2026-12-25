import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import App from './App';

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
      conversations: ids.map((id) => ({ id, title: `Question ${id}`, timestamp: stamp, messageCount: 2, model: models[id] })),
      messagesByConversation: Object.fromEntries(ids.map((id) => [id, turn(id)])),
      activeConversationId: ids[0],
    }),
  );
}

type Call = { url: string; body: Record<string, unknown> };

/** The app over a fake server; `answer` settles the question that is waiting. */
function openApp(path = '/') {
  const calls: Call[] = [];
  let answer: (response: Response) => void = () => undefined;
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
        return new Response(JSON.stringify({ model: body.model }));
      }
      const bodies: Record<string, unknown> = {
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

  it('changes the model of this conversation and says so in it', async () => {
    save({ a: undefined, b: undefined });
    const user = userEvent.setup();
    const { calls, answer } = openApp();
    await user.click(await screen.findByRole('button', { name: `Choose model, now ${DEFAULT}` }));
    await user.click(await screen.findByRole('button', { name: FAST }));
    expect(await screen.findByText(`Switched to ${FAST}`)).toBeVisible();
    expect(screen.getByRole('button', { name: `Choose model, now ${FAST}` })).toHaveFocus();
    await ask(user, 'And now?');
    expect(calls.map(({ body }) => body.model)).toEqual([FAST, FAST]);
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
});
