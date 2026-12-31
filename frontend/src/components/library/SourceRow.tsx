import { Icon } from '../Icon';
import type { ApiSourceSummary } from '../../api/client';
import { labelOf, useLabels } from '../../hooks/useLabels';
import { displayTitle } from '../chat/suggestions';
import { shortCitation } from '../references/reference';

type SourceRowProps = {
  source: ApiSourceSummary;
  selected?: boolean;
  onOpen: (sourceId: string) => void;
  onRemove: (source: ApiSourceSummary) => void;
  onAddFiles: () => void;
};

export const sourceTitle = (source: ApiSourceSummary) => displayTitle(source.title ?? '') || source.id;

function shortDate(value: string | null | undefined): string {
  const date = new Date(value ?? NaN);
  return Number.isNaN(date.getTime())
    ? '–'
    : date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

export function SourceRow({ source, selected = false, onOpen, onRemove, onAddFiles }: SourceRowProps) {
  const title = sourceTitle(source);
  const reading = labelOf(useLabels(), 'reading', source.reading_status);
  const isPaper = source.kind === 'paper';
  return (
    <tr className={selected ? 'is-selected' : undefined}>
      <td>
        <button
          aria-current={selected ? 'true' : undefined}
          className="library-open"
          data-source={source.id}
          onClick={() => onOpen(source.id)}
          type="button"
        >
          {title}
        </button>
        {shortCitation(source.reference) ? <p className="library-by">{shortCitation(source.reference)}</p> : null}
        {source.file_missing ? (
          <p className="library-warning">
            The PDF is not where RCA read it. Answers still use its text.{' '}
            <button aria-label={`Add the PDF of “${title}” again`} className="chip-button" onClick={onAddFiles} type="button">
              Add the PDF again
            </button>
          </p>
        ) : null}
        {source.pages_without_text && source.page_count ? (
          <p className="library-warning">
            {source.pages_without_text} of {source.page_count} pages have no text (scanned?)
          </p>
        ) : null}
        {source.incomplete ? (
          <p className="library-warning">Not fully indexed: add it again to repair</p>
        ) : null}
      </td>
      {isPaper ? (
        <td className="library-reading">{reading?.name}</td>
      ) : null}
      {isPaper ? <td className="library-number library-pages">{source.page_count ?? '–'}</td> : null}
      {/* A note or a run changes; what counts is when RCA last read it. */}
      <td className="library-date">
        {shortDate(isPaper ? source.added_at : (source.latest_revision_created_at ?? source.added_at))}
      </td>
      <td className="library-number">
        <button
          aria-label={`Remove “${title}”`}
          className="icon-button is-removal"
          onClick={() => onRemove(source)}
          title="Remove"
          type="button"
        >
          <Icon name="remove" />
        </button>
      </td>
    </tr>
  );
}
