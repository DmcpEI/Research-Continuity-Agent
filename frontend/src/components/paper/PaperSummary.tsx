import { useEffect, useState } from 'react';
import { useMutation, useMutationState, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  type ApiPaperSummary,
  type ApiPaperWork,
  type ApiStatement,
  checkPassages,
  errorText,
  writeSummary,
} from '../../api/client';
import { pagesLabel } from '../chat/citations';
import { toOpenPassage } from '../chat/PassageNotes';
import type { OpenPassage } from '../viewer/openPassage';
import { paperWorkKey, toDay } from './paperWork';

const FIELDS = [
  { name: 'problem', title: 'Problem' },
  { name: 'approach', title: 'Approach' },
  { name: 'evaluation', title: 'Evaluated on' },
  { name: 'results', title: 'Results' },
  { name: 'limitations', title: 'Limitations' },
];

type PaperSummaryProps = {
  sourceId: string;
  summary: ApiPaperSummary | null;
  onOpenPassage: (passage: OpenPassage | undefined) => void;
};

/** The summary of a paper, written only when it is asked for. */
export function PaperSummary({ sourceId, summary, onOpenPassage }: PaperSummaryProps) {
  const queryClient = useQueryClient();
  const mutationKey = ['paper-summary', sourceId];
  const { mutate } = useMutation({
    mutationKey,
    mutationFn: () => writeSummary(sourceId),
    onSuccess: (written) =>
      queryClient.setQueryData<ApiPaperWork>(paperWorkKey(sourceId), (now) => now && { ...now, summary: written }),
  });
  // Asked of the cache, not of this component: the page can be left while it is written.
  const runs = useMutationState({ filters: { mutationKey }, select: ({ state }) => state });
  const last = runs[runs.length - 1];
  const isWriting = last?.status === 'pending';

  const passages = summary ? FIELDS.flatMap(({ name }) => summary.fields[name] ?? []).flatMap((item) => item.passages) : [];
  const { data: checked } = useQuery({
    queryKey: ['paper-summary-check', sourceId, summary?.created_at],
    queryFn: () => checkPassages(passages.map(({ node_id, text_sha256 }) => ({ node_id, text_sha256 }))),
    enabled: passages.length > 0,
  });
  const hasChanged = checked?.some(({ status }) => status !== 'same') ?? false;

  return (
    <section aria-labelledby="paper-summary">
      <h2 id="paper-summary">Summary</h2>
      {summary ? (
        <>
          {hasChanged ? (
            <p className="library-warning">This paper was read again since, and passages of it changed. Write it again.</p>
          ) : null}
          <dl className="paper-summary">
            {FIELDS.map(({ name, title }) => (
              <div key={name}>
                <dt>{title}</dt>
                {(summary.fields[name] ?? []).map((statement) => (
                  <dd key={statement.text}>
                    <Statement onOpenPassage={onOpenPassage} statement={statement} />
                  </dd>
                ))}
                {(summary.fields[name] ?? []).length === 0 ? (
                  <dd className="paper-empty">Not stated in the passages RCA read.</dd>
                ) : null}
              </div>
            ))}
          </dl>
          <p className="paper-empty">
            {`Written by ${summary.model} on ${toDay(summary.created_at)}. It can misread: check what you use on its page.`}
          </p>
        </>
      ) : isWriting ? null : (
        <p className="paper-empty">
          Problem, approach, evaluation, results and limitations, each with its page. The model reads the opening of the
          paper, its end and the passages found for each; that takes about half a minute.
        </p>
      )}
      <div aria-live="polite">{isWriting ? <Writing since={last.submittedAt} /> : null}</div>
      {!isWriting && last?.status === 'error' ? (
        <p className="library-problem" role="alert">
          {errorText(last.error)}
        </p>
      ) : null}
      {isWriting ? null : (
        <button className="plain-button" onClick={() => mutate()} type="button">
          {summary ? 'Write it again' : 'Write a summary'}
        </button>
      )}
    </section>
  );
}

function Statement({ statement, onOpenPassage }: { statement: ApiStatement; onOpenPassage: PaperSummaryProps['onOpenPassage'] }) {
  const pages = statement.passages.map((passage) => pagesLabel(passage) || 'passage');
  return (
    <>
      {statement.text}{' '}
      {statement.passages.map((passage, index) => {
        const nth = pages.slice(0, index + 1).filter((page) => page === pages[index]).length;
        const label = nth > 1 ? `${pages[index]} (${nth})` : pages[index];
        return (
          <button
            aria-label={`Open ${label}: ${statement.text.slice(0, 60)}`}
            className="chip-button"
            key={passage.node_id}
            onClick={() => onOpenPassage(toOpenPassage(passage, statement.text))}
            type="button"
          >
            {label}
          </button>
        );
      })}
    </>
  );
}

function Writing({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return (
    <p className="paper-empty">
      Reading the paper and writing its summary. You can leave this page.{' '}
      <span aria-hidden="true">{`${Math.max(0, Math.floor((now - since) / 1000))} s`}</span>
    </p>
  );
}
