import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ApiHighlight, ApiLabels } from '../../api/client';
import { DEFAULT_LABELS } from '../../hooks/useLabels';
import { render } from '../../test/render';
import { forgetNotes } from '../paper/useNotes';
import { SourcePanel } from './SourcePanel';

const word = (text: string, x: number, y: number) => ({ text, boxes: [{ x, y, width: 0.08, height: 0.0125 }] });
const LINES = [0.4, 0.42, 0.44];
const WORDS = LINES.flatMap((y, line) => ['a', 'b', 'c', 'd'].map((name, index) => word(`${name}${line}`, 0.1 + index * 0.09, y)));
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const highlight = (id: string, from: number, to: number, more: Partial<ApiHighlight> = {}): ApiHighlight => ({
  id,
  kind: 'method',
  note: '',
  text: WORDS.slice(from, to + 1).map(({ text }) => text).join(' '),
  page: 1,
  place: { first_page: 1, first_word: from, last_page: 1, last_word: to },
  created_at: '2026-12-26T10:00:00+00:00',
  ...more,
});
/** Not in jsdom, whose pointer events would come without a place. */
class PointerEventStandIn extends MouseEvent {
  readonly pointerType: string;
  constructor(type: string, { pointerType = 'mouse', ...init }: PointerEventInit = {}) {
    super(type, init);
    this.pointerType = pointerType;
  }
}

