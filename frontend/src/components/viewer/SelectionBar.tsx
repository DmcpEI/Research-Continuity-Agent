import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { SelectedWords } from '../../api/client';
import { MAX_AROUND, MAX_SELECTED } from '../chat/aboutWords';
import { Icon } from '../Icon';
import { aroundWords, asQuote, inOrder, isSamePlace, selectedText, type WordSelection, type WordsByPage } from './wordSelection';

type SelectionBarProps = {
  selection: WordSelection;
  words: WordsByPage;
  title?: string;
  /** Selected by keyboard: the end that moves is kept in view. With the mouse the page stays put. */
  isByKeyboard: boolean;
  onAsk?: (words: SelectedWords) => void;
};

/** What can be done with the selected words, beside the end that moves. */
export function SelectionBar({ selection, words, title, isByKeyboard, onAsk }: SelectionBarProps) {
  const bar = useRef<HTMLDivElement>(null);
  const [result, setResult] = useState<'copied' | 'refused' | null>(null);
  const { from, to } = selection;
  const text = selectedText(words, selection);
  const word = words[to.page]?.[to.word];
  // Under the last word, or over the first when it was drawn upwards; the other way at a page end.
  const isUp = !isSamePlace(from, to) && isSamePlace(inOrder(selection)[0], to);
  const box = word && (isUp ? word.boxes[0] : word.boxes[word.boxes.length - 1]);
  const isAbove = box && (isUp ? box.y > 0.07 : box.y + box.height > 0.93);

  useEffect(() => setResult(null), [text]);
  useLayoutEffect(() => {
    if (isByKeyboard) {
      bar.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' }); // the bar is beside that end
    }
  }, [to, isByKeyboard]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(asQuote(text ?? '', title, selection)); // missing on plain http from another machine
      setResult('copied');
    } catch {
      setResult('refused');
    }
  };

  const ask = () => {
    const around = aroundWords(words, selection, 30) ?? '';
    onAsk?.({ text: text ?? '', page: inOrder(selection)[0].page, around: around.length > MAX_AROUND ? '' : around });
  };

  if (!box) {
    return null;
  }
  const across = (box.x + box.width / 2) * 100;
  return (
    <div
      className="selection-bar"
      ref={bar}
      // Moved left by the share of its own width that it is across the page, so it never leaves it.
      style={{
        left: `${across}%`,
        top: `calc(${(isAbove ? box.y : box.y + box.height) * 100}% ${isAbove ? '-' : '+'} 6px)`,
        transform: `translate(-${across}%, ${isAbove ? '-100%' : '0'})`,
      }}
    >
      {onAsk ? (
        <button
          className="text-button"
          disabled={text === null || text.length > MAX_SELECTED}
          onClick={ask}
          type="button"
        >
          <Icon name="ask" />
          {text !== null && text.length > MAX_SELECTED ? 'Too long to ask about' : 'Ask about this'}
        </button>
      ) : null}
      <button className="text-button" disabled={text === null} onClick={() => void copy()} type="button">
        <Icon name={result === 'copied' ? 'check' : 'copy'} />
        {result === 'refused' ? 'Your browser did not allow copying' : 'Copy quote'}
      </button>
      <span className="visually-hidden" role="status">
        {result === 'copied' ? 'Copied with title and page.' : text === null ? '' : `Selected: ${text.length > 160 ? `${text.slice(0, 80)} … ${text.slice(-80)}` : text}`}
      </span>
    </div>
  );
}
