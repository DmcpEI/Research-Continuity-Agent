import type { QueryClient } from '@tanstack/react-query';
import type { ApiReference, ApiSourceSummary } from '../../api/client';
import { asLatex } from '../outline/latex';

/** What is kept of a paper, by its source ID; nothing for a paper without details, a note or an experiment. */
export type ReferenceOf = (sourceId: string) => ApiReference | null | undefined;

const SOURCES = ['sources'];
/** The number that stands on a paper, to look it up by. */
export const numberKey = (sourceId: string) => ['reference', sourceId];

/** From the library as it is loaded now: for a copy or a file, which are made in one go. */
export function referencesIn(queryClient: QueryClient | undefined): ReferenceOf {
  const known = new Map(queryClient?.getQueryData<ApiSourceSummary[]>(SOURCES)?.map(({ id, reference }) => [id, reference]));
  return (sourceId) => known.get(sourceId);
}

export const showReference = (queryClient: QueryClient, sourceId: string, reference: ApiReference | null) =>
  queryClient.setQueryData<ApiSourceSummary[]>(SOURCES, (sources) =>
    sources?.map((source) => (source.id === sourceId ? { ...source, reference } : source)),
  );

type Name = { family: string; suffix: string; given: string };

/** "Family, Given" or "Family, Jr, Given"; without a comma, or in braces as in BibTeX, the whole is one name. */
function nameOf(author: string): Name {
  const whole = /^\{(.*)\}$/.exec(author);
  if (whole || !author.includes(',')) {
    return { family: (whole ? whole[1] : author).trim(), suffix: '', given: '' };
  }
  const [family, ...rest] = author.split(',').map((part) => part.trim());
  return { family, suffix: rest.length > 1 ? rest[0] : '', given: rest.slice(rest.length > 1 ? 1 : 0).join(' ') };
}

