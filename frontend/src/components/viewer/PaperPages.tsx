import { type CSSProperties, type FocusEvent, type FormEvent, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ApiError, getPages, getPageUrl, locatePassage, type PassagePlace } from '../../api/client';
import type { OpenPassage } from './openPassage';
import { SourceText } from './SourceText';

const NO_PLACE: PassagePlace = { pages: [], found: [] };
const ZOOMS = [1, 1.25, 1.5, 2, 3];
const WIDEST_AT_100 = 960; // as .paper-page in the stylesheet: 10 pt text is then 16 px

let lastZoom = 1; // kept for the next paper

/** The pages of a paper, and where a passage stands in it: null while looking, an error when the PDF
 * cannot be shown. */
export function usePlace(sourceId: string, hasPages: boolean, passage?: OpenPassage): PassagePlace | Error | null {
  const [place, setPlace] = useState<PassagePlace | Error | null>(null);

  useEffect(() => {
    let current = true;
    setPlace(null);
    if (!hasPages) {
      return;
    }
    (passage
      ? locatePassage({ source_id: sourceId, text: passage.text, quote: passage.quote, page: passage.page })
      : getPages(sourceId)
    )
      .then((found) => current && setPlace(found))
      .catch((reason: unknown) => current && setPlace(reason instanceof Error ? reason : new Error(String(reason))));
    return () => {
      current = false;
    };
  }, [sourceId, hasPages, passage]);

  return place;
}

/** The point of the paper in the middle of the view: a page, and how far down and across it. */
type Spot = { page: number; down: number; across: number };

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
      }
    : null;
}

function showSpot(view: HTMLElement, { page: index, down, across }: Spot) {
  const page = view.children[index] as HTMLElement | undefined;
  if (page) {
    view.scrollTop = page.offsetTop + down * page.offsetHeight - view.clientHeight / 2;
    view.scrollLeft = page.offsetLeft + across * page.offsetWidth - view.clientWidth / 2;
  }
}

/** The page that takes most of the view. Of several whole ones: the one gone to, the last at the end
 * of the paper, else the first. */
function pageInView(view: HTMLElement, goneTo: number): number {
  const bottom = view.scrollTop + view.clientHeight;
  const shown = ([...view.children] as HTMLElement[]).map(
    ({ offsetTop, offsetHeight }) => Math.min(bottom, offsetTop + offsetHeight) - Math.max(view.scrollTop, offsetTop),
  );
  const most = Math.max(...shown) - 1; // a pixel of rounding
  if (shown[goneTo - 1] >= most) {
    return goneTo;
  }
  const isAtEnd = view.scrollTop > 0 && bottom >= view.scrollHeight - 1;
  return isAtEnd && shown[shown.length - 1] >= most ? shown.length : shown.findIndex((part) => part >= most) + 1;
}

type PaperPagesProps = {
  sourceId: string;
  passage?: OpenPassage;
  place: PassagePlace | Error | null;
};

/** The pages of a paper as pictures; with a passage, open where it stands, with its words marked. */
export function PaperPages({ sourceId, passage, place }: PaperPagesProps) {
  const view = useRef<HTMLDivElement>(null);
  const target = useRef<HTMLElement>(null);
  const spot = useRef<Spot | null>(null);
  const goneTo = useRef(0);
  const width = useRef(0); // of the view, when the spot was last taken or shown
  const [zoom, setZoom] = useState(lastZoom);
  const [viewWidth, setViewWidth] = useState(0);
  const [inView, setInView] = useState(1);
  const [typed, setTyped] = useState<string | null>(null);

  const isShown = !(place instanceof Error);
  const { pages, found } = place instanceof Error || place === null ? NO_PLACE : place;
  const first = found[0]?.page ?? passage?.page ?? 1;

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
    goneTo.current = 0;
    if (view.current) {
      view.current.scrollTop = 0;
    }
    if (passage) {
      target.current?.scrollIntoView({ block: 'center', inline: 'center' });
    }
    setInView(1);
    handleScroll();
  }, [place]);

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
    if (view.current && view.current.clientHeight > 0 && (!width.current || width.current === view.current.clientWidth)) {
      spot.current = spotInView(view.current);
      setInView(pageInView(view.current, goneTo.current));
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
      const page = Math.min(number, pages.length);
      goneTo.current = page;
      view.current?.children[page - 1]?.scrollIntoView({ block: 'start' });
      handleScroll(); // also when it was in view already, and nothing scrolled
    }
    setTyped(null);
  };

  const sharpness = (width: number) =>
    Math.min(4, Math.max(2, Math.ceil((Math.min(viewWidth, WIDEST_AT_100) * zoom * window.devicePixelRatio) / width)));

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
              onFocus={(event) => event.target.select()}
              value={typed ?? (pages.length > 0 ? inView : '')}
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
        {place === null
          ? passage
            ? 'Looking for the passage…'
            : 'Opening the paper…'
          : !passage
            ? ''
            : found.length > 0
              ? `Marked on page ${found.map(({ page }) => page).join(' and ')} of ${pages.length}.`
              : 'This passage was not found in the PDF, so nothing is marked.'}
      </p>
      <div
        aria-label="Pages"
        className="paper-pages"
        onScroll={handleScroll}
        ref={view}
        role="region"
        style={{ '--zoom': zoom } as CSSProperties}
        tabIndex={0}
      >
        {pages.map(({ width, height }, index) => {
          const number = index + 1;
          const boxes = found.find(({ page }) => page === number)?.boxes ?? [];
          return (
            <figure
              className="paper-page"
              key={number}
              ref={number === first && boxes.length === 0 ? target : undefined}
              style={{ aspectRatio: `${width} / ${height}` }}
            >
              <img alt={`Page ${number}`} loading="lazy" src={getPageUrl(sourceId, number, sharpness(width))} />
              {boxes.map((box, boxIndex) => (
                <span
                  className="page-mark"
                  key={boxIndex}
                  ref={number === first && boxIndex === 0 ? target : undefined}
                  style={{
                    left: `${box.x * 100}%`,
                    top: `${box.y * 100}%`,
                    width: `${box.width * 100}%`,
                    height: `${box.height * 100}%`,
                  }}
                />
              ))}
            </figure>
          );
        })}
      </div>
    </>
  );
}
