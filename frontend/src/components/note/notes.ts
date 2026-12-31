import type { QueryClient } from '@tanstack/react-query';
import { type ApiLabels, type ApiNoteText, type ApiSourceSummary, changeLabel, getLabels, getNoteText, saveNoteText } from '../../api/client';
import { LABELS_KEY } from '../../hooks/useLabels';
import type { NotesTarget } from '../paper/useNotes';
import { splitNote } from './noteText';

/** Where react-query keeps the text of a note, and the list of its earlier versions. */
export const noteTextKey = (id: string) => ['note-text', id];
export const versionsKey = (id: string) => ['note-versions', id];
export const helpKey = (id: string) => ['note-help', id];

export const isNote = (sourceId: string) => sourceId.startsWith('src:note/');

// What a note starts with that is not saved yet: it is saved once something is typed.
const started = new Map<string, string>();

/** An ID for a new note, which starts with `text`. */
export function startNote(text = ''): string {
  const digits = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0'));
  const id = `src:note/note-${digits.join('')}`;
  started.set(id, text);
  return id;
}

/** What a note that is not saved yet starts with instead. */
export const startWith = (id: string, text: string) => void started.set(id, text);

/** Made here, with no other copy anywhere. */
export const isWrittenHere = (id: string) => /^src:note\/note-[\da-f]{32}$/.test(id);

export const isStarted = (id: string) => started.has(id);

/** Keeps a text and shows it as kept, here and in the lists. */
export async function keepNote(queryClient: QueryClient, id: string, text: string, before: string, keep = false) {
  const saved = await saveNoteText(id, { text, before, keep });
  // An answer that is still on its way is older than this one, and would put the old text back.
  await queryClient.cancelQueries({ queryKey: noteTextKey(id) });
  // As it was typed, which is what the next save replaces.
  queryClient.setQueryData<ApiNoteText>(noteTextKey(id), { ...saved, text });
  started.delete(id); // from now on the server has it
  const listed = queryClient.getQueryData<ApiSourceSummary[]>(['sources'])?.find((source) => source.id === id);
  if (listed?.title !== saved.title) {
    void queryClient.invalidateQueries({ queryKey: ['sources'] });
    void queryClient.invalidateQueries({ queryKey: ['status'] });
  }
  void queryClient.invalidateQueries({ queryKey: ['notebook'] });
  void queryClient.invalidateQueries({ queryKey: versionsKey(id) });
  void queryClient.invalidateQueries({ queryKey: helpKey(id) }); // is of a text before this one
}

export const wholeNote = (queryClient: QueryClient, id: string): NotesTarget => {
  const saved = () => queryClient.getQueryData<ApiNoteText>(noteTextKey(id))?.text;
  return {
    key: `whole ${id}`,
    sourceId: id,
    what: 'note',
    called: (text) => splitNote(text).title.trim() || (isWrittenHere(id) ? 'Untitled note' : undefined),
    kept: () => saved() ?? started.get(id) ?? '',
    before: () => saved() ?? '',
    load: async () => (await getNoteText(id)).text,
    save: (text, before, keep) => keepNote(queryClient, id, text, before, keep),
  };
};

/** The text of a template for notes, which is saved while it is typed like a note. */
export const textOfTemplate = (queryClient: QueryClient, id: string): NotesTarget => {
  const find = (labels?: ApiLabels) => labels?.template.find((template) => template.id === id);
  const shown = () => find(queryClient.getQueryData<ApiLabels>(LABELS_KEY));
  return {
    key: `template ${id}`,
    sourceId: `template/${id}`,
    what: 'template',
    called: (text) => shown()?.name ?? (splitNote(text).title.trim() || 'Untitled'),
    kept: () => shown()?.text ?? '',
    load: async () => find(await getLabels())?.text ?? '',
    save: async (text, text_before) => {
      await changeLabel('template', id, { text, text_before });
      await queryClient.cancelQueries({ queryKey: LABELS_KEY }); // an older answer would put the old text back
      queryClient.setQueryData<ApiLabels>(
        LABELS_KEY,
        (labels) => labels && { ...labels, template: labels.template.map((one) => (one.id === id ? { ...one, text } : one)) },
      );
      void queryClient.invalidateQueries({ queryKey: LABELS_KEY }); // that answer could have had a new name
    },
  };
};
