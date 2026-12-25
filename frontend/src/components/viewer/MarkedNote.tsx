import { type ComponentProps, type ReactNode, useMemo } from 'react';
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

// "&gt;" is one sign on the page.
const ENTITY = /&(?:#\d{1,7}|#[xX][\da-fA-F]{1,6}|[a-zA-Z][\da-zA-Z]{1,31});/y;

/** Where each character of a shown text stands in what was written: "\\*" is one star, and the
 * indentation of a list's second line is not shown. Null when the two do not follow each other. */
function placesOf(shown: string, written: string, from: number): number[] | null {
  const places: number[] = [];
  let at = 0;
  for (const letter of shown) {
    const isSpace = /\s/.test(letter);
    if (isSpace && /\s/.test(written[at] ?? '')) {
      places.push(from + at); // a line end in a piece of code is shown as a space
      at += 1;
      continue;
    }
    while (!isSpace && /\s/.test(written[at] ?? '')) {
      at += 1;
    }
    ENTITY.lastIndex = at;
    const [entity] = ENTITY.exec(written) ?? [];
    const isEntity = entity !== undefined && (letter !== '&' || /^&(?:amp|#38|#[xX]26);$/.test(entity));
    if (!isEntity) {
      at = written.indexOf(letter, at);
    }
    if (at < 0 && letter === '\n') {
      at = written.length; // a block of code always ends its last line, also at the end of a note
    }
    if (at < 0) {
      return null;
    }
    for (let unit = 0; unit < letter.length; unit += 1) {
      places.push(from + at + (isEntity ? 0 : unit));
    }
    at += isEntity ? entity.length : letter.length;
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
        if ((child.properties?.className as string[] | undefined)?.includes('formula')) {
          return [isMarked ? mark(child) : child]; // marked as a whole
        }
        visit(child, isCode || child.tagName === 'pre', position);
        return [child];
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
const NoteLink = (props: ComponentProps<'a'>) => {
  if ('data-footnote-backref' in props) {
    return null; // the arrow back
  }
  return /^(?:https?:|mailto:)/i.test(props.href ?? '') ? <Link {...props} /> : <>{props.children}</>;
};
const COMPONENTS = { a: NoteLink };

/** The names at the top of a note ("---" around "tags: …") as a block of their own, not as a heading.
 * Each line there is a name, a part of a list, or indented; else the "---" is a rule. */
const TOP = /^---([ \t]*\n(?:(?:[\w-]+[ \t]*:|- |[ \t]+\S)[^\n]*\n)+)---(?=[ \t]*(?:\n|$))/;
const fenceTop = (text: string) => text.replace(TOP, '```$1```');

/** A Markdown note as formatted text, with the range of its source marked. */
export function MarkedNote({ text, range, instead }: { text: string; range: Range | null; instead?: ReactNode }) {
  const [start, end] = range ?? [text.length, text.length];
  return useMemo(
    () => (
      <Markdown components={COMPONENTS} instead={instead} rehypePlugins={[[rehypeMark, { source: text, range: [start, end] }]]}>
        {fenceTop(text)}
      </Markdown>
    ),
    [end, instead, start, text],
  );
}