describe('Highlights on the pages (step 66a-2)', () => {
  let server: ApiHighlight[];
  let file: string;
  let labels: ApiLabels;
  let sent: { method: string; url: string; body: Record<string, unknown> }[];
  let refuse: Record<string, () => Response>;
  const scrolled: ScrollIntoViewOptions[] = [];
  const original = Element.prototype.scrollIntoView;

  beforeEach(() => {
    vi.stubGlobal('PointerEvent', PointerEventStandIn);
    [server, sent, refuse, file, labels] = [[], [], {}, 'first', structuredClone(DEFAULT_LABELS)];
    scrolled.length = 0;
    Element.prototype.scrollIntoView = ((options: ScrollIntoViewOptions) => scrolled.push(options)) as never;
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
      const [url, method] = [String(input), init?.method ?? 'GET'];
      if (url.startsWith('/api/source-words')) {
        return json({ words: url.endsWith('page=1') ? WORDS : [], file_version: 'first' });
      }
      if (url.startsWith('/api/notebook')) {
        const stands = url.includes('kind=highlight') && url.includes('source_id=src%3Apdf%2Fa') ? [{ id: 'highlight:used', kind: 'highlight', sections: [{ id: 's1', title: 'Method', outline: 'o1', outline_title: 'Thesis' }] }] : [];
        return json({ items: stands, total: 0, kept: 0, papers: [], tags: [] });
      }
      if (url === '/api/labels') {
        return json(labels);
      }
      if (!url.startsWith('/api/highlight')) {
        return json({ pages: [{ width: 600, height: 800 }, { width: 600, height: 800 }], found: [] });
      }
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      if (method !== 'GET') {
        sent.push({ method, url, body });
      }
      if (refuse[method]) {
        return refuse[method]();
      }
      const id = url.split('/').pop();
      if (method === 'POST') {
        const { first_word, last_word } = body.place;
        const added = highlight(`new-${sent.length}`, first_word, last_word, { kind: body.kind, text: body.text });
        server = [...server, added];
        return json(added);
      }
      if (method === 'PATCH') {
        const { note_before, ...change } = body;
        const now = server.find((one) => one.id === id);
        if (note_before !== undefined && now?.note !== note_before && now?.note !== change.note) {
          return json({ detail: 'This note was changed in another window.' }, 409);
        }
        server = server.map((one) => (one.id === id ? { ...one, ...change } : one));
        return json(server.find((one) => one.id === id));
      }
      if (method === 'DELETE') {
        server = server.filter((one) => one.id !== id);
        return json({ id });
      }
      return json({ highlights: server, is_pdf_read: true, file_version: file });
    });
    // Pages of 600 by 800 pixels, one under the other.
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      const index = this.classList.contains('paper-page') ? [...(this.parentElement?.children ?? [])].indexOf(this) : 0;
      return new DOMRect(0, index * 800, 600, 800);
    });
  });
  afterEach(() => {
    forgetNotes('src:pdf/a');
    Element.prototype.scrollIntoView = original;
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  const open = async (...highlights: ApiHighlight[]) => {
    server = highlights;
    const user = userEvent.setup();
    const { container } = render(<SourcePanel onAsk={vi.fn()} onClose={vi.fn()} sourceId="src:pdf/a" title="A paper" />);
    await screen.findAllByRole('img');
    await act(async () => undefined);
    await act(async () => undefined);
    const count = (what: string) => container.querySelectorAll(what).length;
    return { user, view: screen.getByRole('region', { name: 'Pages' }), count };
  };
  const image = () => screen.getByRole('img', { name: 'Page 1' });
  const at = (index: number) => {
    const [box] = WORDS[index].boxes;
    return { clientX: (box.x + 0.04) * 600, clientY: (box.y + 0.006) * 800 };
  };
  const drag = (from: number, to: number) => {
    fireEvent.pointerDown(image(), { button: 0, ...at(from) });
    fireEvent.pointerMove(image(), { buttons: 1, ...at(to) });
    fireEvent.pointerUp(image(), at(to));
  };
  const click = (index: number) => {
    fireEvent.pointerDown(image(), { button: 0, ...at(index) });
    fireEvent.pointerUp(image(), at(index));
    fireEvent.click(image(), { detail: 1, ...at(index) });
  };
  const button = (name: string | RegExp) => screen.getByRole('button', { name });
  const card = () => screen.queryByRole('group', { name: 'Category of the highlight' });
  const note = () => screen.getByRole('textbox', { name: 'Note on these words' });

  it('keeps the selected words with one press, and then the kind chosen for the next ones too', async () => {
    const { user, count } = await open();
    drag(1, 5);
    await user.click(button('Highlight'));
    expect(await screen.findByRole('group', { name: 'Category of the highlight' })).toBeInTheDocument();
    expect(sent[0]).toMatchObject({
      method: 'POST',
      url: '/api/highlights',
      body: {
        source_id: 'src:pdf/a',
        kind: 'important',
        text: 'b0 c0 d0 a1 b1',
        place: { first_page: 1, first_word: 1, last_page: 1, last_word: 5 },
      },
    });
    expect(button('Important')).toHaveAttribute('aria-pressed', 'true');
    expect(button('Important')).toHaveFocus();
    expect(count('.page-highlight.is-orange.is-open')).toBe(2);
    expect(count('.page-selection')).toBe(0);
    await user.click(button('Result'));
    await waitFor(() => expect(count('.page-highlight.is-green')).toBe(2));
    expect(sent[1].body).toEqual({ kind: 'result' });

    drag(11, 9); // upwards
    await user.click(button('Highlight'));
    await waitFor(() => expect(sent).toHaveLength(3));
    expect(sent[2].body).toMatchObject({ kind: 'result', place: { first_word: 9, last_word: 11 } });
    await user.click(await screen.findByRole('button', { name: 'Important' })); // as it began
    await waitFor(() => expect(sent).toHaveLength(4));
  });

  it('offers the categories of one’s own, in their order and colour', async () => {
    labels.highlight = [
      { id: 'own1', name: 'Cite', colour: 'teal', used: 1 },
      { id: 'own2', name: 'Check', colour: 'grey', used: 0 },
    ];
    const { user, count } = await open(highlight('one', 0, 1, { kind: 'own2' }), highlight('two', 9, 11, { kind: 'gone' }));
    expect(count('.page-highlight.is-grey')).toBe(1);
    expect(button(/^Check: /)).toHaveTextContent('Ch');
    expect(button(/^Highlight: /)).toHaveTextContent('H'); // of a category this window does not know
    drag(5, 6);
    await user.click(button('Highlight'));
    await waitFor(() => expect(sent[0]?.body).toMatchObject({ kind: 'own1' })); // the last one used is not there
    const group = await screen.findByRole('group', { name: 'Category of the highlight' });
    expect([...group.querySelectorAll('button')].map((one) => one.textContent || one.title)).toEqual(['Cite', 'Check', 'Change the categories']);
    refuse.PATCH = () => json({ detail: 'This category was removed. Choose another one.' }, 422);
    labels.highlight.pop(); // in another window
    await user.click(button('Check'));
    expect(await screen.findByRole('alert')).toHaveTextContent('The category was not changed: This category was removed. Choose another one.');
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Check' })).not.toBeInTheDocument());
  });

  it('says why words could not be kept, and leaves them selected', async () => {
    const { user, count } = await open();
    refuse.POST = () => json({ detail: 'The PDF of this paper has changed.' }, 409);
    drag(1, 2);
    await user.click(button('Highlight'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Not highlighted: The PDF of this paper has changed.');
    expect(count('.page-selection')).toBe(1);
    fireEvent.keyDown(screen.getByRole('region', { name: 'Pages' }), { key: 'ArrowRight', shiftKey: true });
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument()); // it was about other words
    expect(button('Highlight')).toBeEnabled();
  });

  it('leaves the keys to the field that asks where to use it', async () => {
    const copied = vi.fn(async () => undefined);
    const { user } = await open(highlight('one', 0, 1));
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: copied } });
    await user.click(button('Method: “a0 b0”'));
    await user.click(button('Use in…'));
    const field = screen.getByRole('textbox', { name: 'Section, question, idea or decision' });
    await user.type(field, 'Seal twice');
    fireEvent.keyDown(field, { key: 'c', metaKey: true });
    fireEvent.keyDown(field, { key: 'ArrowLeft', shiftKey: true });
    fireEvent.keyDown(field, { key: 'ArrowLeft', altKey: true });
    expect(copied).not.toHaveBeenCalled();
    expect(field).toBeInTheDocument();
    expect(field).toHaveValue('Seal twice');
  });

  it('opens one from its tag by keyboard, and goes back to the tag', async () => {
    const { user } = await open(highlight('one', 0, 1, { note: 'Why?' }), highlight('two', 1, 4, { kind: 'result' }));
    const tag = button('Method: “a0 b0”, with a note');
    expect(tag).toHaveTextContent('M');
    expect(tag).toHaveAttribute('title', 'Method: Why?');
    const other = button('Result: “b0 c0 d0 a1”');
    expect(Number.parseFloat(other.style.top)).toBeGreaterThan(Number.parseFloat(tag.style.top) + 2); // not on it
    tag.focus();
    await user.keyboard('{Enter}');
    expect(button('Method')).toHaveFocus();
    expect(scrolled).toEqual([{ block: 'nearest', inline: 'nearest' }]);
    expect(note()).toHaveValue('Why?');
    await user.keyboard('{Escape}');
    expect(card()).toBeNull();
    expect(tag).toHaveFocus();
  });

  it('opens the one that a clicked word is in, the inner one of two', async () => {
    const { count } = await open(highlight('outer', 0, 7), highlight('inner', 2, 3, { kind: 'result' }));
    click(2);
    expect(button('Result')).toHaveAttribute('aria-pressed', 'true');
    expect(scrolled).toEqual([]); // the page stays under the mouse
    click(6);
    expect(button('Method')).toHaveAttribute('aria-pressed', 'true');
    click(10);
    expect(card()).toBeNull();
    // A second click still picks the word itself.
    fireEvent.doubleClick(image(), at(2));
    expect(count('.page-selection')).toBe(1);
    expect(button('Highlight')).toBeEnabled();
  });

  it('gives the keys to the note while it is written, and saves it on the way out', async () => {
    const { user } = await open(highlight('one', 0, 1));
    click(0);
    await user.click(note());
    await user.keyboard('ab{Shift>}{ArrowLeft}{/Shift}');
    const copying = fireEvent.keyDown(note(), { key: 'c', metaKey: true });
    expect(copying).toBe(true); // the browser copies what is selected in the note
    expect(card()).not.toBeNull();
    expect(note()).toHaveValue('ab');
    await user.keyboard('{Escape}');
    expect(card()).toBeNull();
    await waitFor(() => expect(server[0].note).toBe('ab'));
    expect(sent.every(({ body }) => 'note_before' in body)).toBe(true);
    expect(await screen.findByRole('button', { name: 'Method: “a0 b0”, with a note' })).toBeInTheDocument();
  });

  it('keeps both notes when another window wrote one, and says when the highlight is gone', async () => {
    const { user } = await open(highlight('one', 0, 1));
    click(0);
    server = [{ ...server[0], note: 'Theirs' }];
    fireEvent.change(note(), { target: { value: 'Mine' } });
    fireEvent.blur(note());
    await user.click(await screen.findByRole('button', { name: 'Keep both' }));
    await waitFor(() => expect(server[0].note).toBe('Theirs\n\nMine'));
    refuse.PATCH = () => json({ detail: 'This highlight was removed.' }, 404);
    fireEvent.change(note(), { target: { value: 'Late' } });
    fireEvent.blur(note());
    expect(await screen.findByText(/Not saved: This highlight was removed\./)).toBeInTheDocument();
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await user.click(button('Discard it'));
    expect(note()).toHaveValue('Late');
    confirm.mockReturnValue(true);
    await user.click(button('Discard it'));
    expect(screen.queryByText(/Not saved/)).not.toBeInTheDocument();
  });

  it('says in which section one stands, and asks before it goes', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { user } = await open(highlight('used', 0, 1));
    click(0);
    expect(await screen.findByRole('button', { name: 'Method · Thesis' })).toBeInTheDocument();
    await user.click(button('Remove'));
    expect(confirm).toHaveBeenCalledWith('Remove this highlight? What you use it in keeps its words, but no longer leads to the paper.');
    expect(server).toHaveLength(1);
  });

  it('removes one at once, asks first when there is a note, and can mark the words again', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { user, count } = await open(highlight('one', 0, 1, { note: 'Mine' }), highlight('two', 8, 9));
    click(8);
    await user.click(button('Remove'));
    expect(confirm).not.toHaveBeenCalled();
    await waitFor(() => expect(button('Highlight')).toHaveFocus());
    expect(count('.page-highlight')).toBe(1);
    expect(count('.page-selection')).toBe(1);
    click(0);
    await user.click(button('Remove'));
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(server.map(({ id }) => id)).toEqual(['one']);
    confirm.mockReturnValue(true);
    refuse.DELETE = () => json({ detail: 'Disk full.' }, 500);
    await user.click(button('Remove'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Not removed: Disk full.');
    refuse = {};
    await user.click(button('Remove'));
    await waitFor(() => expect(server).toEqual([]));
  });

  it('puts the card where the view has room for it', async () => {
    const heights = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(170);
    try {
      await open(highlight('one', 0, 8));
      const bar = () => document.querySelector('.selection-bar') as HTMLElement;
      click(4);
      expect(bar().style.transform).toContain('-100%'); // over the first line, at 320 of 800
      fireEvent.keyDown(screen.getByRole('region', { name: 'Pages' }), { key: 'Escape' });
      heights.mockReturnValue(350);
      click(4);
      expect(bar().style.transform).not.toContain('-100%');
      expect(bar().style.top).toContain('45.25%'); // under the last line
    } finally {
      heights.mockRestore();
    }
  });

  const refocus = async () => {
    await act(async () => void window.dispatchEvent(new Event('visibilitychange')));
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
  };

  it('still shows a note whose highlight was removed in another window', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { user } = await open(highlight('one', 0, 1));
    const written = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    click(0);
    fireEvent.change(note(), { target: { value: 'My long thought' } });
    server = [];
    refuse.PATCH = () => json({ detail: 'This highlight was removed.' }, 404);
    await refocus();
    expect(await screen.findByText('My long thought')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('is not saved: This highlight was removed.');
    await user.click(button('Copy it'));
    expect(written).toHaveBeenCalledWith('My long thought');
    await user.click(button('Discard it'));
    expect(screen.queryByText('My long thought')).not.toBeInTheDocument();
  });

  it('marks nothing with the places of another file than the one it shows', async () => {
    const { count } = await open(highlight('one', 0, 1));
    expect(count('.page-highlight')).toBe(1);
    server = [highlight('one', 4, 5)];
    file = 'second';
    await refocus();
    expect(await screen.findByText(/The PDF of this paper has changed/)).toBeInTheDocument();
    expect(count('.page-highlight, .highlight-tag')).toBe(0);
  });

  it('closes the card when a finger presses beside it', async () => {
    await open(highlight('one', 0, 1));
    const tap = (index: number) => {
      fireEvent.pointerDown(image(), { button: 0, pointerType: 'touch', ...at(index) });
      fireEvent.click(image(), { detail: 1, ...at(index) });
    };
    tap(0);
    expect(card()).not.toBeNull();
    tap(10);
    expect(card()).toBeNull();
  });

  it('keeps the keys with the pages when a highlight is extended', async () => {
    const { user, view } = await open();
    drag(1, 3);
    await user.click(button('Highlight'));
    await waitFor(() => expect(button('Important')).toHaveFocus());
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}');
    expect(card()).toBeNull();
    expect(view).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('button', { name: 'Highlight' })).not.toBeInTheDocument();
  });

  it('extends an opened highlight at its end, by mouse and by keyboard', async () => {
    const { view } = await open(highlight('one', 1, 3));
    click(2);
    fireEvent.pointerDown(image(), { button: 0, shiftKey: true, ...at(6) });
    expect(screen.getByText('Selected: b0 c0 d0 a1 b1 c1')).toBeInTheDocument();
    click(2);
    fireEvent.keyDown(view, { key: 'ArrowRight', shiftKey: true });
    expect(screen.getByText('Selected: b0 c0 d0 a1')).toBeInTheDocument();
  });

  it('opens the one whose tag is pressed when two are at the same words', async () => {
    const { user } = await open(highlight('one', 0, 1, { note: 'A' }), highlight('two', 0, 1, { kind: 'result', note: 'B' }));
    await user.click(button(/^Result: /));
    expect(note()).toHaveValue('B');
    await user.click(button(/^Method: /));
    expect(note()).toHaveValue('A');
  });

  it('does not take the end of a selection in the note for a press on the page', async () => {
    await open(highlight('one', 0, 1), highlight('two', 8, 9, { kind: 'result' }));
    click(0);
    fireEvent.pointerDown(note(), { button: 0, ...at(0) });
    fireEvent.click(image(), { detail: 1, ...at(8) }); // where browsers send it
    expect(button('Method')).toHaveAttribute('aria-pressed', 'true');
  });

  it('says "Saved" only of the note that was', async () => {
    const { user } = await open(highlight('one', 0, 1), highlight('two', 8, 9, { kind: 'result' }));
    click(0);
    fireEvent.change(note(), { target: { value: 'x' } });
    fireEvent.blur(note());
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    await user.click(button(/^Result: /));
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
  });

  it('sends one kind after the other, so that the last one stays', async () => {
    const { user } = await open(highlight('one', 0, 1));
    click(0);
    let answer = (_response: Response) => undefined as void;
    refuse.PATCH = () => new Promise<Response>((resolve) => (answer = resolve)) as never;
    await user.click(button('Result'));
    await user.click(button('Limitation'));
    expect(sent.map(({ body }) => body.kind)).toEqual(['result']);
    refuse = {};
    answer(json({}));
    await waitFor(() => expect(sent.map(({ body }) => body.kind)).toEqual(['result', 'limitation']));
    await waitFor(() => expect(button('Limitation')).toHaveAttribute('aria-pressed', 'true'));
  });

  it('forgets what was typed when the highlight is removed with it', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const { user } = await open(highlight('one', 0, 1));
    click(0);
    refuse.PATCH = () => json({ detail: 'Disk full.' }, 500);
    fireEvent.change(note(), { target: { value: 'Mine' } });
    await user.click(button('Remove'));
    await waitFor(() => expect(button('Highlight')).toHaveFocus());
    expect(screen.queryByText(/is not saved/)).not.toBeInTheDocument();
  });

  it('draws nothing for words that are not in the paper any more', async () => {
    const { count } = await open(highlight('lost', 0, 1, { place: null }));
    expect(count('.page-highlight, .highlight-tag')).toBe(0);
  });

  it('opens a highlight chosen elsewhere in the middle of the view', async () => {
    server = [highlight('one', 4, 6)];
    render(<SourcePanel mark={server[0]} onClose={vi.fn()} sourceId="src:pdf/a" />);
    await waitFor(() => expect(button('Method')).toHaveFocus());
    expect(scrolled[scrolled.length - 1]).toEqual({ block: 'center', inline: 'nearest' });
    expect(within(image().closest('figure') as HTMLElement).getByRole('group')).toBe(card());
  });
});
