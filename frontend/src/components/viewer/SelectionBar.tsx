import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { addHighlight, type ApiHighlight, errorText, type SelectedWords } from '../../api/client';
import { LABELS_KEY, useLabels } from '../../hooks/useLabels';
import { MAX_AROUND, MAX_SELECTED } from '../chat/aboutWords';
import { Icon } from '../Icon';
import { referencesIn, shortCitation } from '../references/reference';
import { HighlightCard } from './HighlightCard';
import { highlightOf, showHighlights, toPlace, withHighlight } from './highlights';
import type { Arrival } from './useWordSelection';
import { aroundWords, asQuote, inOrder, isSamePlace, selectedText, type WordSelection, type WordsByPage } from './wordSelection';

let lastKind = 'important'; // most papers are read for one thing at a time

const GAP = 6; // pixels between the words and the bar

type SelectionBarProps = {
  sourceId: string;
  highlights: readonly ApiHighlight[];
  selection: WordSelection;
  words: WordsByPage;
  title?: string;
  arrival: Arrival;
  onAsk?: (words: SelectedWords) => void;
};

/** What can be done with the selected words, beside the end that moves; of a highlight, its card. */
export function SelectionBar({ sourceId, highlights, selection, words, title, arrival, onAsk }: SelectionBarProps) {
  const queryClient = useQueryClient();
  const categories = useLabels().highlight;
  const bar = useRef<HTMLDivElement>(null);
  const [result, setResult] = useState<'copied' | 'refused' | null>(null);
  const { from, to } = selection;
  const text = selectedText(words, selection);
  const word = words[to.page]?.[to.word];
  const highlight = highlightOf(selection, highlights);
  // Under the last word, or over the first when it was drawn upwards; the other way at a page end.
  const isUp = !isSamePlace(from, to) && isSamePlace(inOrder(selection)[0], to);
  let box = word && (isUp ? word.boxes[0] : word.boxes[word.boxes.length - 1]);
  let isAbove = box && (isUp ? box.y > 0.07 : box.y + box.height > 0.93);
  // The card is higher than the bar, and goes where the view has room for it.
  const [isOver, setIsOver] = useState(true);
  const [start, end] = inOrder(selection).map(({ page, word }) => (page === to.page ? words[page]?.[word]?.boxes : undefined));
  const top = start?.[0] ?? box;
  const bottom = end?.[end.length - 1] ?? box;
  if (highlight) {
    box = isOver ? top : bottom;
    isAbove = isOver;
  }

  // The button pressed goes when the bar becomes a card, or the card the bar: on to what took its place.
  const takeFocus = useRef(false);
  const add = useMutation({
    mutationFn: (kind: string) =>
      addHighlight({ source_id: sourceId, kind, place: toPlace(selection), text: text ?? '' }),
    onSuccess: (added) => {
      takeFocus.current = true;
      return showHighlights(queryClient, sourceId, withHighlight(added));
    },
    onSettled: () => void queryClient.invalidateQueries({ queryKey: LABELS_KEY }),
  });

  const focusFirst = () => {
    const first = bar.current?.querySelector<HTMLElement>('[aria-pressed="true"]') ?? bar.current?.querySelector('button');
    first?.focus({ preventScroll: true });
  };
  useEffect(() => {
    if (takeFocus.current) {
      takeFocus.current = false;
      focusFirst();
    }
  }, [highlight?.id]);

  useEffect(() => {
    setResult(null);
    add.reset();
  }, [text]);
  const isShown = Boolean(box);
  useLayoutEffect(() => {
    const [view, page] = ['.paper-pages', '.paper-page'].map((name) => bar.current?.closest(name)?.getBoundingClientRect());
    if (highlight && bar.current && view && page && top && bottom) {
      const height = bar.current.offsetHeight + GAP;
      const over = page.top + top.y * page.height - height - view.top;
      const under = view.bottom - (page.top + (bottom.y + bottom.height) * page.height + height);
      // Over the words when it can be: what comes next is still to be read. Not over a page before.
      setIsOver(start ? over >= 0 || over >= under : under < 0 && over > under);
    }
  }, [highlight?.id, to, isShown]);
  useLayoutEffect(() => {
    takeFocus.current = false; // of other words
    if (isShown && arrival !== 'mouse') {
      // The bar is beside that end.
      bar.current?.scrollIntoView?.({ block: arrival === 'list' ? 'center' : 'nearest', inline: 'nearest' });
    }
    if (isShown && (arrival === 'tag' || arrival === 'list')) {
      focusFirst();
    }
  }, [to, arrival, isShown, isOver]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(asQuote(text ?? '', shortCitation(referencesIn(queryClient)(sourceId)) || title, selection)); // missing on plain http from another machine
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
  const isTooLong = text !== null && text.length > MAX_SELECTED;
  const actions = (
    <>
      {onAsk ? (
        <button className="text-button" disabled={text === null || isTooLong} onClick={ask} type="button">
          <Icon name="ask" />
          {isTooLong ? 'Too long to ask about' : 'Ask about this'}
        </button>
      ) : null}
      <button className="text-button" disabled={text === null} onClick={() => void copy()} type="button">
        <Icon name={result === 'copied' ? 'check' : 'copy'} />
        {result === 'refused' ? 'Your browser did not allow copying' : 'Copy quote'}
      </button>
    </>
  );
  return (
    <div
      className="selection-bar"
      ref={bar}
      // Moved left by the share of its own width that it is across the page, so it never leaves it.
      style={{
        left: `${across}%`,
        top: `calc(${(isAbove ? box.y : box.y + box.height) * 100}% ${isAbove ? '-' : '+'} ${GAP}px)`,
        transform: `translate(-${across}%, ${isAbove ? '-100%' : '0'})`,
      }}
    >
      {highlight ? (
        <HighlightCard
          highlight={highlight}
          key={highlight.id}
          onKind={(kind) => (lastKind = kind)}
          onRemove={() => (takeFocus.current = true)}
          sourceId={sourceId}
        >
          {actions}
        </HighlightCard>
      ) : (
        <>
          <button
            className="text-button"
            disabled={text === null || isTooLong || add.isPending}
            onClick={() => add.mutate((categories.find(({ id }) => id === lastKind) ?? categories[0]).id)}
            type="button"
          >
            <Icon name="highlight" />
            {isTooLong ? 'Too long to highlight' : 'Highlight'}
          </button>
          {actions}
          {add.isError ? (
            <span className="selection-failure" role="alert">
              {`Not highlighted: ${errorText(add.error)}`}
            </span>
          ) : null}
        </>
      )}
      <span className="visually-hidden" role="status">
        {result === 'copied' ? 'Copied with its source and page.' : text === null ? '' : `Selected: ${text.length > 160 ? `${text.slice(0, 80)} … ${text.slice(-80)}` : text}`}
      </span>
    </div>
  );
}
