/** What an answer cites of a source: the passage, and the sentence of it to mark ('' for all of it). */
export type OpenPassage = { text: string; quote: string; page: number | null };

/** Opens a source beside the page, at a passage of it when one is given. */
export type OpenSource = (sourceId: string, passage?: OpenPassage) => void;
