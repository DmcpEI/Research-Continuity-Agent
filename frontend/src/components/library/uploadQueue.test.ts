import { ApiError, type ApiIngestResult } from '../../api/client';
import { kindOfFile, uploadOneByOne, uploadSummary } from './uploadQueue';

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
    expect(outcome).toEqual({ total: 3, added: 3, updated: 0, restored: 0, unchanged: 0, failed: [], cancelled: false, notSent: 0 });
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
      updated: 0,
      restored: 0,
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
    expect(outcome).toEqual({ total: 3, added: 2, updated: 0, restored: 0, unchanged: 0, failed: [], cancelled: true, notSent: 1 });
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
      updated: 0,
      restored: 0,
      unchanged: 0,
      failed: [{ name: 'b.pdf', reason: 'Failed to fetch' }],
      cancelled: false,
      notSent: 2,
    });
  });
});

describe('uploadSummary', () => {
  const base = { updated: 0, restored: 0, unchanged: 0, failed: [], cancelled: false, notSent: 0 };
  it('says what was added, already there, failed, stopped or not sent', () => {
    expect(uploadSummary({ ...base, total: 2, added: 2 })).toEqual({ message: 'Added 2 of 2 files.', problems: [] });
    expect(
      uploadSummary({ ...base, total: 3, added: 1, updated: 0, restored: 0, unchanged: 1, failed: [{ name: 'scan.pdf', reason: 'no text layer' }] }),
    ).toEqual({
      message: 'Added 1 of 3 files. 1 was already in your library.',
      problems: ['scan.pdf: no text layer'],
    });
    expect(uploadSummary({ ...base, total: 20, added: 3, cancelled: true, notSent: 17 })).toEqual({
      message: 'Stopped after adding 3 of 20 files.',
      problems: [],
    });
    expect(uploadSummary({ ...base, total: 5, added: 0, updated: 0, restored: 0, unchanged: 1, cancelled: true, notSent: 4 }).message).toBe(
      'Stopped after adding 0 of 5 files. 1 was already in your library.',
    );
    expect(
      uploadSummary({ ...base, total: 4, added: 1, failed: [{ name: 'b.pdf', reason: 'Failed to fetch' }], notSent: 2 }),
    ).toEqual({
      message: 'Added 1 of 4 files. 2 not sent: RCA could not be reached.',
      problems: ['b.pdf: Failed to fetch'],
    });
    expect(uploadSummary({ ...base, total: 2, added: 2, updated: 1 }).message).toBe(
      'Added 2 of 2 files. 1 replaced an earlier version.',
    );
    expect(uploadSummary({ ...base, total: 1, added: 1, restored: 1 }).message).toBe(
      'Added 1 of 1 file. 1 gave a paper its PDF back.',
    );
    // The server names the file itself in most messages.
    expect(
      uploadSummary({ ...base, total: 1, added: 0, failed: [{ name: 'a.md', reason: 'a.md is not plain text.' }] }).problems,
    ).toEqual(['a.md is not plain text.']);
  });
});

describe('kindOfFile', () => {
  it('knows papers, notes and experiments by their ending', () => {
    expect(['A.PDF', 'b.md', 'c.txt', 'd.json', 'e.yaml', 'f.yml'].map(kindOfFile)).toEqual([
      'paper',
      'note',
      'note',
      'experiment',
      'experiment',
      'experiment',
    ]);
    expect(['slides.pptx', 'pdf.', '', 'x.constructor'].map(kindOfFile)).toEqual(Array(4).fill(undefined));
  });
});
