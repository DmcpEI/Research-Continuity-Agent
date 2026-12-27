import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiOffer } from './api/client';
import App from './App';
import { FakeLibrary } from './test/fakeLibrary';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const QUESTION = 'How long does the glue hold?';
const GLUE = { id: 'src:pdf/glue', title: 'Glue' };
const source = ({ id, title }: { id: string; title: string }) => ({ id, title, kind: 'paper', chunk_count: 3, latest_revision_created_at: 'r1' });
const entry = (id: string, title: string) => ({
  id, kind: 'question', at: '2026-12-27T10:00:00+00:00', sources: [], titles: [], tags: [], title, text: '', status: 'open', updated_at: 'v1', rests_on: [], used_in: [],
});
const ENTRIES = [entry('entry:q1', QUESTION), entry('entry:q2', 'Why rubber?')];

type Kept = { id: string; title: string; conversation_id: string; message_id: string };

/** The app over a server that offers `offers`, and is looking for the first `looks` times it is asked. */
function openApp({ offers = [] as ApiOffer[], looks = 0, path = '/notebook', failing = '' } = {}) {
  const conversations = new FakeLibrary();
  const server = { offers, looks, failing, isWaiting: false, kept: [] as Kept[], sources: [source({ id: 'src:pdf/bags', title: 'Bags' })] };
  const calls: { method: string; url: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      if (url.startsWith('/api/conversations')) {
        return conversations.fetch(url, init);
      }
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      calls.push({ method, url, body });
      if (server.failing && `${method} ${url}` === server.failing) {
        return json({ detail: 'No room.' }, 500);
      }
      if (url === '/api/notebook/offers') {
        if (method === 'PATCH') {
          server.offers = server.offers.filter(({ id }) => id !== body.entry);
          return json({ id: body.entry });
        }
        server.looks -= 1;
        return json(server.looks >= 0 ? { offers: [], is_looking: true } : { offers: server.offers, is_looking: false, is_waiting: server.isWaiting });
      }
      if (url.startsWith('/api/notebook?')) {
        const isOffered = url.includes('status=offered');
        const items = ENTRIES.filter(({ id }) => !isOffered || server.offers.some((offer) => offer.id === id));
        return json({ items, total: items.length, kept: ENTRIES.length, papers: [], tags: [] });
      }
      if (url === '/api/notebook/entries') {
        const { conversation_id, message_id } = body.asked_in as Kept;
        server.kept.push({ id: 'entry:new', title: String(body.title), conversation_id, message_id });
        return json({ id: 'entry:new' });
      }
      if (url === '/api/notebook/answers') {
        return json({ answers: [], questions: server.kept });
      }
      if (url === '/api/sources') {
        return json(server.sources);
      }
      return json({});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const sent = () => calls.filter(({ method }) => method !== 'GET').map(({ method, url, body }) => [`${method} ${url}`, body]);
  return { calls, client, sent, server, user: userEvent.setup() };
}
const book = () => within(screen.getByRole('region', { name: 'Notebook' }));
const OFFER = { id: 'entry:q1', question: QUESTION, sources: [GLUE] };

function saveChat(answer: Record<string, unknown>, question: Record<string, unknown> = {}) {
  const at = '2026-12-27T10:00:00.000Z';
  window.localStorage.setItem(
    'rca-conversations',
    JSON.stringify({
      conversations: [{ id: 'c1', title: 'Glue', timestamp: at }],
      messagesByConversation: {
        c1: [
          { id: 'm1', role: 'user', content: 'And how long?', timestamp: at, ...question },
          { id: 'm2', role: 'assistant', content: 'It is not in the passages.', timestamp: at, outcome: 'not_found', citations: [], ...answer },
        ],
      },
      activeConversationId: 'c1',
    }),
  );
}

describe('Open questions that something new may answer (step 72b)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    window.localStorage.clear();
  });

  it('says so beside Notebook and over its list, and shows them alone', async () => {
    const { calls, user } = openApp({ offers: [OFFER] });
    expect(await screen.findByRole('img', { name: '1 open question may be answered now' })).toBeInTheDocument();
    expect(book().getByText(/Something you added may answer an open question of yours/)).toBeInTheDocument();
    await user.click(book().getByRole('button', { name: 'Show it' }));
    await waitFor(() => expect(book().queryByText('Why rubber?')).not.toBeInTheDocument());
    expect(calls.map(({ url }) => url)).toContain('/api/notebook?kind=question&status=offered&limit=50');
    expect(book().getByText('1 of 2 entries')).toBeInTheDocument();
    expect(book().getByRole('button', { name: 'Glue' })).toBeInTheDocument();
  });

  it('says nothing when there is nothing, or when the server does not know', async () => {
    openApp({ failing: 'GET /api/notebook/offers' });
    expect(await book().findByText('Why rubber?')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /may be answered/ })).not.toBeInTheDocument();
    expect(book().queryByText(/may answer/)).not.toBeInTheDocument();
  });

  it('puts the question in the box again, sent by nobody but the user', async () => {
    const { calls, user } = openApp({ offers: [OFFER] });
    await user.click(await book().findByRole('button', { name: 'Ask again' }));
    const box = screen.getByRole('textbox', { name: 'Ask a question' });
    expect(box).toHaveValue(QUESTION);
    expect(box).toHaveFocus();
    expect(calls.some(({ url }) => url.startsWith('/api/chat'))).toBe(false);
    await user.clear(box);
    await user.click(screen.getByRole('link', { name: /Notebook/ }));
    await user.click(await screen.findByRole('link', { name: 'Ask' }));
    await user.click(screen.getAllByRole('button', { name: /^New question/ })[0]);
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toHaveValue(''); // it is not put back
  });

  it('keeps what was typed in the box already', async () => {
    const { user } = openApp({ offers: [OFFER], path: '/' });
    await user.type(await screen.findByRole('textbox', { name: 'Ask a question' }), 'My long question');
    await user.click(screen.getByRole('link', { name: /Notebook/ }));
    await user.click(await book().findByRole('button', { name: 'Ask again' }));
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toHaveValue(`My long question\n${QUESTION}`);
  });

  it('puts another question in place of one that was not sent', async () => {
    const { user } = openApp({ offers: [OFFER, { ...OFFER, id: 'entry:q2', question: 'Why rubber?' }] });
    await user.click((await book().findAllByRole('button', { name: 'Ask again' }))[0]);
    await user.click(screen.getByRole('link', { name: /Notebook/ }));
    await user.click(book().getAllByRole('button', { name: 'Ask again' })[1]);
    expect(screen.getByRole('textbox', { name: 'Ask a question' })).toHaveValue('Why rubber?');
  });

  it('shows one more in the list when it is found while the list is limited to these', async () => {
    const { client, server, user } = openApp({ offers: [OFFER] });
    await user.click(await book().findByRole('button', { name: 'Show it' }));
    await waitFor(() => expect(book().queryByText('Why rubber?')).not.toBeInTheDocument());
    server.offers = [OFFER, { ...OFFER, id: 'entry:q2', question: 'Why rubber?' }];
    await act(() => client.invalidateQueries({ queryKey: ['offers'] }));
    expect(await book().findByText('Why rubber?')).toBeInTheDocument();
  });

  it('offers it no more after "Not now", and says when that failed', async () => {
    const { sent, server, user } = openApp({ offers: [OFFER], failing: 'PATCH /api/notebook/offers' });
    await user.click(await book().findByRole('button', { name: 'Not now' }));
    expect(await book().findByText('Not changed: No room.')).toBeInTheDocument();
    server.failing = '';
    await user.click(book().getByRole('button', { name: 'Not now' }));
    await waitFor(() => expect(book().queryByRole('button', { name: 'Not now' })).not.toBeInTheDocument());
    expect(sent().pop()).toEqual(['PATCH /api/notebook/offers', { entry: 'entry:q1', sources: [GLUE.id] }]);
    expect(screen.queryByRole('img', { name: /may be answered/ })).not.toBeInTheDocument();
  });

  it('names the three best, and how many more', async () => {
    const sources = [1, 2, 3, 4, 5].map((n) => ({ id: `src:pdf/p${n}`, title: `Paper ${n}` }));
    openApp({ offers: [{ ...OFFER, sources }] });
    expect(await book().findByRole('button', { name: 'Paper 3' })).toBeInTheDocument();
    expect(book().queryByRole('button', { name: 'Paper 4' })).not.toBeInTheDocument();
    expect(book().getByText('and 2 more')).toBeInTheDocument();
  });

  it('asks again while RCA is looking, and when the library changes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const { calls, client, server } = openApp({ offers: [OFFER], looks: 1 });
    expect(await book().findByText('Why rubber?')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /may be answered/ })).not.toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(2100));
    expect(await screen.findByRole('img', { name: '1 open question may be answered now' })).toBeInTheDocument();
    server.offers = [OFFER, { ...OFFER, id: 'entry:q2' }];
    server.sources = [...server.sources, source(GLUE)];
    await act(() => client.invalidateQueries({ queryKey: ['sources'] }));
    expect(await screen.findByRole('img', { name: '2 open questions may be answered now' })).toBeInTheDocument();
    const asked = () => calls.filter(({ url }) => url === '/api/notebook/offers').length;
    const before = asked();
    await act(() => vi.advanceTimersByTimeAsync(120_000));
    expect(asked()).toBe(before); // there is nothing to wait for
    server.isWaiting = true; // Ollama has stopped: now and then
    await act(() => client.invalidateQueries({ queryKey: ['offers'] }));
    const then = asked();
    await act(() => vi.advanceTimersByTimeAsync(61_000));
    expect(asked() - then).toBeGreaterThanOrEqual(2);
    expect(asked() - then).toBeLessThan(6);
  });
});

