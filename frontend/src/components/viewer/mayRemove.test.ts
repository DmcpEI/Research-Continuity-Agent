import { mayRemove } from './highlights';

describe('Removing a highlight (step 72b)', () => {
  afterEach(() => void vi.restoreAllMocks());

  it.each([
    ['', 0, null],
    ['', 1, 'Remove this highlight? What you use it in keeps its words, but no longer leads to the paper.'],
    ['mine', 0, 'Remove this highlight and your note on it?'],
    ['mine', 2, 'Remove this highlight and your note on it? What you use it in keeps its words, but no longer leads to the paper.'],
  ])('asks with the note “%s” and %i uses: %s', (note, usedIn, question) => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    expect(mayRemove(note, usedIn)).toBe(question === null);
    expect(confirm.mock.calls).toEqual(question === null ? [] : [[question]]);
  });
});
