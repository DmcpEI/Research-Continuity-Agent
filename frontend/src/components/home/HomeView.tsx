import { type ReactNode, useEffect, useId, useMemo, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { type ApiHome, type EntryKind, errorText, getHome } from '../../api/client';
import { useChatLinks } from '../../hooks/useChatLinks';
import { useLabels } from '../../hooks/useLabels';
import { useOffers } from '../../hooks/useOffers';
import { useSources } from '../../hooks/useSources';
import { displayTitle } from '../chat/suggestions';
import { ENTRY_KINDS, statusName, useShowInNotebook, useShowOutline } from '../entries/entries';
import { toDay } from '../paper/paperWork';
import { lastRead } from '../viewer/readingPlace';
import { askedSince, dayName, dayOf, daysBefore, daysOf, isPeriod, type Place, placeOfLinked, placesToGoOn, startOf, withCount } from './days';
import { lastPeriod, MeetingPage } from './MeetingPage';

type HomeViewProps = {
  isOpen: boolean;
  /** The day that the page for a meeting starts at; null: that page is not open. */
  meeting: string | null;
  onOpenSource: (sourceId: string) => void;
};

/** How many days back: a week, and then more when asked. */
const PERIODS = [7, 30, 365, 36_500];
const PERIOD_NAMES = ['the last 7 days', 'the last 30 days', 'the last year', 'all this time'];

/** The day it is, also when the window was left open overnight. */
function useToday(): string {
  const [today, setToday] = useState(() => dayOf(new Date()));
  useEffect(() => {
    const look = () => setToday(dayOf(new Date()));
    const timer = setInterval(look, 60_000);
    window.addEventListener('focus', look);
    return () => {
      clearInterval(timer);
      window.removeEventListener('focus', look);
    };
  }, []);
  return today;
}

/** Where to go on, what is open, and what happened when. */
export function HomeView({ isOpen, meeting, onOpenSource }: HomeViewProps) {
  const today = useToday();
  return (
    <div className="library-layout">
      {meeting !== null ? (
        <MeetingPage isOpen={isOpen} since={isPeriod(meeting, today) ? meeting : lastPeriod(today)} today={today} />
      ) : (
        <Overview isOpen={isOpen} onOpenSource={onOpenSource} today={today} />
      )}
    </div>
  );
}

function Overview({ isOpen, onOpenSource, today }: { isOpen: boolean; onOpenSource: (id: string) => void; today: string }) {
  const navigate = useNavigate();
  const [period, setPeriod] = useState(0);
  const first = daysBefore(today, PERIODS[period] - 1);
  const { data, isError, error, refetch } = useQuery({
    queryKey: ['notebook', 'home', first],
    queryFn: () => getHome(startOf(first)),
    enabled: isOpen,
    staleTime: 0, // what it tells of is changed on other pages
    placeholderData: keepPreviousData,
  });
  const { data: sources = [], isLoading } = useSources();
  const { chats, openQuestion } = useChatLinks();
  const showInNotebook = useShowInNotebook();
  const showOutline = useShowOutline();
  const { conversations, messagesByConversation } = chats;

  // Hidden, it has nothing to work out with every answer on Ask.
  const papers = useMemo(() => (isOpen ? sources.filter(({ kind }) => kind === 'paper') : []), [isOpen, sources]);
  const recent = useMemo(() => {
    const reading = papers.flatMap(({ id, title }) => {
      const last = lastRead(id);
      return last ? [{ id: `source:${id}`, name: displayTitle(title), ...last }] : [];
    });
    return isOpen ? placesToGoOn(data?.recent ?? [], conversations, reading) : [];
  }, [isOpen, data, conversations, papers]);
  const days = useMemo(
    () => (isOpen ? daysOf(data?.events ?? [], askedSince(conversations, messagesByConversation, startOf(first))) : []),
    [isOpen, data, conversations, messagesByConversation, first],
  );

  const open = ({ id, message }: Place) => {
    const [, kind, own] = /^(\w+):(.*)$/s.exec(id) ?? [];
    if (kind === 'source') {
      onOpenSource(own);
    } else if (kind === 'outline') {
      showOutline(own);
    } else if (kind === 'conversation') {
      const asked = (messagesByConversation[own] ?? []).filter(({ role }) => role === 'user');
      openQuestion(own, message ?? asked[asked.length - 1]?.id ?? '');
    } else {
      showInNotebook(id);
    }
  };

  const isEmpty = data && !isLoading && sources.length === 0 && recent.length === 0 && days.length === 0 && data.open.length === 0;
  return (
    <section aria-label="Home" className="paper">
      <div className="paper-column home">
        <header className="library-header">
          <h1>Home</h1>
          <button className="plain-button" onClick={() => {
              navigate(`/home?meeting=${lastPeriod(today)}`);
              document.getElementById('main')?.focus({ preventScroll: true }); // this button goes
            }} type="button">
            Page for a meeting
          </button>
        </header>
        {isError ? (
          <p className="library-problem" role="alert">
            {`Your work could not be loaded: ${errorText(error)} `}
            <button className="plain-button" onClick={() => void refetch()} type="button">
              Try again
            </button>
          </p>
        ) : null}
        {!data && !isError ? <p className="library-empty">Loading your work…</p> : null}
        {isEmpty ? (
          <div className="library-empty">
            <p>Nothing here yet. Add papers or ask a question, and this page shows where to go on, what is open and what you did on which day.</p>
            <button className="main-button" onClick={() => navigate('/library')} type="button">
              Go to the Library
            </button>
          </div>
        ) : null}

        {recent.length > 0 ? (
          <Part name="Go on">
            <ul className="paper-questions">
              {recent.map((place) => (
                <Row key={place.id} name={place.name} note={`${place.where} · ${dayName(dayOf(place.at), today)}`} onOpen={() => open(place)} />
              ))}
            </ul>
          </Part>
        ) : null}
        {data && !isEmpty ? <OpenThings found={data.open} onOpen={open} papers={papers} /> : null}
        {data && !isEmpty ? (
          <Part name="What happened">
            {days.length === 0 ? <p className="paper-empty">{`Nothing in ${PERIOD_NAMES[period]}.`}</p> : null}
            {days.map(({ day, lines }) => (
              <section aria-label={dayName(day, today)} className="home-day" key={day}>
                <h3>{dayName(day, today)}</h3>
                <dl>
                  {lines.map(({ what, places }) => (
                    <div key={what}>
                      <dt>{what}</dt>
                      <dd>
                        <Few count={places.length}>
                          {(shown) =>
                            places.slice(0, shown).map((place) => (
                              <button className="home-place" key={place.id} onClick={() => open(place)} type="button">
                                {withCount(place.name, place.count)}
                              </button>
                            ))
                          }
                        </Few>
                      </dd>
                    </div>
                  ))}
                </dl>
              </section>
            ))}
            {period < PERIODS.length - 1 ? (
              <button className="plain-button" onClick={() => setPeriod(period + 1)} type="button">
                {`Show ${PERIOD_NAMES[period + 1]}`}
              </button>
            ) : null}
          </Part>
        ) : null}
      </div>
    </section>
  );
}

function Part({ name, children }: { name: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id}>
      <h2 id={id}>{name}</h2>
      {children}
    </section>
  );
}

