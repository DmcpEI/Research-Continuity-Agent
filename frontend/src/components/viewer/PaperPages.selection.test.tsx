import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../../test/render';
import type { AboutWords } from '../../api/client';
import { SourcePanel } from './SourcePanel';

const word = (text: string, x: number, y: number) => ({ text, boxes: [{ x, y, width: 0.08, height: 0.0125 }] });
const WORDS: Record<string, unknown[]> = {
  1: [word('Bags', 0.1, 0.1), word('open', 0.19, 0.1), word('here.', 0.1, 0.12), word('Arms', 0.19, 0.12)],
  2: [],
  3: [word('Later', 0.1, 0.1)],
};
/** Not in jsdom, whose pointer events would come without a place. */
class PointerEventStandIn extends MouseEvent {
  readonly pointerType: string;
  constructor(type: string, { pointerType = 'mouse', ...init }: PointerEventInit = {}) {
    super(type, init);
    this.pointerType = pointerType;
  }
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe('Selecting words on a page (step 66a)', () => {
  let written: string[];
  let failing: Set<string>;
  const missing = new Set<string>();
  let asked: string[];
  let mayCopy: boolean;

  beforeEach(() => {
    vi.stubGlobal('PointerEvent', PointerEventStandIn);
    [written, failing, asked, mayCopy] = [[], new Set(), [], true];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (url) => {
      const page = /\/source-words\/src:pdf\/a\?page=(\d+)$/.exec(String(url))?.[1];
      if (!page) {
        return json({ pages: [1, 2, 3].map(() => ({ width: 600, height: 800 })), found: [] });
      }
      asked.push(page);
      if (missing.has(page)) {
        return json({ detail: 'Page not found' }, 404);
      }
      return failing.has(page) ? json({ detail: 'no' }, 500) : json({ words: WORDS[page] });
    });
    // Pages of 600 by 800 pixels, one under the other; the view shows the first.
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      const index = this.classList.contains('paper-page') ? [...(this.parentElement?.children ?? [])].indexOf(this) : 0;
      return new DOMRect(0, index * 800, 600, 800);
    });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  const open = async (onAsk?: (words: AboutWords) => void) => {
    const user = userEvent.setup();
    vi.spyOn(navigator.clipboard, 'writeText').mockImplementation(async (text) => {
      if (!mayCopy) {
        throw new Error('no');
      }
      written.push(text);
    });
    const { container } = render(<SourcePanel onAsk={onAsk} onClose={vi.fn()} sourceId="src:pdf/a" title="A paper" />);
    await screen.findAllByRole('img');
    await waitFor(() => expect(asked).toEqual(['1', '2']));
    await act(async () => undefined);
    const view = screen.getByRole('region', { name: 'Pages' });
    return { user, view, marks: () => container.querySelectorAll('.page-selection').length };
  };
  const page = (number: number) => screen.getByRole('img', { name: `Page ${number}` });
  const press = (x: number, y: number, more = {}) =>
    fireEvent.pointerDown(page(Math.floor(y / 800) + 1), { button: 0, clientX: x, clientY: y, pointerType: 'mouse', ...more });
  const drag = (from: [number, number], to: [number, number], more = {}) => {
    press(...from, more);
    fireEvent.pointerMove(page(1), { buttons: 1, clientX: to[0], clientY: to[1] });
    fireEvent.pointerUp(page(1), { clientX: to[0], clientY: to[1] });
  };
  const copyQuote = () => screen.getByRole('button', { name: 'Copy quote' });

  it('selects from word to word by dragging, and copies them as a quote', async () => {
    const { user, marks } = await open();
    drag([130, 85], [70, 101]);
    expect(marks()).toBe(2);
    await user.click(copyQuote());
    expect(written).toEqual(['“open here.” (A paper, p. 1)']);
    expect(await screen.findByText('Copied with its source and page.')).toHaveAttribute('role', 'status');
    press(400, 600);
    expect(marks()).toBe(0);
    expect(screen.queryByRole('button', { name: 'Copy quote' })).not.toBeInTheDocument();
  });

  it('stays open where scrolling into view gives a promise, as in Chrome now', async () => {
    const original = Element.prototype.scrollIntoView;
    let scrolls = 0;
    Element.prototype.scrollIntoView = (() => Promise.resolve((scrolls += 1))) as never;
    try {
      const { user, view, marks } = await open();
      drag([130, 85], [70, 101]);
      drag([70, 85], [70, 101]);
      expect(marks()).toBe(2);
      expect(scrolls).toBe(0); // the page stays under the mouse
      view.focus();
      await user.keyboard('{Shift>}{ArrowRight}{ArrowRight}{/Shift}');
      expect(scrolls).toBe(1); // by keyboard the end stays in view; there is no fifth word
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });

  it('ends where the button is let go, also when a quick move was not told before', async () => {
    const { user } = await open();
    press(70, 85);
    fireEvent.pointerMove(page(1), { buttons: 1, clientX: 130, clientY: 85 });
    fireEvent.pointerUp(page(1), { clientX: 130, clientY: 101 });
    await user.click(copyQuote());
    expect(written).toEqual(['“Bags open here. Arms” (A paper, p. 1)']);
  });

  it('takes a small move for a click, and leaves fingers, other buttons and figures alone', async () => {
    const { marks } = await open();
    drag([130, 85], [132, 85]);
    drag([130, 85], [70, 101], { pointerType: 'touch' });
    drag([130, 85], [70, 101], { button: 2 });
    drag([400, 600], [70, 101]);
    expect(marks()).toBe(0);
  });

  it('selects a word on a double click, and extends with Shift', async () => {
    const { user, marks } = await open();
    fireEvent.doubleClick(page(1), { clientX: 70, clientY: 85 });
    expect(marks()).toBe(1);
    press(130, 101, { shiftKey: true });
    await user.click(copyQuote());
    expect(written).toEqual(['“Bags open here. Arms” (A paper, p. 1)']);
  });

  it('works from the keyboard, and leaves the plain arrows to the page', async () => {
    const { user, view, marks } = await open();
    view.focus();
    await user.keyboard('{ArrowDown}');
    expect(marks()).toBe(0);
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}{Alt>}{ArrowRight}{/Alt}{Shift>}{ArrowDown}{/Shift}');
    expect(screen.getByText('Selected: open here. Arms')).toHaveAttribute('role', 'status');
    await user.keyboard('{Meta>}c{/Meta}');
    expect(written).toEqual(['open here. Arms']);
    await user.tab();
    expect(screen.getByRole('button', { name: 'Highlight' })).toHaveFocus();
    await user.tab();
    expect(copyQuote()).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(marks()).toBe(0);
    expect(view).toHaveFocus();
  });

  it('goes on over the pages between, and waits until they are read', async () => {
    failing.add('2');
    const { user } = await open();
    failing.clear();
    press(130, 101);
    fireEvent.pointerMove(page(1), { buttons: 1, clientX: 70, clientY: 1685 }); // on a page not read yet
    await waitFor(() => expect(asked).toEqual(['1', '2', '3']));
    await act(async () => undefined);
    fireEvent.pointerMove(page(1), { buttons: 1, clientX: 71, clientY: 1685 });
    fireEvent.pointerUp(page(1), { clientX: 71, clientY: 1685 });
    expect(copyQuote()).toBeDisabled(); // the page between was not read
    await waitFor(() => expect(copyQuote()).toBeEnabled());
    await user.click(copyQuote());
    expect(written).toEqual([expect.stringMatching(/^“Arms Later” \(A paper, pp\. 1–3\)$/)]);
  });

  it('says why nothing is selected on a scan, and on a page that is not read, which it asks for again', async () => {
    failing.add('1');
    const { marks } = await open();
    drag([130, 885], [70, 901]);
    expect(screen.getByText(/No text was found on this page/)).toHaveAttribute('role', 'status');
    failing.clear();
    drag([130, 85], [70, 101]);
    expect(screen.getByText(/words of this page are not read yet/)).toBeInTheDocument();
    await waitFor(() => expect(asked).toEqual(['1', '2', '1']));
    await act(async () => undefined);
    drag([130, 85], [70, 101]);
    expect(marks()).toBe(2);
    expect(screen.queryByText(/not read yet/)).not.toBeInTheDocument();
  });

  it('asks about the selected words, and gives the room back to the question', async () => {
    const onAsk = vi.fn();
    const { user } = await open(onAsk);
    await user.click(screen.getByRole('button', { name: 'Full width' }));
    drag([130, 85], [70, 101]);
    await user.click(screen.getByRole('button', { name: 'Ask about this' }));
    expect(onAsk).toHaveBeenCalledTimes(1);
    expect(onAsk).toHaveBeenCalledWith({
      sourceId: 'src:pdf/a',
      text: 'open here.',
      page: 1,
      around: 'Bags open here. Arms',
    });
    expect(screen.getByRole('button', { name: 'Full width' })).toBeInTheDocument();
  });

  it('does not offer it where nothing can be asked, nor for more words than a question can hold', async () => {
    const long = WORDS[1];
    WORDS[1] = [word('x'.repeat(4001), 0.1, 0.1), word('open', 0.19, 0.1)];
    try {
      await open(vi.fn());
      drag([70, 85], [70, 85]);
      fireEvent.doubleClick(page(1), { clientX: 70, clientY: 85 });
      expect(screen.getByRole('button', { name: 'Too long to ask about' })).toBeDisabled();
      expect(copyQuote()).toBeEnabled();
    } finally {
      WORDS[1] = long;
    }
  });

  it('stops when the button was let go somewhere it could not see', async () => {
    const { view, marks } = await open();
    press(130, 85);
    fireEvent.pointerMove(page(1), { buttons: 2, clientX: 70, clientY: 101 }); // only the right one is held
    expect(marks()).toBe(0);
    press(130, 85);
    fireEvent.lostPointerCapture(view);
    fireEvent.pointerMove(page(1), { buttons: 1, clientX: 70, clientY: 101 });
    expect(marks()).toBe(0);
    press(130, 85);
    fireEvent.pointerCancel(view);
    fireEvent.pointerMove(page(1), { buttons: 1, clientX: 70, clientY: 101 });
    expect(marks()).toBe(0);
  });

  it('keeps the selection when Shift and a click find no word, and says why', async () => {
    failing.add('1');
    const { view, marks } = await open();
    view.focus();
    failing.clear();
    fireEvent.keyDown(view, { key: 'ArrowRight', shiftKey: true });
    expect(screen.getByText(/not read yet/)).toBeInTheDocument();
    await waitFor(() => expect(asked).toEqual(['1', '2', '1']));
    await act(async () => undefined);
    drag([130, 85], [70, 101]);
    expect(screen.queryByText(/not read yet/)).not.toBeInTheDocument();
    press(130, 885, { shiftKey: true });
    expect(marks()).toBe(2);
    expect(screen.getByText(/No text was found on this page/)).toBeInTheDocument();
  });

  it('keeps what a second press draws, and leaves a double tap of a finger alone', async () => {
    const { user, marks } = await open();
    drag([130, 85], [70, 101]);
    fireEvent.doubleClick(page(1), { clientX: 70, clientY: 101 });
    await user.click(copyQuote());
    expect(written).toEqual(['“open here.” (A paper, p. 1)']);
    press(400, 600);
    press(70, 85, { pointerType: 'touch' });
    fireEvent.doubleClick(page(1), { clientX: 70, clientY: 85 });
    expect(marks()).toBe(0);
  });

  it('says so when the keys cannot copy, also where the browser has no clipboard', async () => {
    mayCopy = false;
    const { view } = await open();
    drag([130, 85], [70, 101]);
    fireEvent.keyDown(view, { key: 'c', metaKey: true });
    expect(await screen.findByText('Your browser did not allow copying.')).toBeInTheDocument();
    drag([130, 85], [70, 101]);
    expect(screen.queryByText('Your browser did not allow copying.')).not.toBeInTheDocument();
    vi.spyOn(navigator, 'clipboard', 'get').mockReturnValue(undefined as never);
    fireEvent.keyDown(view, { key: 'c', metaKey: true });
    expect(await screen.findByText('Your browser did not allow copying.')).toBeInTheDocument();
  });

  it('takes no keys that are the browser\'s', async () => {
    const { view, marks } = await open();
    const isTaken = (init: KeyboardEventInit) => !fireEvent.keyDown(view, init);
    expect(isTaken({ key: 'ArrowLeft', altKey: true })).toBe(false); // back, while nothing is selected
    drag([130, 85], [70, 101]);
    expect(isTaken({ key: 'C', ctrlKey: true, shiftKey: true })).toBe(false);
    expect(isTaken({ key: 'ArrowRight', shiftKey: true, altKey: true })).toBe(false);
    expect(isTaken({ key: 'ArrowRight', shiftKey: true, metaKey: true })).toBe(false);
    expect(marks()).toBe(2);
    expect(written).toEqual([]);
  });

  it('asks again by itself for a page between that could not be read', async () => {
    failing.add('2');
    const { user } = await open();
    press(130, 101);
    fireEvent.pointerMove(page(1), { buttons: 1, clientX: 70, clientY: 1685 });
    await waitFor(() => expect(asked).toContain('3'));
    await act(async () => undefined);
    fireEvent.pointerUp(page(1), { clientX: 71, clientY: 1685 });
    await act(async () => undefined);
    expect(copyQuote()).toBeDisabled();
    failing.clear();
    await waitFor(() => expect(copyQuote()).toBeEnabled(), { timeout: 4000 });
    await user.click(copyQuote());
    expect(written).toHaveLength(1);
  });

  it('asks again at the same pace however often it was asked in between', async () => {
    failing.add('1');
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const { marks } = await open();
      press(130, 85);
      for (let move = 0; move < 10; move += 1) {
        fireEvent.pointerMove(page(1), { buttons: 1, clientX: 70, clientY: 101 + move });
        await act(async () => vi.advanceTimersByTimeAsync(10));
      }
      fireEvent.pointerUp(page(1), { clientX: 70, clientY: 101 });
      expect(marks()).toBe(0);
      failing.clear();
      const before = asked.length;
      await act(async () => vi.advanceTimersByTimeAsync(4000));
      expect(asked.slice(before)).toEqual(['1']); // once, not once for every failure
      expect(screen.queryByText(/not read yet/)).not.toBeInTheDocument(); // no longer true
    } finally {
      vi.useRealTimers();
    }
  });

