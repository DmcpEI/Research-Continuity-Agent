import type { Range } from './MarkedNote';

/** One value of an experiment: its name with those it stands under, and the lines it takes in the file. */
export type Row = { name: string; value: string; range: Range };

const LINE = /^\s*(?:("(?:[^"\\]|\\.)*"): )?(.*?),?$/;
const LONGEST_LIST = 20;
/** Text without its quotes; numbers as the file has them, as "1.0" is not "1". */
const shown = (value: string): string => {
  if (value === '{}' || value === '[]') {
    return 'empty';
  }
  return value.startsWith('"') ? (JSON.parse(value) as string) : value === 'null' ? 'none' : value;
};

/** A group or list being read: its first row, and whether it holds only plain values so far. */
type Open = { name: string; isList: boolean; count: number; first: number; isPlain: boolean };

/**
 * The values of an experiment as rows, from the JSON that RCA stores: one value on each line. Read by
 * line, as JSON.parse would change numbers and refuse NaN. Null for anything else.
 */
export function experimentRows(text: string): Row[] | null {
  const rows: Row[] = [];
  const open: Open[] = [];
  let at = 0;
  try {
    for (const line of text.split('\n')) {
      const range: Range = [at + line.length - line.trimStart().length, at + line.length];
      at += line.length + 1;
      const [, key, value] = LINE.exec(line) ?? [];
      const parent = open[open.length - 1];
      if (value === '}' || value === ']') {
        if (key || !parent || parent.isList !== (value === ']')) {
          return null;
        }
        open.pop();
        const { count, name } = parent;
        if (parent.isList && parent.isPlain) {
          const items = rows.splice(parent.first);
          const more = count > LONGEST_LIST ? `, … (${count} values)` : '';
          const list = items.slice(0, LONGEST_LIST).map((item) => item.value).join(', ');
          rows.push({ name, value: list + more, range: [items[0].range[0], items[count - 1].range[1]] });
        }
        continue;
      }
      if (!value || (parent ? parent.isList === Boolean(key) : open.length > 0 || rows.length > 0 || value !== '{')) {
        return null;
      }
      const own = key ? (JSON.parse(key) as string) : parent ? `[${(parent.count += 1)}]` : '';
      const name = parent?.name && key ? `${parent.name}.${own}` : `${parent?.name ?? ''}${own}`;
      if (value === '{' || value === '[') {
        if (parent) {
          parent.isPlain = false;
        }
        open.push({ name, isList: value === '[', count: 0, first: rows.length, isPlain: true });
      } else {
        rows.push({ name, value: shown(value), range });
      }
    }
  } catch {
    return null;
  }
  return open.length === 0 && rows.length > 0 ? rows : null;
}
