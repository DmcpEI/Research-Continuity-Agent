import { memo } from 'react';
import { type AnswerOutcome, type ApiCitation, type NamedPaper } from '../../api/client';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { CitationChip } from './CitationChip';
import { CitedPassages } from './CitedPassages';
import { QueryTrace } from './QueryTrace';
import { displayTitle } from './suggestions';

type BubbleOutcome = AnswerOutcome | 'error' | 'stopped';

// `icon` is decorative (hidden from screen readers); `detail` is the explanation, shown as a
// tooltip and kept in the page for keyboard, touch and screen-reader users.
type Badge = { label: string; className: string; icon?: string; detail?: string };

const BADGES: Record<BubbleOutcome, Badge | null> = {
  answered: { label: '✓ Cited', className: 'is-grounded' },
  // Says what the reply says (it notes a gap), not that a reader would judge it incomplete.
  partial: {
    icon: '◐',
    label: 'Cited, gap noted',
    className: 'is-partial',
    detail: 'The answer cites your papers and says part of what you asked is not in them.',
  },
  unverified: { label: '⚠ Unverified', className: 'is-unverified' },
  not_found: { label: 'No evidence found', className: 'is-not-found' },
  conversational: null,
  error: { label: 'Request failed', className: 'is-error' },
  stopped: { label: 'Stopped', className: 'is-not-found' },
};

type AnswerBubbleProps = {
  content: string;
  citations: ApiCitation[];
  // Messages saved before outcomes existed only have `grounded`.
  outcome?: BubbleOutcome;
  grounded: boolean;
  cutOff?: boolean;
  namedPaper?: NamedPaper | null;
  missingPapers?: string[];
  trace: Record<string, unknown> | null;
  onCitationClick?: (sourceId: string) => void;
  onRetry?: () => void;
};

// A marker left unfinished at the end: a draft mid-write, or a reply cut off by the length
// limit. Only a marker's start counts, so ordinary text such as `arr[i` stays.
export function dropUnfinishedMarker(content: string): string {
  // A numbered citation (step 25) mid-write: "[[1", "[[1, ", "[[12]". A single "[1" is a
  // paper's own reference and stays.
  const numbered = /\[\[[\d,\s]*\]?$/.exec(content);
  if (numbered) {
    return content.slice(0, numbered.index);
  }
  const tail = /\[\[?([^[\]\s]*)$/.exec(content);
  if (!tail) {
    return content;
  }
  const start = tail[1];
  const isMarker = /^(?:src|chk):/.test(start) || 'src:'.startsWith(start) || 'chk:'.startsWith(start);
  return isMarker ? content.slice(0, tail.index) : content;
}

// Citation markers are shown as chips, not inline; the streamed draft drops them the same way.
export function stripCitationMarkers(content: string): string {
  return dropUnfinishedMarker(content)
    .replace(/\[\[[\w:/.-]+\]\]/g, '')
    .replace(/\[\[\d+(?:\s*,\s*\d+)*\]\]/g, '')
    .replace(/\[(?:src|chk):[^[\]\s]+\]/g, '')
    .split('\n')
    .map((line) => line.trimEnd())
    .join('\n')
    .trim();
}

export const AnswerBubble = memo(function AnswerBubble({
  content,
  citations,
  outcome,
  grounded,
  cutOff = false,
  namedPaper,
  missingPapers,
  trace,
  onCitationClick,
  onRetry,
}: AnswerBubbleProps) {
  const normalizedCitations = citations.filter((citation, index, all) => {
    const sourceId = citation.source_id?.trim();
    const isValid = sourceId.startsWith('src:') || sourceId.startsWith('chk:');
    if (!isValid) {
      return false;
    }
    return all.findIndex((item) => item.source_id === citation.source_id) === index;
  });

  const displayContent = stripCitationMarkers(content);

  // An outcome this build does not know (newer server) falls back to the grounded flag too.
  const fallback = grounded ? BADGES.answered : BADGES.unverified;
  const known = outcome !== undefined && Object.prototype.hasOwnProperty.call(BADGES, outcome);
  const badge = known ? BADGES[outcome] : fallback;

  return (
    <article className="answer-bubble">
      {badge ? (
        <header>
          <span className={`grounded-badge ${badge.className}`} title={badge.detail}>
            {/* a no-break space: a plain one collapses at the end of a flex item */}
            {badge.icon ? <span aria-hidden="true">{`${badge.icon}\u00a0`}</span> : null}
            {badge.label}
            {badge.detail ? <span className="visually-hidden">{badge.detail}</span> : null}
          </span>
        </header>
      ) : null}

      {namedPaper?.title ? (
        <p className="answer-named-paper">
          {`“${namedPaper.description}” read as: ${displayTitle(namedPaper.title)}`}
        </p>
      ) : null}

      {Array.isArray(missingPapers) && missingPapers.length > 0 ? (
        <p className="answer-missing-paper">
          {`No paper title in your library matches ${missingPapers.map((name) => `“${name}”`).join(' or ')}.`}
        </p>
      ) : null}

      <div className="answer-prose">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{displayContent}</ReactMarkdown>
      </div>

      {cutOff ? (
        <p className="answer-cut-off">This answer was cut off at the length limit, so it may be incomplete.</p>
      ) : null}

      {normalizedCitations.length > 0 ? (
        <div className="citations-row">
          {normalizedCitations.map((citation) => (
            <CitationChip
              key={`${citation.source_id}-${citation.title}`}
              onClick={onCitationClick}
              sourceId={citation.source_id}
            />
          ))}
        </div>
      ) : null}

      <CitedPassages citations={citations} />

      {onRetry ? (
        <button className="answer-retry" type="button" onClick={onRetry}>
          Retry
        </button>
      ) : null}

      <QueryTrace trace={trace} />
    </article>
  );
});