describe('Keep as open question (step 72b)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it('keeps the question as RCA read it, with the words it was about, and says so', async () => {
    const about = { sourceId: 'src:pdf/bags', text: 'the glue', page: 2, around: 'where the glue is' };
    saveChat({ trace: { read_as: QUESTION } }, { about });
    const { sent, server, user } = openApp({ path: '/', failing: 'POST /api/notebook/entries' });
    await user.click(await screen.findByRole('button', { name: 'Keep as open question' }));
    expect(await screen.findByText('Not kept: No room.')).toBeInTheDocument();
    server.failing = '';
    await user.click(screen.getByRole('button', { name: 'Keep as open question' }));
    expect(await screen.findByText(/Kept as an open question/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Keep as open question' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Open' })).toHaveFocus();
    expect(sent().pop()).toEqual([
      'POST /api/notebook/entries',
      {
        kind: 'question',
        title: `${QUESTION} (about “the glue”)`,
        text: '',
        asked_in: { conversation_id: 'c1', message_id: 'm2', asked_at: '2026-12-27T10:00:00.000Z' },
      },
    ]);
  });

  it('keeps all of a question too long for one line', async () => {
    const long = 'x'.repeat(600);
    saveChat({}, { content: long });
    const { sent, user } = openApp({ path: '/' });
    await user.click(await screen.findByRole('button', { name: 'Keep as open question' }));
    await screen.findByText(/Kept as an open question/);
    expect(sent().pop()?.[1]).toMatchObject({ title: long.slice(0, 500), text: long });
  });

  it('is not kept a second time when it is asked again and not answered again', async () => {
    saveChat({}, { content: `  ${QUESTION}` });
    const { client, server } = openApp({ path: '/' });
    expect(await screen.findByRole('button', { name: 'Keep as open question' })).toBeInTheDocument();
    server.kept = [{ id: 'entry:q1', title: QUESTION, conversation_id: 'c0', message_id: 'm9' }];
    await act(() => client.invalidateQueries({ queryKey: ['saved-answers'] }));
    expect(await screen.findByText(/Kept as an open question/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Keep as open question' })).not.toBeInTheDocument();
  });

  it('is not there under an answer', async () => {
    saveChat({ outcome: 'answered', content: 'Nine hours.' });
    openApp({ path: '/' });
    expect(await screen.findByText('Nine hours.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Keep as open question' })).not.toBeInTheDocument();
  });
});
