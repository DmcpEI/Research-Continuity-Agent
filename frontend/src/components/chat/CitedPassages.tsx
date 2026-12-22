import { useState, type SyntheticEvent } from 'react';
import { checkPassages, type ApiCitation, type ApiCitedPassage, type PassageStatus } from '../../api/client';

type CitedPassagesProps = {
  citations: ApiCitation[];
};

const STATUS_TEXT: Partial<Record<PassageStatus, string>> = {
  changed: 'This passage has changed since this answer: the source was read again.',
  removed: 'This passage is no longer in your library.',
};

// Saved answers come back from browser storage, so check the shape before trusting it. The
// limits match POST /passages/check: one passage it refuses would fail the check for all.
function isPassage(value: unknown): value is ApiCitedPassage {
  const passage = value as ApiCitedPassage | null;
  return (
    typeof passage?.node_id === 'string' &&
    passage.node_id.length <= 300 &&
    typeof passage.text === 'string' &&
    typeof passage.text_sha256 === 'string' &&
    /^[0-9a-f]{64}$/.test(passage.text_sha256)
  );
}

function pagesLabel(passage: ApiCitedPassage): string | null {
  const { page_start: start, page_end: end } = passage;
  if (typeof start !== 'number') {
    return null;
  }
  return typeof end === 'number' && end !== start ? `pp. ${start}–${end}` : `p. ${start}`;
}

// The passages an answer cited, as the library stored them, and whether the library still holds them.
export function CitedPassages({ citations }: CitedPassagesProps) {
  const [statuses, setStatuses] = useState<Record<string, PassageStatus>>({});
  const [checking, setChecking] = useState(false);
  const [checked, setChecked] = useState(false);
  const [checkFailed, setCheckFailed] = useState(false);

  const rows = citations.flatMap((citation) =>
    (Array.isArray(citation.passages) ? citation.passages : [])
      .filter(isPassage)
      .map((passage) => ({ title: citation.title, passage })),
  );
  if (rows.length === 0) {
    return null;
  }

  // Checked once, when first opened; a failed check is tried again on the next open.
  const handleToggle = (event: SyntheticEvent<HTMLDetailsElement>) => {
    if (!event.currentTarget.open || checked || checking) {
      return;
    }
    setChecking(true);
    checkPassages(rows.map(({ passage }) => ({ node_id: passage.node_id, text_sha256: passage.text_sha256 })))
      .then((results) => {
        setStatuses(Object.fromEntries(results.map((result) => [result.node_id, result.status])));
        setChecked(true);
        setCheckFailed(false);
      })
      .catch(() => setCheckFailed(true))
      .finally(() => setChecking(false));
  };

  return (
    <details className="cited-passages" onToggle={handleToggle}>
      <summary>{`Cited passages (${rows.length})`}</summary>
      <ol>
        {rows.map(({ title, passage }, index) => {
          const pages = pagesLabel(passage);
          const status = STATUS_TEXT[statuses[passage.node_id]];
          return (
            <li key={`${passage.node_id}-${index}`}>
              <p className="cited-passage-source">{pages ? `${title} · ${pages}` : title}</p>
              <blockquote className="cited-passage-text">{passage.text}</blockquote>
              {status ? (
                <p className="cited-passage-status" role="status">
                  {status}
                </p>
              ) : null}
            </li>
          );
        })}
      </ol>
      {checkFailed ? <p className="cited-passage-status">Could not check whether these passages changed.</p> : null}
    </details>
  );
}
