import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { type ApiLinked, type ApiNotebookItem, type EntryKind, type EntryStatus, getNotebook } from '../../api/client';
import { KINDS } from '../viewer/highlights';

export const ENTRY_KINDS: Record<EntryKind, string> = { question: 'Question', idea: 'Idea', decision: 'Decision' };

/** What the three statuses are called: the same three for all, so that all that is open can be asked for. */
export const STATUS_WORDS: Record<EntryKind, Record<EntryStatus, string>> = {
  question: { open: 'Open', done: 'Answered', dropped: 'Dropped' },
  idea: { open: 'To try', done: 'Worked', dropped: 'Dropped' },
  decision: { open: 'To decide', done: 'Decided', dropped: 'Taken back' },
};

export type Entry = ApiNotebookItem & { kind: EntryKind; title: string; status: EntryStatus };

export const isEntry = (item: ApiNotebookItem): item is Entry => item.id.startsWith('entry:');

/** The notebook's ID of an entry that an answer cites as a source; null for a source. */
export const toEntryId = (sourceId: string) => (sourceId.startsWith('src:entry/') ? `entry:${sourceId.slice('src:entry/'.length)}` : null);

const LINK_KINDS = { highlight: 'Highlight', note: 'Note', answer: 'Saved answer', paper: 'Paper', experiment: 'Experiment', ...ENTRY_KINDS };

/** What the other end of a link is, in words. */
export const linkKind = ({ kind, highlight_kind }: ApiLinked) => (highlight_kind && KINDS[highlight_kind]) || LINK_KINDS[kind];

/** The entries that rest on a source, on words of it or on what cites it. */
export const useEntriesOn = (sourceId: string) =>
  useQuery({
    queryKey: ['notebook', 'on', sourceId],
    queryFn: async () => (await getNotebook({ kind: 'entry', source_id: sourceId }, 1000)).items.filter(isEntry),
  });

/** Shows one thing of the notebook, or all of it. */
export function useShowInNotebook() {
  const navigate = useNavigate();
  return (itemId: string | null) => {
    navigate(itemId ? `/notebook?item=${encodeURIComponent(itemId)}` : '/notebook');
    document.getElementById('main')?.focus({ preventScroll: true });
  };
}
