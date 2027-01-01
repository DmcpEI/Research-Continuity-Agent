import { type DragEvent, type FormEvent, type Ref, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  ApiError,
  type ApiFetchResult,
  type ApiIngestResult,
  type ApiSourceSummary,
  deleteSource,
  errorText,
  fetchPaper,
  ingestFile,
} from '../../api/client';
import { useSources } from '../../hooks/useSources';
import { Icon } from '../Icon';
import { NotePage } from '../note/NotePage';
import { isNote, isWrittenHere, noteTextKey, startNote, versionsKey } from '../note/notes';
import { PaperPage } from '../paper/PaperPage';
import { highlightsKey } from '../viewer/highlights';
import { forgetSpot } from '../viewer/readingPlace';
import { paperWorkKey } from '../paper/paperWork';
import { UnsavedNotes } from '../paper/UnsavedNotes';
import { forgetNotes, hasDraft, useUnsavedNotes } from '../paper/useNotes';
import { LookUpAll } from '../references/LookUpAll';
import { numberKey } from '../references/reference';
import { SourcePanel } from '../viewer/SourcePanel';
import { DEMO_PAPERS } from './demoPapers';
import { labelOf, useLabels } from '../../hooks/useLabels';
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
    empty: 'No notes yet. Write one here, or add Markdown or text files (.md, .txt).',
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

/** Where it is read: on a page of its own, or else beside the list. */
const hasPage = (source?: ApiSourceSummary) => source?.kind === 'paper' || source?.can_be_edited;

/** What the first screen of Ask has the Library do. */
export type LibraryActions = {
  chooseFiles: () => void;
  addDemo: () => void;
  /** Shows a paper, a note or an experiment, each where it is read. */
  open: (sourceId: string) => void;
};

type LibraryViewProps = {
  onSourceRemoved: (sourceId: string) => void;
  actions?: Ref<LibraryActions>;
  /** The paper or note whose page is open over the list, and how to open one (null: back to the list). */
  paperId?: string | null;
  onOpenPaper: (sourceId: string | null) => void;
};


