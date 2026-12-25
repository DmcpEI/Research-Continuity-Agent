import { render, screen, waitFor } from '@testing-library/react';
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
    expect(JSON.parse(String(fetched.mock.calls[0][1]?.body))).toEqual({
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
    expect(screen.getByRole('link', { name: 'Open PDF' })).toHaveAttribute('href', '/api/sources/src:pdf/a/pdf#page=4');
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

  it('says when a note cannot be loaded', async () => {
    serve({ '/source-text/src:note/m': () => json({ detail: 'x' }, 500) });
    open('src:note/m');
    expect(await screen.findByRole('alert')).toHaveTextContent('This source could not be loaded.');
  });

  it('shows the passage chosen last when an earlier answer comes in late', async () => {
    const waiting: ((response: Response) => void)[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => new Promise((resolve) => waiting.push(resolve)));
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

  it('opens a whole paper in the browser viewer', () => {
    render(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/a" />);
    expect(screen.getByTitle('PDF viewer')).toBeInTheDocument();
  });
});

describe('Finding words in a text', () => {
  it('ignores the spaces between them and reads signs as signs', () => {
    expect(findWords('a (b)\n c* d', '(b) c*')).toEqual([2, 9]);
    expect(findWords('a b', 'c')).toBeNull();
    expect(findWords('a b', ' ')).toBeNull();
  });
});
