import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import type { ApiHome, ApiPlace } from './api/client';
import App from './App';
import { dayOf, daysBefore } from './components/home/days';
import { keepSpot, lastRead } from './components/viewer/readingPlace';
import * as files from './download';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const ago = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();
const PAPER = { id: 'src:pdf/Bags', title: 'Bags', kind: 'paper', chunk_count: 3, latest_path: null, content_sha256: null, latest_revision_created_at: null, reading_status: 'to_read' };
const NOTE = { ...PAPER, id: 'src:note/week', title: 'Week 1', kind: 'note', can_be_edited: true, reading_status: '' };
const RUN = { ...PAPER, id: 'src:experiment/otter', title: 'Otter', kind: 'experiment', reading_status: '' };
const whole = ({ id, kind, title }: { id: string; kind: string; title: string }) => ({ id: `source:${id}`, kind, text: '', sources: [id], titles: [title] }) as ApiPlace;
const own = (id: string, kind: string, text: string) => ({ id, kind, text, sources: [], titles: [], status: 'open', label: 'open' }) as ApiPlace;
const SIZE = own('entry:size', 'question', 'Which size?');
const CAMERA = own('entry:camera', 'question', 'Which camera?');
const THESIS = { ...own('outline:o1', 'outline', 'Thesis') };
const HOME: ApiHome = {
  recent: [
    { at: ago(0), item: THESIS },
    { at: ago(1), item: whole(RUN) },
  ],
  open: [
    { at: ago(3), item: SIZE },
    { at: ago(4), item: CAMERA },
  ],
  events: [
    { at: ago(0), item: whole(NOTE), what: 'changed' },
    { at: ago(0), item: whole(RUN), what: 'added' },
    { at: ago(1), item: own('answer:a1', 'answer', 'Does it slip?'), what: 'saved' },
  ],
};

function Address() {
  const { pathname, search } = useLocation();
  return <output aria-label="Address">{decodeURIComponent(pathname + search)}</output>;
}

function openApp(path: string, home: () => Response = () => json(HOME), sources: unknown[] = [PAPER, NOTE, RUN], more: Record<string, unknown> = {}, special: (url: string) => Response | undefined = () => undefined) {
  const asked: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      asked.push(url);
      const own = special(url);
      if (own) {
        return own;
      }
      if (url.startsWith('/api/home')) {
        return home();
      }
      const found = Object.entries({ '/api/sources': sources, '/api/source-text/': { text: 'accuracy: 0.84' }, '/api/runs': { runs: [], fields: [] }, '/api/notebook/offers': { offers: [{ id: 'entry:camera', question: 'Which camera?', sources: [] }] }, '/api/outlines/': { id: 'o1', title: 'Thesis', sections: [{ id: 'o1', title: 'Thesis', text: '', depth: 0, parent: null, items: [] }] }, '/api/outlines': { outlines: [] }, '/api/notebook?': { items: [], total: 0, kept: 0, tags: [], sources: [] }, ...more }).find(([start]) => url.startsWith(start));
      return json(found ? found[1] : {});
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
        <Address />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { asked, user: userEvent.setup(), address: () => screen.getByRole('status', { name: 'Address' }).textContent };
}
const part = async (name: string) => within(await screen.findByRole('region', { name }));

