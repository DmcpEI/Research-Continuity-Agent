// Browser storage throws when full (about 5 MB per site) or blocked. A throw inside a React effect
// unmounts the whole app, so every write goes through here: false means nothing was saved.
export function saveToStorage(key: string, value: string): boolean {
  try {
    window.localStorage.setItem(key, value);
    return true;
  } catch (error) {
    console.warn(`Could not save ${key} in browser storage`, error);
    return false;
  }
}

/** What was saved, or null when there is nothing or storage is blocked. */
export function readFromStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}
