import { type DragEvent, type FormEvent, useMemo, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  ApiError,
  type ApiFetchResult,
  type ApiSourceSummary,
  deleteSource,
  fetchPaper,
  ingestFile,
} from '../../api/client';
import { useSources } from '../../hooks/useSources';
import { SourcePanel } from '../viewer/SourcePanel';
import { SourceRow, sourceTitle } from './SourceRow';
import { FILE_TYPES, kindOfFile, type SourceKind, uploadOneByOne, uploadSummary } from './uploadQueue';

const KINDS: { kind: SourceKind; tab: string; one: string; empty: string }[] = [
  {
    kind: 'paper',
    tab: 'Papers',
    one: 'paper',
    empty: 'No papers yet. Add PDFs from this computer, or a paper by its arXiv ID or DOI.',
  },
  {
    kind: 'note',
    tab: 'Notes',
    one: 'note',
    empty: 'No notes yet. Add Markdown or text files (.md, .txt), such as meeting notes or a reading list.',
  },
  {
    kind: 'experiment',
    tab: 'Experiments',
    one: 'experiment',
    empty: 'No experiments yet. Add the results of a run as a .json or .yaml file.',
  },
];

// A folder of code can be added from the command line; it is listed with the notes.
const kindOf = (source: ApiSourceSummary): SourceKind =>
  source.kind === 'paper' || source.kind === 'experiment' ? source.kind : 'note';

type LibraryViewProps = {
  onSourceRemoved: (sourceId: string) => void;
};

