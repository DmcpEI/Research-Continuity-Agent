import { useEffect, useRef, useState } from 'react';
import { getPdfUrl } from '../../api/client';
import { PaperPages, usePlace } from './PaperPages';
import { PdfViewer } from './PdfViewer';
import type { OpenPassage } from './openPassage';
import { SourceText } from './SourceText';

// Kept while no panel is open, and shared by the chat and the library.
let lastWidth: number | null = null;

/** Wide enough to read a page, with room left for the answer beside it. */
const startWidth = () => Math.max(284, Math.min(600, window.innerWidth * 0.38));

type SourcePanelProps = {
  sourceId: string;
  title?: string;
  passage?: OpenPassage;
  /** The library knows its PDF is gone: show the text RCA read from it instead. */
  fileMissing?: boolean;
  onClose: () => void;
};

/** The open source beside the chat or the library; there is no panel without one. */
export function SourcePanel({ sourceId, title, passage, fileMissing = false, onClose }: SourcePanelProps) {
  const [width, setWidth] = useState(() => lastWidth ?? startWidth());
  const isPaper = !/^src:(?:note|experiment|git)\//.test(sourceId);
  const place = usePlace(sourceId, isPaper ? passage : undefined);
  const page = (place instanceof Error ? undefined : place?.found[0]?.page) ?? passage?.page;
  const openedFrom = useRef<Element | null>(null);

  useEffect(() => {
    openedFrom.current = document.activeElement;
  }, [sourceId, passage]);

  const handleClose = () => {
    onClose();
    // The close button is gone with the panel: go back to the citation or row that opened it.
    // To the page when that is gone too (another tab of the library), or never had the focus
    // (Safari does not give it to a clicked button).
    const opener = openedFrom.current;
    const isThere = opener instanceof HTMLElement && opener.isConnected && opener !== document.body;
    (isThere ? opener : document.getElementById('main'))?.focus();
  };

  const handleResizeStart = (event: React.MouseEvent<HTMLDivElement>) => {
    event.preventDefault();

    const startX = event.clientX;
    const widest = Math.min(600, window.innerWidth * 0.45); // as max-width in the stylesheet
    const widthBefore = Math.min(width, widest);

    const handleMouseMove = (moveEvent: MouseEvent) => {
      const nextWidth = widthBefore + (startX - moveEvent.clientX);
      lastWidth = Math.min(widest, Math.max(240, nextWidth));
      setWidth(lastWidth);
    };

    const handleMouseUp = () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    };

    window.addEventListener('mousemove', handleMouseMove);
    window.addEventListener('mouseup', handleMouseUp);
  };

  return (
    <aside aria-label="Source" className="source-panel" style={{ width }}>
      <div className="source-panel-resize-handle" onMouseDown={handleResizeStart} />
      <div className="source-panel-header">
        <span className="source-panel-title" title={title}>
          {title ?? 'Source'}
        </span>
        {isPaper && !fileMissing && !(place instanceof Error) ? (
          <a
            className="source-panel-link"
            href={`${getPdfUrl(sourceId)}${page ? `#page=${page}` : ''}`}
            rel="noreferrer"
            target="_blank"
          >
            Open PDF
          </a>
        ) : null}
        <button
          aria-label="Close source"
          className="source-panel-close-btn"
          onClick={handleClose}
          type="button"
        >
          Close
        </button>
      </div>
      <div className="source-panel-content">
        {!isPaper ? (
          <SourceText passage={passage} sourceId={sourceId} />
        ) : passage ? (
          <PaperPages passage={passage} place={place} sourceId={sourceId} />
        ) : fileMissing ? (
          <SourceText
            note="The PDF of this paper is not where RCA read it. This is the text RCA kept from it."
            sourceId={sourceId}
          />
        ) : (
          <PdfViewer sourceId={sourceId} />
        )}
      </div>
    </aside>
  );
}
