import '@testing-library/jest-dom';

// Node 25+ ships a global localStorage that is undefined without --localstorage-file
// and shadows jsdom's. Install an in-memory Storage so tests behave like a browser.
if (typeof window.localStorage?.clear !== 'function') {
  const store = new Map<string, string>();
  const storage: Storage = {
    get length() {
      return store.size;
    },
    clear: () => store.clear(),
    getItem: (key) => store.get(key) ?? null,
    key: (index) => Array.from(store.keys())[index] ?? null,
    removeItem: (key) => {
      store.delete(key);
    },
    setItem: (key, value) => {
      store.set(key, String(value));
    },
  };
  Object.defineProperty(window, 'localStorage', { value: storage, configurable: true });
}

// jsdom has no layout, so it has no scrollIntoView; code that scrolls must not fail tests by it.
Element.prototype.scrollIntoView ??= () => undefined;

// Nor can it open a dialog over the page. A browser gives the focus back when it closes.
const openers = new WeakMap<HTMLDialogElement, Element | null>();
HTMLDialogElement.prototype.showModal ??= function showModal(this: HTMLDialogElement) {
  this.open = true;
  openers.set(this, document.activeElement);
  this.querySelector<HTMLElement>('button, input, textarea')?.focus(); // as a browser does
};
HTMLDialogElement.prototype.close ??= function close(this: HTMLDialogElement) {
  this.open = false;
  (openers.get(this) as HTMLElement | null)?.focus();
};
