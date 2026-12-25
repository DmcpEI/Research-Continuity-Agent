import { type ComponentProps, useMemo } from 'react';
import { Link, Markdown } from '../text/Markdown';

/** A place in the source text: where it starts and where it ends. */
export type Range = [start: number, end: number];

type HtmlNode = {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  position?: { start: { offset?: number }; end: { offset?: number } };
  children?: HtmlNode[];
};

/** Where each character of a shown text stands in what was written: "\\*" is one star, and the
 * indentation of a list's second line is not shown. Null when the two do not follow each other. */
function placesOf(shown: string, written: string, from: number): number[] | null {
  const places: number[] = [];
  let at = 0;
  for (const letter of shown) {
    at = written.indexOf(letter, at);
    if (at < 0 && letter === '\n') {
      at = written.length; // a block of code always ends its last line, also at the end of a note
    }
    if (at < 0) {
      return null;
    }
    for (let unit = 0; unit < letter.length; unit += 1) {
      places.push(from + at + unit);
    }
    at += letter.length;
  }
  return places;
}

/** Puts a <mark> around what is shown of a range of the source text. */
function rehypeMark({ source, range: [start, end] }: { source: string; range: Range }) {
  const mark = (...children: HtmlNode[]): HtmlNode => ({ type: 'element', tagName: 'mark', properties: {}, children });
  const visit = (node: HtmlNode, isCode: boolean, around: HtmlNode['position']) => {
    node.children = node.children?.flatMap((child) => {
      const position = child.position ?? around;
      const from = position?.start.offset ?? 0;
      const to = position?.end.offset ?? 0;
      const isMarked = from < end && to > start;
      if (child.type === 'element') {
        const inCode = isCode || child.tagName === 'pre';
        visit(child, inCode, position);
        return [child.tagName === 'math' && isMarked ? mark(child) : child];
      }
      const value = child.value ?? '';
      if (child.type !== 'text' && child.type !== 'raw') {
        return [child];
      }
      if (!child.position && !isCode && !value.trim()) {
        return []; // line ends between blocks: the ones of the note itself are shown (see the stylesheet)
      }
      const places = isMarked ? placesOf(value, source.slice(from, to), from) : [];
      const inRange = (place: number) => place >= start && place < end;
      const first = places ? places.findIndex(inRange) : 0;
      if (first < 0) {
        return [{ type: 'text', value }];
      }
      const last = places ? places.length - [...places].reverse().findIndex(inRange) : value.length;
      return [
        { type: 'text', value: value.slice(0, first) },
        mark({ type: 'text', value: value.slice(first, last) }),
        { type: 'text', value: value.slice(last) },
      ].filter((part) => part.value !== '');
    });
  };
  return (tree: HtmlNode) => visit(tree, false, undefined);
}

/** A link to another file of the note's own folder, or to a footnote, leads nowhere here: only its words. */
const NoteLink = (props: ComponentProps<'a'>) =>
  /^(?:https?:|mailto:)/i.test(props.href ?? '') ? <Link {...props} /> : <>{props.children}</>;
const COMPONENTS = { a: NoteLink };

/** The names at the top of a note ("---" around "tags: …") as a block of their own, not as a heading. */
const fenceTop = (text: string) => text.replace(/^---([ \t]*\n(?:(?!---)[^\n`]*\n)+)---(?=[ \t]*(?:\n|$))/, '```$1```');

/** A Markdown note as formatted text, with the range of its source marked. */
export function MarkedNote({ text, range }: { text: string; range: Range | null }) {
  const [start, end] = range ?? [text.length, text.length];
  return useMemo(
    () => (
      <Markdown components={COMPONENTS} rehypePlugins={[[rehypeMark, { source: text, range: [start, end] }]]}>
        {fenceTop(text)}
      </Markdown>
    ),
    [end, start, text],
  );
}
