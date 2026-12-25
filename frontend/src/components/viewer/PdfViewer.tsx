import { getPdfUrl } from '../../api/client';

/** A whole paper in the browser's own viewer, which can search, select and zoom. */
export function PdfViewer({ sourceId }: { sourceId: string }) {
  return (
    <div className="pdf-viewer">
      <iframe className="pdf-viewer-frame" src={`${getPdfUrl(sourceId)}#toolbar=0`} title="PDF viewer" />
    </div>
  );
}
