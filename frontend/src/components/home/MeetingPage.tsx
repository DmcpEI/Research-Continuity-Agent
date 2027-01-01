import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { errorText, getHome, getNotebook, getRuns } from '../../api/client';
import { download } from '../../download';
import { useLabels } from '../../hooks/useLabels';
import { useSources } from '../../hooks/useSources';
import { readFromStorage, saveToStorage } from '../../storage';
import { Icon } from '../Icon';
import { Markdown } from '../text/Markdown';
import { daysBefore, EARLIEST, isPeriod, startOf } from './days';
import { meetingParts, type Part, PARTS, toMeeting } from './meeting';

const PERIOD_KEY = 'rca.meeting-since';
const ALL = 100_000; // the most the server gives at once

/** The day the last page for a meeting started at; a week ago at first. */
export function lastPeriod(today: string): string {
  const kept = readFromStorage(PERIOD_KEY);
  return isPeriod(kept, today) ? kept : daysBefore(today, 7);
}

/** One page to take to a meeting: what was kept since a day, to copy or to save. */
export function MeetingPage({ isOpen, since, today }: { isOpen: boolean; since: string; today: string }) {
  const navigate = useNavigate();
  const labels = useLabels();
  const library = useSources();
  const sources = library.data;
  const now = { enabled: isOpen, staleTime: 0 };
  const home = useQuery({ queryKey: ['notebook', 'home', since], queryFn: () => getHome(startOf(since)), ...now });
  const entries = useQuery({ queryKey: ['notebook', 'meeting', 'entry'], queryFn: () => getNotebook({ kind: 'entry' }, ALL), ...now });
  const highlights = useQuery({ queryKey: ['notebook', 'meeting', 'highlight'], queryFn: () => getNotebook({ kind: 'highlight' }, ALL), ...now });
  const runs = useQuery({ queryKey: ['runs'], queryFn: getRuns, ...now });
  const [typed, setTyped] = useState(since);
  const [left, setLeft] = useState<ReadonlySet<Part>>(new Set());
  const [said, setSaid] = useState('');
  useEffect(() => setTyped(since), [since]);

  const asked = [home, entries, highlights, runs, library];
  const failed = asked.find(({ isError }) => isError);
  const kept = useMemo(() => {
    const references = new Map(sources?.map(({ id, reference }) => [id, reference]));
    return home.data && entries.data && highlights.data && runs.data && sources
      ? { home: home.data, items: [...entries.data.items, ...highlights.data.items], runs: runs.data.runs ?? [], labels, referenceOf: (id: string) => references.get(id) }
      : null;
  }, [home.data, entries.data, highlights.data, runs.data, labels, sources]);
  const parts = useMemo(() => (kept ? meetingParts(since, kept) : null), [since, kept]);
  const text = useMemo(() => (kept ? toMeeting(since, today, kept, left) : ''), [since, today, kept, left]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text); // missing on plain http from another machine
      setSaid('Copied.');
    } catch {
      setSaid('Your browser did not allow copying.');
    }
  };

  return (
    <section aria-label="Page for a meeting" className="paper">
      <div className="paper-column home">
        <button className="text-button paper-back" onClick={() => {
            navigate('/home');
            document.getElementById('main')?.focus({ preventScroll: true }); // this button goes
          }} type="button">
          <Icon name="back" />
          Home
        </button>
        <header className="library-header">
          <h1>Page for a meeting</h1>
          <button className="main-button" disabled={!kept} onClick={() => void copy()} type="button">
            Copy
          </button>
          <button
            className="plain-button"
            disabled={!kept}
            onClick={() => {
              download(new Blob([text], { type: 'text/markdown' }), `rca-meeting-${today}.md`);
              setSaid('Saved.');
            }}
            type="button"
          >
            Save as Markdown
          </button>
        </header>
        <div className="home-choices">
          <label>
            Since
            <input
              max={today}
              min={EARLIEST}
              onBlur={() => setTyped(since)} // half a date is none
              onChange={({ target: { value } }) => {
                setTyped(value);
                if (isPeriod(value, today)) {
                  setSaid('');
                  saveToStorage(PERIOD_KEY, value);
                  navigate(`/home?meeting=${value}`, { replace: true });
                }
              }}
              type="date"
              value={typed}
            />
          </label>
          {parts
            ? (Object.keys(PARTS) as Part[])
                .filter((part) => parts[part].length > 0)
                .map((part) => (
                  <label key={part}>
                    <input
                      checked={!left.has(part)}
                      onChange={() => {
                        setSaid('');
                        setLeft(new Set(left.has(part) ? [...left].filter((one) => one !== part) : [...left, part]));
                      }}
                      type="checkbox"
                    />
                    {`${PARTS[part]} (${parts[part].length})`}
                  </label>
                ))
            : null}
        </div>
        {/* Always mounted, so a screen reader hears the change. */}
        <p className="library-status" role="status">
          {said}
        </p>
        {failed ? (
          <p className="library-problem" role="alert">
            {`This page could not be made: ${errorText(failed.error)} `}
            <button className="plain-button" onClick={() => asked.filter(({ isError }) => isError).forEach(({ refetch }) => void refetch())} type="button">
              Try again
            </button>
          </p>
        ) : kept ? (
          <article aria-label="The page" className="answer-prose home-page">
            <Markdown>{text}</Markdown>
          </article>
        ) : (
          <p className="library-empty">Making the page…</p>
        )}
      </div>
    </section>
  );
}