export function LibraryView({ onSourceRemoved, actions, paperId = null, onOpenPaper }: LibraryViewProps) {
  const [openSourceId, setOpenSourceId] = useState<string | null>(null);
  const [kind, setKind] = useState<SourceKind>('paper');
  const [filter, setFilter] = useState('');
  const [readingStatus, setReadingStatus] = useState('');
  const labels = useLabels();
  const [message, setMessage] = useState('');
  // Its own line: a removal or a fetch can finish while files are being added.
  const [progress, setProgress] = useState('');
  const [problems, setProblems] = useState<string[]>([]);
  const [isFetchOpen, setFetchOpen] = useState(false);
  const [identifier, setIdentifier] = useState('');
  const [isDropTarget, setDropTarget] = useState(false);
  // Set while files are being added; Stop aborts it, which stops after the file in flight (step 33).
  const [uploadController, setUploadController] = useState<AbortController | null>(null);
  const uploadingName = useRef('');
  const fileInput = useRef<HTMLInputElement>(null);
  const fetchToggle = useRef<HTMLButtonElement>(null);
  const fetchForm = useRef<HTMLFormElement>(null);
  const status = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();
  const { data: sources = [], isLoading, isError, refetch } = useSources();
  const openSource = sources.find(({ id }) => id === openSourceId);

  // Back on the list, the focus is on the paper just left.
  const list = useRef<HTMLDivElement>(null);
  const listHeading = useRef<HTMLHeadingElement>(null);
  const lastPaper = useRef(paperId);
  useEffect(() => {
    if (!paperId && lastPaper.current) {
      const titles = list.current?.querySelectorAll<HTMLElement>('[data-source]') ?? [];
      const row = [...titles].find(({ dataset }) => dataset.source === lastPaper.current);
      (row ?? listHeading.current)?.focus(); // the filter can leave it out by now
    }
    lastPaper.current = paperId;
  }, [paperId]);

  const handleOpen = (sourceId: string) => {
    const source = sources.find(({ id }) => id === sourceId);
    if (hasPage(source)) {
      setOpenSourceId(null);
      onOpenPaper(sourceId);
    } else {
      setOpenSourceId(sourceId);
    }
  };

  const reload = () => {
    void queryClient.invalidateQueries({ queryKey: ['sources'] });
    void queryClient.invalidateQueries({ queryKey: ['status'] });
  };

  // A new action starts with a clean page, unless files still being added have something to say.
  const clearProblems = () => setProblems((others) => (uploadController ? others : []));

  /** Whether something is being added already; then it says to wait. */
  const isAdding = () => {
    const wait = 'Wait until the files being added are done, then add these.';
    if (uploadController) {
      setProblems((others) => [...others.filter((other) => other !== wait), wait]);
    }
    return uploadController !== null;
  };

  /** Adds things one at a time, with the progress and Stop in the status line. */
  const addAll = async <Item extends { name: string }>(
    items: Item[],
    add: (item: Item, controller: AbortController) => Promise<ApiIngestResult>,
    one: string,
    total = items.length,
  ) => {
    setFilter(''); // or it could hide them
    setReadingStatus('');
    const controller = new AbortController();
    setUploadController(controller);
    try {
      const outcome = await uploadOneByOne(items, (item) => add(item, controller), {
        signal: controller.signal,
        onProgress: (index, count, name) => {
          uploadingName.current = name;
          setProgress(`Adding ${index} of ${count}: ${name}`);
        },
      });
      const summary = uploadSummary({ ...outcome, total }, one);
      setMessage(summary.message);
      setProblems((others) => [...others, ...summary.problems]);
    } finally {
      setUploadController(null);
      setProgress('');
      reload();
    }
  };

  const addDemo = async () => {
    if (isAdding()) {
      return;
    }
    setMessage('');
    setProblems([]);
    setKind('paper');
    const add = async ({ arxiv }: { arxiv: string }, controller: AbortController) => {
      try {
        const result = await fetchPaper(arxiv);
        reload(); // it can be asked about while the next one is on its way
        return result;
      } catch (error) {
        if (error instanceof ApiError && error.status === 403) {
          controller.abort(); // downloads are turned off: the others would say the same
        }
        throw error;
      }
    };
    await addAll(DEMO_PAPERS, add, 'paper');
  };

  const addFiles = async (files: File[]) => {
    if (files.length > 0 && paperId) {
      onOpenPaper(null); // what becomes of them is told on the list
    }
    if (files.length === 0 || isAdding()) {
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
    const lost = new Set(sources.filter((source) => source.file_missing).map(({ id }) => id));
    const add = async (file: File) => {
      const result = await ingestFile(file);
      const isBack = result.ingest_status === 'unchanged' && lost.has(result.source_id);
      return isBack ? { ...result, ingest_status: 'restored' } : result;
    };
    await addAll(known, add, 'file', files.length);
  };

  // The button that was pressed is on the page just left; this page is not shown yet.
  const takeFocus = () => requestAnimationFrame(() => status.current?.focus());
  useImperativeHandle(actions, () => ({
    chooseFiles: () => {
      fileInput.current?.click();
      takeFocus();
    },
    addDemo: () => {
      void addDemo();
      takeFocus();
    },
    open: (sourceId) => {
      const source = sources.find(({ id }) => id === sourceId);
      const isPaper = sourceId.startsWith('src:pdf/');
      setKind(source ? kindOf(source) : isPaper ? 'paper' : sourceId.startsWith('src:experiment/') ? 'experiment' : 'note');
      if (!source) {
        reload(); // not read yet, or added in another window since
      }
      if (source ? hasPage(source) : isPaper || isWrittenHere(sourceId)) {
        onOpenPaper(sourceId);
      } else {
        onOpenPaper(null); // it is shown beside the list
        setOpenSourceId(sourceId);
      }
    },
  }));

  const fetchMutation = useMutation({
    mutationFn: fetchPaper,
    onSuccess: (result) => {
      setMessage(fetchedText(result));
      setIdentifier('');
      // Only for someone still waiting there; others are reading or typing elsewhere by now.
      if (fetchForm.current?.contains(document.activeElement)) {
        setKind('paper');
        setFilter('');
        setReadingStatus('');
        fetchToggle.current?.focus();
      }
      setFetchOpen(false);
      reload();
    },
    onError: (error, asked) => {
      setMessage('');
      if (!isFetchOpen) {
        setProblems((others) => [...others, `${asked}: ${errorText(error)}`]);
      }
    },
  });

  const handleFetch = (event: FormEvent) => {
    event.preventDefault();
    const value = identifier.trim();
    if (value && !fetchMutation.isPending) {
      clearProblems();
      setMessage('Fetching the paper…');
      fetchMutation.mutate(value);
    }
  };

  const removeMutation = useMutation({
    mutationFn: async (source: ApiSourceSummary) => {
      try {
        await deleteSource(source.id);
      } catch (error) {
        // Already removed, in another window: that is what was asked for.
        if (!(error instanceof ApiError && error.status === 404)) {
          throw error;
        }
      }
    },
    onSuccess: (_result, source) => {
      setOpenSourceId((open) => (open === source.id ? null : open));
      onSourceRemoved(source.id);
      forgetNotes(source.id);
      forgetSpot(source.id);
      queryClient.removeQueries({ queryKey: paperWorkKey(source.id) });
      queryClient.removeQueries({ queryKey: highlightsKey(source.id) });
      queryClient.removeQueries({ queryKey: numberKey(source.id) });
      queryClient.removeQueries({ queryKey: noteTextKey(source.id) });
      queryClient.removeQueries({ queryKey: versionsKey(source.id) });
      setMessage(`Removed “${sourceTitle(source)}”.`);
      if (!(document.activeElement instanceof HTMLInputElement)) {
        status.current?.focus(); // its row, and the button in it, are gone
      }
      reload();
    },
    onError: (error, source) => {
      setMessage('');
      setProblems((others) => [...others, `Could not remove “${sourceTitle(source)}”: ${errorText(error)}`]);
    },
  });

  const handleRemove = (source: ApiSourceSummary) => {
    // The server deletes only RCA's own copy of an added file (step 26).
    const confirmed = window.confirm(
      `Remove “${sourceTitle(source)}” from your library?\n\nAnswers will no longer use it. ` +
        (isWrittenHere(source.id)
          ? 'You wrote it in RCA, so there is no other copy: it is gone with its earlier versions.'
          : `The copy RCA made of an added file is deleted${source.can_be_edited ? ', with what you changed in it here' : ''}; your own file stays where it is.`) +
        deletedToo(source),
    );
    if (confirmed) {
      clearProblems();
      setMessage(`Removing “${sourceTitle(source)}”…`);
      removeMutation.mutate(source);
    }
  };

  const unsavedNotes = useUnsavedNotes();
  const titleOf = (sourceId: string) => {
    const source = sources.find(({ id }) => id === sourceId);
    return source ? sourceTitle(source) : sourceId;
  };

  const wanted = filter.trim().toLowerCase();
  const byKind = useMemo(() => {
    const matching = sources.filter(
      (source) => [sourceTitle(source), source.id, ...(source.reference?.authors ?? []), source.reference?.year ?? ''].some((text) => text.toLowerCase().includes(wanted)),
    );
    return (of: SourceKind) => matching.filter((source) => kindOf(source) === of);
  }, [sources, wanted]);
  const current = KINDS.find((entry) => entry.kind === kind) ?? KINDS[0];
  // A status that was removed since hides nothing.
  const byStatus = kind === 'paper' ? labelOf(labels, 'reading', readingStatus) : undefined;
  const listed = byKind(kind).filter((source) => !byStatus || source.reading_status === byStatus.id);

  const holdsFiles = (event: DragEvent) => event.dataTransfer.types.includes('Files');

  return (
    <div
      className="library-layout"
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
      <section
        aria-label="Library"
        className={isDropTarget ? 'library is-drop-target' : 'library'}
        hidden={paperId !== null}
      >
        <header className="library-header">
          <h1 ref={listHeading} tabIndex={-1}>
            Library
          </h1>
          <div className="library-add">
            <button
              aria-expanded={isFetchOpen}
              className="plain-button"
              onClick={() => {
              if (!fetchMutation.isPending) {
                fetchMutation.reset(); // an old error is not about what is typed next
              }
              setFetchOpen((open) => !open);
            }}
              ref={fetchToggle}
              type="button"
            >
              Add by arXiv ID or DOI
            </button>
            <button
              className={kind === 'note' ? 'plain-button' : 'main-button'}
              disabled={uploadController !== null}
              onClick={() => fileInput.current?.click()}
              type="button"
            >
              Add files
            </button>
            {kind === 'note' ? (
              <button className="main-button" onClick={() => onOpenPaper(startNote())} type="button">
                New note
              </button>
            ) : null}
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
            ref={fetchForm}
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
          {[progress, message].filter(Boolean).join(' ')}
          {uploadController && !uploadController.signal.aborted ? (
            <button
              className="plain-button"
              onClick={() => {
                uploadController.abort();
                setProgress(`Finishing ${uploadingName.current}, then stopping.`);
                status.current?.focus(); // this button goes
              }}
              type="button"
            >
              Stop
            </button>
          ) : null}
        </div>
        {problems.length > 0 ? (
          <ul className="library-problem" role="alert">
            {problems.map((problem, index) => (
              // Two files can fail in the same words.
              <li key={index}>{problem}</li>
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
          {kind === 'paper' && labels.reading.length > 0 ? (
            <label className="library-find">
              Reading status
              <span className="quiet-select">
                <select onChange={(event) => setReadingStatus(event.target.value)} value={byStatus?.id ?? ''}>
                  <option value="">All</option>
                  {labels.reading.map(({ id, name }) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </select>
                <Icon name="down" />
              </span>
            </label>
          ) : null}
          <label className="library-find">
            Find
            <input onChange={(event) => setFilter(event.target.value)} type="search" value={filter} />
          </label>
        </div>

        {/* Always mounted: a look-up goes on while something else is listed. */}
        <LookUpAll onOpen={handleOpen} papers={kind === 'paper' ? listed : []} />

        <div className="library-list" ref={list}>
          <UnsavedNotes notes={unsavedNotes} titleOf={titleOf} />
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
              {wanted
                ? `No ${current.one} matches “${filter.trim()}”.`
                : byStatus
                  ? `No paper has the reading status “${byStatus.name}”.`
                  : `${current.empty} You can also drop files on this page.`}
            </p>
          ) : null}
          {!isError && listed.length > 0 ? (
            <table aria-label={current.tab}>
              <thead>
                <tr>
                  <th scope="col">Title</th>
                  {kind === 'paper' ? (
                    <th className="library-reading" scope="col">
                      Reading status
                    </th>
                  ) : null}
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
                    onOpen={handleOpen}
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
      {paperId && isNote(paperId) ? (
        <NotePage id={paperId} key={paperId} onBack={() => onOpenPaper(null)} onOpenNote={onOpenPaper} />
      ) : paperId ? (
        <PaperPage
          isLoading={isLoading}
          onRetry={isError ? () => void refetch() : undefined}
          key={paperId}
          onAddFiles={() => fileInput.current?.click()}
          onBack={() => onOpenPaper(null)}
          paper={sources.find(({ id, kind: of }) => id === paperId && of === 'paper')}
        />
      ) : openSourceId ? (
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

/** What the reader kept about a paper goes with it. */
function deletedToo({ id, has_notes, highlight_count: count = 0 }: ApiSourceSummary): string {
  return [
    has_notes || hasDraft(id) ? '\n\nYour notes about it are deleted too.' : '',
    count > 0 ? `\n\nYour ${count === 1 ? 'highlight' : `${count} highlights`} in it, and what you noted on ${count === 1 ? 'it' : 'them'}, will be gone.` : '',
  ].join('');
}

function fetchedText(result: ApiFetchResult): string {
  const title = result.title || result.source_id;
  if (result.ingest_status === 'unchanged') {
    return `“${title}” is already in your library.`;
  }
  const where = result.origin.kind === 'arxiv' ? 'arXiv' : 'DOI';
  return `Added “${title}” (${where} ${result.origin.identifier}).`;
}