/** "Jean-Luc A." as "J.-L. A."; as it is in a script that has no initials. */
function initialsOf(given: string): string {
  if (/[^\p{Script=Latin}\p{Script=Greek}\p{Script=Cyrillic}\p{M}\s.'’ʼ-]/u.test(given)) {
    return given;
  }
  return given
    .replace(/\.(?=\p{L})/gu, '. ')
    .split(/\s+/)
    .map((word) =>
      /^\p{Ll}/u.test(word) // "van", which belongs to the family name
        ? word
        : word
            .split('-')
            .map((part) => (/\p{L}\p{M}*/u.exec(part)?.[0] ?? '') + (/\p{L}/u.test(part) ? '.' : ''))
            .filter(Boolean)
            .join('-'),
    )
    .filter(Boolean)
    .join(' ');
}

/** "Chen et al., 2022"; "" when no author is known. */
export function shortCitation(reference: ApiReference | null | undefined): string {
  const names = (reference?.authors ?? []).map((author) => nameOf(author).family);
  if (!reference || names.length === 0) {
    return '';
  }
  const who = names.length > 2 ? `${names[0]} et al.` : names.join(' and ');
  return reference.year ? `${who}, ${reference.year}` : who;
}

export const linkOf = ({ doi, arxiv, url }: ApiReference): string =>
  doi
    ? `https://doi.org/${encodeURI(doi).replace(/[#?]/g, encodeURIComponent)}`
    : arxiv
      ? `https://arxiv.org/abs/${arxiv}`
      : encodeURI(url).replace(/%25(?=[\dA-F]{2})/gi, '%'); // what was encoded already stays so

const sentence = (text: string) => (/[.?!]$/.test(text) ? text : `${text}.`);

const asRange = (pages: string) => pages.replace(/\s*(?:--+|[–—])\s*/g, '–').replace(/^([\w:.]+)\s*-\s*([\w:.]+)$/, '$1–$2');

/** The whole reference, in the style of authors and year; the title when nothing is kept. */
export function fullText(reference: ApiReference | null | undefined, title: string): string {
  if (!reference) {
    return title;
  }
  const { type, year, venue, volume, number, pages, publisher, arxiv } = reference;
  const names = reference.authors.map((author) => {
    const { family, suffix, given } = nameOf(author);
    return [family, initialsOf(given), suffix].filter(Boolean).join(', ');
  });
  const last = names.length - 1;
  const who =
    names.length > 20 ? `${names.slice(0, 19).join(', ')}, … ${names[last]}` : names.length > 1 ? `${names.slice(0, last).join(', ')}, & ${names[last]}` : (names[0] ?? '');
  const own = reference.title || title;
  const pageRange = asRange(pages);
  const issue = `${volume}${number ? `(${number})` : ''}`;
  const isPart = type === 'inproceedings' || type === 'incollection';
  const place = isPart
    ? [venue && `In ${venue}`, issue, pageRange && `pp. ${pageRange}`]
    : [venue, issue, pageRange];
  return [
    who ? sentence(year ? `${who} (${year})` : who) : '',
    sentence(!who && year ? `${own} (${year})` : own),
    place.some(Boolean) ? sentence(place.filter(Boolean).join(', ')) : '',
    publisher && type !== 'article' ? sentence(publisher) : '',
    arxiv && !venue ? `arXiv:${arxiv}.` : '',
    linkOf(reference),
  ]
    .filter(Boolean)
    .join(' ');
}

const ENTRY: Record<ApiReference['type'], string> = {
  article: 'article',
  inproceedings: 'inproceedings',
  book: 'book',
  incollection: 'incollection',
  thesis: 'phdthesis',
  report: 'techreport',
  misc: 'misc',
};

// BibTeX counts every brace, also one that is escaped.
const inBraces = (text: string) => asLatex(text).replace(/\\([{}])/g, (_, brace) => `\\ensuremath{\\${brace === '{' ? 'l' : 'r'}brace}`);
// As it is: what prints an address or a DOI reads it letter by letter.
const asIs = (text: string) => text.replace(/[{}\\]/g, encodeURIComponent);

function bibName(author: string): string {
  const { family, suffix, given } = nameOf(author);
  // "and" stands between two names.
  const part = (text: string) => (/(^|\s)and(\s|$)/i.test(text) ? `{${inBraces(text)}}` : inBraces(text));
  return given || suffix ? [family, suffix, given].filter(Boolean).map(part).join(', ') : `{${inBraces(family)}}`;
}

/** The paper as an entry of a .bib file. What is not known is left out. */
export function toBibtex(reference: ApiReference, title: string): string {
  const { type, year, venue, volume, number, pages, publisher, doi, arxiv, url, key } = reference;
  const isMisc = type === 'misc';
  const fields: [string, string][] = [
    ['author', reference.authors.map(bibName).join(' and ')],
    ['title', `{${inBraces(reference.title || title)}}`], // or most styles write it in small letters
    ['year', year],
    // Every style prints this one; the fields for arXiv only some.
    [type === 'article' ? 'journal' : type === 'inproceedings' || type === 'incollection' ? 'booktitle' : 'howpublished', inBraces(venue || (isMisc && arxiv ? `arXiv:${arxiv}` : ''))],
    ['volume', inBraces(volume)],
    ['number', inBraces(number)],
    ['pages', inBraces(asRange(pages)).replace(/\\textendash\{\}/g, '--')],
    [type === 'thesis' ? 'school' : type === 'report' ? 'institution' : 'publisher', inBraces(publisher)],
    ['type', type === 'thesis' ? 'Thesis' : ''], // else it says "PhD thesis", which nobody said
    ['doi', asIs(doi)],
    ['eprint', isMisc ? '' : arxiv],
    ['archivePrefix', !isMisc && arxiv ? 'arXiv' : ''],
    ['url', asIs(url || (isMisc && !doi && arxiv ? linkOf(reference) : ''))],
  ];
  const lines = fields.filter(([, value]) => value).map(([name, value]) => `  ${name} = {${value}}`);
  return `@${ENTRY[type]}{${key},\n${lines.join(',\n')}\n}\n`;
}
