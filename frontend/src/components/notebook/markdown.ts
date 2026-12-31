import type { ApiLabels, ApiLinked, ApiNotebookItem, EntryKind } from '../../api/client';
import type { Message } from '../../hooks/useChat';
import { DEFAULT_LABELS, labelOf } from '../../hooks/useLabels';
import { toMessages } from '../../hooks/savedConversations';
import { citeText, MARKER_TOKEN, ownLabel, pagesLabel } from '../chat/citations';
import { displayTitle } from '../chat/suggestions';
import { type Entry, isEntry, linkKind, statusName } from '../entries/entries';
import { toDay } from '../paper/paperWork';

/** The question and the answer of a saved one; they were kept by some version of this app. */
export function toSaved({ saved }: ApiNotebookItem): { question?: Message; answer?: Message } {
  const [question] = toMessages([saved?.question]);
  const [answer] = toMessages([saved?.answer]);
  return { question, answer };
}

export const isDay = (value: unknown): value is string | Date =>
  (typeof value === 'string' || value instanceof Date) && !Number.isNaN(new Date(value).getTime());

/** Words from a source as one line of Markdown that reads as the same words. */
export const asWords = (text: string) =>
  text
    .replace(/\s+/g, ' ')
    .trim()
    .split(/(https?:\/\/[^\s<>]+)/i)
    // A web address is not read for escapes: between < and > it is taken as it is.
    .map((part, index) => (index % 2 === 1 ? `<${part}>` : escaped(part)))
    .join('')
    .replace(/#+$/, (end) => '\\#'.repeat(end.length)) // it would close a heading
    .replace(/^(?:[-+#>=|]|\d+(?=[.)]))/, (start) => (/^\d/.test(start) ? `${start}\\` : `\\${start}`));

const escaped = (text: string) =>
  text
    .replace(
      // Inside a word, as in "a_b", "_" means nothing, and an e-mail address would keep the "\".
      /[\\`*$~[]|(?<![\p{L}\p{N}])_|_(?![\p{L}\p{N}])|<(?=[a-z/!?])|&(?=#?\w+;)|\](?=[(:[])/giu,
      '\\$&',
    )
    .replace(/\bwww(?=\.)/gi, '$&\\'); // else it is an address too, and keeps every "\"

/** Markdown of the user or of the model, with nothing left open that would take in what follows. */
export function closed(markdown: string): string {
  let fence: RegExpExecArray | null = null;
  const lines = markdown
    .trim()
    .split(/\r\n|\r|\n/)
    .map((line) => {
      const mark = /^( {0,3})(`{3,}(?=[^`]*$)|~{3,})(.*)$/.exec(line);
      if (fence) {
        if (mark && mark[2].startsWith(fence[2]) && !mark[3].trim()) {
          fence = null;
        }
        return line;
      }
      fence = mark;
      // These go on to their own end, over empty lines too.
      return line.replace(/^( {0,3})<(?=[!?]|(?:script|pre|style|textarea)\b)/i, '$1\\<');
    });
  const open = fence as RegExpExecArray | null;
  return [...lines, ...(open ? [open[1] + open[2]] : [])].join('\n');
}

export const asQuote = (text: string) => `> ${asWords(text)}`;

const factsOf = (facts: (string | null | undefined | false)[]) => facts.filter(Boolean).join(', ');
const tagsOf = ({ tags }: ApiNotebookItem) => (tags.length > 0 ? `Tags: ${tags.map(asWords).join(', ')}` : '');

function highlightText(item: ApiNotebookItem, labels: ApiLabels): string[] {
  const facts = factsOf([asWords(labelOf(labels, 'highlight', item.highlight_kind)?.name ?? 'Highlight'), item.page ? `p. ${item.page}` : '', isDay(item.at) && toDay(item.at)]);
  return [asQuote(item.text), `${facts}. ${tagsOf(item)}`.trim(), item.note?.trim() ? `My note:\n\n${closed(item.note)}` : ''];
}

export function answerText(item: ApiNotebookItem): string[] {
  const { answer } = toSaved(item);
  const cited = citeText(answer?.content ?? item.text, answer?.citations ?? []);
  const facts = factsOf([
    typeof answer?.model === 'string' && `Answered by ${answer.model}`,
    isDay(answer?.timestamp) && `on ${toDay(answer.timestamp)}`,
  ]);
  return [
    `### ${asWords(item.question || 'Answer without its question')}`,
    item.about ? `About these words:\n\n${asQuote(item.about)}` : '',
    closed(cited.text.replace(MARKER_TOKEN, (_, index: string) => `\\[${cited.markers[Number(index)].note.number}\\]`)),
    `${facts ? `${facts.replace(', on ', ' on ')}. ` : ''}${tagsOf(item)}`.trim(),
    ...cited.notes.flatMap(({ number, title, passage }) => {
      const own = passage ? ownLabel(passage) : ''; // not to be read as the paper's words
      return [
        `\\[${number}\\] ${factsOf([`${own ? `${own}: ` : ''}${asWords(title)}`, pagesLabel(passage)])}`,
        passage ? asQuote(passage.text) : '',
        passage?.note?.trim() ? `My note:\n\n${closed(passage.note)}` : '',
      ];
    }),
  ];
}

export function linkText(linked: ApiLinked, labels: ApiLabels): string {
  const { text, titles, page, gone } = linked;
  const from = titles.length > 1 ? `${titles.length} sources` : displayTitle(titles[0] ?? '');
  const where = factsOf([text ? from && asWords(from) : '', page ? `p. ${page}` : '', gone && 'no longer in RCA']);
  const words = linked.kind === 'highlight' ? `“${text.trim()}”` : text.trim() || from;
  return `- ${asWords(linkKind(labels, linked))}: ${asWords(words)}${where ? ` (${where})` : ''}`;
}

export function entryText(item: Entry, labels: ApiLabels): string[] {
  const { title, text, at, rests_on: restsOn = [] } = item;
  return [
    `### ${asWords(title)}`,
    `${factsOf([asWords(statusName(labels, item)), isDay(at) && `written down on ${toDay(at)}`])}. ${tagsOf(item)}`.trim(),
    closed(text),
    restsOn.length > 0 ? `Rests on:

${restsOn.map((linked) => linkText(linked, labels)).join('\n')}` : '',
  ];
}

const ENTRY_PARTS: [EntryKind, string][] = [
  ['decision', 'Decisions'],
  ['idea', 'Ideas'],
  ['question', 'Questions'],
];

/** The experiments an entry rests on that are still in the library. */
export const experimentsOf = ({ rests_on: restsOn = [] }: ApiNotebookItem) =>
  restsOn.filter(({ kind, gone }) => kind === 'experiment' && !gone).map(({ sources: [id] }) => id);

/** A file as it is, whatever marks are in it. */
export function asFile(text: string): string {
  const fence = '`'.repeat(Math.max(3, ...[...text.matchAll(/`+/g)].map(([run]) => run.length + 1)));
  return `${fence}
${text.trim()}
${fence}`;
}

/** Everything given, as one Markdown file: what was decided and asked, by paper, then the answers. `texts`: of notes that were
 * added as files, by their source, because the list has only a part of each; and of experiments to give in full. */
export function toMarkdown(items: ApiNotebookItem[], texts: Record<string, string>, about: string, labels = DEFAULT_LABELS): string {
  const parts = ['# Research notebook', asWords(about)];
  const papers = new Map<string, ApiNotebookItem[]>();
  for (const [kind, heading] of ENTRY_PARTS) {
    const own = items.filter(isEntry).filter((item) => item.kind === kind);
    parts.push(...(own.length > 0 ? [`## ${heading}`, ...own.flatMap((item) => entryText(item, labels))] : []));
  }
  for (const item of items.filter((one) => one.kind !== 'answer' && !isEntry(one))) {
    papers.set(item.sources[0], [...(papers.get(item.sources[0]) ?? []), item]);
  }
  for (const [, ofPaper] of papers) {
    parts.push(`## ${asWords(displayTitle(ofPaper[0].titles[0]))}`);
    for (const item of ofPaper.filter(({ kind }) => kind === 'note')) {
      const isFile = item.id.startsWith('file:');
      parts.push(isFile ? closed(texts[item.sources[0]] ?? item.text) : `My notes on this paper:\n\n${closed(item.text)}`, tagsOf(item));
    }
    const highlights = ofPaper.filter(({ kind }) => kind === 'highlight');
    highlights.sort((a, b) => (a.page ?? 0) - (b.page ?? 0));
    parts.push(...highlights.flatMap((item) => highlightText(item, labels)));
  }
  const experiments = new Map(items.flatMap(({ rests_on: restsOn = [] }) => restsOn).map(({ sources: [id], titles: [title] }) => [id, title]));
  const inFull = [...experiments].filter(([id]) => id?.startsWith('src:experiment/') && texts[id]);
  if (inFull.length > 0) {
    parts.push('## Experiments', ...inFull.flatMap(([id, title]) => [`### ${asWords(displayTitle(title))}`, asFile(texts[id])]));
  }
  const answers = items.filter(({ kind }) => kind === 'answer');
  if (answers.length > 0) {
    parts.push('## Saved answers', ...answers.flatMap(answerText));
  }
  return `${parts.filter(Boolean).join('\n\n')}\n`;
}
