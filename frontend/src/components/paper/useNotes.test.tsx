import { act, renderHook } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { discardNotes, type NotesTarget, useNotes, useUnsavedNotes } from './useNotes';

it('draws the pages that list unsaved texts only when there are some', () => {
  const target: NotesTarget = { key: 'paper p', sourceId: 'p', what: 'paper', kept: () => '', load: vi.fn(), save: vi.fn() };
  const drawn = vi.fn();
  const list = renderHook(() => drawn(useUnsavedNotes()));
  const notes = renderHook(() => useNotes(target));
  try {
    act(() => notes.result.current.type('a'));
    act(() => notes.result.current.type('ab'));
    expect(notes.result.current.text).toBe('ab');
    expect(drawn).toHaveBeenCalledTimes(1);
  } finally {
    act(() => discardNotes(target.key));
    notes.unmount();
    list.unmount();
  }
});
