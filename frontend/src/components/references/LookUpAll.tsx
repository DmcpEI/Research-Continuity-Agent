import { useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { ApiError, type ApiSourceSummary, errorText, getReference, lookUpReference } from '../../api/client';
import { download } from '../../download';
import { sourceTitle } from '../library/SourceRow';
import { showReference, toBibtex } from './reference';

const papersOf = (count: number) => `${count} paper${count === 1 ? '' : 's'}`;

/** How many of the listed papers can be cited, the look-up of the others, and all as one .bib file. */
export function LookUpAll({ papers, onOpen }: { papers: ApiSourceSummary[]; onOpen: (sourceId: string) => void }) {
  const queryClient = useQueryClient();
  const known = papers.flatMap((paper) => (paper.reference ? [{ title: sourceTitle(paper), reference: paper.reference }] : []));
  const missing = papers.filter(({ reference }) => !reference);
  const [progress, setProgress] = useState('');
  const [result, setResult] = useState('');
  const [problems, setProblems] = useState<{ id: string; title: string; problem: string }[]>([]);
  const [run, setRun] = useState<AbortController | null>(null);
  // Not those that have their details by now.
  const left = problems.filter(({ id }) => missing.some((paper) => paper.id === id));
  const line = useRef<HTMLSpanElement>(null);

  // One after the other: arXiv asks for some seconds between two questions.
  const lookUp = async () => {
    const controller = new AbortController();
    setRun(controller);
    setProblems([]);
    setResult('');
    let found = 0;
    let unreached = 0;
    let stopped = '';
    for (const [index, paper] of missing.entries()) {
      const title = sourceTitle(paper);
      if (controller.signal.aborted) {
        stopped = 'Stopped. ';
        break;
      }
      setProgress(`Looking up ${index + 1} of ${missing.length}: ${title}`);
      const say = (problem: string) => setProblems((others) => [...others, { id: paper.id, title, problem }]);
      try {
        const { identifier } = await getReference(paper.id);
        if (!identifier) {
          say('no arXiv ID or DOI on its first page.');
          continue;
        }
        const { found: reference, is_kept: isKept, fits } = await lookUpReference(paper.id, identifier);
        unreached = 0;
        if (isKept) {
          found += 1;
          showReference(queryClient, paper.id, reference);
        } else if (!fits) {
          say(`${identifier} is of “${reference.title}”. Open the paper to decide.`);
        }
      } catch (error) {
        const status = error instanceof ApiError ? error.status : 0;
        unreached += status === 502 ? 1 : 0;
        // The others would say the same.
        if (status === 0 || status === 403 || unreached === 3) {
          stopped = `${errorText(error)} `;
          break;
        }
        say(errorText(error));
      }
    }
    setProgress('');
    setResult(`${stopped}Found the details of ${found} of ${papersOf(missing.length)}.`);
    setRun(null);
    void queryClient.invalidateQueries({ queryKey: ['sources'] });
  };

  const save = () => {
    const entries = known.sort((a, b) => a.reference.key.localeCompare(b.reference.key)).map(({ reference, title }) => toBibtex(reference, title));
    download(new Blob([entries.join('\n')], { type: 'application/x-bibtex' }), 'rca-references.bib');
  };

  if (papers.length === 0 && !run) {
    return null;
  }
  return (
    <div className="look-up-all">
      <div hidden={papers.length === 0}>
        <span>{`${known.length} of ${papersOf(papers.length)} have details to cite them by.`}</span>
        {run ? null : missing.length > 0 ? (
          <button
            className="chip-button"
            onClick={() => {
              void lookUp();
              line.current?.focus(); // this button goes
            }}
            title="Asks arXiv and doi.org by the number on each paper; nothing else is sent"
            type="button"
          >
            {`Look up ${known.length === 0 ? 'all' : 'the other'} ${missing.length}`}
          </button>
        ) : null}
        {known.length > 0 ? (
          <button className="chip-button" onClick={save} type="button">
            Export BibTeX
          </button>
        ) : null}
      </div>
      <div>
        <span ref={line} tabIndex={-1}>
          {progress}
          {/* Only the end is announced, not each of a thousand titles. */}
          <span aria-live="polite">{result}</span>
        </span>
        {run && !run.signal.aborted ? (
          <button
            className="chip-button"
            onClick={() => {
              run.abort();
              setProgress('Stopping after this one.');
              line.current?.focus();
            }}
            type="button"
          >
            Stop
          </button>
        ) : null}
      </div>
      {left.length > 0 ? (
        <ul>
          {left.map(({ id, title, problem }) => (
            <li key={id}>
              <button className="chip-button" onClick={() => onOpen(id)} type="button">
                {title}
              </button>{' '}
              {problem}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
