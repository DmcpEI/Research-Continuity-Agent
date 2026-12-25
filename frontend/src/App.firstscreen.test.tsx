import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import manifest from '../../demo/papers.json';
import App from './App';
import { DEMO_PAPERS } from './components/library/demoPapers';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const DEMO = 'Try it with five demo papers';

/** The app on an empty library; `answer` replies to each request for a paper. */
function start(answer: (identifier: string) => Response | Promise<Response>) {
  const held: object[] = [];
  const asked: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url === '/api/sources/fetch') {
        const { identifier } = JSON.parse(String(init?.body));
        asked.push(identifier);
        const reply = await answer(identifier);
        if (reply.ok) {
          held.push({ id: `src:pdf/${identifier}`, title: `Paper ${identifier}`, kind: 'paper', chunk_count: 3 });
        }
        return reply;
      }
      return json(url === '/api/sources' ? held : {});
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { asked, user: userEvent.setup() };
}
const added = (identifier: string) =>
  json({ source_id: `src:pdf/${identifier}`, ingest_status: 'created', title: 'x', origin: { kind: 'arxiv', identifier } });

describe('The first screen (step 63e)', () => {
  const original = Element.prototype.scrollIntoView;
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    Element.prototype.scrollIntoView = original;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it('names the papers of the public demo', () => {
    expect(DEMO_PAPERS.map(({ arxiv }) => arxiv)).toEqual(manifest.papers.map(({ arxiv }) => arxiv));
    for (const [index, { name }] of DEMO_PAPERS.entries()) {
      expect(manifest.papers[index].title.startsWith(name)).toBe(true);
    }
  });

  it('opens the file chooser and the Library with one press', async () => {
    const { asked, user } = start(added);
    const choose = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => undefined);
    await user.click(await screen.findByRole('button', { name: 'Add papers' }));
    expect(choose.mock.contexts[0]).toBe(screen.getByLabelText('Files to add'));
    expect(screen.getByRole('heading', { name: 'Library' })).toBeVisible();
    expect(asked).toEqual([]);
    await waitFor(() => expect(document.querySelector('.library-status')).toHaveFocus());
  });

  it('downloads nothing until asked, then the demo papers one by one', async () => {
    let inFlight = 0;
    let most = 0;
    const { asked, user } = start(async (identifier) => {
      most = Math.max(most, (inFlight += 1));
      await new Promise((resolve) => setTimeout(resolve, 5));
      inFlight -= 1;
      return added(identifier);
    });
    const demo = await screen.findByRole('button', { name: DEMO });
    expect(asked).toEqual([]);
    await user.click(demo);
    expect(await screen.findByText('Added 5 of 5 papers.')).toBeVisible();
    expect(asked).toEqual(DEMO_PAPERS.map(({ arxiv }) => arxiv));
    expect(most).toBe(1);
    await waitFor(() => expect(screen.getAllByRole('button', { name: /^Remove/ })).toHaveLength(5));
  });

  it('lists each paper as soon as it is added', async () => {
    const { user } = start((id) => (id === DEMO_PAPERS[0].arxiv ? added(id) : new Promise(() => undefined)));
    await user.click(await screen.findByRole('button', { name: DEMO }));
    expect(await screen.findByText(/Adding 2 of 5/)).toBeVisible();
    expect(await screen.findByRole('button', { name: /^Remove/ })).toBeVisible();
  });

  it('goes on after a paper that fails, and says which', async () => {
    const { user } = start((id) => (id === DEMO_PAPERS[1].arxiv ? json({ detail: 'arXiv did not answer.' }, 502) : added(id)));
    await user.click(await screen.findByRole('button', { name: DEMO }));
    expect(await screen.findByText('Added 4 of 5 papers.')).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent(`${DEMO_PAPERS[1].name}: arXiv did not answer.`);
  });

  it('asks once when downloads are turned off', async () => {
    const { asked, user } = start(() => json({ detail: 'Downloads are turned off in Settings.' }, 403));
    await user.click(await screen.findByRole('button', { name: DEMO }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Downloads are turned off in Settings.');
    expect(asked).toHaveLength(1);
  });

  it('stops after the paper on its way, and does not start a second time meanwhile', async () => {
    let finish: (reply: Response) => void = () => undefined;
    const { asked, user } = start(() => new Promise((resolve) => (finish = resolve)));
    await user.click(await screen.findByRole('button', { name: DEMO }));
    expect(await screen.findByText(/Adding 1 of 5: JSONSchemaBench/)).toBeVisible();
    await waitFor(() => expect(document.querySelector('.library-status')).toHaveFocus());
    await user.click(screen.getByRole('link', { name: 'Ask' }));
    await user.click(await screen.findByRole('button', { name: DEMO }));
    expect(asked).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Stop' }));
    finish(added(DEMO_PAPERS[0].arxiv));
    expect(await screen.findByText('Stopped after adding 1 of 5 papers.')).toBeVisible();
    expect(asked).toHaveLength(1);
  });
});
