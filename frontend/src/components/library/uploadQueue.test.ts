import { ApiError, type ApiIngestResult } from '../../api/client';
import { uploadOneByOne, uploadSummary } from './uploadQueue';

const file = (name: string) => new File(['%PDF'], name, { type: 'application/pdf' });
const result = (status: string) => ({ ingest_status: status }) as ApiIngestResult;

describe('uploadOneByOne (step 33)', () => {
  it('sends one file at a time, in order, and reports progress before each', async () => {
    let inFlight = 0;
    let most = 0;
    const sent: string[] = [];
    const progress: string[] = [];
    const ingest = async (f: File) => {
      inFlight += 1;
      most = Math.max(most, inFlight);
      sent.push(f.name);
      await new Promise((resolve) => setTimeout(resolve, 5));
      inFlight -= 1;
      return result('created');
    };

    const outcome = await uploadOneByOne([file('a.pdf'), file('b.pdf'), file('c.pdf')], ingest, {
      onProgress: (index, total, name) => progress.push(`${index} of ${total}: ${name}`),
    });

    expect(most).toBe(1);
    expect(sent).toEqual(['a.pdf', 'b.pdf', 'c.pdf']);
    expect(progress).toEqual(['1 of 3: a.pdf', '2 of 3: b.pdf', '3 of 3: c.pdf']);
    expect(outcome).toEqual({ total: 3, added: 3, unchanged: 0, failed: [], cancelled: false, notSent: 0 });
  });

  it('keeps going after a failed file and names it with the reason', async () => {
    const ingest = async (f: File) => {
      if (f.name === 'scan.pdf') throw new ApiError(422, 'scan.pdf has no text layer', '');
      return result(f.name === 'old.pdf' ? 'unchanged' : 'created');
    };

    const outcome = await uploadOneByOne([file('scan.pdf'), file('old.pdf'), file('new.pdf')], ingest);

    expect(outcome).toEqual({
      total: 3,
      added: 1,
      unchanged: 1,
      failed: [{ name: 'scan.pdf', reason: 'scan.pdf has no text layer' }],
      cancelled: false,
      notSent: 0,
    });
  });

  it('when cancelled, lets the file in flight finish and sends no more', async () => {
    // Review: aborting the request did not stop the server, so the file landed unseen.
    const controller = new AbortController();
    const sent: string[] = [];
    const ingest = async (f: File) => {
      sent.push(f.name);
      if (f.name === 'b.pdf') controller.abort();
      return result('created');
    };

    const outcome = await uploadOneByOne([file('a.pdf'), file('b.pdf'), file('c.pdf')], ingest, {
      signal: controller.signal,
    });

    expect(sent).toEqual(['a.pdf', 'b.pdf']);
    expect(outcome).toEqual({ total: 3, added: 2, unchanged: 0, failed: [], cancelled: true, notSent: 1 });
  });

  it('stops at the first error that is not from RCA (server unreachable)', async () => {
    const sent: string[] = [];
    const ingest = async (f: File) => {
      sent.push(f.name);
      if (f.name === 'b.pdf') throw new TypeError('Failed to fetch');
      return result('created');
    };

    const outcome = await uploadOneByOne([file('a.pdf'), file('b.pdf'), file('c.pdf'), file('d.pdf')], ingest);

    expect(sent).toEqual(['a.pdf', 'b.pdf']);
    expect(outcome).toEqual({
      total: 4,
      added: 1,
      unchanged: 0,
      failed: [{ name: 'b.pdf', reason: 'Failed to fetch' }],
      cancelled: false,
      notSent: 2,
    });
  });
});

describe('uploadSummary', () => {
  const base = { unchanged: 0, failed: [], cancelled: false, notSent: 0 };
  it('says what was added, already there, failed, stopped or not sent', () => {
    expect(uploadSummary({ ...base, total: 2, added: 2 })).toEqual({ message: 'Added 2 of 2 PDFs.', error: null });
    expect(
      uploadSummary({ ...base, total: 3, added: 1, unchanged: 1, failed: [{ name: 'scan.pdf', reason: 'no text layer' }] }),
    ).toEqual({
      message: 'Added 1 of 3 PDFs. 1 was already in your library.',
      error: 'Could not add scan.pdf: no text layer',
    });
    expect(uploadSummary({ ...base, total: 20, added: 3, cancelled: true, notSent: 17 })).toEqual({
      message: 'Stopped after adding 3 of 20 PDFs.',
      error: null,
    });
    expect(uploadSummary({ ...base, total: 5, added: 0, unchanged: 1, cancelled: true, notSent: 4 }).message).toBe(
      'Stopped after adding 0 of 5 PDFs. 1 was already in your library.',
    );
    expect(
      uploadSummary({ ...base, total: 4, added: 1, failed: [{ name: 'b.pdf', reason: 'Failed to fetch' }], notSent: 2 }),
    ).toEqual({
      message: 'Added 1 of 4 PDFs. 2 not sent: RCA could not be reached.',
      error: 'Could not add b.pdf: Failed to fetch',
    });
  });
});