describe('Home (step 73)', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it('opens each thing in its own place with one press', async () => {
    const { user, address } = openApp('/home');
    const press = async (region: string, name: RegExp | string, to: string) => {
      await user.click((await part(region)).getByRole('button', { name }));
      await waitFor(() => expect(address()).toBe(to));
      expect(document.getElementById('main')).toContainElement(document.activeElement as HTMLElement);
      expect(document.activeElement?.closest('[hidden]')).toBeNull(); // not on what was left
      await user.click(screen.getByRole('link', { name: 'Home' }));
    };
    await press('Go on', /Thesis/, '/notebook?outline=o1');
    await press('Open', /Which size\?/, '/notebook?item=entry:size');
    await press('Open', /^Bags/, '/library?paper=src:pdf/Bags');
    await press('What happened', 'Week 1', '/library?paper=src:note/week');
    await press('What happened', 'Does it slip?', '/notebook?item=answer:a1');
    // An experiment has no page: it opens beside the list, also when a paper was open there.
    await user.click((await part('What happened')).getByRole('button', { name: 'Otter' }));
    expect(address()).toBe('/library');
    expect(screen.getByRole('button', { name: /^Experiments/ })).toHaveAttribute('aria-pressed', 'true');
    expect(await screen.findByRole('button', { name: 'Close source' })).toBeVisible();
  });

  it('puts first what may be answered now, and says where reading stopped', async () => {
    keepSpot('src:pdf/Bags', { page: 3, down: 0, across: 0, isTop: false });
    openApp('/home', undefined, [PAPER, { ...PAPER, id: 'src:pdf/Boxes', title: 'Boxes', reading_status: 'read' }]);
    const open = await part('Questions');
    expect(open.getAllByRole('button').map(({ textContent }) => textContent)).toEqual([
      expect.stringMatching(/^Which camera\?May be answered now · since /),
      expect.stringMatching(/^Which size\?Open · since /),
    ]);
    expect((await part('Go on')).getAllByRole('button')[0]).toHaveTextContent(/^BagsPaper, page 4 · Today$/);
    // What is read is not open.
    expect((await part('Open')).getByRole('region', { name: 'Papers: To read' })).toBeVisible();
    expect((await part('Open')).queryByRole('button', { name: /^Boxes/ })).not.toBeInTheDocument();
  });

  it('opens a paper, a note and an experiment that the list does not have yet', async () => {
    const recent = [PAPER, { ...NOTE, id: `src:note/note-${'a'.repeat(32)}` }, RUN].map((one) => ({ at: ago(0), item: whole(one) }));
    const { user, address, asked } = openApp('/home', () => json({ ...HOME, recent, events: [] }), []);
    for (const [name, to] of [[/^Bags/, '/library?paper=src:pdf/Bags'], [/^Week 1/, `/library?paper=${recent[1].item.sources[0]}`], [/^Otter/, '/library']] as const) {
      const before = asked.filter((url) => url === '/api/sources').length;
      await user.click((await part('Go on')).getByRole('button', { name }));
      expect(address()).toBe(to);
      await waitFor(() => expect(asked.filter((url) => url === '/api/sources').length).toBeGreaterThan(before));
      if (to !== '/library') {
        await user.click(screen.getByRole('link', { name: 'Home' }));
      }
    }
    expect(screen.getByRole('button', { name: /^Experiments/ })).toHaveAttribute('aria-pressed', 'true');
  });

  it('goes to the page for a meeting and back with the keyboard, also from another page', async () => {
    const { user, address } = openApp('/home?meeting=2026-12-20');
    await user.click(screen.getByRole('link', { name: 'Library' }));
    await user.click(screen.getByRole('link', { name: 'Home' }));
    expect(address()).toBe('/home?meeting=2026-12-20');
    await user.click(screen.getByRole('button', { name: 'Home' }));
    expect(document.getElementById('main')).toHaveFocus();
    await user.click(await screen.findByRole('button', { name: 'Page for a meeting' }));
    expect(document.getElementById('main')).toHaveFocus();
  });

  it('says so when the page for a meeting cannot be made, and tries again', async () => {
    let isDown = true;
    const { user } = openApp('/home?meeting=2026-12-20', undefined, undefined, {}, (url) => (isDown && url === '/api/sources' ? json({ detail: 'The library is busy' }, 503) : undefined));
    expect(await screen.findByText(/This page could not be made: .*busy/)).toBeVisible();
    isDown = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('article', { name: 'The page' })).toBeVisible();
  });

  it('opens a conversation at its question', async () => {
    const turn = (id: string) => [
      { id: `q-${id}`, role: 'user', content: `Is it ${id}?`, timestamp: ago(0) },
      { id: `a-${id}`, role: 'assistant', content: 'Very.', outcome: 'answered', citations: [], timestamp: ago(0) },
    ];
    localStorage.setItem(
      'rca-conversations',
      JSON.stringify({
        conversations: [{ id: 'c1', title: 'About grip', timestamp: ago(0), messageCount: 4 }],
        messagesByConversation: { c1: [...turn('firm'), ...turn('wet')] },
        activeConversationId: 'c1',
      }),
    );
    const shown = vi.fn();
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      shown(this.id);
    });
    const { user, address } = openApp('/home');
    await user.click((await part('What happened')).getByRole('button', { name: 'About grip (2)' }));
    expect(address()).toBe('/');
    expect(shown).toHaveBeenLastCalledWith('turn-q-firm'); // the first of that day
    await user.click(screen.getByRole('link', { name: 'Home' }));
    await user.click((await part('Go on')).getByRole('button', { name: /^About grip/ }));
    expect(shown).toHaveBeenLastCalledWith('turn-q-wet'); // the last one asked
  });

  it('shows more days when asked', async () => {
    const { asked, user } = openApp('/home');
    await user.click(await screen.findByRole('button', { name: 'Show the last 30 days' }));
    await screen.findByRole('button', { name: 'Show the last year' });
    const since = asked.filter((url) => url.startsWith('/api/home')).map((url) => dayOf(new URLSearchParams(url.split('?')[1]).get('since')!));
    expect(since).toEqual([daysBefore(dayOf(new Date()), 6), daysBefore(dayOf(new Date()), 29)]);
  });

  it('says what it is for when there is nothing', async () => {
    const { user, address } = openApp('/home', () => json({ events: [], recent: [], open: [] }), []);
    await user.click(await screen.findByRole('button', { name: 'Go to the Library' }));
    expect(address()).toBe('/library');
  });

  it('can be asked again after it failed', async () => {
    let isDown = true;
    const { user } = openApp('/home', () => (isDown ? json({ detail: 'The library is busy' }, 503) : json(HOME)));
    expect(await screen.findByText(/Your work could not be loaded: .*busy/)).toBeVisible();
    isDown = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('region', { name: 'Go on' })).toBeVisible();
  });

  it('makes a page for a meeting, to copy or to save, and keeps the day it started at', async () => {
    const save = vi.spyOn(files, 'download').mockImplementation(() => undefined);
    const { user, address } = openApp('/home');
    const today = dayOf(new Date());
    await user.click(await screen.findByRole('button', { name: 'Page for a meeting' }));
    expect(address()).toBe(`/home?meeting=${daysBefore(today, 7)}`);
    const page = within(await screen.findByRole('article', { name: 'The page' }));
    expect(page.getByRole('heading', { name: 'Open' })).toBeVisible();
    await user.click(screen.getByRole('checkbox', { name: 'Open (2)' }));
    expect(page.queryByRole('heading', { name: 'Open' })).not.toBeInTheDocument();

    const copied = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    await user.click(screen.getByRole('button', { name: 'Copy' }));
    expect(copied.mock.calls[0][0]).toMatch(/^# Meeting, .*\n\nSince .*\n\n## Experiments\n\n- Otter, added/);
    expect(await screen.findByText('Copied.')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Save as Markdown' }));
    expect(save.mock.calls[0][1]).toBe(`rca-meeting-${today}.md`);

    const field = screen.getByLabelText('Since');
    fireEvent.change(field, { target: { value: '0002-01-01' } }); // on the way to 2026
    expect(address()).toBe(`/home?meeting=${daysBefore(today, 7)}`);
    fireEvent.change(field, { target: { value: daysBefore(today, 20) } });
    expect(address()).toBe(`/home?meeting=${daysBefore(today, 20)}`);
    await user.click(screen.getByRole('button', { name: 'Home' }));
    await user.click(await screen.findByRole('button', { name: 'Page for a meeting' }));
    expect(address()).toBe(`/home?meeting=${daysBefore(today, 20)}`);
  });

  it('keeps when a paper was last read', () => {
    keepSpot('src:pdf/Bags', { page: 0, down: 0.5, across: 0, isTop: true });
    expect(lastRead('src:pdf/Bags')).toEqual({ at: expect.stringMatching(/^\d{4}-.*Z$/), page: 1 });
    localStorage.setItem('rca.read-at.src:pdf/Old', JSON.stringify({ page: 2, down: 0, across: 0, isTop: false })); // from before
    expect(lastRead('src:pdf/Old')).toBeNull();
    expect(lastRead('src:pdf/None')).toBeNull();
  });
});
