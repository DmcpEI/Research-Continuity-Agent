import { type KeyboardEvent, type MouseEvent, type PointerEvent, type RefObject, useEffect, useRef, useState } from 'react';
import { ApiError, type ApiHighlight, getPageWords, type PageWord, type PassagePlace } from '../../api/client';
import { highlightAt, toSelection } from './highlights';
import {
  inOrder,
  isDirection,
  isSamePlace,
  nearestWord,
  type Place,
  selectedText,
  stepFrom,
  type WordSelection,
} from './wordSelection';

const START_WITHIN = 24; // points: a drag that begins further from any word is on a figure
const CLICK_WITHIN = 6;
const ASK_AGAIN_AFTER = 3000; // ms
const DRAG_FROM = 4; // pixels: less is a click

/** A point of the paper: the page from 1, and fractions of it. */
type Point = { page: number; x: number; y: number };
type Drag = { clientX: number; clientY: number; pointerId: number; start: Point; from?: Place; hasMoved: boolean };

type UseWordSelectionArgs = {
  sourceId: string;
  pages: PassagePlace['pages'];
  /** The page in view: its words and those of the pages beside it are read. */
  page: number;
  view: RefObject<HTMLElement | null>;
  highlights: readonly ApiHighlight[];
};

/** How the selection came: with the mouse the page stays put, with the others it follows. */
export type Arrival = 'mouse' | 'keyboard' | 'tag' | 'list';

/** The words selected on the pages of a paper, by mouse or keyboard. The browser's own selection
 * jumps by whole paragraphs between lines and columns; this one goes to the nearest word. */
