import type { Heading, Nodes } from 'mdast';
import type { ApiLabels, ApiLinked, ApiNotebookItem, ApiOutline } from '../../api/client';
import { displayTitle } from '../chat/suggestions';
import { isEntry } from '../entries/entries';
import { answerText, asFile, asQuote, asWords, type Cite, citeShort, closed, entryText, linkText, listOf, papersOf, referenceText } from '../notebook/markdown';
import { type Edit, edited, everyNode, placeOf, readMarkdown, together } from '../notebook/readMarkdown';
import type { ReferenceOf } from '../references/reference';
import { heading, latexDocument, toLatex } from './latex';

/** What an outline stands for in a file: a heading, or what stands under it as Markdown. */
type Part = { title: string; depth: number } | { markdown: string };

export type OutlineTexts = {
  /** What stands in it, whole, by ID. */
  items: Map<string, ApiNotebookItem>;
  /** Of notes that were added as files and of experiments, by their source. */
  texts: Record<string, string>;
  labels: ApiLabels;
  referenceOf: ReferenceOf;
};

/** Markdown with its headings as bold lines: only the sections of the outline are headings in it. */
export function withoutHeadings(markdown: string): string {
  let lastEnd = -1;
  let defined = 0;
  const edits = everyNode(readMarkdown(markdown)).flatMap((node): Edit[] => {
    if (node.type === 'definition') {
      defined = placeOf(node).end;
    }
    if (node.type !== 'heading') {
      return [];
    }
    const { end } = placeOf(node);
    // Links that are defined right above an underlined one are counted to it.
    const start = Math.max(placeOf(node).start, defined + (/^[\s>]*/.exec(markdown.slice(defined, end))?.[0].length ?? 0));
    const lineStart = markdown.lastIndexOf('\n', start - 1) + 1;
    const indent = markdown.slice(lineStart, start);
    const lineBefore = lineStart > 0 ? markdown.slice(markdown.lastIndexOf('\n', lineStart - 2) + 1, lineStart - 1) : '';
    // Each is a paragraph of its own. Two that follow each other need one line between them.
    const needsBefore = !indent.trim() && lineBefore.trim() !== '' && lineStart - 1 > lastEnd;
    const next = /^[^\S\n]*\n([^\n]*)/.exec(markdown.slice(end, end + 1000))?.[1] ?? '';
    const needsAfter = /^[^\S\n]*(?![-+*]\s)\S/.test(next);
    lastEnd = /^[^\S\n]*(?=\n)/.exec(markdown.slice(end, end + 1000)) ? markdown.indexOf('\n', end) : end;
    const after = needsAfter ? `\n${indent.replace(/[^\s>]/g, ' ')}`.trimEnd() || '\n' : '';
    return [{ start, end, to: `${needsBefore ? `\n${indent}` : ''}${asBold(node, markdown, start)}${after}` }];
  });
  return edited(markdown, edits);
}

