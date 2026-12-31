import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { ApiError, type ApiPaperWork, changePaperWork, errorText, getPaperWork } from '../../api/client';
import { paperWorkKey, showKept } from './paperWork';

/** What the notes are on, such as a paper or words marked in it, or a note of its own, and how they are kept. */
export type NotesTarget = {
  key: string;
  sourceId: string;
  what: 'paper' | 'words' | 'note' | 'template' | 'section';
  /** Its name, when that is not the title of the source. */
  called?: (text: string) => string | undefined;
  /** What the app shows as kept. */
  kept: () => string;
  /** What the server has, when the app shows something that is not saved yet. */
  before?: () => string;
  load: () => Promise<string>;
  /** Keeps them when the server still has `before`, and shows them as kept. `keep`: `before` was written in another
   * window and is to stay as an earlier version. */
  save: (text: string, before: string, keep?: boolean) => Promise<void>;
};

/** Notes the server does not have yet. */
type Draft = {
  text: string;
  /** What the server had when typing began: it refuses to replace anything else. */
  before: string;
  keep?: boolean;
  target: NotesTarget;
  problem?: { reason: string; isConflict: boolean; isGone: boolean };
};

export const notesOfPaper = (queryClient: QueryClient, sourceId: string): NotesTarget => ({
  key: sourceId,
  sourceId,
  what: 'paper',
  kept: () => queryClient.getQueryData<ApiPaperWork>(paperWorkKey(sourceId))?.notes ?? '',
  load: async () => (await getPaperWork(sourceId)).notes,
  save: async (notes, notes_before) => {
    await changePaperWork(sourceId, { notes, notes_before });
    await showKept(queryClient, sourceId, { notes });
  },
});

const PAUSE = 800; // after the last key

// By target and outside the page, which can be left and opened again while its notes are being saved.
const drafts = new Map<string, Draft>();
const sending = new Set<string>();
const listeners = new Set<() => void>();
export type Unsaved = Pick<Draft, 'target' | 'text'> & NonNullable<Draft['problem']>;
let unsaved: Unsaved[] = [];

function tellAll() {
  const now = [...drafts.values()].flatMap(({ target, text, problem }) => (problem ? [{ target, text, ...problem }] : []));
  if (now.length > 0 || unsaved.length > 0) {
    unsaved = now; // else each key typed anywhere would draw the pages that list them anew
  }
  listeners.forEach((listener) => listener());
}
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

/** Saves notes: one request at a time, and again for what was typed meanwhile. */
export async function saveNotes(key: string) {
  if (sending.has(key)) {
    return;
  }
  sending.add(key);
  try {
    for (let draft = drafts.get(key); draft; draft = drafts.get(key)) {
      const { text, before, keep, target } = draft;
      drafts.set(key, { text, before, keep, target });
      tellAll();
      await target.save(text, before, keep);
      const now = drafts.get(key);
      if (now?.text === text) {
        drafts.delete(key);
      } else if (now) {
        drafts.set(key, { ...now, before: text, keep: false });
      }
    }
  } catch (error) {
    const now = drafts.get(key); // gone when the paper or the highlight was removed meanwhile
    if (now) {
      const status = error instanceof ApiError ? error.status : 0;
      const problem = { reason: errorText(error), isConflict: status === 409, isGone: status === 404 };
      drafts.set(key, { ...now, problem });
    }
  } finally {
    sending.delete(key);
    tellAll();
  }
}

/** Puts what another window wrote before what was typed here, and saves that. Of a whole note, the other text becomes
 * an earlier version: twice the same note in one is of no use. */
export async function keepBoth({ key, load, what }: NotesTarget) {
  try {
    const kept = await load();
    const draft = drafts.get(key);
    if (draft) {
      const text = what === 'note' ? draft.text : [kept, draft.text].filter((part) => part.trim()).join('\n\n');
      drafts.set(key, { ...draft, text, before: kept, keep: what === 'note' });
    }
  } catch {
    // The save below fails for the same reason, and says so.
  }
  await saveNotes(key);
}

/** What was typed is only here: asked before it goes. */
export function askToDiscard(key: string) {
  if (window.confirm('Discard what you wrote? It is not saved anywhere else.')) {
    discardNotes(key);
  }
}

export function discardNotes(key: string) {
  drafts.delete(key);
  tellAll();
}

/** For a paper that was removed: one added later under the same name starts with nothing. */
export function forgetNotes(sourceId: string) {
  [...drafts.values()].filter(({ target }) => target.sourceId === sourceId).forEach(({ target }) => drafts.delete(target.key));
  tellAll();
}

/** Whether something is typed that is not saved yet; of notes on a paper the key is its ID. */
export const hasDraft = (key: string) => drafts.has(key);
/** What is typed and not saved yet. */
export const draftOf = (key: string) => drafts.get(key)?.text;
export const useIsDraft = (key: string) => useSyncExternalStore(subscribe, () => drafts.has(key));

/** The notes that could not be saved, and why. */
export const useUnsavedNotes = () => useSyncExternalStore(subscribe, () => unsaved);

window.addEventListener('beforeunload', (event) => {
  if (drafts.size > 0) {
    drafts.forEach((_draft, key) => void saveNotes(key));
    event.preventDefault(); // the browser asks before the words are lost
  }
});

/** Notes on one thing, saved while they are typed, on leaving the field and on leaving the page. */
export function useNotes(target: NotesTarget) {
  const { key } = target;
  const draft = useSyncExternalStore(subscribe, () => drafts.get(key));
  const isSending = useSyncExternalStore(subscribe, () => sending.has(key));
  const [wasTyped, setWasTyped] = useState(draft !== undefined);
  const timer = useRef(0);
  // Read here and not handed down: a save changes it in the same moment as it ends the draft.
  const kept = target.kept();

  const save = () => {
    window.clearTimeout(timer.current);
    void saveNotes(key);
  };

  const type = (text: string) => {
    window.clearTimeout(timer.current);
    if (text === kept && !sending.has(key) && !drafts.get(key)?.problem) {
      setWasTyped(false);
      drafts.delete(key); // typed and taken back: there is nothing to save
      tellAll();
      return;
    }
    setWasTyped(true);
    drafts.set(key, { ...(drafts.get(key) ?? { before: target.before?.() ?? kept, target }), text });
    tellAll();
    timer.current = window.setTimeout(save, PAUSE);
  };

  useEffect(() => {
    void saveNotes(key); // what an earlier visit could not save
    return () => {
      window.clearTimeout(timer.current);
      void saveNotes(key);
    };
  }, [key]);

  return {
    text: draft?.text ?? kept,
    type,
    save,
    what: target.what,
    keepBoth: () => void keepBoth(target),
    discard: () => askToDiscard(key),
    problem: draft?.problem,
    state: draft?.problem ? 'failed' : isSending && draft ? 'saving' : draft ? 'typing' : wasTyped ? 'saved' : 'untouched',
  } as const;
}
