import { type CSSProperties, type FocusEvent, type FormEvent, type SyntheticEvent, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { ApiError, type ApiHighlight, getPages, getPageUrl, locatePassage, type PassagePlace, type SelectedWords } from '../../api/client';
import { highlightOf, noteKey, useHighlights } from './highlights';
import type { OpenPassage } from './openPassage';
import { PageHighlights } from './PageHighlights';
import { keepSpot, keptSpot, type Spot } from './readingPlace';
import { SelectionBar } from './SelectionBar';
import { UnsavedNotes } from '../paper/UnsavedNotes';
import { useUnsavedNotes } from '../paper/useNotes';
import { SourceText } from './SourceText';
import { useWordSelection } from './useWordSelection';
import { selectedBoxes, toStyle } from './wordSelection';

const NO_PLACE: PassagePlace = { pages: [], found: [] };
const NO_HIGHLIGHTS: ApiHighlight[] = [];
const ZOOMS = [1, 1.25, 1.5, 2, 3];
const WIDEST_AT_100 = 960; // as .paper-page in the stylesheet: 10 pt text is then 16 px

let lastZoom = 1; // kept for the next paper

/** The pages of a paper, and where a passage stands in it: null while looking, an error when the PDF
 * cannot be shown. */
export function usePlace(sourceId: string, hasPages: boolean, passage?: OpenPassage): PassagePlace | Error | null {
  const [answer, setAnswer] = useState<{ sourceId: string; passage?: OpenPassage; place: PassagePlace | Error }>();

  useEffect(() => {
    let current = true;
    const setPlace = (place: PassagePlace | Error) => current && setAnswer({ sourceId, passage, place });
    setAnswer(undefined);
    if (!hasPages) {
      return;
    }
    (passage
      ? locatePassage({ source_id: sourceId, text: passage.text, quote: passage.quote, page: passage.page })
      : getPages(sourceId)
    )
      .then(setPlace)
      .catch((reason: unknown) => setPlace(reason instanceof Error ? reason : new Error(String(reason))));
    return () => {
      current = false;
    };
  }, [sourceId, hasPages, passage]);

  // Never the pages of the paper before, not even for the one render until the effect has run.
  return hasPages && answer?.sourceId === sourceId && answer.passage === passage ? answer.place : null;
}

function spotInView(view: HTMLElement): Spot | null {
  const middle = view.scrollTop + view.clientHeight / 2;
  const pages = [...view.children] as HTMLElement[];
  const at = pages.findIndex((page) => page.offsetTop + page.offsetHeight >= middle);
  const page = pages[at < 0 ? pages.length - 1 : at];
  return page && page.offsetHeight > 0
    ? {
        page: pages.indexOf(page),
        down: (middle - page.offsetTop) / page.offsetHeight,
        across: (view.scrollLeft + view.clientWidth / 2 - page.offsetLeft) / page.offsetWidth,
        isTop: view.scrollTop <= 0,
      }
    : null;
}

function showSpot(view: HTMLElement, { page: index, down, across, isTop }: Spot) {
  const page = view.children[index] as HTMLElement | undefined;
  if (page) {
    view.scrollTop = isTop ? 0 : page.offsetTop + down * page.offsetHeight - view.clientHeight / 2;
    view.scrollLeft = page.offsetLeft + across * page.offsetWidth - view.clientWidth / 2;
  }
}

/** The page that takes most of the view; the one gone to while it is whole in view. Of several that
 * take as much: the last at the end of the paper, else the first. */
function pageInView(view: HTMLElement, goneTo: number): number {
  const bottom = view.scrollTop + view.clientHeight;
  const pages = [...view.children] as HTMLElement[];
  const shown = pages.map(
    ({ offsetTop, offsetHeight }) => Math.min(bottom, offsetTop + offsetHeight) - Math.max(view.scrollTop, offsetTop),
  );
  const most = Math.max(...shown) - 1; // a pixel of rounding
  const asked = pages[goneTo - 1];
  if (asked && shown[goneTo - 1] >= Math.min(most, asked.offsetHeight - 1)) {
    return goneTo;
  }
  const isAtEnd = view.scrollTop > 0 && bottom >= view.scrollHeight - 1;
  return isAtEnd && shown[shown.length - 1] >= most ? shown.length : shown.findIndex((part) => part >= most) + 1;
}

type PaperPagesProps = {
  sourceId: string;
  title?: string;
  passage?: OpenPassage;
  /** A highlight to open. */
  mark?: ApiHighlight | null;
  place: PassagePlace | Error | null;
  /** The page in view, from 1. */
  page: number;
  onPage: (page: number) => void;
  onAsk?: (words: SelectedWords) => void;
};

/** The pages of a paper as pictures; with a passage, open where it stands, with its words marked. */
export function PaperPages({ sourceId, title, passage, mark, place, page, onPage, onAsk }: PaperPagesProps) {
  const view = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLInputElement>(null);
  const target = useRef<HTMLElement>(null);
  const spot = useRef<Spot | null>(null);
  const goneTo = useRef(0);
  // The reader moved the pages, not a passage or a highlight that was opened: that place is kept.
  const isReading = useRef(false);
  const startReading = (event?: SyntheticEvent) => {
    // Pressing or typing in the card of a highlight is not reading on.
    if (!(event?.target instanceof Element && event.target.closest('.selection-bar, .highlight-tag'))) {
      isReading.current = true;
    }
  };
  const width = useRef(0); // of the view, when the spot was last taken or shown
  const [zoom, setZoom] = useState(lastZoom);
  const [viewWidth, setViewWidth] = useState(0);
  const [typed, setTyped] = useState<string | null>(null);

  const isShown = !(place instanceof Error);
  const { pages, found } = place instanceof Error || place === null ? NO_PLACE : place;
  const first = found[0]?.page ?? passage?.page ?? 1;
  const helpId = useId();
  const { data, isFetching } = useHighlights(sourceId);
  // The words read here and the places of the highlights have to be of one and the same file.
  const [isReplaced, setIsReplaced] = useState(false);
  const highlights = isReplaced ? NO_HIGHLIGHTS : (data?.highlights ?? NO_HIGHLIGHTS);
  const picked = useWordSelection({ sourceId, pages, page, view, highlights });
  const files = new Set([...picked.files, ...(data?.file_version && picked.files.length > 0 ? [data.file_version] : [])]);
  if (isReplaced !== files.size > 1) {
    setIsReplaced(files.size > 1);
  }
  const unsaved = useUnsavedNotes();
  const openId = picked.selection ? highlightOf(picked.selection, highlights)?.id : undefined;

  // What is read stays where it is when the pages change size: with the zoom, or with the panel.
  useLayoutEffect(() => {
    if (view.current && spot.current) {
      showSpot(view.current, spot.current);
    }
  }, [zoom]);

  useEffect(() => {
    const element = view.current;
    if (!element || typeof ResizeObserver === 'undefined') {
      return;
    }
    const observer = new ResizeObserver(() => {
      width.current = element.clientWidth;
      setViewWidth(element.clientWidth);
      if (spot.current) {
        showSpot(element, spot.current);
      }
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [isShown]);

  useEffect(() => {
    spot.current = null;
    goneTo.current = first;
    isReading.current = false;
    const left = passage || pages.length === 0 ? null : keptSpot(sourceId);
    if (view.current) {
      view.current.scrollTop = 0;
      view.current.scrollLeft = 0;
      width.current = view.current.clientWidth; // the pages can bring a scrollbar that takes room
      if (passage && target.current) {
        // Words wider than the view are read from their start.
        const isWider = target.current.offsetWidth > view.current.clientWidth;
        target.current.scrollIntoView({ block: 'center', inline: isWider ? 'start' : 'center' });
      } else if (left) {
        goneTo.current = 0;
        showSpot(view.current, left);
      }
    }
    onPage(first);
    handleScroll();
  }, [place]);

  useEffect(() => {
    if (mark && pages.length > 0) {
      isReading.current = false;
      picked.show(mark, 'list');
    }
  }, [place, mark]);

  // The next number typed replaces the one shown, also right after a jump.
  useLayoutEffect(() => {
    if (typed === null && document.activeElement === box.current) {
      box.current?.select();
    }
  }, [page, typed]);

  if (place instanceof Error) {
    const gone = place instanceof ApiError && place.status === 404;
    return (
      <SourceText
        note={`The PDF of this paper ${gone ? 'is not where RCA read it' : 'could not be shown'}. This is the text RCA kept from it.`}
        passage={passage}
        sourceId={sourceId}
      />
    );
  }

  function handleScroll() {
    // In a view that has just changed width the browser moved the pages, not the reader.
    const isSettled = !width.current || width.current === view.current?.clientWidth;
    if (view.current?.firstChild && view.current.clientHeight > 0 && isSettled) {
      spot.current = spotInView(view.current);
      onPage(pageInView(view.current, goneTo.current));
      if (spot.current && isReading.current) {
        keepSpot(sourceId, spot.current);
      }
    }
  }

  const handleZoom = (step: 1 | -1) => {
    const next = ZOOMS[ZOOMS.indexOf(zoom) + step];
    if (next) {
      lastZoom = next;
      setZoom(next);
    }
  };

  const handleGoTo = (event: FormEvent | FocusEvent) => {
    event.preventDefault();
    const number = Number.parseInt(typed ?? '', 10);
    if (number > 0) {
      startReading();
      goneTo.current = Math.min(number, pages.length);
      view.current?.children[goneTo.current - 1]?.scrollIntoView({ block: 'start' });
      handleScroll(); // also when it was in view already, and nothing scrolled
    }
    setTyped(null);
  };

  const shownWidth = Math.min(viewWidth, WIDEST_AT_100) * zoom;
  const sharpness = (width: number) =>
    Math.min(4, Math.max(2, Math.ceil((shownWidth * window.devicePixelRatio) / width)));

  return (
    <>
      <div className="paper-bar">
        <form onSubmit={handleGoTo}>
          <label>
            Page{' '}
            <input
              autoComplete="off"
              disabled={pages.length === 0}
              inputMode="numeric"
              onBlur={handleGoTo}
              onChange={(event) => setTyped(event.target.value)}
              onClick={() => typed === null && box.current?.select()}
              onFocus={(event) => event.target.select()}
              onKeyDown={(event) => event.key === 'Escape' && setTyped(null)}
              ref={box}
              value={typed ?? (pages.length > 0 ? page : '')}
            />
          </label>{' '}
          of {pages.length || '…'}
        </form>
        <div aria-label="Zoom" className="paper-zoom" role="group">
          <button aria-disabled={zoom === ZOOMS[0]} aria-label="Zoom out" onClick={() => handleZoom(-1)} type="button">
            −
          </button>
          <output>{Math.round(zoom * 100)}%</output>
          <button aria-disabled={zoom === ZOOMS[ZOOMS.length - 1]} aria-label="Zoom in" onClick={() => handleZoom(1)} type="button">
            +
          </button>
        </div>
      </div>
      <p className="source-note" role="status">
        {isReplaced && !isFetching
          ? 'The PDF of this paper has changed since it was opened here. Close it and open it again to see your highlights.'
          : place === null
          ? passage
            ? 'Looking for the passage…'
            : 'Opening the paper…'
          : !passage
            ? ''
            : found.length > 0
              ? `Marked on page ${found.map((place) => place.page).join(' and ')} of ${pages.length}.`
              : 'This passage was not found in the PDF, so nothing is marked.'}
      </p>
      <UnsavedNotes
        notes={unsaved.filter(({ target }) => target.sourceId === sourceId && target.what === 'words' && target.key !== noteKey(openId))}
      />
      <p className="selection-problem" role="status">
        {picked.problem}
      </p>
      <p hidden id={helpId}>
        Shift and an arrow key select words, Alt and an arrow key move the selection, Escape clears it.
      </p>
      <div
        aria-describedby={helpId}
        aria-label="Pages"
        className="paper-pages"
        {...picked.handlers}
        onKeyDownCapture={startReading}
        onPointerDownCapture={(event) => {
          startReading(event);
          setTyped(null); // reading here: the number must not take the page away
        }}
        onScroll={() => {
          setTyped(null); // reading on: a number left in the box must not pull back later
          handleScroll();
        }}
        onTouchMove={startReading}
        onWheel={startReading}
        ref={view}
        role="region"
        style={{ '--zoom': zoom } as CSSProperties}
        tabIndex={0}
      >
        {pages.map(({ width, height }, index) => {
          const number = index + 1;
          const boxes = found.find((place) => place.page === number)?.boxes ?? [];
          return (
            <figure
              className="paper-page"
              key={number}
              ref={number === first && boxes.length === 0 ? target : undefined}
              style={{ aspectRatio: `${width} / ${height}` }}
            >
              <img alt={`Page ${number}`} draggable={false} loading="lazy" src={getPageUrl(sourceId, number, sharpness(width))} />
              {boxes.map((box, boxIndex) => (
                <span
                  className="page-mark"
                  key={boxIndex}
                  ref={number === first && boxIndex === 0 ? target : undefined}
                  style={toStyle(box)}
                />
              ))}
              <PageHighlights
                highlights={highlights}
                onOpen={(highlight) => picked.show(highlight, 'tag')}
                openId={openId}
                page={number}
                shownHeight={(shownWidth * height) / width}
                size={{ width, height }}
                words={picked.words}
              />
              {picked.selection && !openId
                ? selectedBoxes(number, picked.words, picked.selection, { width, height }).map((box, boxIndex) => (
                    <span className="page-selection" key={boxIndex} style={toStyle(box)} />
                  ))
                : null}
              {picked.selection?.to.page === number && !picked.isDrawing ? (
                <SelectionBar
                  arrival={picked.arrival}
                  highlights={highlights}
                  onAsk={onAsk}
                  selection={picked.selection}
                  sourceId={sourceId}
                  title={title}
                  words={picked.words}
                />
              ) : null}
            </figure>
          );
        })}
      </div>
    </>
  );
}
