import { type FocusEvent, useEffect, useRef, useState } from 'react';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type ApiHighlight, type ApiLinked, type ApiNotebookItem, type EntryKind, type EntryStatus, errorText, getHighlights, getNotebook, getSourceText, type NotebookFilters, type NotebookKind } from '../../api/client';
import { download } from '../../download';
import { useChatLinks } from '../../hooks/useChatLinks';
import { labelOf, useLabels } from '../../hooks/useLabels';
import { useOffers } from '../../hooks/useOffers';
import { useSources } from '../../hooks/useSources';
import { displayTitle } from '../chat/suggestions';
import { type Entry, isEntry, MEANINGS, toEntryId, useShowInNotebook, useShowOutline } from '../entries/entries';
import { EntryDialog } from '../entries/EntryDialog';
import { Icon } from '../Icon';
import { Outlines } from '../outline/Outlines';
import { toDay } from '../paper/paperWork';
import { referencesIn } from '../references/reference';
import { highlightsKey } from '../viewer/highlights';
import type { OpenPassage } from '../viewer/openPassage';
import { SourcePanel } from '../viewer/SourcePanel';
import { NotebookItem } from './NotebookItem';
import { experimentsOf, toMarkdown } from './markdown';

const KIND_OPTIONS: Record<NotebookKind, string> = {
  entry: 'Questions, ideas, decisions',
  question: 'Questions',
  idea: 'Ideas',
  decision: 'Decisions',
  highlight: 'Highlights',
  note: 'Notes',
  answer: 'Saved answers',
};

const ENTRY_OPTIONS = ['entry', 'question', 'idea', 'decision'];
const STATUS_OPTIONS = [...Object.entries(MEANINGS), ['offered', 'May be answered now']] as [EntryStatus | 'offered', string][];

const OF = ':'; // between a kind and its category in the value of an option

const NO_FILTERS: NotebookFilters = { q: '', kind: '', status: '', label: '', source_id: '', tag: '' };
const PAGE = 50;
const ALL = 100_000; // the most the server gives at once

type Opened = { sourceId: string; title: string; passage?: OpenPassage; mark?: ApiHighlight };

type NotebookViewProps = {
  isOpen: boolean;
  /** The one thing to show, instead of the list. */
  itemId: string | null;
  /** An outline to show instead of what is kept; '' for the list of outlines. */
  outlineId?: string | null;
  onOpenPaper: (sourceId: string) => void;
};

