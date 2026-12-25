import { ApiError, type ApiIngestResult } from '../../api/client';

export type SourceKind = 'paper' | 'note' | 'experiment';

const KIND_BY_ENDING = new Map<string, SourceKind>([
  ['pdf', 'paper'],
  ['md', 'note'],
  ['txt', 'note'],
  ['json', 'experiment'],
  ['yaml', 'experiment'],
  ['yml', 'experiment'],
]);

/** For the file chooser: what the server takes. */
export const FILE_TYPES = [...KIND_BY_ENDING.keys()]
  .map((ending) => `.${ending}`)
  .join(',');

/** What a file becomes in the library, or undefined when RCA cannot add it. */
export function kindOfFile(name: string): SourceKind | undefined {
  return KIND_BY_ENDING.get(name.slice(name.lastIndexOf('.') + 1).toLowerCase());
}

export type UploadOutcome = {
  total: number;
  added: number;
  /** Of those added, the ones that took the place of what an earlier file had given. */
  updated: number;
  /** Of those added, the PDFs a paper had lost. */
  restored: number;
  unchanged: number;
  failed: { name: string; reason: string }[];
  cancelled: boolean;
  /** Files never sent: after Cancel, or after RCA could not be reached. */
  notSent: number;
};

/**
 * Adds files one at a time (step 33): sending them all at once ran six ingests side by side and slowed
 * every answer, a failed file hid the others, and nothing could be stopped. A file RCA refuses does not
 * stop the rest; an error from the network (RCA unreachable) does. Aborting `signal` lets the file in
 * flight finish (the server would finish it anyway) and sends no more.
 */
export async function uploadOneByOne<Item extends { name: string }>(
  files: Item[],
  ingest: (file: Item) => Promise<ApiIngestResult>,
  options: { signal?: AbortSignal; onProgress?: (index: number, total: number, name: string) => void } = {},
): Promise<UploadOutcome> {
  const outcome: UploadOutcome = {
    total: files.length,
    added: 0,
    updated: 0,
    restored: 0,
    unchanged: 0,
    failed: [],
    cancelled: false,
    notSent: 0,
  };
  for (const [index, file] of files.entries()) {
    if (options.signal?.aborted) {
      outcome.cancelled = true;
      outcome.notSent = files.length - index;
      break;
    }
    options.onProgress?.(index + 1, files.length, file.name);
    try {
      const result = await ingest(file);
      if (result.ingest_status === 'unchanged') {
        outcome.unchanged += 1;
      } else {
        outcome.added += 1;
        outcome.updated += result.ingest_status === 'updated' ? 1 : 0;
        outcome.restored += result.ingest_status === 'restored' ? 1 : 0;
      }
    } catch (error) {
      outcome.failed.push({ name: file.name, reason: reasonText(error) });
      if (!(error instanceof ApiError)) {
        outcome.notSent = files.length - index - 1;
        break;
      }
    }
  }
  return outcome;
}

export function uploadSummary(outcome: UploadOutcome, one = 'file'): { message: string; problems: string[] } {
  const files = `${outcome.total} ${one}${outcome.total === 1 ? '' : 's'}`;
  let message = outcome.cancelled
    ? `Stopped after adding ${outcome.added} of ${files}.`
    : `Added ${outcome.added} of ${files}.`;
  if (outcome.updated > 0) {
    message += ` ${outcome.updated} replaced an earlier version.`;
  }
  if (outcome.restored > 0) {
    message += ` ${outcome.restored} gave a paper its PDF back.`;
  }
  if (outcome.unchanged > 0) {
    message += ` ${outcome.unchanged} ${outcome.unchanged === 1 ? 'was' : 'were'} already in your library.`;
  }
  if (!outcome.cancelled && outcome.notSent > 0) {
    message += ` ${outcome.notSent} not sent: RCA could not be reached.`;
  }
  // Most reasons from the server already start with the name of the file.
  const problems = outcome.failed.map(({ name, reason }) => (reason.includes(name) ? reason : `${name}: ${reason}`));
  return { message, problems };
}

function reasonText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.detail || `error ${error.status}`;
  }
  return error instanceof Error ? error.message : 'upload failed';
}