export function useWordSelection({ sourceId, pages, page, view, highlights }: UseWordSelectionArgs) {
  const [words, setWords] = useState<Record<number, PageWord[]>>({});
  const [files, setFiles] = useState<string[]>([]); // that the words were read from: more than one when it was replaced
  const [selection, setSelection] = useState<WordSelection | null>(null);
  const [isDrawing, setIsDrawing] = useState(false);
  const [arrival, setArrival] = useState<Arrival>('mouse');
  // `until`: the page whose words make it untrue when they come.
  const [said, setSaid] = useState<{ text: string; until?: number }>({ text: '' });
  const setProblem = (text: string, until?: number) => setSaid({ text, until });
  const problem = said.until && words[said.until] ? '' : said.text;
  const asked = useRef(new Set<number>());
  const drag = useRef<Drag | null>(null);
  const [round, setRound] = useState(0);
  const askAgain = useRef<number | null>(null);
  // The last press, for the double click it may end: what it drew stays, and a finger selects nothing.
  const press = useRef({ hasMoved: false, isTouch: false, isOnBar: false });

  // Another passage or another answer of the server: other pages.
  useEffect(() => {
    drag.current = null;
    setSelection(null);
    setIsDrawing(false);
    setProblem('');
  }, [pages]);

  const last = pages.length;
  const wanted = [page, page + 1, page - 1];
  if (selection) {
    const [first, end] = inOrder(selection);
    for (let number = first.page; number <= end.page; number += 1) {
      wanted.push(number);
    }
  }
  const wantedKey = [...new Set(wanted)].filter((number) => number >= 1 && number <= last).join(' ');
  const read = (number: number) => {
    if (!asked.current.has(number)) {
      asked.current.add(number);
      getPageWords(sourceId, number)
        .then(({ words: found, file_version: file }) => {
          setWords((previous) => ({ ...previous, [number]: found }));
          setFiles((previous) => (!file || previous.includes(file) ? previous : [...previous, file]));
        })
        .catch((error) => {
          if (error instanceof ApiError && error.status === 404) {
            setWords((previous) => ({ ...previous, [number]: [] })); // damaged: it will not get better
            return;
          }
          asked.current.delete(number);
          // One round for all that failed; sooner when it is needed.
          askAgain.current ??= window.setTimeout(() => {
            askAgain.current = null;
            setRound((count) => count + 1);
          }, ASK_AGAIN_AFTER);
        });
    }
  };
  useEffect(() => {
    wantedKey.split(' ').filter(Boolean).map(Number).forEach(read);
  }, [sourceId, wantedKey, round]);

  /** The point under the pointer; beside or between the pages, the nearest of the nearest page. */
  const pointAt = (clientX: number, clientY: number): Point | null => {
    let nearest: (Point & { away: number }) | null = null;
    [...(view.current?.children ?? [])].forEach((element, index) => {
      const { left, top, width, height } = element.getBoundingClientRect();
      const away = Math.max(top - clientY, 0, clientY - top - height);
      if (width > 0 && height > 0 && (!nearest || away < nearest.away)) {
        nearest = { page: index + 1, x: (clientX - left) / width, y: (clientY - top) / height, away };
      }
    });
    return nearest;
  };

  const wordAt = (point: Point | null, within = Infinity): Place | null => {
    const found = point && nearestWord(words[point.page] ?? [], point.x, point.y, pages[point.page - 1]);
    return point && found && found.distance <= within ? { page: point.page, word: found.word } : null;
  };

  /** Why a page gives no words; one that is not read yet is asked for. */
  const explain = (number: number) => {
    if (!words[number]) {
      read(number);
      setProblem('The words of this page are not read yet. Try again in a moment.', number);
    } else if (words[number].length === 0) {
      setProblem('No text was found on this page (it may be a scan), so its words cannot be selected.');
    }
  };

  /** A highlight was opened at its first word, but goes on from its last, like words just selected. */
  const toGoOn = (now: WordSelection): WordSelection => {
    const [from, to] = inOrder(now);
    return now.opened ? { from, to } : now;
  };
  const moveTo = (to: Place) =>
    setSelection((previous) => {
      const now = previous && toGoOn(previous);
      return now && !isSamePlace(now.to, to) ? { from: now.from, to } : previous;
    });

  const drawTo = (clientX: number, clientY: number) => {
    const current = drag.current;
    if (!current) {
      return;
    }
    current.hasMoved ||= Math.hypot(clientX - current.clientX, clientY - current.clientY) >= DRAG_FROM;
    if (!current.hasMoved) {
      return;
    }
    press.current.hasMoved = true;
    if (!current.from) {
      const from = wordAt(current.start, START_WITHIN);
      if (!from) {
        explain(current.start.page);
        return;
      }
      setProblem('');
      current.from = from;
      setIsDrawing(true);
      setSelection({ from, to: from });
    }
    const point = pointAt(clientX, clientY);
    const to = wordAt(point);
    if (to) {
      moveTo(to);
    } else if (point && !words[point.page]) {
      read(point.page);
    }
  };
  const latestDrawTo = useRef(drawTo);
  latestDrawTo.current = drawTo;

  // Held over or under the pages, they scroll on.
  const pointer = useRef({ x: 0, y: 0 });
  useEffect(() => {
    if (!isDrawing) {
      return;
    }
    const timer = window.setInterval(() => {
      const element = view.current;
      if (element) {
        const { top, bottom } = element.getBoundingClientRect();
        const { x, y } = pointer.current;
        const over = Math.min(y - top, 0) + Math.max(y - bottom, 0);
        if (over !== 0) {
          element.scrollTop += Math.max(-40, Math.min(40, over / 2));
          latestDrawTo.current(x, y);
        }
      }
    }, 50);
    return () => window.clearInterval(timer);
  }, [isDrawing, view]);

  const isOnBar = (target: EventTarget) => target instanceof Element && target.closest('.selection-bar, .highlight-tag') !== null;

  const end = () => {
    drag.current = null;
    setIsDrawing(false);
  };
  const pickWord = (event: MouseEvent<HTMLElement>) => {
    // Shift extends what there is, also on a second click.
    if (isOnBar(event.target) || event.shiftKey || press.current.hasMoved || press.current.isTouch) {
      return;
    }
    const point = pointAt(event.clientX, event.clientY);
    const word = wordAt(point, CLICK_WITHIN);
    if (word) {
      setSelection({ from: word, to: word });
    } else if (point) {
      explain(point.page);
    }
  };
  /** Opens a highlight. The end that "moves" is its first word: its tag is beside that. */
  const show = ({ id, place }: ApiHighlight, how: Arrival) => {
    if (place) {
      const { from, to } = toSelection(place);
      setProblem('');
      setArrival(how);
      setSelection({ from: to, to: from, opened: id });
    }
  };
  const openHighlight = (event: MouseEvent<HTMLElement>) => {
    // Also when the button was pressed in a note, and let go over the page.
    if (isOnBar(event.target) || event.shiftKey || press.current.hasMoved || press.current.isOnBar) {
      return;
    }
    const word = wordAt(pointAt(event.clientX, event.clientY), CLICK_WITHIN);
    const marked = word && highlightAt(word, highlights);
    if (marked) {
      show(marked, 'mouse');
    } else if (press.current.isTouch) {
      setSelection(null); // a finger that presses selects nothing, so nothing has closed the card yet
    }
  };
  const isOwn = ({ pointerId }: PointerEvent) => drag.current?.pointerId === pointerId;
  const endOwn = (event: PointerEvent) => isOwn(event) && end();

  const handlers = {
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      const isInPage = event.target instanceof Element && event.target.closest('.paper-page') !== null;
      press.current = { hasMoved: false, isTouch: event.pointerType === 'touch', isOnBar: isOnBar(event.target) };
      // A finger scrolls; the scrollbars and the bar are not the page.
      if (event.button !== 0 || event.pointerType === 'touch' || !isInPage || isOnBar(event.target)) {
        return;
      }
      setProblem('');
      setArrival('mouse');
      const start = pointAt(event.clientX, event.clientY);
      if (event.shiftKey && selection) {
        const word = wordAt(start);
        if (word) {
          moveTo(word);
        } else if (start) {
          explain(start.page);
        }
        return;
      }
      setSelection(null);
      if (start) {
        drag.current = { clientX: event.clientX, clientY: event.clientY, pointerId: event.pointerId, start, hasMoved: false };
        event.currentTarget.setPointerCapture?.(event.pointerId);
      }
    },
    onPointerMove: (event: PointerEvent<HTMLElement>) => {
      if (!isOwn(event)) {
        return;
      }
      if ((event.buttons & 1) === 0) {
        end(); // let go where the page could not see it, as over a menu of the system
      } else {
        pointer.current = { x: event.clientX, y: event.clientY };
        drawTo(event.clientX, event.clientY);
      }
    },
    onPointerUp: (event: PointerEvent<HTMLElement>) => {
      if (isOwn(event)) {
        drawTo(event.clientX, event.clientY); // the browser may leave out the last moves of a quick one
        end();
      }
    },
    onPointerCancel: endOwn,
    onLostPointerCapture: endOwn,
    onMouseDown: (event: MouseEvent<HTMLElement>) => {
      const isInPage = event.target instanceof Element && event.target.closest('.paper-page') !== null;
      if (event.button === 0 && isInPage && !isOnBar(event.target)) {
        event.preventDefault(); // no dragging of the picture; the keys go to the pages all the same
        view.current?.focus({ preventScroll: true });
      }
    },
    onDoubleClick: pickWord,
    // A third press has cleared the word that the second one picked.
    onClick: (event: MouseEvent<HTMLElement>) => {
      if (event.detail > 2) {
        pickWord(event);
      } else if (event.detail === 1) {
        openHighlight(event);
      }
    },
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      const { key } = event;
      if (key === 'Escape' && (selection || problem)) {
        event.preventDefault();
        setProblem('');
        setSelection(null);
        // The button pressed may be going with it: back to the tag it was opened from, or the pages.
        const tag = view.current?.querySelector<HTMLElement>('.highlight-tag[aria-expanded="true"]');
        (tag ?? view.current)?.focus({ preventScroll: true });
      } else if (event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLInputElement) {
        return; // the keys are for what is typed
      } else if (key.toLowerCase() === 'c' && (event.metaKey || event.ctrlKey) && !event.shiftKey && selection) {
        const text = selectedText(words, selection);
        if (text !== null) {
          event.preventDefault();
          const refused = () => setProblem('Your browser did not allow copying.');
          if (navigator.clipboard) {
            navigator.clipboard.writeText(text).catch(refused);
          } else {
            refused(); // plain http from another machine
          }
        }
      } else if (isDirection(key) && event.shiftKey !== event.altKey && !event.metaKey && !event.ctrlKey) {
        if (!selection && event.altKey) {
          return; // nothing to move: Alt and an arrow go back and forward in the browser
        }
        event.preventDefault();
        setProblem('');
        setArrival('keyboard');
        view.current?.focus({ preventScroll: true }); // the button pressed goes when a card becomes a bar
        if (!selection) {
          const first = firstInView();
          if (first) {
            setSelection({ from: first, to: first });
          } else {
            explain(page);
          }
          return;
        }
        if (!words[toGoOn(selection).to.page]) {
          explain(toGoOn(selection).to.page);
          return;
        }
        const now = toGoOn(selection);
        const to = stepFrom(now.to, key, words, pages);
        setSelection({ from: event.shiftKey ? now.from : to, to });
      }
    },
  };

  /** The first word of the page in view that is not scrolled past. */
  const firstInView = (): Place | null => {
    const element = view.current?.children[page - 1];
    const box = element?.getBoundingClientRect();
    const top = box && box.height > 0 && view.current ? (view.current.getBoundingClientRect().top - box.top) / box.height : 0;
    const own = words[page] ?? [];
    const seen = own.findIndex(({ boxes }) => boxes[0].y >= top);
    return own.length > 0 ? { page, word: Math.max(seen, 0) } : null;
  };

  return { words, files, selection, isDrawing, arrival, problem, handlers, show };
}