/** Everything the user keeps, from every paper and conversation, to be found by what it says. */
export function NotebookView({ isOpen, itemId, outlineId = null, onOpenPaper }: NotebookViewProps) {
  const queryClient = useQueryClient();
  const [chosen, setFilters] = useState(NO_FILTERS);
  const labels = useLabels();
  // Of highlights the category, of one kind of entry one of its statuses; one that was removed since hides nothing.
  const listOf = chosen.kind === 'highlight' || (chosen.kind !== 'entry' && ENTRY_OPTIONS.includes(chosen.kind)) ? (chosen.kind as 'highlight' | EntryKind) : null;
  const label = listOf ? labelOf(labels, listOf, chosen.label) : undefined;
  const filters: NotebookFilters = { ...chosen, label: label?.id ?? '' };
  const [shown, setShown] = useState(PAGE);
  const show = useShowInNotebook();
  const showOutline = useShowOutline();
  const offers = useOffers();
  const { data, isError, error, refetch, isPlaceholderData } = useQuery({
    queryKey: ['notebook', itemId ?? filters, shown, filters.status === 'offered' ? offers.map(({ id }) => id) : null],
    queryFn: () => getNotebook(itemId ? { item: itemId } : filters, shown),
    enabled: isOpen && outlineId === null,
    gcTime: 10_000, // each letter typed is another list
    placeholderData: keepPreviousData,
  });
  const { data: sources } = useSources();
  const [opened, setOpened] = useState<Opened | null>(null);
  // What became of the entry pressed last, when there was nothing to open.
  const [problem, setProblem] = useState<{ itemId: string; text: string } | null>(null);
  const press = useRef(0);
  const { papers = [], tags = [] } = data ?? {};
  const isAlone = itemId !== null && !isPlaceholderData;
  const [written, setWritten] = useState<{ entry?: Entry } | null>(null);

  // A button can go with what it did, or with its entry, and the focus with it. It then goes to the
  // entry that stands there now, else to the search field.
  const find = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const last = useRef<{ element: Element; entry: number } | null>(null);
  const entries = () => [...(list.current?.querySelectorAll<HTMLElement>('.notebook-open') ?? [])];
  const noteFocus = ({ target }: FocusEvent) => {
    const entry = target.closest('li')?.querySelector<HTMLElement>('.notebook-open');
    // A field that goes was left by the reader, who is somewhere else by then.
    last.current = target instanceof HTMLButtonElement ? { element: target, entry: entry ? entries().indexOf(entry) : -1 } : null;
  };
  useEffect(() => {
    if (last.current && !last.current.element.isConnected && document.activeElement === document.body) {
      const { entry } = last.current;
      last.current = null;
      const all = entries();
      (all[Math.min(entry, all.length - 1)] ?? find.current ?? document.getElementById('main'))?.focus();
    }
  });

  const change = (next: Partial<NotebookFilters>) => {
    setFilters((now) => ({ ...now, ...next }));
    setShown(PAGE);
    setProblem(null);
  };
  const isFiltered = Object.values(filters).some((value) => value.trim());

  const openSource = (itemId: string, sourceId: string, passage?: OpenPassage) => {
    press.current += 1;
    const entryId = toEntryId(sourceId);
    if (entryId) {
      show(entryId);
      return;
    }
    const source = sources?.find(({ id }) => id === sourceId);
    if (sources && !source) {
      setProblem({ itemId, text: 'This source is no longer in your library.' });
      return;
    }
    setProblem(null);
    setOpened({ sourceId, title: displayTitle(source?.title ?? '') || sourceId, passage });
  };

  /** `at`: the entry it was opened from, which says so when it cannot be. */
  const openHighlight = async (item: Pick<ApiLinked, 'id' | 'sources' | 'titles'>, at = item.id) => {
    const [sourceId] = item.sources;
    press.current += 1;
    const own = press.current; // another one can be pressed while a long paper is read
    setProblem(null);
    let found: { text: string } | { mark: ApiHighlight };
    try {
      const { highlights, is_pdf_read } = await queryClient.fetchQuery({
        queryKey: highlightsKey(sourceId),
        queryFn: () => getHighlights(sourceId),
      });
      const mark = highlights.find(({ id }) => `highlight:${id}` === item.id);
      if (!mark) {
        void queryClient.invalidateQueries({ queryKey: ['notebook'] });
        found = { text: 'This highlight was removed.' };
      } else if (!is_pdf_read) {
        found = { text: 'The PDF of this paper cannot be read, so the highlight cannot be shown in it.' };
      } else if (!mark.place) {
        found = { text: 'The PDF has changed since. These words are not found in it any more, or stand in it more than once now.' };
      } else {
        found = { mark: { ...mark } }; // a new one: the same highlight can be opened again
      }
    } catch (reason) {
      found = { text: `Not opened: ${errorText(reason)}` };
    }
    if (own !== press.current) {
      return;
    }
    if ('mark' in found) {
      setOpened({ sourceId, title: displayTitle(item.titles[0]), mark: found.mark });
    } else {
      setProblem({ itemId: at, text: found.text });
    }
  };

  const openLinked = (at: string, linked: ApiLinked) => {
    const [sourceId] = linked.sources;
    if (linked.kind === 'highlight') {
      void openHighlight(linked, at);
    } else if (linked.id.startsWith('file:') || linked.kind === 'experiment') {
      openSource(at, sourceId);
    } else if (linked.id.startsWith('note:') || linked.kind === 'paper') {
      onOpenPaper(sourceId);
    } else {
      show(linked.id);
    }
  };

  const open = (item: ApiNotebookItem) => {
    const [sourceId] = item.sources;
    if (item.kind === 'highlight') {
      void openHighlight(item);
    } else if (item.id.startsWith('file:')) {
      if (!filters.q.trim() && sources?.find(({ id }) => id === sourceId)?.can_be_edited) {
        onOpenPaper(sourceId);
      } else {
        // The part that was found is marked in it, when something was looked for.
        openSource(item.id, sourceId, filters.q.trim() ? { text: item.text, quote: '', page: null } : undefined);
      }
    } else {
      onOpenPaper(sourceId);
    }
  };

  const [withEvidence, setWithEvidence] = useState(false);
  const isExporting = useRef(false); // isPending comes too late for a double click
  const exportAll = useMutation({
    onSettled: () => {
      isExporting.current = false;
    },
    /** `only`: this one entry. One alone always comes with what it rests on. */
    mutationFn: async (only?: string) => {
      const alone = only ?? itemId;
      const evidence = alone || (withEvidence && isFiltered) ? { evidence: 'true' as const } : {};
      const { items } = await getNotebook({ ...(alone ? { item: alone } : filters), ...evidence }, ALL);
      const files = [
        ...items.filter(({ id }) => id.startsWith('file:')).map(({ sources: [id] }) => id),
        ...(evidence.evidence ? new Set(items.flatMap(experimentsOf)) : []),
      ];
      const texts: Record<string, string> = {};
      for (const id of files) {
        texts[id] = (await getSourceText(id)).text;
      }
      const asked = items.filter(({ is_evidence }) => !is_evidence).length;
      const narrowed = (alone ? [] : [
        filters.q.trim() && `with “${filters.q.trim()}”`,
        filters.kind && KIND_OPTIONS[filters.kind].toLowerCase(),
        STATUS_OPTIONS.find(([status]) => status === filters.status)?.[1].toLowerCase(),
        label && `“${label.name}”`,
        filters.source_id && `from “${displayTitle(papers.find(({ id }) => id === filters.source_id)?.title ?? '')}”`,
        filters.tag && `tagged “${filters.tag}”`,
      ]).filter(Boolean);
      const about = `Exported from RCA on ${toDay(new Date())}: ${count(asked)}${narrowed.length > 0 ? `, only ${narrowed.join(', ')}` : ''}${evidence.evidence && items.some(({ rests_on: restsOn }) => restsOn?.length) ? `, with what ${asked === 1 ? 'it rests' : 'they rest'} on` : ''}.`;
      const now = new Date();
      const day = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((part) => String(part).padStart(2, '0')).join('-');
      download(new Blob([toMarkdown(items, texts, about, labels, referencesIn(queryClient))], { type: 'text/markdown' }), `rca-notebook-${day}.md`);
    },
  });
  const makeExport = (only?: string) => {
    if (!isExporting.current) {
      isExporting.current = true;
      exportAll.mutate(only);
    }
  };

  return (
    <div className="library-layout">
      <section aria-label="Notebook" className="library" onFocus={noteFocus}>
        <header className="library-header">
          <h1>Notebook</h1>
          {outlineId === null ? (
            <div className="library-add">
              <button className="main-button" onClick={() => setWritten({})} type="button">
                New entry
              </button>
              <button
                className="plain-button"
                disabled={!data || data.total === 0 || exportAll.isPending}
                onClick={() => makeExport()}
                title="Everything listed below, as one file"
                type="button"
              >
                {exportAll.isPending ? 'Exporting…' : 'Export as Markdown'}
              </button>
            </div>
          ) : null}
        </header>
        <div aria-label="Part of the notebook" className="library-tabs notebook-tabs" role="group">
          <button aria-pressed={outlineId === null} onClick={() => (outlineId === null ? undefined : show(null))} type="button">
            Everything
          </button>
          <button aria-pressed={outlineId !== null} onClick={() => showOutline('')} type="button">
            Outlines
          </button>
        </div>
        <Outlines id={outlineId} isOpen={isOpen && outlineId !== null} onOpenLinked={openLinked} problem={problem} />
        {exportAll.isError ? (
          <p className="library-problem" role="alert">{`Not exported: ${errorText(exportAll.error)}`}</p>
        ) : null}

        {outlineId === null && itemId === null && (isFiltered || (data && data.kept > 0)) ? (
          <div className="library-bar notebook-bar">
            <label className="library-find">
              Find
              <input
                maxLength={1000} // the most the server takes
                onChange={(event) => change({ q: event.target.value })}
                ref={find}
                type="search"
                value={filters.q}
              />
            </label>
            <Choice
              label="Kind"
              onChange={(value) => {
                const [kind, category = ''] = value.split(OF);
                change({ kind: kind as NotebookKind | '', label: category, status: ENTRY_OPTIONS.includes(kind) ? filters.status : '' });
              }}
              options={Object.entries(KIND_OPTIONS).flatMap(([kind, text]) => [
                [kind, text],
                ...(kind === 'highlight' ? labels.highlight.map(({ id, name }) => [kind + OF + id, `${text}: ${name}`]) : []),
              ] as [string, string][])}
              value={filters.kind + (filters.kind === 'highlight' && label ? OF + label.id : '')}
            />
            {ENTRY_OPTIONS.includes(filters.kind) ? (
              <Choice
                label="Status"
                onChange={(value) => {
                  const [status, own = ''] = value.split(OF);
                  change({ status: status as NotebookFilters['status'], label: own });
                }}
                options={[
                  ...STATUS_OPTIONS,
                  // By name where more than one counts as the same, or when chosen before: else it is the option above.
                  ...(listOf ? labels[listOf] : [])
                    .filter(({ id, means }, _, all) => id === label?.id || all.filter((other) => other.means === means).length > 1)
                    .map(({ id, name }): [string, string] => [OF + id, name]),
                ]}
                value={label ? OF + label.id : filters.status}
              />
            ) : null}
            <Choice
              label="Source"
              onChange={(source_id) => change({ source_id })}
              options={papers.map(({ id, title, count: of }) => [id, `${displayTitle(title)} (${of})`])}
              value={filters.source_id}
            />
            {tags.length > 0 || filters.tag ? (
              <Choice
                label="Tag"
                onChange={(tag) => change({ tag })}
                options={tags.map(({ name, count: of }) => [name, `${name} (${of})`])}
                value={filters.tag}
              />
            ) : null}
          </div>
        ) : null}

        <div className="library-list" hidden={outlineId !== null}>
          {offers.length > 0 && itemId === null && filters.status !== 'offered' ? (
            <p className="notebook-offers" role="status">
              {`Something you added may answer ${offers.length === 1 ? 'an open question' : `${offers.length} open questions`} of yours.`}
              <button className="chip-button" onClick={() => change({ ...NO_FILTERS, kind: 'question', status: 'offered' })} type="button">
                {offers.length === 1 ? 'Show it' : 'Show them'}
              </button>
            </p>
          ) : null}
          {isError ? (
            <p className="library-empty" role="alert">
              {`Your notebook could not be loaded: ${errorText(error)}`}{' '}
              <button className="plain-button" onClick={() => void refetch()} type="button">
                Try again
              </button>
            </p>
          ) : null}
          {!data && !isError ? <p className="library-empty">Loading your notebook…</p> : null}
          {data?.kept === 0 ? (
            <p className="library-empty">
              Nothing here yet. Select words in a paper and press Highlight, write notes on a paper’s page, press Save under an
              answer, or write down a question, an idea or a decision with New entry.
            </p>
          ) : null}
          {data && data.kept > 0 ? (
            <p className="notebook-count" role="status">
              {data.total === 0 ? (isAlone ? 'This is no longer in your notebook.' : 'Nothing matches.') : isFiltered || isAlone ? `${data.total} of ${count(data.kept)}` : count(data.kept)}
              {isFiltered || isAlone ? (
                <button className="text-button" onClick={() => (isAlone ? show(null) : change(NO_FILTERS))} type="button">
                  Show all
                </button>
              ) : null}
              {isFiltered && !isAlone && (data.items.length < data.total || data.items.some(({ rests_on: restsOn }) => restsOn?.length)) ? (
                <label className="notebook-evidence">
                  <input checked={withEvidence} onChange={(event) => setWithEvidence(event.target.checked)} type="checkbox" />
                  Export with what they rest on
                </label>
              ) : null}
            </p>
          ) : null}
          {data && data.items.length > 0 ? (
            <ul className="notebook-items" ref={list}>
              {data.items.map((item) => (
                <NotebookItem
                  isAlone={isAlone}
                  item={item}
                  key={isAlone ? `only ${item.id}` : item.id}
                  knownTags={tags.map(({ name }) => name)}
                  offer={offers.find(({ id }) => id === item.id)}
                  onExport={() => makeExport(item.id)}
                  onEdit={() => isEntry(item) && setWritten({ entry: item })}
                  onOpen={() => open(item)}
                  onOpenLinked={(linked) => openLinked(item.id, linked)}
                  onOpenSource={(sourceId, passage) => openSource(item.id, sourceId, passage)}
                  onTag={(tag) => {
                    change({ tag });
                    if (itemId !== null) {
                      show(null);
                    }
                  }}
                  problem={problem?.itemId === item.id ? problem.text : ''}
                  words={isAlone ? '' : filters.q}
                />
              ))}
            </ul>
          ) : null}
          {data && data.items.length < data.total ? (
            <button
              className="plain-button notebook-more"
              onClick={({ currentTarget }) => {
                last.current = { element: currentTarget, entry: data.items.length }; // the first new one
                setShown(shown + PAGE);
              }}
              type="button"
            >
              {`Show ${Math.min(PAGE, data.total - data.items.length)} more`}
            </button>
          ) : null}
        </div>
      </section>
      {written ? (
        <EntryDialog
          entry={written.entry}
          onClose={() => setWritten(null)}
          onSaved={(id) => {
            setWritten(null);
            if (!written.entry) {
              show(id); // open, to say what it rests on
            }
          }}
        />
      ) : null}
      {opened ? <OpenedSource onClose={() => setOpened(null)} onOpenPaper={onOpenPaper} opened={opened} /> : null}
    </div>
  );
}

