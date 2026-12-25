import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { getPdfUrl } from '../../api/client';
import { PaperPages, usePlace } from './PaperPages';
import type { OpenPassage } from './openPassage';
import { SidePanel } from './SidePanel';
import { SourceText } from './SourceText';

type SourcePanelProps = {
  sourceId: string;
  title?: string;
  passage?: OpenPassage;
  /** The library knows its PDF is gone: show the text RCA read from it instead. */
  fileMissing?: boolean;
  /** The passages of the answer are behind it: closing goes back to them. */
  isOverPassages?: boolean;
  onClose: () => void;
};

/** The open source beside the chat or the library. */
export function SourcePanel({ sourceId, title, passage, fileMissing = false, isOverPassages = false, onClose }: SourcePanelProps) {
  const isPaper = !/^src:(?:note|experiment|git)\//.test(sourceId);
  const place = usePlace(sourceId, isPaper && !fileMissing, passage);
  const [isFullWidth, setIsFullWidth] = useState(false);
  const page = (place instanceof Error ? undefined : place?.found[0]?.page) ?? passage?.page;
  const openedFrom = useRef<Element | null>(null);
  const close = useRef<HTMLButtonElement | null>(null);
  const wasOverPassages = useRef(isOverPassages);

  useEffect(() => {
    openedFrom.current = document.activeElement;
    if (openedFrom.current?.closest('[hidden]')) {
      close.current?.focus(); // the passages it was pressed in are behind this panel now
    }
  }, [sourceId, passage]);

  // On a resize "Back to passages" becomes "Close", or the other way round: the focus follows.
  useEffect(() => {
    if (wasOverPassages.current !== isOverPassages && document.activeElement === document.body) {
      close.current?.focus({ preventScroll: true });
    }
    wasOverPassages.current = isOverPassages;
  }, [isOverPassages]);

  const handleClose = () => {
    flushSync(onClose); // what opened it may be hidden until then
    // The close button is gone with the panel: go back to the citation or row that opened it.
    // To the page when that is gone too (another tab of the library), or never had the focus
    // (Safari does not give it to a clicked button).
    const opener = openedFrom.current;
    const isThere = opener instanceof HTMLElement && opener.isConnected && opener !== document.body;
    (isThere ? opener : document.getElementById('main'))?.focus();
  };

  return (
    <SidePanel
      header={
        <>
          {isOverPassages ? (
            <button className="source-panel-close-btn" onClick={handleClose} ref={close} type="button">
              Back to passages
            </button>
          ) : null}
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
          <button className="source-panel-close-btn" onClick={() => setIsFullWidth(!isFullWidth)} type="button">
            {isFullWidth ? 'Side by side' : 'Full width'}
          </button>
          {isOverPassages ? null : (
            <button
              aria-label="Close source"
              className="source-panel-close-btn"
              onClick={handleClose}
              ref={close}
              type="button"
            >
              Close
            </button>
          )}
        </>
      }
      isFullWidth={isFullWidth}
      kind="source"
      label="Source"
    >
      {!isPaper ? (
        <SourceText passage={passage} sourceId={sourceId} />
      ) : fileMissing ? (
        <SourceText
          note="The PDF of this paper is not where RCA read it. This is the text RCA kept from it."
          passage={passage}
          sourceId={sourceId}
        />
      ) : (
        <PaperPages passage={passage} place={place} sourceId={sourceId} />
      )}
    </SidePanel>
  );
}
