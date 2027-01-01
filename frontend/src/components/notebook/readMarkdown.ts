import type { Nodes, Root } from 'mdast';
import remarkGfm from 'remark-gfm';
import remarkParse from 'remark-parse';
import { unified } from 'unified';

const parser = unified().use(remarkParse).use(remarkGfm);

/** Markdown as the app shows it, read. */
export const readMarkdown = (markdown: string): Root => parser.parse(markdown);

/** Every node, each before those in it. */
export function everyNode(node: Nodes): Nodes[] {
  const found: Nodes[] = [];
  const left = [node];
  for (let next = left.pop(); next; next = left.pop()) {
    found.push(next);
    if ('children' in next) {
      left.push(...[...next.children].reverse());
    }
  }
  return found;
}

/** Where a node stands. Only links that are found in plain text have no place, and none is asked for. */
export const placeOf = ({ position }: Nodes) => ({ start: position?.start.offset ?? 0, end: position?.end.offset ?? 0 });

export type Edit = { start: number; end: number; to: string };

/** The text with each of these places written anew; none may lie in another. */
export function edited(text: string, edits: readonly Edit[]): string {
  let at = 0;
  const parts = [...edits]
    .sort((a, b) => a.start - b.start)
    .flatMap(({ start, end, to }) => {
      const before = text.slice(at, start);
      at = end;
      return [before, to];
    });
  return [...parts, text.slice(at)].join('');
}

const nameOf = (text: string) => text.toLowerCase().replace(/\s+/g, ' ');
const LABEL = /\[(?:\\.|[^[\]\\])*\]/;

/** The parts of one file. A link or a footnote with a name leads to what its own note says, also when another note has
 * the same name; and a list does not go on in the next. */
export function together(parts: readonly string[]): string {
  const roots = parts.map(readMarkdown);
  const read = parts.map(nameOf);
  const named = parts.map((part, index) => {
    const nodes = everyNode(roots[index]);
    const names = new Map<string, string>(); // "[^1]" or "[1]", and the new one
    for (const node of nodes) {
      if (node.type === 'definition' || node.type === 'footnoteDefinition') {
        const { start, end } = placeOf(node);
        const old = nameOf(LABEL.exec(part.slice(start, end))?.[0] ?? '');
        if (old && read.some((text, other) => other !== index && text.includes(old))) {
          let next = `${old.slice(0, -1)}-${index}]`;
          while (read.some((text) => text.includes(next))) {
            next = `${next.slice(0, -1)}-${index}]`;
          }
          names.set(old, next);
        }
      }
    }
    const edits = nodes.flatMap((node): Edit[] => {
      const isReference = node.type === 'linkReference' || node.type === 'imageReference';
      if (!isReference && node.type !== 'footnoteReference' && node.type !== 'definition' && node.type !== 'footnoteDefinition') {
        return [];
      }
      const { start, end } = placeOf(node);
      const own = part.slice(start, end);
      const label = isReference ? (new RegExp(`${LABEL.source}$`).exec(own)?.[0] ?? '') : (LABEL.exec(own)?.[0] ?? '');
      if (isReference && node.referenceType !== 'full') {
        // Its words are its name: "[a]" or "[a][]".
        const words = label === '[]' ? own.slice(0, -2) : own;
        const next = names.get(nameOf(words.replace(/^!/, '')));
        return next ? [{ start: start + words.length, end, to: next }] : [];
      }
      const next = names.get(nameOf(label));
      const at = isReference ? end - label.length : start;
      return next ? [{ start: at, end: at + label.length, to: next }] : [];
    });
    return edited(part, edits);
  });
  const isList = (node?: Nodes) => node?.type === 'list';
  return named
    .map((part, index) => {
      const before = roots[index - 1]?.children;
      return isList(before?.[before.length - 1]) && isList(roots[index].children[0]) ? `<!-- -->\n\n${part}` : part;
    })
    .join('\n\n');
}
