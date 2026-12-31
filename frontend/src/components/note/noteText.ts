/** The title of a note is its first line, "# Title"; the page shows it apart from the rest. */
export function splitNote(text: string): { title: string; body: string } {
  const [head, title] = /^# (.*)(?:\n{1,2}|$)/.exec(text) ?? ['', ''];
  return { title, body: text.slice(head.length) };
}

/** The text again. Without a title there is no heading: a note may have none. */
export const joinNote = (title: string, body: string) => (title ? `# ${title}\n\n${body}` : body);

/** A name for the file, without what a computer refuses in one. */
export const fileName = (title: string) => `${title.replace(/[\s\\/:*?"<>|\p{Cc}]+/gu, ' ').trim().slice(0, 80) || 'note'}.md`;
