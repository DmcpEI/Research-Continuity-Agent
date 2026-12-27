import type { QueryClient } from '@tanstack/react-query';
import type { ApiPaperWork, ApiSourceSummary } from '../../api/client';

/** Where react-query keeps the reading status, notes and summary of a paper. */
export const paperWorkKey = (sourceId: string) => ['paper-work', sourceId];

/** Shows what was kept, on the page and in the list, without asking the server for either again. */
export async function showKept(queryClient: QueryClient, sourceId: string, change: Partial<ApiPaperWork>) {
  void queryClient.invalidateQueries({ queryKey: ['notebook'] });
  // An answer that is still on its way is older than this change, and would put the old text back.
  await queryClient.cancelQueries({ queryKey: paperWorkKey(sourceId) });
  queryClient.setQueryData<ApiPaperWork>(paperWorkKey(sourceId), (now) => now && { ...now, ...change });
  const { reading_status, notes } = change;
  queryClient.setQueryData<ApiSourceSummary[]>(['sources'], (now) =>
    now?.map((source) =>
      source.id === sourceId
        ? {
            ...source,
            ...(reading_status === undefined ? {} : { reading_status }),
            ...(notes === undefined ? {} : { has_notes: notes.trim() !== '' }),
          }
        : source,
    ),
  );
}

export const toDay = (value: string | Date) =>
  new Date(value).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
