import type { ApiNotebookItem } from '../../api/client';
import type { Message } from '../../hooks/useChat';
import { toMessages } from '../../hooks/savedConversations';
import { citeText, MARKER_TOKEN, ownLabel, pagesLabel } from '../chat/citations';
import { displayTitle } from '../chat/suggestions';
import { toDay } from '../paper/paperWork';
import { KINDS } from '../viewer/highlights';

/** The question and the answer of a saved one; they were kept by some version of this app. */
export function toSaved({ saved }: ApiNotebookItem): { question?: Message; answer?: Message } {
  const [question] = toMessages([saved?.question]);
  const [answer] = toMessages([saved?.answer]);
  return { question, answer };
}

export const isDay = (value: unknown): value is string | Date =>
  (typeof value === 'string' || value instanceof Date) && !Number.isNaN(new Date(value).getTime());

/** Words from a source as one line of Markdown that reads as the same words. */
const asWords = (text: string) =>
  text
    .replace(/\s+/g, ' ')
    .trim()
    .split(/(https?:\/\/[^\s<>]+)/i)
    // A web address is not read for escapes: between < and > it is taken as it is.
    .map((part, index) => (index % 2 === 1 ? `<${part}>` : escaped(part)))
    .join('')
    .replace(/^(?:[-+#>=|]|\d+(?=[.)]))/, (start) => (/^\d/.test(start) ? `${start}\\` : `\\${start}`));

const escaped = (text: string) =>
  text.replace(
    // Inside a word, as in "a_b", "_" means nothing, and an e-mail address would keep the "\".
    /[\\`*$~]|(?<![\p{L}\p{N}])_|_(?![\p{L}\p{N}])|<(?=[a-z/!?])|&(?=#?\w+;)|\](?=[(:[])/giu,
    '\\$&',
  );

const asQuote = (text: string) => `> ${asWords(text)}`;

const factsOf = (facts: (string | null | undefined | false)[]) => facts.filter(Boolean).join(', ');
const tagsOf = ({ tags }: ApiNotebookItem) => (tags.length > 0 ? `Tags: ${tags.map(asWords).join(', ')}` : '');

function highlightText(item: ApiNotebookItem): string[] {
  const facts = factsOf([item.highlight_kind && KINDS[item.highlight_kind], item.page ? `p. ${item.page}` : '', isDay(item.at) && toDay(item.at)]);
  return [asQuote(item.text), `${facts}. ${tagsOf(item)}`.trim(), item.note?.trim() ? `My note: ${item.note.trim()}` : ''];
}

function answerText(item: ApiNotebookItem): string[] {
  const { question, answer } = toSaved(item);
  const cited = citeText(answer?.content ?? item.text, answer?.citations ?? []);
  const facts = factsOf([
    typeof answer?.model === 'string' && `Answered by ${answer.model}`,
    isDay(answer?.timestamp) && `on ${toDay(answer.timestamp)}`,
  ]);
  return [
    `### ${asWords(item.question || 'Answer without its question')}`,
    question?.about ? `About these words:\n\n${asQuote(question.about.text)}` : '',
    cited.text.replace(MARKER_TOKEN, (_, index: string) => `\\[${cited.markers[Number(index)].note.number}\\]`),
    `${facts ? `${facts.replace(', on ', ' on ')}. ` : ''}${tagsOf(item)}`.trim(),
    ...cited.notes.flatMap(({ number, title, passage }) => {
      const own = passage ? ownLabel(passage) : ''; // not to be read as the paper's words
      return [
        `\\[${number}\\] ${factsOf([`${own ? `${own}: ` : ''}${asWords(title)}`, pagesLabel(passage)])}`,
        passage ? asQuote(passage.text) : '',
        passage?.note ? `My note: ${passage.note.trim()}` : '',
      ];
    }),
  ];
}

/** Everything given, as one Markdown file: by paper, then the answers. `texts`: of notes that were
 * added as files, by their source; the list has only a part of each. */
export function toMarkdown(items: ApiNotebookItem[], texts: Record<string, string>, about: string): string {
  const parts = ['# Research notebook', about];
  const papers = new Map<string, ApiNotebookItem[]>();
  for (const item of items.filter(({ kind }) => kind !== 'answer')) {
    papers.set(item.sources[0], [...(papers.get(item.sources[0]) ?? []), item]);
  }
  for (const [, ofPaper] of papers) {
    parts.push(`## ${asWords(displayTitle(ofPaper[0].titles[0]))}`);
    for (const item of ofPaper.filter(({ kind }) => kind === 'note')) {
      const isFile = item.id.startsWith('file:');
      parts.push(isFile ? (texts[item.sources[0]] ?? item.text) : `My notes on this paper:\n\n${item.text.trim()}`, tagsOf(item));
    }
    const highlights = ofPaper.filter(({ kind }) => kind === 'highlight');
    highlights.sort((a, b) => (a.page ?? 0) - (b.page ?? 0));
    parts.push(...highlights.flatMap(highlightText));
  }
  const answers = items.filter(({ kind }) => kind === 'answer');
  if (answers.length > 0) {
    parts.push('## Saved answers', ...answers.flatMap(answerText));
  }
  return `${parts.filter(Boolean).join('\n\n')}\n`;
}
