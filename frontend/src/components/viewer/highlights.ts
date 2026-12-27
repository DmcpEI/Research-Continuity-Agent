import { type QueryClient, useQuery } from '@tanstack/react-query';
import { type ApiHighlight, type ApiHighlights, type ApiSourceSummary, changeHighlight, getHighlights, type HighlightKind } from '../../api/client';
import type { NotesTarget } from '../paper/useNotes';
import { inOrder, isSamePlace, type Place, type WordSelection } from './wordSelection';

/** In the order they are offered. The first letters differ: they stand in the margin of the page. */
export const KINDS: Record<HighlightKind, string> = {
  important: 'Important',
  method: 'Method',
  result: 'Result',
  limitation: 'Limitation',
};

export const highlightsKey = (sourceId: string) => ['highlights', sourceId];

/** The words marked in a paper, in reading order. */
export const useHighlights = (sourceId: string) =>
  useQuery({ queryKey: highlightsKey(sourceId), queryFn: () => getHighlights(sourceId) });

export const toSelection = (place: NonNullable<ApiHighlight['place']>): WordSelection => ({
  from: { page: place.first_page, word: place.first_word },
  to: { page: place.last_page, word: place.last_word },
});

export const toPlace = (selection: WordSelection): NonNullable<ApiHighlight['place']> => {
  const [first, last] = inOrder(selection);
  return { first_page: first.page, first_word: first.word, last_page: last.page, last_word: last.word };
};

const compare = (a: Place, b: Place) => a.page - b.page || a.word - b.word;

/** The highlight of exactly these words; the one that was opened when there are two. */
export function highlightOf(selection: WordSelection, highlights: readonly ApiHighlight[]): ApiHighlight | undefined {
  const [first, last] = inOrder(selection);
  const same = highlights.filter(({ place }) => {
    const own = place && toSelection(place);
    return own && isSamePlace(own.from, first) && isSamePlace(own.to, last);
  });
  return same.find(({ id }) => id === selection.opened) ?? same[0];
}

/** The highlight a word is in; of several, the one that begins last: it lies on the others. */
export function highlightAt(word: Place, highlights: readonly ApiHighlight[]): ApiHighlight | undefined {
  return highlights
    .flatMap((highlight) => (highlight.place ? [{ highlight, ...toSelection(highlight.place) }] : []))
    .filter(({ from, to }) => compare(from, word) <= 0 && compare(word, to) <= 0)
    .sort((a, b) => compare(b.from, a.from) || compare(a.to, b.to))[0]?.highlight;
}

/** Shows a change that the server has kept, without asking it for all of them again. */
export async function showHighlights(
  queryClient: QueryClient,
  sourceId: string,
  change: (now: ApiHighlight[]) => ApiHighlight[],
) {
  const queryKey = highlightsKey(sourceId);
  void queryClient.invalidateQueries({ queryKey: ['notebook'] });
  // An answer that is still on its way is older than this change.
  await queryClient.cancelQueries({ queryKey });
  const now = queryClient.getQueryData<ApiHighlights>(queryKey);
  if (!now) {
    await Promise.all([queryKey, ['sources']].map((stale) => queryClient.invalidateQueries({ queryKey: stale })));
    return;
  }
  const highlights = change(now.highlights);
  queryClient.setQueryData<ApiHighlights>(queryKey, { ...now, highlights });
  queryClient.setQueryData<ApiSourceSummary[]>(['sources'], (sources) =>
    sources?.map((source) => (source.id === sourceId ? { ...source, highlight_count: highlights.length } : source)),
  );
}

export const withHighlight = (added: ApiHighlight) => (now: ApiHighlight[]) =>
  [...now.filter(({ id }) => id !== added.id), added].sort((a, b) => {
    const [one, other] = [a, b].map(({ place, page }) => (place ? toSelection(place).from : { page, word: 0 }));
    return compare(one, other);
  });

export const withChange = (id: string, change: Partial<ApiHighlight>) => (now: ApiHighlight[]) =>
  now.map((highlight) => (highlight.id === id ? { ...highlight, ...change } : highlight));

export const withoutHighlight = (id: string) => (now: ApiHighlight[]) => now.filter((highlight) => highlight.id !== id);

/** Asks before something goes that cannot be marked again. */
export function mayRemove(note: string, usedIn: number): boolean {
  const hasNote = note.trim() !== '';
  const question = hasNote ? 'Remove this highlight and your note on it?' : 'Remove this highlight?';
  const lost = usedIn > 0 ? ' What you use it in keeps its words, but no longer leads to the paper.' : '';
  return (!hasNote && !lost) || window.confirm(question + lost);
}

export const noteKey = (id?: string) => `highlight ${id}`;

/** The note of a highlight, for useNotes. */
export const noteOf = (queryClient: QueryClient, sourceId: string, { id }: ApiHighlight): NotesTarget => {
  const find = (all?: ApiHighlights) => all?.highlights.find((highlight) => highlight.id === id);
  return {
    key: noteKey(id),
    sourceId,
    isOnWords: true,
    kept: () => find(queryClient.getQueryData<ApiHighlights>(highlightsKey(sourceId)))?.note ?? '',
    load: async () => find(await getHighlights(sourceId))?.note ?? '',
    save: async (note, note_before) => {
      await changeHighlight(id, { note, note_before });
      await showHighlights(queryClient, sourceId, withChange(id, { note }));
    },
  };
};