/** The words of a heading, bold as a whole. */
function asBold(heading: Heading, markdown: string, start: number): string {
  const { end } = placeOf(heading);
  const own = markdown.slice(start, end);
  const mark = /^#{1,6}(?=[ \t]|$)[ \t]*/.exec(own)?.[0]; // else it is underlined
  const from = mark?.length ?? 0;
  const to = mark === undefined ? own.lastIndexOf('\n') : own.length - (/(?:^|[ \t])[ \t]*#+[ \t]*$/.exec(own.slice(from))?.[0].length ?? 0);
  // Bold in bold would end it.
  const marks = everyNode(heading)
    .filter(({ type }) => type === 'strong')
    .flatMap((strong) => [placeOf(strong).start, placeOf(strong).end - 2])
    .map((at) => ({ start: at - start - from, end: at - start - from + 2, to: '' }));
  const inside = edited(own.slice(from, to), marks).replace(/[ \t]*\n[ \t>]*/g, ' ').trim();
  if (!/[^*_\s-]/.test(inside)) {
    return inside.replace(/[*_-]/g, '\\$&');
  }
  return `**${inside}${/(?:^|[^\\])(?:\\\\)*\\$/.test(inside) ? '\\' : ''}**`;
}

function textOf(linked: ApiLinked, { items, texts, labels }: OutlineTexts, cite: Cite): string {
  const item = items.get(linked.id);
  const { titles, sources, page, kind } = linked;
  const name = displayTitle(titles[0] ?? '');
  const title = asWords(name);
  if (linked.gone || (!item && !linked.id.startsWith('source:'))) {
    return linkText(linked, labels, cite).slice(2); // its last words, with what it was
  }
  if (!item) {
    const text = texts[sources[0]];
    return kind === 'experiment' && text ? `Experiment: ${title}\n\n${asFile(text)}` : linkText(linked, labels, cite).slice(2);
  }
  if (item.kind === 'highlight') {
    const note = item.note?.trim() ? `My note:\n\n${closed(item.note)}` : '';
    return [asQuote(item.text), cite(sources[0], name, page ? `p. ${page}` : null), note].filter(Boolean).join('\n\n');
  }
  if (item.id.startsWith('file:')) {
    return closed(texts[sources[0]] ?? item.text);
  }
  if (item.kind === 'note') {
    return `My notes on ${title}:\n\n${closed(item.text)}`;
  }
  return (isEntry(item) ? entryText(item, labels, cite) : answerText(item, cite)).filter(Boolean).join('\n\n');
}

function partsOf({ sections }: ApiOutline, texts: OutlineTexts, cite: Cite): Part[] {
  return sections.flatMap(({ title, depth, text, items }): Part[] => [
    ...(depth > 0 ? [{ title, depth }] : []),
    ...[closed(text), ...items.map((linked) => textOf(linked, texts, cite))].map((markdown) => ({ markdown: withoutHeadings(markdown) })),
  ]);
}

/** An outline, or one section of it, as a file for a text editor. */
export function toOutlineFile(outline: ApiOutline, texts: OutlineTexts, as: 'markdown' | 'latex'): string {
  const { referenceOf } = texts;
  const papers = papersOf(outline.sections.flatMap(({ items }) => items.flatMap((linked) => [linked, texts.items.get(linked.id) ?? linked])));
  if (as === 'latex') {
    const cite: Cite = (id, title, page) => {
      const key = referenceOf(id)?.key;
      return key ? `[${page ?? ''}](cite:${key})` : [asWords(title), page].filter(Boolean).join(', ');
    };
    // Each by itself: a list or a footnote of one goes on in no other.
    const body = partsOf(outline, texts, cite).map((part) => ('title' in part ? heading(part.title, part.depth) : toLatex(part.markdown)));
    const others = papers.filter(({ id }) => !referenceOf(id));
    const known = papers.flatMap(({ id, title }) => {
      const reference = referenceOf(id);
      return reference ? [`\\bibitem{${reference.key}} ${toLatex(referenceText(reference, title))}`] : [];
    });
    return latexDocument(
      outline.title,
      [
        ...body,
        ...(others.length > 0 ? [heading('Sources', 1), toLatex(listOf(others, referenceOf))] : []),
        known.length > 0
          ? `% The .bib file from the Library of RCA has the same keys: with it, \\bibliography takes the place of this list.\n\\begin{thebibliography}{99}\n${known.join('\n')}\n\\end{thebibliography}`
          : '',
      ]
        .filter(Boolean)
        .join('\n\n'),
    );
  }
  const cite = citeShort(papers, referenceOf);
  const parts = partsOf(outline, texts, cite);
  const lines = parts.map((part) => ('title' in part ? `${'#'.repeat(part.depth + 1)} ${asWords(part.title)}` : part.markdown));
  return `${together([`# ${asWords(outline.title)}`, ...lines, ...(papers.length > 0 ? ['## Sources', listOf(papers, referenceOf)] : [])].filter((line) => line.trim()))}\n`;
}

/** The name of the file, for any computer. */
export const fileNameOf = (title: string) =>
  title
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^A-Za-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')
    .slice(0, 60)
    .toLowerCase() || 'outline';
