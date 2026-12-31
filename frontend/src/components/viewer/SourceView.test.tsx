import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../../test/render';
import { SourcePanel } from './SourcePanel';
import { findWords } from './SourceText';

const PASSAGE = { text: 'Cups fail on porous boxes. Foam seals them.', quote: 'Foam seals them.', page: 3 };
const PLACE = {
  pages: Array.from({ length: 5 }, () => ({ width: 612, height: 792 })),
  found: [{ page: 4, boxes: [{ x: 0.1, y: 0.25, width: 0.5, height: 0.02 }] }],
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const serve = (answers: Record<string, () => Response>) =>
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
    const path = Object.keys(answers).find((end) => String(url).endsWith(end));
    return path ? answers[path]() : json({ detail: 'no such route' }, 404);
  });
const open = (sourceId = 'src:pdf/a', passage: typeof PASSAGE | undefined = PASSAGE) =>
  render(<SourcePanel onClose={vi.fn()} passage={passage} sourceId={sourceId} title="A paper" />);

describe('A passage in its source (step 60)', () => {
  const original = Element.prototype.scrollIntoView;
  const scrolled: Element[] = [];
  beforeEach(() => {
    scrolled.length = 0;
    Element.prototype.scrollIntoView = function (this: Element) {
      scrolled.push(this);
    };
  });
  afterEach(() => {
    Element.prototype.scrollIntoView = original;
    vi.restoreAllMocks();
  });

  it('shows the pages of the paper and goes to the marked words', async () => {
    const fetched = serve({ '/passages/locate': () => json(PLACE) });
    const { container } = open();
    expect(await screen.findByText('Marked on page 4 of 5.')).toHaveAttribute('role', 'status');
    expect(JSON.parse(String(fetched.mock.calls.find(([url]) => String(url).endsWith('/locate'))?.[1]?.body))).toEqual({
      source_id: 'src:pdf/a',
      text: PASSAGE.text,
      quote: PASSAGE.quote,
      page: 3,
    });
    expect(screen.getAllByRole('img')).toHaveLength(5);
    expect(screen.getByRole('img', { name: 'Page 4' })).toHaveAttribute('src', '/api/sources/src:pdf/a/pages/4');
    const mark = container.querySelector('.page-mark') as HTMLElement;
    expect(mark).toHaveStyle({ left: '10%', top: '25%', width: '50%', height: '2%' });
    expect(mark.closest('figure')).toContainElement(screen.getByRole('img', { name: 'Page 4' }));
    expect(scrolled).toEqual([mark]);
    await waitFor(() => expect(screen.getByRole('link', { name: 'Open PDF' })).toHaveAttribute('href', '/api/sources/src:pdf/a/pdf#page=4'));
  });

  it('says so when the passage is not in the PDF, and opens the page it was read from', async () => {
    serve({ '/passages/locate': () => json({ ...PLACE, found: [] }) });
    const { container } = open();
    expect(await screen.findByText(/was not found in the PDF, so nothing is marked/)).toBeInTheDocument();
    expect(container.querySelector('.page-mark')).toBeNull();
    expect(scrolled[0]).toContainElement(screen.getByRole('img', { name: 'Page 3' }));
  });

  it('shows the kept text, with the passage marked, when the PDF is gone or cannot be read', async () => {
    for (const [status, words] of [[404, /is not where RCA read it/], [422, /could not be shown/]] as const) {
      serve({
        '/passages/locate': () => json({ detail: 'x' }, status),
        '/source-text/src:pdf/a': () => json({ text: `Before. ${PASSAGE.text} After.` }),
      });
      const { container, unmount } = open();
      expect(await screen.findByText(words)).toBeInTheDocument();
      await waitFor(() => expect(container.querySelector('mark')).toHaveTextContent(/^Foam seals them\.$/));
      expect(screen.queryByRole('link', { name: 'Open PDF' })).not.toBeInTheDocument();
      unmount();
    }
  });

  it('says that a removed source is gone, and nothing about kept text', async () => {
    serve({});
    open();
    expect(await screen.findByRole('alert')).toHaveTextContent('This source is no longer in your library.');
    expect(screen.queryByText(/text RCA kept/)).not.toBeInTheDocument();
  });

  it('marks the sentence inside the cited passage, not the same words before it', async () => {
    serve({ '/source-text/src:note/m': () => json({ text: `Foam seals them. Later: ${PASSAGE.text}` }) });
    const { container } = open('src:note/m');
    await waitFor(() => expect(container.querySelector('mark')).toBeInTheDocument());
    expect(container.querySelector('mark')?.previousSibling?.textContent).toMatch(/porous boxes\. $/);
  });

  it('says so when a changed note no longer holds the passage', async () => {
    serve({ '/source-text/src:note/m': () => json({ text: 'Something else.' }) });
    const { container } = open('src:note/m');
    expect(await screen.findByRole('status')).toHaveTextContent('was not found in the text, so nothing is marked');
    expect(container.querySelector('mark')).toBeNull();
  });

  it('shows a note as text, and no link to a PDF it does not have', async () => {
    serve({ '/source-text/src:note/m': () => json({ text: '# Meeting\n\n- Foam seals\n  them.' }) });
    const { container } = open('src:note/m');
    await waitFor(() => expect(container.querySelector('mark')?.textContent).toBe('Foam seals\n  them.'));
    expect(container.querySelector('.source-text')?.textContent).toBe('# Meeting\n\n- Foam seals\n  them.');
    expect(screen.queryByRole('link', { name: 'Open PDF' })).not.toBeInTheDocument();
  });

  it('formats a Markdown note, with the passage marked and in sight', async () => {
    serve({ '/source-text/src:note/m': () => json({ text: `# Meeting\n\n- ${PASSAGE.text}`, is_markdown: true }) });
    const { container } = open('src:note/m');
    expect(await screen.findByRole('heading', { name: 'Meeting' })).toBeInTheDocument();
    expect(container.querySelector('li mark')).toHaveTextContent(/^Foam seals them\.$/);
    await waitFor(() => expect(scrolled[0]).toHaveTextContent(/^Foam seals them\.$/));
  });

  it('shows a note as typed, and marked, when it is too long or too deep to format', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    for (const start of ['# Long '.padEnd(100_001, 'x '), '>'.repeat(6000)]) {
      const text = `${start}\n\n${PASSAGE.text}`;
      serve({ '/source-text/src:note/m': () => json({ text, is_markdown: true }) });
      const { container, unmount } = open('src:note/m');
      await waitFor(() => expect(container.querySelector('pre mark')).toHaveTextContent(/^Foam seals them\.$/));
      expect(container.querySelector('pre')?.textContent).toBe(text);
      unmount();
    }
  });

  it('shows an experiment as a table over its file, and marks the cited value in both', async () => {
    const text = JSON.stringify({ metrics: { accuracy: 0.81, latency_s: 2.4 }, name: 'Pipeline A' }, null, 2);
    serve({ '/source-text/src:experiment/a': () => json({ text, is_markdown: false }) });
    const { container } = render(
      <SourcePanel
        onClose={vi.fn()}
        passage={{ text, quote: '"latency_s": 2.4', page: null }}
        sourceId="src:experiment/a"
        title="Pipeline A"
      />,
    );
    const table = await screen.findByRole('table', { name: 'Values' });
    expect(within(table).getByRole('row', { name: 'metrics.accuracy 0.81' })).toBeInTheDocument();
    expect([...container.querySelectorAll('mark')].map((mark) => mark.textContent)).toEqual(['2.4', '"latency_s": 2.4']);
    expect(container.querySelector('pre')?.textContent).toBe(text);
  });

  it('says when a note cannot be loaded', async () => {
    serve({ '/source-text/src:note/m': () => json({ detail: 'x' }, 500) });
    open('src:note/m');
    expect(await screen.findByRole('alert')).toHaveTextContent('This source could not be loaded.');
  });

  it('shows the passage chosen last when an earlier answer comes in late', async () => {
    const waiting: ((response: Response) => void)[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation((url) =>
      new Promise((resolve) => String(url).endsWith('/locate') && waiting.push(resolve)),
    );
    const panel = (passage: typeof PASSAGE) => (
      <SourcePanel onClose={vi.fn()} passage={passage} sourceId="src:pdf/a" title="A paper" />
    );
    const { rerender } = render(panel(PASSAGE));
    rerender(panel({ ...PASSAGE, quote: 'Cups fail' }));
    waiting[1](json({ ...PLACE, found: [{ ...PLACE.found[0], page: 2 }] }));
    expect(await screen.findByText('Marked on page 2 of 5.')).toBeInTheDocument();
    waiting[0](json(PLACE));
    await new Promise((resolve) => setTimeout(resolve));
    expect(screen.getByText('Marked on page 2 of 5.')).toBeInTheDocument();
  });

  it('opens a whole paper in the same pages, at its first one', async () => {
    const fetched = serve({ '/source-pages/src:pdf/a': () => json({ ...PLACE, found: [] }) });
    const { container } = render(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/a" />);
    expect(await screen.findAllByRole('img')).toHaveLength(5);
    const asked = fetched.mock.calls.map(([url]) => String(url)).filter((url) => !/\/(source-words|highlights|labels)\b/.test(url));
    expect(asked).toEqual(['/api/source-pages/src:pdf/a']); // nothing is looked for
    expect(container.querySelector('.source-note')).toBeEmptyDOMElement();
    expect(container.querySelector('iframe, .page-mark')).toBeNull();
    expect(scrolled).toEqual([]);
    expect(screen.getByRole('link', { name: 'Open PDF' })).toHaveAttribute('href', '/api/sources/src:pdf/a/pdf');
  });

  it('marks the passage in the kept text of a paper the library knows is gone', async () => {
    const fetched = serve({ '/source-text/src:pdf/a': () => json({ text: `Before. ${PASSAGE.text} After.` }) });
    const { container } = render(<SourcePanel fileMissing onClose={vi.fn()} passage={PASSAGE} sourceId="src:pdf/a" />);
    await waitFor(() => expect(container.querySelector('mark')).toHaveTextContent(/^Foam seals them\.$/));
    expect(fetched).toHaveBeenCalledOnce(); // its pages are not asked for
  });
});

/** jsdom has no layout: pages of 400 x 500 at 100%, 10 apart, in a view of the size given. Page 3 can
 * be a low one. */
function layOut(view: { width: number; height: number; third?: number }) {
  const zoom = (element: HTMLElement) =>
    Number((element.closest('.paper-pages') as HTMLElement | null)?.style.getPropertyValue('--zoom'));
  const index = (element: HTMLElement) => [...(element.parentElement?.children ?? [])].indexOf(element);
  const sizes: Record<string, (this: HTMLElement) => number> = {
    clientWidth: () => view.width,
    clientHeight: () => view.height,
    offsetLeft: () => 0,
    offsetWidth() {
      return this.className === 'page-mark' ? 300 * zoom(this) : 400 * zoom(this);
    },
    offsetHeight() {
      return (index(this) === 2 ? (view.third ?? 500) : 500) * zoom(this);
    },
    offsetTop() {
      const before = [...(this.parentElement?.children ?? [])].slice(0, index(this)) as HTMLElement[];
      return before.reduce((top, page) => top + page.offsetHeight + 10, 0);
    },
    scrollHeight() {
      return ([...this.children] as HTMLElement[]).reduce((top, page) => top + page.offsetHeight + 10, 0);
    },
  };
  const kept = Object.keys(sizes).map((name) => {
    const owner = name.startsWith('offset') ? HTMLElement.prototype : Element.prototype;
    const original = Object.getOwnPropertyDescriptor(owner, name) as PropertyDescriptor;
    Object.defineProperty(owner, name, { configurable: true, get: sizes[name] });
    return () => Object.defineProperty(owner, name, original);
  });
  const { scrollIntoView } = Element.prototype;
  Element.prototype.scrollIntoView = function (this: HTMLElement) {
    const page = this.closest('.paper-page') as HTMLElement;
    const list = page.parentElement as HTMLElement;
    list.scrollTop = Math.min(page.offsetTop, list.scrollHeight - list.clientHeight);
  };
  return () => {
    kept.forEach((restore) => restore());
    Element.prototype.scrollIntoView = scrollIntoView;
  };
}

/** The pages are there first, then the place to open at, and one render later its page number. */
const settled = () => act(async () => undefined);

describe('Reading a paper (step 63d)', () => {
  let restore = () => undefined as void;
  afterEach(() => {
    window.localStorage.clear();
    restore();
    vi.restoreAllMocks();
  });
  const read = async (view: { width: number; height: number; third?: number }) => {
    restore = layOut(view);
    serve({ '/source-pages/src:pdf/a': () => json({ ...PLACE, found: [] }) });
    const { unmount } = render(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/a" />);
    await screen.findAllByRole('img');
    await settled();
    const pages = screen.getByRole('region', { name: 'Pages' });
    const scrollTo = (top: number) => {
      pages.scrollTop = top;
      fireEvent.scroll(pages);
    };
    return { user: userEvent.setup(), pages, scrollTo, number: screen.getByRole('textbox', { name: 'Page' }), unmount };
  };
  const button = (name: string) => screen.getByRole('button', { name });
  const percent = () => within(screen.getByRole('group', { name: 'Zoom' })).getByRole('status').textContent;

  it('says which page is in view', async () => {
    const { number, scrollTo } = await read({ width: 400, height: 600 });
    expect(number.closest('form')).toHaveTextContent('Page of 5');
    expect(number).toHaveValue('1');
    scrollTo(200); // 300 of the first page, 290 of the second
    expect(number).toHaveValue('1');
    scrollTo(220);
    expect(number).toHaveValue('2');
    scrollTo(5 * 510 - 600);
    expect(number).toHaveValue('5');
  });

  it('is right at both ends when several pages fit in the view', async () => {
    const { number, scrollTo, user } = await read({ width: 400, height: 1100 });
    expect(number).toHaveValue('1');
    scrollTo(5 * 510 - 1100);
    expect(number).toHaveValue('5');
    await user.type(number, '4{Enter}'); // in view already, beside the last one
    expect(number).toHaveValue('4');
    scrollTo(0);
    expect(number).toHaveValue('1');
  });

  it('goes to the page typed, and nowhere for what is no page', async () => {
    const { number, pages, user } = await read({ width: 400, height: 600 });
    await user.type(number, '3{Enter}');
    expect(pages.scrollTop).toBe(2 * 510);
    expect(number).toHaveValue('3');
    for (const nothing of ['0', '-2', 'x', '']) {
      await user.clear(number);
      await user.type(number, `${nothing}{Enter}`);
      expect(pages.scrollTop).toBe(2 * 510);
      expect(number).toHaveValue('3');
    }
    await user.clear(number);
    await user.type(number, '99');
    await user.tab(); // leaving the box goes there too
    expect(number).toHaveValue('5');
  });

  it('takes a second number in place of the first, and forgets one that was left there', async () => {
    const { number, pages, scrollTo, user } = await read({ width: 400, height: 600 });
    await user.click(number);
    await user.keyboard('2{Enter}');
    await user.keyboard('4{Enter}');
    expect(number).toHaveValue('4');

    await user.keyboard('2');
    scrollTo(0); // reading on instead
    await user.click(pages);
    expect(number).toHaveValue('1');

    await user.click(number);
    await user.keyboard('3{Escape}');
    expect(number).toHaveValue('1');
    await user.tab();
    expect(pages.scrollTop).toBe(0);
  });

  it('says the page gone to also when the next one is larger', async () => {
    const { number, scrollTo, user } = await read({ width: 400, height: 600, third: 200 });
    await user.type(number, '3{Enter}'); // 200 of it, 390 of the next
    expect(number).toHaveValue('3');
    scrollTo(1020 + 150);
    expect(number).toHaveValue('4');
  });

  it('opens where it was left, but not for what an opened passage showed', async () => {
    const first = await read({ width: 400, height: 600 });
    fireEvent.wheel(first.pages);
    first.scrollTo(1500);
    first.unmount();
    restore();
    const second = await read({ width: 400, height: 1000 }); // the middle of the view stays: 1800 down
    expect(second.pages.scrollTop).toBe(1300);
    expect(second.number).toHaveValue('4'); // the only one whole in view
    second.unmount();

    serve({ '/passages/locate': () => json(PLACE) });
    const { unmount } = render(<SourcePanel onClose={vi.fn()} passage={PASSAGE} sourceId="src:pdf/a" />);
    await screen.findByText('Marked on page 4 of 5.');
    await settled();
    const pages = screen.getByRole('region', { name: 'Pages' });
    expect(pages.scrollTop).toBe(1530); // the passage, not where it was left
    fireEvent.scroll(pages);
    unmount();
    restore();
    const third = await read({ width: 400, height: 1000 });
    expect(third.pages.scrollTop).toBe(1300);
    await third.user.type(third.number, '1{Enter}');
    third.unmount();
    restore();
    expect((await read({ width: 400, height: 1000 })).pages.scrollTop).toBe(0);
  });

  it('does not take a highlight, or typing on its card, for reading on', async () => {
    const kept = '{"page":1,"down":0.5,"across":0.5,"isTop":false}';
    window.localStorage.setItem('rca.read-at.src:pdf/a', kept);
    restore = layOut({ width: 400, height: 600 });
    const place = { first_page: 1, first_word: 0, last_page: 1, last_word: 0 };
    const highlight = { id: 'one', kind: 'method', note: '', text: 'Foam', page: 1, place, created_at: '' } as const;
    serve({
      '/source-pages/src:pdf/a': () => json({ ...PLACE, found: [] }),
      '/highlights/src:pdf/a': () => json({ highlights: [highlight], is_pdf_read: true }),
      'page=1': () => json({ words: [{ text: 'Foam', boxes: [{ x: 0.1, y: 0.5, width: 0.1, height: 0.01 }] }] }),
    });
    const { rerender } = render(<SourcePanel mark={highlight} onClose={vi.fn()} sourceId="src:pdf/a" />);
    const note = await screen.findByRole('textbox', { name: 'Note on these words' });
    const pages = screen.getByRole('region', { name: 'Pages' });
    expect(pages.scrollTop).toBe(0); // at the highlight, not where it was left
    fireEvent.pointerDown(note);
    await userEvent.type(note, 'Mine');
    fireEvent.scroll(pages);
    expect(window.localStorage.getItem('rca.read-at.src:pdf/a')).toBe(kept);
    fireEvent.wheel(pages);
    fireEvent.scroll(pages);
    const readTo = window.localStorage.getItem('rca.read-at.src:pdf/a');
    expect(readTo).not.toBe(kept);
    rerender(<SourcePanel mark={{ ...highlight }} onClose={vi.fn()} sourceId="src:pdf/a" />);
    pages.scrollTop = 900;
    fireEvent.scroll(pages);
    expect(window.localStorage.getItem('rca.read-at.src:pdf/a')).toBe(readTo);
  });

  it.each(['{', 'null', '{"page":"2","down":0,"across":0}', '{"page":99,"down":0,"across":0}'])(
    'opens at the top when what the browser kept is of no use: %s',
    async (kept) => {
      window.localStorage.setItem('rca.read-at.src:pdf/a', kept);
      const { number, pages } = await read({ width: 400, height: 600 });
      expect(pages.scrollTop).toBe(0);
      expect(number).toHaveValue('1');
    },
  );

  it('gives the browser the page in view', async () => {
    const { scrollTo } = await read({ width: 400, height: 600 });
    scrollTo(3 * 510);
    await waitFor(() => expect(screen.getByRole('link', { name: 'Open PDF' })).toHaveAttribute('href', '/api/sources/src:pdf/a/pdf#page=4'));
  });

  it('keeps the top when it is at the top', async () => {
    const { pages, user } = await read({ width: 400, height: 600 });
    await user.click(button('Zoom in'));
    expect(pages.scrollTop).toBe(0);
    await user.click(button('Zoom out'));
  });

  it('opens a passage at its page, from the start of words wider than the view', async () => {
    restore = layOut({ width: 400, height: 1100 });
    const into = vi.spyOn(Element.prototype, 'scrollIntoView');
    serve({ '/passages/locate': () => json(PLACE), '/source-pages/src:pdf/b': () => json({ ...PLACE, found: [] }) });
    const { rerender } = render(<SourcePanel onClose={vi.fn()} passage={PASSAGE} sourceId="src:pdf/a" />);
    await screen.findByText('Marked on page 4 of 5.');
    await settled();
    expect(into).toHaveBeenLastCalledWith({ block: 'center', inline: 'center' });
    expect(screen.getByRole('textbox', { name: 'Page' })).toHaveValue('4');
    await userEvent.click(button('Zoom in'));
    await userEvent.click(button('Zoom in')); // the words are 450 wide now

    // The next paper starts at its top, and is never asked for the pages of this one.
    rerender(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/b" />);
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    await screen.findAllByRole('img');
    expect(screen.getByRole('textbox', { name: 'Page' })).toHaveValue('1');

    rerender(<SourcePanel onClose={vi.fn()} passage={PASSAGE} sourceId="src:pdf/a" />);
    await screen.findByText('Marked on page 4 of 5.');
    await settled();
    expect(into).toHaveBeenLastCalledWith({ block: 'center', inline: 'start' });
    await userEvent.click(button('Zoom out'));
    await userEvent.click(button('Zoom out'));
  });

  it('never asks for the pages of the paper before', async () => {
    const asked: string[] = [];
    const set = vi.spyOn(Element.prototype, 'setAttribute').mockImplementation(function (this: Element, name, value) {
      if (this instanceof HTMLImageElement && name === 'src') asked.push(String(value));
      this.setAttributeNS(null, name, value);
    });
    const one = { pages: [PLACE.pages[0]], found: [] };
    serve({ '/source-pages/src:pdf/a': () => json({ ...PLACE, found: [] }), '/source-pages/src:pdf/b': () => json(one) });
    const { rerender } = render(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/a" />);
    await waitFor(() => expect(screen.getAllByRole('img')).toHaveLength(5));
    rerender(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/b" />);
    await waitFor(() => expect(screen.getAllByRole('img')).toHaveLength(1));
    set.mockRestore();
    expect(asked.filter((url) => url.includes('src:pdf/b'))).toEqual(['/api/sources/src:pdf/b/pages/1']);
  });

  it('zooms around what is in the middle, asks for sharper pages, and stays so for the next paper', async () => {
    const { pages, scrollTo, unmount, user } = await read({ width: 400, height: 600 });
    expect(percent()).toBe('100%');
    expect(button('Zoom out')).toHaveAttribute('aria-disabled', 'true');
    await user.click(button('Zoom out'));
    expect(percent()).toBe('100%');

    scrollTo(510 + 250 - 300); // the middle of page 2
    await user.click(button('Zoom in'));
    expect(percent()).toBe('125%');
    expect(pages.scrollTop).toBeCloseTo(635 + 312.5 - 300);
    expect(pages.scrollLeft).toBeCloseTo(50);
    unmount();
    restore();

    const again = await read({ width: 400, height: 600 });
    expect(percent()).toBe('125%');
    for (let press = 0; press < 5; press += 1) {
      await again.user.click(button('Zoom in'));
    }
    expect(percent()).toBe('300%');
    expect(button('Zoom in')).toHaveAttribute('aria-disabled', 'true');
    for (let press = 0; press < 4; press += 1) {
      await again.user.click(button('Zoom out'));
    }
    expect(percent()).toBe('100%');
  });

  it('keeps the place and sharpens the pages when the panel gets wider', async () => {
    let resized = () => undefined as void;
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(callback: () => void) {
          resized = callback;
        }
        observe() {
          resized(); // as the browser does
        }
        disconnect() {}
      },
    );
    try {
      const view = { width: 400, height: 600 };
      const { pages, scrollTo } = await read(view);
      scrollTo(510 + 250 - 300);
      view.width = 2400; // drawn at 960 at most: 960 / 612 is still scale 2
      scrollTo(0); // the browser moves it when the pages change size, and says so first
      act(() => resized());
      expect(pages.scrollTop).toBe(510 + 250 - 300);
      expect(screen.getByRole('img', { name: 'Page 1' })).toHaveAttribute('src', '/api/sources/src:pdf/a/pages/1');
      await userEvent.click(button('Zoom in'));
      await userEvent.click(button('Zoom in'));
      expect(screen.getByRole('img', { name: 'Page 1' })).toHaveAttribute('src', '/api/sources/src:pdf/a/pages/1?scale=3');
      await userEvent.click(button('Zoom out'));
      await userEvent.click(button('Zoom out'));
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('Finding words in a text', () => {
  it('ignores the spaces between them and reads signs as signs', () => {
    expect(findWords('a (b)\n c* d', '(b) c*')).toEqual([2, 9]);
    expect(findWords('a b', 'c')).toBeNull();
    expect(findWords('a b', ' ')).toBeNull();
  });
});
