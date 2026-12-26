import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { type QueryClient, useQueryClient } from '@tanstack/react-query';
import { ApiError, type ApiPaperWork, changePaperWork, errorText, getPaperWork } from '../../api/client';
import { paperWorkKey, showKept } from './paperWork';

/** Notes the server does not have yet. */
type Draft = {
  text: string;
  /** What the server had when typing began: it refuses to replace anything else. */
  before: string;
  queryClient: QueryClient;
  problem?: { reason: string; isConflict: boolean };
};

const PAUSE = 800; // after the last key

// By paper and outside the page, which can be left and opened again while its notes are being saved.
const drafts = new Map<string, Draft>();
const sending = new Set<string>();
const listeners = new Set<() => void>();
let unsaved: { sourceId: string; reason: string }[] = [];

function tellAll() {
  unsaved = [...drafts].flatMap(([sourceId, { problem }]) => (problem ? [{ sourceId, reason: problem.reason }] : []));
  listeners.forEach((listener) => listener());
}
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

/** Saves the notes of a paper: one request at a time, and again for what was typed meanwhile. */
export async function saveNotes(sourceId: string) {
  if (sending.has(sourceId)) {
    return;
  }
  sending.add(sourceId);
  try {
    for (let draft = drafts.get(sourceId); draft; draft = drafts.get(sourceId)) {
      const { text, before, queryClient } = draft;
      drafts.set(sourceId, { text, before, queryClient });
      tellAll();
      await changePaperWork(sourceId, { notes: text, notes_before: before });
      await showKept(queryClient, sourceId, { notes: text });
      const now = drafts.get(sourceId);
      if (now?.text === text) {
        drafts.delete(sourceId);
      } else if (now) {
        drafts.set(sourceId, { ...now, before: text });
      }
    }
  } catch (error) {
    const now = drafts.get(sourceId); // gone when the paper was removed meanwhile
    if (now) {
      const isConflict = error instanceof ApiError && error.status === 409;
      drafts.set(sourceId, { ...now, problem: { reason: errorText(error), isConflict } });
    }
  } finally {
    sending.delete(sourceId);
    tellAll();
  }
}

/** Puts what another window wrote before what was typed here, and saves that. */
async function keepBoth(sourceId: string) {
  try {
    const { notes } = await getPaperWork(sourceId);
    const draft = drafts.get(sourceId);
    if (draft) {
      const text = [notes, draft.text].filter((part) => part.trim()).join('\n\n');
      drafts.set(sourceId, { ...draft, text, before: notes });
    }
  } catch {
    // The save below fails for the same reason, and says so.
  }
  await saveNotes(sourceId);
}

/** For a paper that was removed: one added later under the same name starts with nothing. */
export function forgetNotes(sourceId: string) {
  drafts.delete(sourceId);
  tellAll();
}

export const hasDraft = (sourceId: string) => drafts.has(sourceId);

/** The papers whose notes could not be saved, and why. */
export const useUnsavedNotes = () => useSyncExternalStore(subscribe, () => unsaved);

window.addEventListener('beforeunload', (event) => {
  if (drafts.size > 0) {
    drafts.forEach((_draft, sourceId) => void saveNotes(sourceId));
    event.preventDefault(); // the browser asks before the words are lost
  }
});

/** The notes of one paper, saved while they are typed, on leaving the field and on leaving the page. */
export function useNotes(sourceId: string) {
  const queryClient = useQueryClient();
  const draft = useSyncExternalStore(subscribe, () => drafts.get(sourceId));
  const isSending = useSyncExternalStore(subscribe, () => sending.has(sourceId));
  const [wasTyped, setWasTyped] = useState(draft !== undefined);
  const timer = useRef(0);
  // Read here and not handed down: a save changes it in the same moment as it ends the draft.
  const kept = queryClient.getQueryData<ApiPaperWork>(paperWorkKey(sourceId))?.notes ?? '';

  const save = () => {
    window.clearTimeout(timer.current);
    void saveNotes(sourceId);
  };

  const type = (text: string) => {
    setWasTyped(true);
    drafts.set(sourceId, { ...(drafts.get(sourceId) ?? { before: kept, queryClient }), text });
    tellAll();
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(save, PAUSE);
  };

  useEffect(() => {
    void saveNotes(sourceId); // what an earlier visit could not save
    return () => {
      window.clearTimeout(timer.current);
      void saveNotes(sourceId);
    };
  }, [sourceId]);

  return {
    text: draft?.text ?? kept,
    type,
    save,
    keepBoth: () => void keepBoth(sourceId),
    problem: draft?.problem,
    state: draft?.problem ? 'failed' : isSending && draft ? 'saving' : draft ? 'typing' : wasTyped ? 'saved' : 'untouched',
  } as const;
}
