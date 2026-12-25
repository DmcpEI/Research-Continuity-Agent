import { useEffect, useRef, useState } from 'react';
import { ApiError, getPageUrl, locatePassage, type PassagePlace } from '../../api/client';
import type { OpenPassage } from './openPassage';
import { SourceText } from './SourceText';

const NO_PLACE: PassagePlace = { pages: [], found: [] };

/** Where a passage stands in its PDF: null while looking, an error when the PDF cannot be shown. */
export function usePlace(sourceId: string, passage?: OpenPassage): PassagePlace | Error | null {
  const [place, setPlace] = useState<PassagePlace | Error | null>(null);

  useEffect(() => {
    let current = true;
    setPlace(null);
    if (!passage) {
      return;
    }
    locatePassage({ source_id: sourceId, text: passage.text, quote: passage.quote, page: passage.page })
      .then((found) => current && setPlace(found))
      .catch((reason: unknown) => current && setPlace(reason instanceof Error ? reason : new Error(String(reason))));
    return () => {
      current = false;
    };
  }, [sourceId, passage]);

  return place;
}

type PaperPagesProps = {
  sourceId: string;
  passage: OpenPassage;
  place: PassagePlace | Error | null;
};

/** The pages of a paper as pictures, open where a passage stands, with its words marked. */
export function PaperPages({ sourceId, passage, place }: PaperPagesProps) {
  const target = useRef<HTMLElement>(null);

  useEffect(() => {
    target.current?.scrollIntoView({ block: 'center' });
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

  const { pages, found } = place ?? NO_PLACE;
  const first = found[0]?.page ?? passage.page;
  return (
    <>
      <p className="source-note" role="status">
        {place === null
          ? 'Looking for the passage…'
          : found.length > 0
            ? `Marked on page ${found.map(({ page }) => page).join(' and ')} of ${pages.length}.`
            : 'This passage was not found in the PDF, so nothing is marked.'}
      </p>
      <div aria-label="Pages" className="paper-pages" role="region" tabIndex={0}>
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
              <img alt={`Page ${number}`} loading="lazy" src={getPageUrl(sourceId, number)} />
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
