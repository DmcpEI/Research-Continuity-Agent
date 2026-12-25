import {
  type ChangeEvent,
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { ApiError, type ApiFetchResult, deleteSource, fetchPaper, ingestFile } from '../../api/client';
import { useSources } from '../../hooks/useSources';
import { displayTitle } from '../chat/suggestions';
import { SourcePanel } from '../viewer/SourcePanel';
import { SourceRow } from './SourceRow';
import { uploadOneByOne, uploadSummary } from './uploadQueue';

type LibraryViewProps = {
  onSourceRemoved: (sourceId: string) => void;
};

export function LibraryView({ onSourceRemoved }: LibraryViewProps) {
  const [openSourceId, setOpenSourceId] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [identifier, setIdentifier] = useState('');
  const [fetchMessage, setFetchMessage] = useState<string | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [contextMenu, setContextMenu] = useState<
    { sourceId: string; x: number; y: number } | null
  >(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const queryClient = useQueryClient();
  const { data: sources = [], isLoading, isError } = useSources();
  const openTitle = sources?.find(({ id }) => id === openSourceId)?.title;

  // Set while PDFs are being added; Cancel aborts it, which stops after the file in flight (step 33).
  const [uploadController, setUploadController] = useState<AbortController | null>(null);
  const uploadingNameRef = useRef('');

  const uploadFiles = async (files: File[]) => {
    const controller = new AbortController();
    setUploadController(controller);
    setUploadError(null);
    try {
      const outcome = await uploadOneByOne(files, ingestFile, {
        signal: controller.signal,
        onProgress: (index, total, name) => {
          uploadingNameRef.current = name;
          setUploadMessage(`Adding ${index} of ${total}: ${name}`);
        },
      });
      const { message, error } = uploadSummary(outcome);
      setUploadMessage(message);
      setUploadError(error);
    } finally {
      setUploadController(null);
      void queryClient.invalidateQueries({ queryKey: ['sources'] });
      void queryClient.invalidateQueries({ queryKey: ['status'] });
    }
  };

  const fetchMutation = useMutation({
    mutationFn: async (value: string) => fetchPaper(value),
    onSuccess: (result) => {
      setFetchMessage(fetchedText(result));
      setFetchError(null);
      setIdentifier('');
      void queryClient.invalidateQueries({ queryKey: ['sources'] });
      void queryClient.invalidateQueries({ queryKey: ['status'] });
    },
    onError: (error) => {
      setFetchError(errorText(error, 'Could not fetch the paper.'));
      setFetchMessage(null);
    },
  });

  const handleFetch = (event: FormEvent) => {
    event.preventDefault();
    const value = identifier.trim();
    if (!value || fetchMutation.isPending) {
      return;
    }
    setFetchError(null);
    setFetchMessage('Fetching…');
    fetchMutation.mutate(value);
  };

  const deleteMutation = useMutation({
    mutationFn: async (sourceId: string) => deleteSource(sourceId),
    onSuccess: (_result, sourceId) => {
      setOpenSourceId((open) => (open === sourceId ? null : open));
      onSourceRemoved(sourceId);
      void queryClient.invalidateQueries({ queryKey: ['sources'] });
      void queryClient.invalidateQueries({ queryKey: ['status'] });
    },
  });

  const normalizedFilter = filter.trim().toLowerCase();
  const filteredSources = useMemo(() => {
    if (!normalizedFilter) {
      return sources;
    }

    return sources.filter((source) => {
      const title = source.title.toLowerCase();
      const id = source.id.toLowerCase();
      return title.includes(normalizedFilter) || id.includes(normalizedFilter);
    });
  }, [normalizedFilter, sources]);

  const totalChunks = useMemo(
    () => sources.reduce((sum, source) => sum + source.chunk_count, 0),
    [sources],
  );

  const handleAddSourcesClick = () => {
    setUploadError(null);
    fileInputRef.current?.click();
  };

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = '';

    if (files.length === 0) {
      return;
    }

    const pdfs = files.filter(
      (file) => file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf'),
    );

    if (pdfs.length === 0) {
      setUploadError('Please select one or more PDF files.');
      return;
    }

    void uploadFiles(pdfs).catch((error: unknown) => setUploadError(errorText(error, 'Upload failed.')));
  };

  const handleContextMenu = (sourceId: string, event: ReactMouseEvent<HTMLTableRowElement>) => {
    setContextMenu({ sourceId, x: event.clientX, y: event.clientY });
  };

  const closeContextMenu = () => setContextMenu(null);

  const handleDeleteSource = () => {
    if (!contextMenu) {
      return;
    }
    const source = sources.find((item) => item.id === contextMenu.sourceId);
    const label = source?.title || source?.id || 'this source';
    // The server deletes only RCA's own copy of an uploaded or fetched PDF (step 26).
    const confirmed = window.confirm(
      `Remove ${label} from your library? Files you added from disk stay where they are; ` +
        'the copy RCA stored of an uploaded or fetched PDF is deleted.',
    );
    if (!confirmed) {
      closeContextMenu();
      return;
    }
    deleteMutation.mutate(contextMenu.sourceId, {
      onSettled: () => closeContextMenu(),
    });
  };

  useEffect(() => {
    if (!contextMenu) {
      return;
    }

    const handleClick = (event: globalThis.MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        closeContextMenu();
      }
    };

    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        closeContextMenu();
      }
    };

    window.addEventListener('mousedown', handleClick);
    window.addEventListener('keydown', handleEscape);
    return () => {
      window.removeEventListener('mousedown', handleClick);
      window.removeEventListener('keydown', handleEscape);
    };
  }, [contextMenu]);

  return (
    <div className="library-layout">
      <section className="library-view">
        <header className="library-header">
          <div>
            <h1 className="library-title">Library</h1>
            <p className="library-subtitle">
              {sources.length} sources · {totalChunks} chunks
            </p>
          </div>
          <label className="library-filter-label" htmlFor="library-filter-input">
            <span>Filter</span>
            <input
              id="library-filter-input"
              className="library-filter-input"
              type="search"
              placeholder="Filter sources"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
            />
          </label>
        </header>

        <div className="library-table-wrap">
          <table className="library-table">
            <thead>
              <tr>
                <th scope="col">Source</th>
                <th scope="col">Chunks</th>
                <th scope="col">Updated</th>
              </tr>
            </thead>
            <tbody>
              {isLoading ? (
                <tr className="library-empty-row">
                  <td colSpan={3}>Loading sources...</td>
                </tr>
              ) : null}

              {isError ? (
                <tr className="library-empty-row">
                  <td colSpan={3}>Unable to load sources right now.</td>
                </tr>
              ) : null}

              {!isLoading && !isError && filteredSources.length === 0 ? (
                <tr className="library-empty-row">
                  <td colSpan={3}>No sources match the current filter.</td>
                </tr>
              ) : null}

              {!isLoading && !isError
                ? filteredSources.map((source) => (
                    <SourceRow
                      key={source.id}
                      source={source}
                      onOpen={setOpenSourceId}
                      selected={source.id === openSourceId}
                      onContextMenu={handleContextMenu}
                    />
                  ))
                : null}

              <tr className="library-add-row">
                <td colSpan={3}>
                  <button
                    className="library-add-button"
                    type="button"
                    onClick={handleAddSourcesClick}
                    disabled={uploadController !== null}
                  >
                    + Add sources
                  </button>
                  {uploadMessage ? (
                    <div className="library-upload-status" role="status">
                      {uploadMessage}
                      {uploadController && !uploadController.signal.aborted ? (
                        <button
                          className="library-upload-cancel"
                          type="button"
                          onClick={() => {
                            uploadController.abort();
                            setUploadMessage(`Finishing ${uploadingNameRef.current}, then stopping.`);
                          }}
                        >
                          Cancel
                        </button>
                      ) : null}
                    </div>
                  ) : null}
                  {uploadError ? (
                    <div className="library-upload-status is-error">{uploadError}</div>
                  ) : null}
                  <form className="library-fetch-form" onSubmit={handleFetch}>
                    <input
                      aria-label="arXiv ID or DOI"
                      className="library-filter-input library-fetch-input"
                      disabled={fetchMutation.isPending}
                      onChange={(event) => setIdentifier(event.target.value)}
                      placeholder="arXiv ID or DOI"
                      type="text"
                      value={identifier}
                    />
                    <button className="library-fetch-button" disabled={fetchMutation.isPending} type="submit">
                      Fetch
                    </button>
                  </form>
                  {fetchMessage ? <div className="library-upload-status">{fetchMessage}</div> : null}
                  {fetchError ? <div className="library-upload-status is-error">{fetchError}</div> : null}
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".pdf,application/pdf"
                    multiple
                    onChange={handleFileChange}
                    style={{ display: 'none' }}
                  />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        {contextMenu ? (
          <div
            ref={menuRef}
            className="library-context-menu"
            style={{ top: contextMenu.y, left: contextMenu.x }}
            role="menu"
          >
            <button
              type="button"
              className="library-context-item is-danger"
              role="menuitem"
              onClick={handleDeleteSource}
              disabled={deleteMutation.isPending}
            >
              Remove from library
            </button>
          </div>
        ) : null}
      </section>
      {openSourceId ? (
        <SourcePanel onClose={() => setOpenSourceId(null)} sourceId={openSourceId} title={openTitle && displayTitle(openTitle)} />
      ) : null}
    </div>
  );
}

// The server's own message when there is one, not "API 404: {...}".
function errorText(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    return error.detail || fallback;
  }
  return error instanceof Error ? error.message : fallback;
}

function fetchedText(result: ApiFetchResult): string {
  const title = result.title || result.source_id;
  if (result.ingest_status === 'unchanged') {
    return `“${title}” is already in your library.`;
  }
  const where = result.origin.kind === 'arxiv' ? 'arXiv' : 'DOI';
  return `Added “${title}” (${where} ${result.origin.identifier}).`;
}
