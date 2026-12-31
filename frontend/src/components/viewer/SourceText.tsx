import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, type ApiSourceText, getSourceText } from '../../api/client';
import { experimentRows } from './experimentRows';
import { MarkedNote, type Range } from './MarkedNote';
import type { OpenPassage } from './openPassage';

/** Where the words stand in a text, whatever the spaces and line ends between them. */
export function findWords(text: string, wanted: string): [number, number] | null {
  const words = wanted.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) {
    return null;
  }
  const pattern = words.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
  const match = new RegExp(pattern).exec(text);
  return match ? [match.index, match.index + match[0].length] : null;
}

/** The sentence inside its passage, not the same words elsewhere; else the passage; else the sentence. */
export function findPassage(text: string, { text: passage, quote }: OpenPassage): [number, number] | null {
  const whole = findWords(text, passage);
  if (!whole) {
    return findWords(text, quote);
  }
  const part = findWords(text.slice(...whole), quote);
  return part ? [whole[0] + part[0], whole[0] + part[1]] : whole;
}

/** Signs in a note that is formatted; a longer one stays as typed. An ordinary note of this length takes
 * 0.1 s; one made of "*a**" alone takes the parser 15 s, and that grows with the square of its length. */
export const LONGEST_NOTE = 100_000;

/** The text as it stands in the file, with the range marked. */
export function PlainText({ text, range, isData }: { text: string; range: Range | null; isData: boolean }) {
  const [start, end] = range ?? [text.length, text.length];
  return (
    <pre className={isData ? 'source-file is-data' : 'source-file'}>
      {text.slice(0, start)}
      {range ? <mark>{text.slice(start, end)}</mark> : null}
      {text.slice(end)}
    </pre>
  );
}

/** An experiment's values as a table, or nothing when its text is not the JSON that RCA writes. */
function ExperimentTable({ text, range }: { text: string; range: Range | null }) {
  const rows = useMemo(() => experimentRows(text), [text]);
  return rows ? (
    <>
      <table aria-label="Values" className="experiment-table">
        <tbody>
          {rows.map(({ name, value, range: [start, end] }) => {
            const isMarked = range !== null && start < range[1] && end > range[0];
            return (
              <tr key={start}>
                <th scope="row">{name}</th>
                <td>{isMarked ? <mark>{value}</mark> : value}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <h3 className="source-file-label">The file, as RCA read it</h3>
    </>
  ) : null;
}

type SourceTextProps = {
  sourceId: string;
  passage?: OpenPassage;
  /** Said above the text, once there is one. */
  note?: string;
};

/** A source as the text RCA read, with the passage marked. */
export function SourceText({ sourceId, passage, note }: SourceTextProps) {
  const [source, setSource] = useState<ApiSourceText | null>(null);
  const [failed, setFailed] = useState<'gone' | 'error' | null>(null);
  const body = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let current = true;
    setSource(null);
    setFailed(null);
    getSourceText(sourceId)
      .then((loaded) => current && setSource(loaded))
      .catch(
        (reason: unknown) =>
          current && setFailed(reason instanceof ApiError && reason.status === 404 ? 'gone' : 'error'),
      );
    return () => {
      current = false;
    };
  }, [sourceId]);

  useEffect(() => {
    body.current?.querySelector('mark')?.scrollIntoView({ block: 'center' });
  }, [source, passage]);

  if (failed) {
    return (
      <p className="source-note" role="alert">
        {failed === 'gone' ? 'This source is no longer in your library.' : 'This source could not be loaded.'}
      </p>
    );
  }
  if (source === null) {
    return <p className="source-note">Loading…</p>;
  }
  const { text } = source;
  const place = passage ? findPassage(text, passage) : null;
  const lost = passage && !place ? 'This passage was not found in the text, so nothing is marked.' : '';
  const isExperiment = sourceId.startsWith('src:experiment/');
  const asTyped = <PlainText isData={isExperiment} range={place} text={text} />;
  const said = [note, lost].filter(Boolean).join(' ');
  return (
    <>
      {said ? (
        <p className="source-note" role="status">
          {said}
        </p>
      ) : null}
      <div aria-label="Text of the source" className="source-text" ref={body} role="region" tabIndex={0}>
        {isExperiment ? <ExperimentTable range={place} text={text} /> : null}
        {source.is_markdown && text.length <= LONGEST_NOTE ? (
          <div className="answer-prose note-text">
            <MarkedNote instead={asTyped} range={place} text={text} />
          </div>
        ) : (
          asTyped
        )}
      </div>
    </>
  );
}
