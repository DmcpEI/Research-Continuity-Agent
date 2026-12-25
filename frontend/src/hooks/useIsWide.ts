import { useSyncExternalStore } from 'react';

// Room for the sidebar, a readable column and the passages beside it.
const WIDE = '(min-width: 1100px)';

const subscribe = (onChange: () => void) => {
  const query = window.matchMedia?.(WIDE);
  query?.addEventListener('change', onChange);
  return () => query?.removeEventListener('change', onChange);
};

/** Whether the window has room for a panel beside the text; not where that cannot be known (tests). */
export const useIsWide = () => useSyncExternalStore(subscribe, () => window.matchMedia?.(WIDE).matches ?? false);
