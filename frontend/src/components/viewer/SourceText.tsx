import { useEffect, useRef, useState } from 'react';
import { getSourceText } from '../../api/client';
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

/** A source as the text RCA read, with the passage marked. */
export function SourceText({ sourceId, passage }: { sourceId: string; passage?: OpenPassage }) {
  const [text, setText] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const mark = useRef<HTMLElement>(null);

  useEffect(() => {
    let current = true;
    setText(null);
    setFailed(false);
    getSourceText(sourceId)
      .then((loaded) => current && setText(loaded))
      .catch(() => current && setFailed(true));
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
        This source could not be loaded.
      </p>
    );
  }
  if (text === null) {
    return <p className="source-note">Loading…</p>;
  }
  const place = passage ? (findWords(text, passage.quote) ?? findWords(text, passage.text)) : null;
  const [start, end] = place ?? [text.length, text.length];
  return (
    <pre className={sourceId.startsWith('src:experiment/') ? 'source-text is-data' : 'source-text'} tabIndex={0}>
      {text.slice(0, start)}
      {place ? <mark ref={mark}>{text.slice(start, end)}</mark> : null}
      {text.slice(end)}
    </pre>
  );
}
