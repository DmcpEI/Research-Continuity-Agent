import type { CSSProperties } from 'react';
import type { ApiHighlight } from '../../api/client';
import { labelOf, tagsOf, useLabels } from '../../hooks/useLabels';
import { toSelection } from './highlights';
import { selectedBoxes, toStyle, type WordsByPage } from './wordSelection';

const TAG = 26; // pixels: a tag and the room under it

type PageHighlightsProps = {
  page: number;
  size: { width: number; height: number };
  /** How high the page is shown, in pixels; 0 when that is not known yet. */
  shownHeight: number;
  words: WordsByPage;
  highlights: readonly ApiHighlight[];
  openId?: string;
  onOpen: (highlight: ApiHighlight) => void;
};

/** The marked words of a page. The letter in the margin says the kind without its colour, and opens it. */
export function PageHighlights({ page, size, shownHeight, words, highlights, openId, onOpen }: PageHighlightsProps) {
  const labels = useLabels();
  const tags = tagsOf(labels.highlight);
  const gap = shownHeight ? TAG / shownHeight : 0.03;
  const lowest = { left: -1, right: -1 }; // the last tag on each side: the next one goes under it
  return highlights.map((highlight) => {
    const { id, kind, note, text, place } = highlight;
    const boxes = place ? selectedBoxes(page, words, toSelection(place), size) : [];
    if (!place || boxes.length === 0) {
      return null;
    }
    const side = boxes[0].x < 0.5 ? 'left' : 'right';
    const top = Math.max(boxes[0].y, lowest[side] + gap);
    const isFirstPage = place.first_page === page;
    if (isFirstPage) {
      lowest[side] = top;
    }
    const { name = 'Highlight', colour } = labelOf(labels, 'highlight', kind) ?? {};
    const start = text.length > 60 ? `${text.slice(0, 60)}…` : text;
    return (
      <span key={id}>
        {boxes.map((box, index) => (
          <span className={`page-highlight is-${colour}${id === openId ? ' is-open' : ''}`} key={index} style={toStyle(box)} />
        ))}
        {isFirstPage ? (
          <button
            aria-expanded={id === openId}
            aria-label={`${name}: “${start}”${note.trim() ? ', with a note' : ''}`}
            className={`highlight-tag is-${colour}${note.trim() ? ' has-note' : ''}`}
            onClick={() => onOpen(highlight)}
            style={{ [side]: 0, top: `${top * 100}%` } as CSSProperties}
            title={`${name}${note.trim() ? ': ' + note.trim().slice(0, 200) : ''}`}
            type="button"
          >
            {tags[kind] ?? name[0]}
          </button>
        ) : null}
      </span>
    );
  });
}
