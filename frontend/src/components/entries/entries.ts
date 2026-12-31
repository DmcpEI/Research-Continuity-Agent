import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { type ApiLinked, type ApiNotebookItem, type EntryKind, type ApiLabels, type EntryStatus, getNotebook } from '../../api/client';
import { labelOf } from '../../hooks/useLabels';

export const ENTRY_KINDS: Record<EntryKind, string> = { question: 'Question', idea: 'Idea', decision: 'Decision' };

export type Entry = ApiNotebookItem & { kind: EntryKind; title: string; status: EntryStatus };

export const isEntry = (item: ApiNotebookItem): item is Entry => item.id.startsWith('entry:');

/** What a status counts as, whatever it is called. */
export const MEANINGS: Record<EntryStatus, string> = { open: 'Open', done: 'Done', dropped: 'Dropped' };

/** What the user calls its status. */
export const statusName = (labels: ApiLabels, { kind, status, label }: Pick<Entry, 'kind' | 'status' | 'label'>) =>
  labelOf(labels, kind, label ?? status)?.name ?? MEANINGS[status];

/** The notebook's ID of an entry that an answer cites as a source; null for a source. */
export const toEntryId = (sourceId: string) => (sourceId.startsWith('src:entry/') ? `entry:${sourceId.slice('src:entry/'.length)}` : null);

const LINK_KINDS = { highlight: 'Highlight', note: 'Note', answer: 'Saved answer', paper: 'Paper', experiment: 'Experiment', ...ENTRY_KINDS };

/** What the other end of a link is, in words. */
export const linkKind = (labels: ApiLabels, { kind, highlight_kind }: ApiLinked) =>
  labelOf(labels, 'highlight', highlight_kind)?.name ?? LINK_KINDS[kind];

/** The entries that rest on a source, on words of it or on what cites it. */
export const useEntriesOn = (sourceId: string) =>
  useQuery({
    queryKey: ['notebook', 'on', sourceId],
    queryFn: async () => (await getNotebook({ kind: 'entry', source_id: sourceId }, 1000)).items.filter(isEntry),
  });

/** The sections of outlines that a highlight stands in. All of the paper are asked for at once: a list shows many. */
export const useSectionsOf = (highlightId: string, sourceId: string) =>
  useQuery({
    queryKey: ['notebook', 'highlights of', sourceId],
    queryFn: async () => (await getNotebook({ kind: 'highlight', source_id: sourceId }, 100_000)).items,
  }).data?.find(({ id }) => id === `highlight:${highlightId}`)?.sections ?? [];

/** Shows one thing of the notebook, or all of it. */
export function useShowInNotebook() {
  const navigate = useNavigate();
  return (itemId: string | null) => {
    navigate(itemId ? `/notebook?item=${encodeURIComponent(itemId)}` : '/notebook');
    document.getElementById('main')?.focus({ preventScroll: true });
  };
}

/** Shows one outline, one of its sections in it, or with '' all of them. */
export function useShowOutline() {
  const navigate = useNavigate();
  return (outline: string, section?: string) => {
    navigate(`/notebook?outline=${encodeURIComponent(outline)}${section ? `#${section}` : ''}`);
    document.getElementById('main')?.focus({ preventScroll: true });
  };
}
