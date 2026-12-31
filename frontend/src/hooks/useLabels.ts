import { useQuery } from '@tanstack/react-query';
import { type ApiLabel, type ApiLabels, getLabels, type LabelList } from '../api/client';

/** What a library starts with; shown until the server has said what it has now. */
export const DEFAULT_LABELS: ApiLabels = {
  highlight: [
    { id: 'important', name: 'Important', colour: 'orange', used: 0 },
    { id: 'method', name: 'Method', colour: 'purple', used: 0 },
    { id: 'result', name: 'Result', colour: 'green', used: 0 },
    { id: 'limitation', name: 'Limitation', colour: 'pink', used: 0 },
  ],
  reading: [
    { id: 'to_read', name: 'To read', used: 0 },
    { id: 'reading', name: 'Reading', used: 0 },
    { id: 'read', name: 'Read', used: 0 },
  ],
  question: [
    { id: 'open', name: 'Open', means: 'open', used: 0 },
    { id: 'done', name: 'Answered', means: 'done', used: 0 },
    { id: 'dropped', name: 'Dropped', means: 'dropped', used: 0 },
  ],
  idea: [
    { id: 'open', name: 'To try', means: 'open', used: 0 },
    { id: 'done', name: 'Worked', means: 'done', used: 0 },
    { id: 'dropped', name: 'Dropped', means: 'dropped', used: 0 },
  ],
  decision: [
    { id: 'open', name: 'To decide', means: 'open', used: 0 },
    { id: 'done', name: 'Decided', means: 'done', used: 0 },
    { id: 'dropped', name: 'Taken back', means: 'dropped', used: 0 },
  ],
  template: [], // their texts are the server's to say
};

export const LABELS_KEY = ['labels'];

/** The categories and statuses to choose from, as the user has named and ordered them. */
export function useLabels(): ApiLabels {
  const { data } = useQuery({ queryKey: LABELS_KEY, queryFn: getLabels });
  return data?.highlight ? data : DEFAULT_LABELS;
}

/** One by its ID; none when it was removed since, or added in another window a moment ago. */
export const labelOf = (labels: ApiLabels, of: LabelList, id: string | undefined): ApiLabel | undefined =>
  labels[of].find((label) => label.id === id);

/** What stands in the margin of a page for each category: its first letter, and one more where two begin alike. */
export function tagsOf(categories: readonly ApiLabel[]): Record<string, string> {
  const taken = new Set<string>();
  const tags: Record<string, string> = {};
  for (const { id, name } of categories) {
    const [first, ...rest] = [...name.toLocaleUpperCase()].filter((letter) => letter.trim());
    const tag = [first, ...rest.map((letter) => first + letter.toLocaleLowerCase())].find((one) => !taken.has(one)) ?? first;
    taken.add(tag);
    tags[id] = tag;
  }
  return tags;
}
