import { ApiError, type ApiIngestResult } from '../../api/client';

export type UploadOutcome = {
  total: number;
  added: number;
  unchanged: number;
  failed: { name: string; reason: string }[];
  cancelled: boolean;
  /** Files never sent: after Cancel, or after RCA could not be reached. */
  notSent: number;
};

type Ingest = (file: File) => Promise<ApiIngestResult>;

/**
 * Adds PDFs one at a time (step 33): sending them all at once ran six ingests side by side and slowed
 * every answer, a failed file hid the others, and nothing could be stopped. A file RCA refuses does not
 * stop the rest; an error from the network (RCA unreachable) does. Aborting `signal` lets the file in
 * flight finish (the server would finish it anyway) and sends no more.
 */
export async function uploadOneByOne(
  files: File[],
  ingest: Ingest,
  options: { signal?: AbortSignal; onProgress?: (index: number, total: number, name: string) => void } = {},
): Promise<UploadOutcome> {
  const outcome: UploadOutcome = {
    total: files.length,
    added: 0,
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

export function uploadSummary(outcome: UploadOutcome): { message: string; error: string | null } {
  const pdfs = `${outcome.total} PDF${outcome.total === 1 ? '' : 's'}`;
  let message = outcome.cancelled
    ? `Stopped after adding ${outcome.added} of ${pdfs}.`
    : `Added ${outcome.added} of ${pdfs}.`;
  if (outcome.unchanged > 0) {
    message += ` ${outcome.unchanged} ${outcome.unchanged === 1 ? 'was' : 'were'} already in your library.`;
  }
  if (!outcome.cancelled && outcome.notSent > 0) {
    message += ` ${outcome.notSent} not sent: RCA could not be reached.`;
  }
  const error = outcome.failed.length
    ? `Could not add ${outcome.failed.map((f) => `${f.name}: ${f.reason}`).join('; ')}`
    : null;
  return { message, error };
}

function reasonText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.detail || `error ${error.status}`;
  }
  return error instanceof Error ? error.message : 'upload failed';
}
