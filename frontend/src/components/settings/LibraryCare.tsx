import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { errorText, getBackup, rereadSource } from '../../api/client';
import { useSources } from '../../hooks/useSources';
import { sourceTitle } from '../library/SourceRow';
import { uploadOneByOne } from '../library/uploadQueue';

const papers = (count: number) => (count === 1 ? '1 paper' : `${count} papers`);

/** What is not as good as it could be in the library, and what helps. */
export function LibraryHealth() {
  const queryClient = useQueryClient();
  const { data: sources, isError } = useSources();
  const [message, setMessage] = useState('');
  const [problems, setProblems] = useState<string[]>([]);
  // Set while papers are read again; Stop aborts it, which stops after the paper in work.
  const [controller, setController] = useState<AbortController | null>(null);
  const status = useRef<HTMLParagraphElement>(null);

  if (!sources) {
    return <p>{isError ? 'Your library could not be loaded.' : 'Looking at your library…'}</p>;
  }
  const outdated = sources.filter((source) => source.outdated);
  const missing = sources.filter((source) => source.file_missing).length;
  const incomplete = sources.filter((source) => source.incomplete).length;
  const scanned = sources.filter((source) => (source.pages_without_text ?? 0) > 0).length;

  const readAgain = async () => {
    const running = new AbortController();
    setController(running);
    setProblems([]);
    status.current?.focus(); // the button pressed is about to go
    const queue = outdated.map((source) => ({ name: sourceTitle(source), id: source.id }));
    try {
      const outcome = await uploadOneByOne(queue, ({ id }) => rereadSource(id), {
        signal: running.signal,
        onProgress: (index, total, name) => setMessage(`Reading ${index} of ${total}: ${name}`),
      });
      const done = outcome.added + outcome.unchanged;
      const unreached = !outcome.cancelled && outcome.notSent > 0 ? ' RCA could not be reached for the rest.' : '';
      setMessage(`${outcome.cancelled ? 'Stopped after reading' : 'Read'} ${done} of ${papers(queue.length)} again.${unreached}`);
      setProblems(outcome.failed.map(({ name, reason }) => (reason.includes(name) ? reason : `${name}: ${reason}`)));
    } finally {
      setController(null);
      void queryClient.invalidateQueries({ queryKey: ['sources'] });
      void queryClient.invalidateQueries({ queryKey: ['status'] });
    }
  };

  return (
    <div className="setting">
      <div>
        <h3>Condition</h3>
        {outdated.length + missing + incomplete + scanned === 0 ? <p>Nothing needs your attention.</p> : null}
        {outdated.length > 0 ? (
          <p>
            {papers(outdated.length)} {outdated.length === 1 ? 'was' : 'were'} read by an earlier version of RCA. Reading{' '}
            {outdated.length === 1 ? 'it' : 'them'} again adds page numbers to citations, takes the title printed on the
            paper, and leaves out text a PDF hides. It takes some seconds a paper, and you can go on asking. Make a
            backup first if you want a way back.
          </p>
        ) : null}
        {missing > 0 ? (
          <p>
            {papers(missing)} {missing === 1 ? 'has lost its' : 'have lost their'} PDF. Answers still use the text. Add the file again in
            the <Link to="/library">Library</Link>.
          </p>
        ) : null}
        {incomplete > 0 ? (
          <p>
            {incomplete === 1 ? '1 source was' : `${incomplete} sources were`} not added completely. The{' '}
            <Link to="/library">Library</Link> says which; add the file again.
          </p>
        ) : null}
        {scanned > 0 ? (
          <p>{papers(scanned)} {scanned === 1 ? 'has' : 'have'} pages without text, such as scans. RCA cannot read those pages.</p>
        ) : null}
        <p className="setting-progress" ref={status} role="status" tabIndex={-1}>
          {message}
        </p>
        {problems.length > 0 ? (
          <ul className="library-problem" role="alert">
            {problems.map((problem, index) => (
              <li key={index}>{problem}</li>
            ))}
          </ul>
        ) : null}
      </div>
      <div className="setting-control">
        {controller ? (
          <button
            className="plain-button"
            disabled={controller.signal.aborted}
            onClick={() => {
              controller.abort();
              setMessage('Finishing this paper, then stopping.');
              status.current?.focus();
            }}
            type="button"
          >
            Stop
          </button>
        ) : outdated.length > 0 ? (
          <button className="plain-button" onClick={() => void readAgain()} type="button">
            Read {papers(outdated.length)} again
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function Backup({ folder }: { folder: string }) {
  const backup = useMutation({
    mutationFn: getBackup,
    onSuccess: ({ file, name }) => {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(file);
      link.download = name;
      link.click();
      // The browser has taken the file by then; without this it stays in memory.
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
    },
  });
  return (
    <div className="setting">
      <div>
        <h3>Backup</h3>
        <p>
          One zip file with your library, the files added here and these settings, and how to put them back. Papers added
          from the command line come with their text, without the PDF. Your questions and answers are kept in this browser
          and are not in it.
        </p>
        <p>
          The library is in <span className="setting-path">{folder}</span>.
        </p>
        {backup.isError ? (
          <p className="setting-problem" role="alert">
            No backup was made: {errorText(backup.error)}
          </p>
        ) : null}
      </div>
      <div className="setting-control">
        <span role="status">{backup.isPending ? 'Making it…' : backup.isSuccess ? `Saved as ${backup.data.name}` : ''}</span>
        <button className="plain-button" disabled={backup.isPending} onClick={() => backup.mutate()} type="button">
          Download a backup
        </button>
      </div>
    </div>
  );
}
