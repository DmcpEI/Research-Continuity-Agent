import { useEffect, useRef, useState } from 'react';
import { OpenPdfInNewTabButton, PdfViewer } from './PdfViewer';

// Kept while no panel is open, and shared by the chat and the library.
let lastWidth = 284;

type SourcePanelProps = {
  sourceId: string;
  onClose: () => void;
};

/** The open source beside the chat or the library; there is no panel without one. */
export function SourcePanel({ sourceId, onClose }: SourcePanelProps) {
  const [width, setWidth] = useState(lastWidth);
  const openedFrom = useRef<Element | null>(null);

  useEffect(() => {
    openedFrom.current = document.activeElement;
  }, [sourceId]);

  const handleClose = () => {
    onClose();
    // The close button is gone with the panel: go back to the citation or row that opened it.
    if (openedFrom.current instanceof HTMLElement) {
      openedFrom.current.focus();
    }
  };

  const handleResizeStart = (event: React.MouseEvent<HTMLDivElement>) => {
    event.preventDefault();

    const startX = event.clientX;
    const widest = Math.min(600, window.innerWidth * 0.45); // as max-width in the stylesheet
    const startWidth = Math.min(width, widest);

    const handleMouseMove = (moveEvent: MouseEvent) => {
      const nextWidth = startWidth + (startX - moveEvent.clientX);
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
        <span>Source</span>
        <OpenPdfInNewTabButton sourceId={sourceId} />
        <button
          aria-label="Close source"
          className="source-panel-close-btn"
          onClick={handleClose}
          title="Close source"
          type="button"
        >
          ×
        </button>
      </div>
      <div className="source-panel-content">
        <PdfViewer sourceId={sourceId} />
      </div>
    </aside>
  );
}
