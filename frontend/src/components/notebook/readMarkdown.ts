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
