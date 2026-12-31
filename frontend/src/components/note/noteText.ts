/** The title of a note is its first line, "# Title"; the page shows it apart from the rest. An empty line before a
 * heading says that it is one of the text. */
export function splitNote(text: string): { title: string; body: string } {
  if (/^\n+# /.test(text)) {
    return { title: '', body: text.slice(1) };
  }
  const [head, title] = /^# (.*)(?:\n{1,2}|$)/.exec(text) ?? ['', ''];
  return { title, body: text.slice(head.length) };
}

/** The text again. Without a title there is no heading: a note may have none. */
export const joinNote = (title: string, body: string) => (title ? `# ${title}\n\n${body}` : /^\n*# /.test(body) ? `\n${body}` : body);

/** A name for the file, without what a computer refuses in one. */
export const fileName = (title: string) => `${title.replace(/[\s\\/:*?"<>|\p{Cc}]+/gu, ' ').trim().slice(0, 80) || 'note'}.md`;

/** What a note from a template starts with: {date} becomes the day where the reader is, as 2026-12-31. */
export const fillTemplate = (text: string, now = new Date()) =>
  text.replace(/\{date\}/g, [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((part) => String(part).padStart(2, '0')).join('-'));

const isInWord = (text: string, at: number) => /^[\p{L}\p{N}]{2}$/u.test(text.slice(Math.max(0, at - 1), at + 1));

/** Where a line that RCA read stands in the text of now: at its place, or else the nearest one to it that says the same. */
export function placeOf(text: string, { line, at, text: words }: { line: number; at: number; text: string }): [number, number] | null {
  const before = text.split('\n').slice(0, line);
  const place = before.reduce((sum, one) => sum + one.length + 1, 0) + at;
  let nearest = -1;
  for (let found = text.indexOf(words); found >= 0; found = text.indexOf(words, found + 1)) {
    const isWhole = !isInWord(text, found) && !isInWord(text, found + words.length);
    if (isWhole && (nearest < 0 || Math.abs(found - place) < Math.abs(nearest - place))) {
      nearest = found;
    }
  }
  return nearest < 0 ? null : [nearest, nearest + words.length];
}