const Row = ({ name, note, onOpen }: { name: string; note: string; onOpen: () => void }) => (
  <li>
    <button onClick={onOpen} type="button">
      <span>{name}</span>
      <small>{note}</small>
    </button>
  </li>
);

const FEW = 4;

/** The first few of a list, and the others when asked for. */
function Few({ count, children }: { count: number; children: (shown: number) => ReactNode }) {
  const [isWhole, setWhole] = useState(false);
  const isShort = count <= FEW + 1; // one more is no reason for a button
  return (
    <>
      {children(isWhole || isShort ? count : FEW)}
      {isShort ? null : (
        <button aria-expanded={isWhole} className="text-button" onClick={() => setWhole(!isWhole)} type="button">
          {isWhole ? 'Show fewer' : `Show all ${count}`}
        </button>
      )}
    </>
  );
}

type OpenThingsProps = { found: ApiHome['open']; papers: { id: string; title: string; reading_status?: string }[]; onOpen: (place: Place) => void };

/** Questions, ideas and decisions that are open, and the papers that are to be read or are being read. */
function OpenThings({ found, papers, onOpen }: OpenThingsProps) {
  const labels = useLabels();
  const offered = new Set(useOffers().map(({ id }) => id));
  const groups = (Object.keys(ENTRY_KINDS) as EntryKind[]).map((kind) => ({
    name: `${ENTRY_KINDS[kind]}s`,
    rows: found
      .filter(({ item }) => item.kind === kind)
      .sort((a, b) => Number(offered.has(b.item.id)) - Number(offered.has(a.item.id)))
      .map(({ item, at }) => ({
        ...placeOfLinked(item),
        note: [
          offered.has(item.id) ? 'May be answered now' : statusName(labels, { kind, status: 'open', label: item.label }),
          at && `since ${toDay(at)}`,
        ]
          .filter(Boolean)
          .join(' · '),
      })),
  }));
  // Of the statuses only "Read" is known to be the end of it; the user's own may mean anything.
  const reading = labels.reading
    .filter(({ id }) => id !== 'read')
    .map(({ id, name }) => ({
      name: `Papers: ${name}`,
      rows: papers.filter(({ reading_status: status }) => status === id).map((paper) => ({ id: `source:${paper.id}`, name: displayTitle(paper.title), note: '' })),
    }));
  const shown = [...groups, ...reading].filter(({ rows }) => rows.length > 0);
  return (
    <Part name="Open">
      {shown.length === 0 ? <p className="paper-empty">No open questions, ideas or decisions, and no papers to read.</p> : null}
      {shown.map(({ name, rows }) => (
        <section aria-label={name} className="home-open" key={name}>
          <h3>
            {name} <span>{rows.length}</span>
          </h3>
          <Few count={rows.length}>
            {(count) => (
              <ul className="paper-questions">
                {rows.slice(0, count).map(({ note, ...place }) => (
                  <Row key={place.id} name={place.name} note={note} onOpen={() => onOpen(place)} />
                ))}
              </ul>
            )}
          </Few>
        </section>
      ))}
    </Part>
  );
}