const count = (total: number) => `${total} ${total === 1 ? 'entry' : 'entries'}`;

type ChoiceProps = { label: string; value: string; options: [string, string][]; onChange: (value: string) => void };

function Choice({ label, value, options, onChange }: ChoiceProps) {
  return (
    <label className="library-find">
      {label}
      <span className="quiet-select">
        <select onChange={(event) => onChange(event.target.value)} value={value}>
          <option value="">All</option>
          {/* Chosen, and gone since: the list says that nothing matches, and this says why. */}
          {value && !options.some(([option]) => option === value) ? <option value={value}>{value}</option> : null}
          {options.map(([option, text]) => (
            <option key={option} value={option}>
              {text}
            </option>
          ))}
        </select>
        <Icon name="down" />
      </span>
    </label>
  );
}

function OpenedSource({ opened, onClose, onOpenPaper }: { opened: Opened; onClose: () => void; onOpenPaper: (sourceId: string) => void }) {
  const { ask } = useChatLinks();
  const { data: sources } = useSources();
  const { sourceId, title, passage, mark } = opened;
  return (
    <SourcePanel
      canBeEdited={sources?.find(({ id }) => id === sourceId)?.can_be_edited}
      fileMissing={sources?.find(({ id }) => id === sourceId)?.file_missing}
      mark={mark}
      onAsk={(about) => ask(sourceId, about)}
      onClose={onClose}
      onOpenPage={() => onOpenPaper(sourceId)}
      passage={passage}
      sourceId={sourceId}
      title={title}
    />
  );
}
