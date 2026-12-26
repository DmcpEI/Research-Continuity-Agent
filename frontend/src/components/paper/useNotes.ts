import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import type { QueryClient } from '@tanstack/react-query';
import { ApiError, type ApiPaperWork, changePaperWork, errorText, getPaperWork } from '../../api/client';
import { paperWorkKey, showKept } from './paperWork';

/** What the notes are on, a paper or words marked in it, and how they are kept. */
export type NotesTarget = {
  key: string;
  sourceId: string;
  isOnWords: boolean;
  /** What the app shows as kept. */
  kept: () => string;
  load: () => Promise<string>;
  /** Keeps them when the server still has `before`, and shows them as kept. */
  save: (text: string, before: string) => Promise<void>;
};

/** Notes the server does not have yet. */
type Draft = {
  text: string;
  /** What the server had when typing began: it refuses to replace anything else. */
  before: string;
  target: NotesTarget;
  problem?: { reason: string; isConflict: boolean; isGone: boolean };
};

export const notesOfPaper = (queryClient: QueryClient, sourceId: string): NotesTarget => ({
  key: sourceId,
  sourceId,
  isOnWords: false,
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
  unsaved = [...drafts.values()].flatMap(({ target, text, problem }) => (problem ? [{ target, text, ...problem }] : []));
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
      const { text, before, target } = draft;
      drafts.set(key, { text, before, target });
      tellAll();
      await target.save(text, before);
      const now = drafts.get(key);
      if (now?.text === text) {
        drafts.delete(key);
      } else if (now) {
        drafts.set(key, { ...now, before: text });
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

/** Puts what another window wrote before what was typed here, and saves that. */
export async function keepBoth({ key, load }: NotesTarget) {
  try {
    const kept = await load();
    const draft = drafts.get(key);
    if (draft) {
      const text = [kept, draft.text].filter((part) => part.trim()).join('\n\n');
      drafts.set(key, { ...draft, text, before: kept });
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

/** Notes on the paper itself, not on words of it. */
export const hasDraft = (sourceId: string) => drafts.has(sourceId);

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
    setWasTyped(true);
    drafts.set(key, { ...(drafts.get(key) ?? { before: kept, target }), text });
    tellAll();
    window.clearTimeout(timer.current);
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
    keepBoth: () => void keepBoth(target),
    discard: () => askToDiscard(key),
    problem: draft?.problem,
    state: draft?.problem ? 'failed' : isSending && draft ? 'saving' : draft ? 'typing' : wasTyped ? 'saved' : 'untouched',
  } as const;
}
