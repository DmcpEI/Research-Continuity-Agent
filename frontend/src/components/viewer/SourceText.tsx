import { useEffect, useRef, useState } from 'react';
import { ApiError, getSourceText } from '../../api/client';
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

type SourceTextProps = {
  sourceId: string;
  passage?: OpenPassage;
  /** Said above the text, once there is one. */
  note?: string;
};

/** A source as the text RCA read, with the passage marked. */
export function SourceText({ sourceId, passage, note }: SourceTextProps) {
  const [text, setText] = useState<string | null>(null);
  const [failed, setFailed] = useState<'gone' | 'error' | null>(null);
  const mark = useRef<HTMLElement>(null);

  useEffect(() => {
    let current = true;
    setText(null);
    setFailed(null);
    getSourceText(sourceId)
      .then((loaded) => current && setText(loaded))
      .catch(
        (reason: unknown) =>
          current && setFailed(reason instanceof ApiError && reason.status === 404 ? 'gone' : 'error'),
      );
    return () => {
      current = false;
    };
  }, [sourceId]);

  useEffect(() => {
    mark.current?.scrollIntoView({ block: 'center' });
  }, [text, passage]);

  if (failed) {
    return (
      <p className="source-note" role="alert">
        {failed === 'gone' ? 'This source is no longer in your library.' : 'This source could not be loaded.'}
      </p>
    );
  }
  if (text === null) {
    return <p className="source-note">Loading…</p>;
  }
  const place = passage ? findPassage(text, passage) : null;
  const lost = passage && !place ? 'This passage was not found in the text, so nothing is marked.' : '';
  const said = [note, lost].filter(Boolean).join(' ');
  const [start, end] = place ?? [text.length, text.length];
  return (
    <>
      {said ? (
        <p className="source-note" role="status">
          {said}
        </p>
      ) : null}
      <pre className={sourceId.startsWith('src:experiment/') ? 'source-text is-data' : 'source-text'} tabIndex={0}>
        {text.slice(0, start)}
        {place ? <mark ref={mark}>{text.slice(start, end)}</mark> : null}
        {text.slice(end)}
      </pre>
    </>
  );
}
