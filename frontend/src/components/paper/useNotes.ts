import { useCallback, useEffect, useRef, useState } from 'react';
import { changePaperWork, errorText } from '../../api/client';

/** What was typed and the server does not have yet, by paper: leaving the page never loses it. */
const unsaved = new Map<string, string>();

const PAUSE = 800; // after the last key

type Saving = { state: 'saved' | 'saving' | 'typing' } | { state: 'failed'; reason: string };

/** The notes of one paper, saved while they are typed, on leaving the field and on leaving the page. */
export function useNotes(sourceId: string, kept: string, onSaved: (notes: string) => void) {
  const [text, setText] = useState(() => unsaved.get(sourceId) ?? kept);
  const [saving, setSaving] = useState<Saving | null>(null);
  const timer = useRef(0);
  const isSending = useRef(false);
  const tell = useRef(onSaved);
  tell.current = onSaved;

  // One request at a time, and then again for what was typed meanwhile, so the newest is kept.
  const save = useCallback(async () => {
    window.clearTimeout(timer.current);
    if (isSending.current) {
      return;
    }
    isSending.current = true;
    try {
      for (let next = unsaved.get(sourceId); next !== undefined; next = unsaved.get(sourceId)) {
        setSaving({ state: 'saving' });
        await changePaperWork(sourceId, { notes: next });
        tell.current(next);
        if (unsaved.get(sourceId) === next) {
          unsaved.delete(sourceId);
          setSaving({ state: 'saved' });
        }
      }
    } catch (error) {
      setSaving({ state: 'failed', reason: errorText(error) });
    } finally {
      isSending.current = false;
    }
  }, [sourceId]);

  const type = (next: string) => {
    setText(next);
    unsaved.set(sourceId, next);
    setSaving((now) => (now?.state === 'failed' ? now : { state: 'typing' }));
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void save(), PAUSE);
  };

  useEffect(() => {
    void save(); // what an earlier visit could not save
    const handleClose = (event: BeforeUnloadEvent) => {
      if (unsaved.size > 0) {
        void save();
        event.preventDefault(); // the browser asks before the words are lost
      }
    };
    window.addEventListener('beforeunload', handleClose);
    return () => {
      window.removeEventListener('beforeunload', handleClose);
      void save();
    };
  }, [save]);

  return { text, type, save, saving };
}
