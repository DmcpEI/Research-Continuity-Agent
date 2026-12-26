/** Where react-query keeps the reading status, notes and summary of a paper. */
export const paperWorkKey = (sourceId: string) => ['paper-work', sourceId];

export const toDay = (value: string | Date) =>
  new Date(value).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
