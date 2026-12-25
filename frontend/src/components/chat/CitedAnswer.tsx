import { type ComponentProps, type ReactNode, useCallback, useId, useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { type CitedText, MARKER_TOKEN } from './citations';
import type { OpenSource } from '../viewer/openPassage';
import { PassageNotes } from './PassageNotes';

type CitedAnswerProps = {
  cited: CitedText;
  onOpenSource?: OpenSource;
  children?: ReactNode; // what stands above the text
  footer?: ReactNode;
};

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
        ? // A word joiner keeps a number on the line of the word it follows.
          { type: 'text', value: index < parts.length - 1 && part ? `${part}\u2060` : part }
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

/** An answer with its citations as numbers, and beside it the passage behind each number. */
export function CitedAnswer({ cited, onOpenSource, children, footer }: CitedAnswerProps) {
  const { text, markers, notes } = cited;
  const id = useId();
  // The marker chosen last. `times` makes choosing the same one again show it again.
  const [shown, setShown] = useState<{ marker: number; times: number } | null>(null);
  const show = useCallback(
    (marker: number) => setShown((previous) => ({ marker, times: (previous?.times ?? 0) + 1 })),
    [],
  );
  const markerId = useCallback((marker: number) => `${id}marker-${marker}`, [id]);

  // Kept while only the chosen note changes, so the button that was pressed stays in the page.
  const prose = useMemo(() => {
    const Marker = ({ id: place }: ComponentProps<'cite'>) => {
      const index = Number(place);
      const marker = markers[index];
      return marker ? (
        <button
          aria-label={`Show passage ${marker.note.number}`}
          className="cite"
          id={markerId(index)}
          onClick={() => show(index)}
          type="button"
        >
          {marker.note.number}
        </button>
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
  }, [markerId, markers, show, text]);

  return (
    <div className="answer">
      <div className="answer-main">
        {children}
        <div className="answer-prose">{prose}</div>
        {footer}
      </div>
      {notes.length > 0 ? (
        <PassageNotes markerId={markerId} markers={markers} notes={notes} onOpenSource={onOpenSource} shown={shown} />
      ) : null}
    </div>
  );
}
