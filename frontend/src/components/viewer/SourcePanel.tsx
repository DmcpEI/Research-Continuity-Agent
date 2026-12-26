import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { Icon } from '../Icon';
import { type AboutWords, type ApiHighlight, getPdfUrl } from '../../api/client';
import { PaperPages, usePlace } from './PaperPages';
import type { OpenPassage } from './openPassage';
import { SidePanel } from './SidePanel';
import { SourceText } from './SourceText';

type SourcePanelProps = {
  sourceId: string;
  title?: string;
  passage?: OpenPassage;
  /** A highlight to open; each new object opens it again. */
  mark?: ApiHighlight['place'];
  /** The library knows its PDF is gone: show the text RCA read from it instead. */
  fileMissing?: boolean;
  /** The passages of the answer are behind it: closing goes back to them. */
  isOverPassages?: boolean;
  onClose: () => void;
  /** Goes to the page of this paper; not given there, or for what has no page. */
  onOpenPage?: () => void;
  /** Asks about words selected on a page. */
  onAsk?: (words: AboutWords) => void;
};

/** The open source beside the chat or the library. */
export function SourcePanel({ sourceId, title, passage, mark, fileMissing = false, isOverPassages = false, onClose, onOpenPage, onAsk }: SourcePanelProps) {
  const isPaper = !/^src:(?:note|experiment|git)\//.test(sourceId);
  const place = usePlace(sourceId, isPaper && !fileMissing, passage);
  const [isFullWidth, setIsFullWidth] = useState(false);
  const [page, setPage] = useState(1);
  const openedFrom = useRef<Element | null>(null);
  const close = useRef<HTMLButtonElement | null>(null);
  const wasOverPassages = useRef(isOverPassages);

  useEffect(() => {
    openedFrom.current = document.activeElement;
    if (openedFrom.current?.closest('[hidden]')) {
      close.current?.focus(); // the passages it was pressed in are behind this panel now
    }
  }, [sourceId, passage, mark]);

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

  const widthLabel = isFullWidth ? 'Side by side' : 'Full width';
  return (
    <SidePanel
      header={
        <>
          {isOverPassages ? (
            <button className="text-button" onClick={handleClose} ref={close} type="button">
              <Icon name="back" />
              Back to passages
            </button>
          ) : null}
          <span className="source-panel-title" title={title}>
            {title ?? 'Source'}
          </span>
          {isPaper && onOpenPage ? (
            <button
              aria-label="Notes and summary"
              className="icon-button"
              onClick={onOpenPage}
              title="Notes and summary of this paper"
              type="button"
            >
              <Icon name="page" />
            </button>
          ) : null}
          {isPaper && !fileMissing && !(place instanceof Error) ? (
            <a
              aria-label="Open PDF"
              className="icon-button"
              href={`${getPdfUrl(sourceId)}${page > 1 ? `#page=${page}` : ''}`}
              rel="noreferrer"
              target="_blank"
              title="Open PDF in a new tab"
            >
              <Icon name="openOutside" />
            </a>
          ) : null}
          <button
            aria-label={widthLabel}
            className="icon-button"
            onClick={() => setIsFullWidth(!isFullWidth)}
            title={widthLabel}
            type="button"
          >
            <Icon name={isFullWidth ? 'narrow' : 'widen'} />
          </button>
          {isOverPassages ? null : (
            <button
              aria-label="Close source"
              className="icon-button"
              onClick={handleClose}
              ref={close}
              title="Close source"
              type="button"
            >
              <Icon name="close" />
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
        <PaperPages
          key={sourceId}
          mark={mark}
          onAsk={
            onAsk &&
            ((words) => {
              setIsFullWidth(false); // it would cover the question
              onAsk({ ...words, sourceId });
            })
          }
          onPage={setPage}
          page={page}
          passage={passage}
          place={place}
          sourceId={sourceId}
          title={title}
        />
      )}
    </SidePanel>
  );
}
