import { fileName, fillTemplate, joinNote, splitNote } from './noteText';

describe('A note as a title and a body', () => {
  it.each([
    ['# Week 7\n\nText.', 'Week 7', 'Text.'],
    ['# Week 7\nText.', 'Week 7', 'Text.'],
    ['# Week 7', 'Week 7', ''],
    ['# Week 7 ', 'Week 7 ', ''], // a space being typed stays
    ['# Week 7\n\n\nText.', 'Week 7', '\nText.'], // and so does an empty line
    ['Text.\n\n# Not a title', '', 'Text.\n\n# Not a title'],
    ['## Smaller', '', '## Smaller'],
    ['#tag', '', '#tag'],
    ['\n# A heading\n\nText.', '', '# A heading\n\nText.'], // of the text: only a first line is a title
    ['', '', ''],
  ])('%j', (text, title, body) => {
    expect(splitNote(text)).toEqual({ title, body });
  });

  it('comes back the same from the page', () => {
    for (const [title, body] of [['A', ''], ['A', '\n\nx'], ['', 'x'], ['A ', ' x\n'], ['# A', '# x'], ['', '# x'], ['', '\n# x'], ['', '# ']]) {
      expect(splitNote(joinNote(title, body))).toEqual({ title, body });
    }
  });

  it('from a template has the day of the reader in it', () => {
    expect(fillTemplate('# {date}\n{date} {Date}', new Date(2027, 0, 5, 23, 59))).toBe('# 2027-01-05\n2027-01-05 {Date}');
  });

  it('names its file without what a computer refuses', () => {
    expect(fileName('Week 7: 3/4 "done"?')).toBe('Week 7 3 4 done.md');
    expect(fileName('')).toBe('note.md');
    expect(fileName('///')).toBe('note.md');
  });
});
