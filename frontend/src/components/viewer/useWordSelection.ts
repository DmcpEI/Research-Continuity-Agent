import { type KeyboardEvent, type MouseEvent, type PointerEvent, type RefObject, useEffect, useRef, useState } from 'react';
import { getPageWords, type PageWord, type PassagePlace } from '../../api/client';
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
const DRAG_FROM = 4; // pixels: less is a click

/** A point of the paper: the page from 1, and fractions of it. */
type Point = { page: number; x: number; y: number };
type Drag = { clientX: number; clientY: number; start: Point; from?: Place; hasMoved: boolean };

type UseWordSelectionArgs = {
  sourceId: string;
  pages: PassagePlace['pages'];
  /** The page in view: its words and those of the pages beside it are read. */
  page: number;
  view: RefObject<HTMLElement | null>;
};

/** The words selected on the pages of a paper, by mouse or keyboard. The browser's own selection
 * jumps by whole paragraphs between lines and columns; this one goes to the nearest word. */
export function useWordSelection({ sourceId, pages, page, view }: UseWordSelectionArgs) {
  const [words, setWords] = useState<Record<number, PageWord[]>>({});
  const [selection, setSelection] = useState<WordSelection | null>(null);
  const [isDrawing, setIsDrawing] = useState(false);
  const [isByKeyboard, setIsByKeyboard] = useState(false);
  const [problem, setProblem] = useState('');
  const asked = useRef(new Set<number>());
  const drag = useRef<Drag | null>(null);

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
        .then((found) => setWords((previous) => ({ ...previous, [number]: found })))
        .catch(() => asked.current.delete(number)); // asked for again when it is next needed
    }
  };
  useEffect(() => {
    wantedKey.split(' ').filter(Boolean).map(Number).forEach(read);
  }, [sourceId, wantedKey]);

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

  const moveTo = (to: Place) =>
    setSelection((previous) => (previous && !isSamePlace(previous.to, to) ? { from: previous.from, to } : previous));

  const drawTo = (clientX: number, clientY: number) => {
    const current = drag.current;
    if (!current) {
      return;
    }
    current.hasMoved ||= Math.hypot(clientX - current.clientX, clientY - current.clientY) >= DRAG_FROM;
    if (!current.hasMoved) {
      return;
    }
    if (!current.from) {
      const from = wordAt(current.start, START_WITHIN);
      if (!from) {
        const found = words[current.start.page];
        if (!found) {
          read(current.start.page);
        }
        setProblem(
          found === undefined
            ? 'The words of this page are not read yet. Try again in a moment.'
            : found.length === 0
              ? 'This page is a picture without text, so its words cannot be selected.'
              : '',
        );
        return;
      }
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

  const isOnBar = (target: EventTarget) => target instanceof Element && target.closest('.selection-bar') !== null;

  const end = () => {
    drag.current = null;
    setIsDrawing(false);
  };

  const handlers = {
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      const isInPage = event.target instanceof Element && event.target.closest('.paper-page') !== null;
      // A finger scrolls; the scrollbars and the bar are not the page.
      if (event.button !== 0 || event.pointerType === 'touch' || !isInPage || isOnBar(event.target)) {
        return;
      }
      setProblem('');
      setIsByKeyboard(false);
      const start = pointAt(event.clientX, event.clientY);
      const word = event.shiftKey && selection ? wordAt(start) : null;
      if (word) {
        moveTo(word);
        return;
      }
      setSelection(null);
      if (start) {
        drag.current = { clientX: event.clientX, clientY: event.clientY, start, hasMoved: false };
        event.currentTarget.setPointerCapture?.(event.pointerId);
      }
    },
    onPointerMove: (event: PointerEvent<HTMLElement>) => {
      if (drag.current) {
        pointer.current = { x: event.clientX, y: event.clientY };
        drawTo(event.clientX, event.clientY);
      }
    },
    onPointerUp: (event: PointerEvent<HTMLElement>) => {
      drawTo(event.clientX, event.clientY); // the browser may leave out the last moves of a quick one
      end();
    },
    onPointerCancel: end,
    onMouseDown: (event: MouseEvent<HTMLElement>) => {
      const isInPage = event.target instanceof Element && event.target.closest('.paper-page') !== null;
      if (event.button === 0 && isInPage && !isOnBar(event.target)) {
        event.preventDefault(); // no dragging of the picture; the keys go to the pages all the same
        view.current?.focus({ preventScroll: true });
      }
    },
    onDoubleClick: (event: MouseEvent<HTMLElement>) => {
      const word = isOnBar(event.target) ? null : wordAt(pointAt(event.clientX, event.clientY), CLICK_WITHIN);
      if (word) {
        setSelection({ from: word, to: word });
      }
    },
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      const { key } = event;
      if (key === 'Escape' && selection) {
        event.preventDefault();
        setSelection(null);
        view.current?.focus({ preventScroll: true }); // the button pressed may be going with it
      } else if (key.toLowerCase() === 'c' && (event.metaKey || event.ctrlKey) && !event.shiftKey && selection) {
        const text = selectedText(words, selection);
        if (text !== null) {
          event.preventDefault();
          navigator.clipboard
            ?.writeText(text)
            .catch(() => setProblem('Your browser did not allow copying.'));
        }
      } else if (isDirection(key) && event.shiftKey !== event.altKey && !event.metaKey && !event.ctrlKey) {
        event.preventDefault();
        setProblem('');
        setIsByKeyboard(true);
        if (!selection) {
          const first = firstInView();
          if (first) {
            setSelection({ from: first, to: first });
          } else if (words[page]?.length === 0) {
            setProblem('This page is a picture without text, so its words cannot be selected.');
          }
          return;
        }
        const to = stepFrom(selection.to, key, words, pages);
        setSelection({ from: event.shiftKey ? selection.from : to, to });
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

  return { words, selection, isDrawing, isByKeyboard, problem, handlers };
}
