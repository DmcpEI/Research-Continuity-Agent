import type { ApiSourceSummary } from '../../api/client';

// Source titles are often filenames ("AutoBag_Learning_to_Open_..."); show them as words.
export function displayTitle(title: string): string {
  return title.replace(/_+/g, ' ').replace(/\s+/g, ' ').trim();
}

const LONGEST_LABEL = 36; // with the page, one line of the panel at 380 px

/** No name of a paper: "Re: …", "Table 3: …". */
const NO_NAME = /^(?:.{1,2}|re|fwd?|(?:table|figure|fig\.?|part|chapter|section|appendix|note|notes) ?[\dA-Z]*)$/i;

/** A title short enough for one line: the name before its colon ("AffordGrasp"), else its first words. */
export function shortTitle(title: string): string {
  if (title.length <= LONGEST_LABEL) {
    return title;
  }
  const name = title.split(/:\s/, 1)[0].trim();
  if (name.length <= LONGEST_LABEL && !NO_NAME.test(name) && name) {
    return name;
  }
  const start = title.slice(0, LONGEST_LABEL);
  return `${start.slice(0, Math.max(start.lastIndexOf(' '), 0) || LONGEST_LABEL).replace(/[\s,;:–—\uD800-\uDBFF-]+$/, '')}…`;
}

// ponytail: filenames are often cut at 50 or 90 characters and some have no spaces at all, so
// prefer short titles made of real words; better titles at ingest (DESIGN F7) make this moot.
function isReadable(title: string): boolean {
  return title.length <= 80 && title.split(' ').every((word) => word.length <= 20);
}

function pickTitles(sources: ApiSourceSummary[], count: number): string[] {
  // A meeting note or a run does not "address a problem".
  const papers = sources.filter(({ kind }) => kind === 'paper');
  const titles = [...new Set(papers.map((source) => displayTitle(source.title)).filter(Boolean))];
  const readable = titles.filter(isReadable);
  return (readable.length > 0 ? readable : titles).slice(0, count);
}

const hasRuns = (sources: ApiSourceSummary[]) => sources.some(({ kind }) => kind === 'experiment');

// Questions RCA can answer from this library (checked live: answered with citations).
export function chatSuggestions(sources: ApiSourceSummary[]): string[] {
  return [
    ...pickTitles(sources, 3).map((title) => `What problem does “${title}” address, and how?`),
    ...(hasRuns(sources) ? ['Which of my experiments failed, and why?'] : []),
  ];
}

// One knowledge-base task from the library, one on its experiment runs, and one for any setup.
export function agentExamples(sources: ApiSourceSummary[]): string[] {
  return [
    ...pickTitles(sources, 1).map(
      (title) => `Search the knowledge base for “${title}” and say in one sentence what it is about.`,
    ),
    ...(hasRuns(sources) ? ['List my experiment runs, and say which one is the latest.'] : []),
    'List the files in the workspace folder.',
  ];
}