export function LibraryView({ onSourceRemoved }: LibraryViewProps) {
  const [openSourceId, setOpenSourceId] = useState<string | null>(null);
  const [kind, setKind] = useState<SourceKind>('paper');
  const [filter, setFilter] = useState('');
  const [message, setMessage] = useState('');
  const [problems, setProblems] = useState<string[]>([]);
  const [isFetchOpen, setFetchOpen] = useState(false);
  const [identifier, setIdentifier] = useState('');
  const [isDropTarget, setDropTarget] = useState(false);
  // Set while files are being added; Stop aborts it, which stops after the file in flight (step 33).
  const [uploadController, setUploadController] = useState<AbortController | null>(null);
  const uploadingName = useRef('');
  const fileInput = useRef<HTMLInputElement>(null);
  const fetchToggle = useRef<HTMLButtonElement>(null);
  const status = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();
  const { data: sources = [], isLoading, isError, refetch } = useSources();
  const openSource = sources.find(({ id }) => id === openSourceId);

  const reload = () => {
    void queryClient.invalidateQueries({ queryKey: ['sources'] });
    void queryClient.invalidateQueries({ queryKey: ['status'] });
  };

  const addFiles = async (files: File[]) => {
    if (files.length === 0) {
      return;
    }
    if (uploadController) {
      setProblems(['Wait until the files being added are done, then add these.']);
      return;
    }
    const known = files.filter((file) => kindOfFile(file.name));
    const refused = files
      .filter((file) => !kindOfFile(file.name))
      .map(({ name }) => `${name}: not a PDF, a note (.md, .txt) or an experiment (.json, .yaml).`);
    setMessage('');
    setProblems(refused);
    if (known.length === 0) {
      return;
    }
    const kinds = new Set(known.map((file) => kindOfFile(file.name)));
    const [only] = kinds;
    if (kinds.size === 1 && only) {
      setKind(only); // where the new files will be listed
    }
    const controller = new AbortController();
    setUploadController(controller);
    try {
      const outcome = await uploadOneByOne(known, ingestFile, {
        signal: controller.signal,
        onProgress: (index, total, name) => {
          uploadingName.current = name;
          setMessage(`Adding ${index} of ${total}: ${name}`);
        },
      });
      const summary = uploadSummary({ ...outcome, total: files.length });
      setMessage(summary.message);
      setProblems([...refused, ...summary.problems]);
    } finally {
      setUploadController(null);
      reload();
    }
  };

  const fetchMutation = useMutation({
    mutationFn: fetchPaper,
    onSuccess: (result) => {
      setMessage(fetchedText(result));
      setIdentifier('');
      setFetchOpen(false);
      setKind('paper');
      fetchToggle.current?.focus();
      reload();
    },
    onError: () => setMessage(''),
  });

  const handleFetch = (event: FormEvent) => {
    event.preventDefault();
    const value = identifier.trim();
    if (value && !fetchMutation.isPending) {
      setProblems([]);
      setMessage('Fetching the paper…');
      fetchMutation.mutate(value);
    }
  };

  const removeMutation = useMutation({
    mutationFn: (source: ApiSourceSummary) => deleteSource(source.id),
    onSuccess: (_result, source) => {
      setOpenSourceId((open) => (open === source.id ? null : open));
      onSourceRemoved(source.id);
      setMessage(`Removed “${sourceTitle(source)}”.`);
      status.current?.focus(); // its row, and the button in it, are gone
      reload();
    },
    onError: (error, source) => {
      setMessage('');
      setProblems([`Could not remove “${sourceTitle(source)}”: ${errorText(error)}`]);
    },
  });

  const handleRemove = (source: ApiSourceSummary) => {
    // The server deletes only RCA's own copy of an added file (step 26).
    const confirmed = window.confirm(
      `Remove “${sourceTitle(source)}” from your library?\n\nAnswers will no longer use it. ` +
        'The copy RCA made of an added file is deleted; your own file stays where it is.',
    );
    if (confirmed && !removeMutation.isPending) {
      setProblems([]);
      removeMutation.mutate(source);
    }
  };

  const wanted = filter.trim().toLowerCase();
  const byKind = useMemo(() => {
    const matching = sources.filter(
      (source) => sourceTitle(source).toLowerCase().includes(wanted) || source.id.toLowerCase().includes(wanted),
    );
    return (of: SourceKind) => matching.filter((source) => kindOf(source) === of);
  }, [sources, wanted]);
  const current = KINDS.find((entry) => entry.kind === kind) ?? KINDS[0];
  const listed = byKind(kind);

  const holdsFiles = (event: DragEvent) => event.dataTransfer.types.includes('Files');

  return (
    <div className="library-layout">
      <section
        aria-label="Library"
        className={isDropTarget ? 'library is-drop-target' : 'library'}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
            setDropTarget(false);
          }
        }}
        onDragOver={(event) => {
          if (holdsFiles(event)) {
            event.preventDefault(); // or the browser opens the file in place of the app
            setDropTarget(true);
          }
        }}
        onDrop={(event) => {
          if (holdsFiles(event)) {
            event.preventDefault();
            setDropTarget(false);
            void addFiles(Array.from(event.dataTransfer.files));
          }
        }}
      >
        <header className="library-header">
          <h1>Library</h1>
          <div className="library-add">
            <button
              aria-expanded={isFetchOpen}
              className="plain-button"
              onClick={() => setFetchOpen((open) => !open)}
              ref={fetchToggle}
              type="button"
            >
              Add by arXiv ID or DOI
            </button>
            <button
              className="main-button"
              disabled={uploadController !== null}
              onClick={() => fileInput.current?.click()}
              type="button"
            >
              Add files
            </button>
          </div>
          <input
            accept={FILE_TYPES}
            aria-label="Files to add"
            hidden
            multiple
            onChange={(event) => {
              const files = Array.from(event.target.files ?? []);
              event.target.value = '';
              void addFiles(files);
            }}
            ref={fileInput}
            type="file"
          />
        </header>

        {isFetchOpen ? (
          <form
            className="library-fetch"
            onKeyDown={(event) => {
              if (event.key === 'Escape') {
                setFetchOpen(false);
                fetchToggle.current?.focus();
              }
            }}
            onSubmit={handleFetch}
          >
            <label htmlFor="library-identifier">arXiv ID or DOI</label>
            <div>
              <input
                aria-describedby="library-identifier-help"
                autoFocus
                id="library-identifier"
                onChange={(event) => setIdentifier(event.target.value)}
                readOnly={fetchMutation.isPending}
                type="text"
                value={identifier}
              />
              <button className="plain-button" disabled={fetchMutation.isPending} type="submit">
                Add paper
              </button>
            </div>
            <p id="library-identifier-help">
              For example 2501.10868. The PDF is downloaded from arXiv, or from an open-access copy.
            </p>
            {fetchMutation.isError && !fetchMutation.isPending ? (
              <p className="library-problem" role="alert">
                {errorText(fetchMutation.error)}
              </p>
            ) : null}
          </form>
        ) : null}

        {/* Always mounted, so a screen reader hears the change. */}
        <div className="library-status" ref={status} role="status" tabIndex={-1}>
          {message}
          {uploadController && !uploadController.signal.aborted ? (
            <button
              className="plain-button"
              onClick={() => {
                uploadController.abort();
                setMessage(`Finishing ${uploadingName.current}, then stopping.`);
              }}
              type="button"
            >
              Stop
            </button>
          ) : null}
        </div>
        {problems.length > 0 ? (
          <ul className="library-problem" role="alert">
            {problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        ) : null}

        <div className="library-bar">
          <div aria-label="Kind of source" className="library-tabs" role="group">
            {KINDS.map(({ kind: of, tab }) => (
              <button aria-pressed={of === kind} key={of} onClick={() => setKind(of)} type="button">
                {tab} <span>{byKind(of).length}</span>
              </button>
            ))}
          </div>
          <label className="library-find">
            Find
            <input onChange={(event) => setFilter(event.target.value)} type="search" value={filter} />
          </label>
        </div>

        <div className="library-list">
          {isLoading ? <p className="library-empty">Loading your library…</p> : null}
          {isError ? (
            <p className="library-empty" role="alert">
              Your library could not be loaded.{' '}
              <button className="plain-button" onClick={() => void refetch()} type="button">
                Try again
              </button>
            </p>
          ) : null}
          {!isLoading && !isError && listed.length === 0 ? (
            <p className="library-empty">
              {wanted ? `No ${current.one} matches “${filter.trim()}”.` : `${current.empty} You can also drop files on this page.`}
            </p>
          ) : null}
          {!isError && listed.length > 0 ? (
            <table aria-label={current.tab}>
              <thead>
                <tr>
                  <th scope="col">Title</th>
                  {kind === 'paper' ? (
                    <th className="library-number library-pages" scope="col">
                      Pages
                    </th>
                  ) : null}
                  <th className="library-date" scope="col">
                    {kind === 'paper' ? 'Added' : 'Last read'}
                  </th>
                  <th scope="col">
                    <span className="visually-hidden">Remove</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {listed.map((source) => (
                  <SourceRow
                    key={source.id}
                    onAddFiles={() => fileInput.current?.click()}
                    onOpen={setOpenSourceId}
                    onRemove={handleRemove}
                    selected={source.id === openSourceId}
                    source={source}
                  />
                ))}
              </tbody>
            </table>
          ) : null}
        </div>
      </section>
      {openSourceId ? (
        <SourcePanel
          fileMissing={openSource?.file_missing}
          onClose={() => setOpenSourceId(null)}
          sourceId={openSourceId}
          title={openSource && sourceTitle(openSource)}
        />
      ) : null}
    </div>
  );
}

// The server's own message when there is one, not "API 404: {...}".
function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.detail || `RCA answered with error ${error.status}.`;
  }
  return 'RCA could not be reached.';
}

function fetchedText(result: ApiFetchResult): string {
  const title = result.title || result.source_id;
  if (result.ingest_status === 'unchanged') {
    return `“${title}” is already in your library.`;
  }
  const where = result.origin.kind === 'arxiv' ? 'arXiv' : 'DOI';
  return `Added “${title}” (${where} ${result.origin.identifier}).`;
}