  it('takes a page the server cannot read for one without text, and does not ask for it again', async () => {
    missing.add('1');
    try {
      await open();
      vi.useFakeTimers();
      drag([130, 85], [70, 101]);
      expect(screen.getByText(/No text was found on this page/)).toBeInTheDocument();
      await act(async () => vi.advanceTimersByTimeAsync(20000));
      expect(asked).toEqual(['1', '2']);
    } finally {
      missing.clear();
      vi.useRealTimers();
    }
  });

  it('puts a message away with Escape', async () => {
    const { view } = await open();
    drag([130, 885], [70, 901]);
    expect(screen.getByText(/No text was found/)).toBeInTheDocument();
    fireEvent.keyDown(view, { key: 'Escape' });
    expect(screen.queryByText(/No text was found/)).not.toBeInTheDocument();
  });

  it('keeps the word on a third click, and what Shift extended on a second', async () => {
    const { user, marks } = await open();
    fireEvent.doubleClick(page(1), { clientX: 70, clientY: 85 });
    press(70, 85);
    fireEvent.pointerUp(page(1), { clientX: 70, clientY: 85 });
    fireEvent.click(page(1), { detail: 3, clientX: 70, clientY: 85 });
    expect(marks()).toBe(1);
    press(130, 101, { shiftKey: true });
    fireEvent.doubleClick(page(1), { clientX: 130, clientY: 101, shiftKey: true });
    await user.click(copyQuote());
    expect(written).toEqual(['“Bags open here. Arms” (A paper, p. 1)']);
  });

  it('does not go to a number left in the page box when words are selected', async () => {
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = vi.fn();
    try {
      const { user } = await open();
      await user.type(screen.getByRole('textbox', { name: /^Page/ }), '3');
      press(130, 85);
      fireEvent.mouseDown(page(1), { button: 0 });
      expect(Element.prototype.scrollIntoView).not.toHaveBeenCalled();
      expect(screen.getByRole('textbox', { name: /^Page/ })).toHaveValue('1');
    } finally {
      Element.prototype.scrollIntoView = original;
    }
  });

  it('forgets the words of one paper when another is opened', async () => {
    const { rerender } = render(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/a" title="A" />);
    await waitFor(() => expect(asked).toEqual(['1', '2']));
    await act(async () => undefined);
    rerender(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/b" title="B" />);
    await act(async () => undefined);
    drag([130, 85], [70, 101]);
    expect(screen.queryByRole('button', { name: 'Copy quote' })).not.toBeInTheDocument();
  });

  it('says so when the browser does not allow copying', async () => {
    mayCopy = false;
    const { user } = await open();
    drag([130, 85], [70, 101]);
    await user.click(copyQuote());
    expect(await screen.findByRole('button', { name: 'Your browser did not allow copying' })).toBeInTheDocument();
  });
});
