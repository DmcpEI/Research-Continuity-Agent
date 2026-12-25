import { type ComponentProps, type ReactNode, useCallback, useId, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { type CitedText, MARKER_TOKEN } from './citations';
import type { OpenSource } from '../viewer/openPassage';
import { PassageNotes } from './PassageNotes';

type CitedAnswerProps = {
  cited: CitedText;
  onOpenSource?: OpenSource;
  /** Set when the passages stand in the panel beside the page; without it they stand under the text. */
  onShowPassage?: (marker: number) => void;
  id?: string; // of the answer, so that the panel finds its markers
  children?: ReactNode; // what stands above the text
  footer?: ReactNode;
};

export const toMarkerId = (answerId: string, marker: number) => `${answerId}marker-${marker}`;

type MarkdownNode = {
  type: string;
  value?: string;
  data?: { hName: string; hProperties: Record<string, string> };
  children?: MarkdownNode[];
};

/** Turns each marker token into a <cite>, which an answer's own Markdown has no way to write. */
function remarkMarkers() {
  const split = (value: string): MarkdownNode[] =>
    value.split(MARKER_TOKEN).map((part, index, parts) =>
      index % 2 === 0
        ? { type: 'text', value: part }
        : {
            type: 'marker',
            data: { hName: 'cite', hProperties: { id: part } },
            children: [{ type: 'text', value: part }],
          },
    );
  const visit = (node: MarkdownNode) => {
    if (node.value !== undefined && node.type !== 'text') {
      node.value = node.value.replace(MARKER_TOKEN, ''); // code shows no numbers
    }
    node.children = node.children?.flatMap((child) => {
      if (child.type === 'text') {
        return split(child.value ?? '');
      }
      visit(child);
      return [child];
    });
  };
  return visit;
}

/**
 * An image in an answer, as its description only. The model repeats what it reads, so a document
 * could make it write an image whose address carries what was asked to someone else's server.
 */
export const noImages = { img: ({ alt }: ComponentProps<'img'>) => <>{alt}</> };

/** An answer with its citations as numbers, and the passage behind each number. */
export function CitedAnswer({ cited, onOpenSource, onShowPassage, id: givenId, children, footer }: CitedAnswerProps) {
  const { text, markers, notes } = cited;
  const ownId = useId();
  const id = givenId ?? ownId;
  // The marker chosen last. `times` makes choosing the same one again show it again.
  const [shown, setShown] = useState<{ marker: number; times: number } | null>(null);
  const show = useRef<(marker: number) => void>(() => undefined);
  show.current = onShowPassage ?? ((marker) => setShown((previous) => ({ marker, times: (previous?.times ?? 0) + 1 })));
  const markerId = useCallback((marker: number) => toMarkerId(id, marker), [id]);

  // Kept while only the chosen note changes, so the button that was pressed stays in the page.
  const prose = useMemo(() => {
    const Marker = ({ id: place }: ComponentProps<'cite'>) => {
      const index = Number(place);
      const marker = markers[index];
      return marker ? (
        // Word joiners keep a number on the line of its word and before a full stop. A line can
        // break beside a button all the same, so they are in a span that does not wrap.
        <span className="cite-place">
          {'\u2060'}
          <button
            aria-label={`Show passage ${marker.note.number}`}
            className="cite"
            id={markerId(index)}
            onClick={() => show.current(index)}
            type="button"
          >
            {marker.note.number}
          </button>
          {'\u2060'}
        </span>
      ) : null;
    };
    const Link = ({ href, children: label }: ComponentProps<'a'>) => (
      <a href={href} rel="noreferrer" target="_blank">
        {label}
      </a>
    );
    return (
      <ReactMarkdown components={{ ...noImages, a: Link, cite: Marker }} remarkPlugins={[remarkGfm, remarkMarkers]}>
        {text}
      </ReactMarkdown>
    );
  }, [markerId, markers, text]);

  return (
    <div className="answer">
      <div className="answer-main">
        {children}
        <div className="answer-prose">{prose}</div>
        {footer}
      </div>
      {notes.length > 0 && !onShowPassage ? (
        <PassageNotes markerId={markerId} markers={markers} notes={notes} onOpenSource={onOpenSource} shown={shown} />
      ) : null}
    </div>
  );
}
