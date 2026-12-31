import { type FormEvent, useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, type ApiReference, type ApiSourceSummary, errorText, getReference, keepReference, lookUpReference } from '../../api/client';
import { Icon } from '../Icon';
import { sourceTitle } from '../library/SourceRow';
import { fullText, numberKey, referencesIn, showReference, toBibtex } from './reference';

const TYPES: Record<ApiReference['type'], string> = {
  article: 'Journal article',
  inproceedings: 'Conference paper',
  book: 'Book',
  incollection: 'Chapter of a book',
  thesis: 'Thesis',
  report: 'Report',
  misc: 'Preprint or other',
};
const NOTHING: ApiReference = { type: 'misc', title: '', authors: [], year: '', venue: '', volume: '', number: '', pages: '', publisher: '', doi: '', arxiv: '', url: '', key: '' };

type TextField = Exclude<keyof ApiReference, 'type' | 'authors'>;
const FIELDS: { name: TextField; label: string; longest: number; pattern?: string; hint?: string }[] = [
  { name: 'year', label: 'Year', longest: 20, pattern: '[12][0-9]{3}', hint: 'Four digits, such as 2024' },
  { name: 'venue', label: 'Journal or conference', longest: 500 },
  { name: 'volume', label: 'Volume', longest: 50 },
  { name: 'number', label: 'Number', longest: 50 },
  { name: 'pages', label: 'Pages', longest: 50 },
  { name: 'publisher', label: 'Publisher', longest: 300 },
  { name: 'doi', label: 'DOI', longest: 400, pattern: '(.*[\\s:\\/])?10\\.[0-9]{4,9}/\\S+\\s*', hint: 'Such as 10.1109/LRA.2023.1234567' },
  { name: 'arxiv', label: 'arXiv ID', longest: 100, pattern: '(.*[\\s:\\/])?([0-9]{4}\\.[0-9]{4,5}|[A-Za-z.\\-]+/[0-9]{7})(v[0-9]+)?(\\.pdf)?\\s*', hint: 'Such as 2210.17217' },
  { name: 'url', label: 'Web address', longest: 2000, pattern: 'https?://\\S+', hint: 'Such as https://example.org' },
  { name: 'key', label: 'Citation key', longest: 100, pattern: '[A-Za-z0-9_:.+/\\-]+', hint: 'Letters, digits and _ : . + / -' },
];

/** What was pasted with its address or version, as it is kept. */
const cleaned = (name: 'doi' | 'arxiv', text: string) =>
  name === 'doi'
    ? text.trim().replace(/^(?:(?:https?:\/\/)?(?:dx\.|www\.)?doi\.org\/|doi:\s*)/i, '')
    : text
        .trim()
        .replace(/^(?:(?:https?:\/\/)?(?:www\.|export\.)?arxiv\.org\/(?:abs|pdf)\/|arxiv:\s*)/i, '')
        .replace(/(?:v\d+)?(?:\.pdf)?$/i, '');

/** Something that was looked up, to be put in the form. */
type Found = { fields: ApiReference; fits: boolean };

/** The authors, year and the like of a paper, to cite it by. */
export function ReferenceSection({ paper }: { paper: ApiSourceSummary }) {
  const { id, reference = null } = paper;
  const title = sourceTitle(paper);
  const queryClient = useQueryClient();
  // The form is open when there is a start for it.
  const [start, setStart] = useState<ApiReference | null>(null);
  const [found, setFound] = useState<Found | null>(null);
  const [result, setResult] = useState('');
  const section = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const { data } = useQuery({ queryKey: numberKey(id), queryFn: () => getReference(id) });
  const [typed, setTyped] = useState<string>();
  const number = typed ?? data?.identifier ?? '';

  // Of the form that is open now; closed or opened since, an answer is for nobody.
  const turn = useRef(0);
  const open = (fields: ApiReference | null) => {
    turn.current += 1;
    setStart(fields);
    setFound(null);
  };
  /** The button that was pressed goes; but who is somewhere else by now stays there. */
  const toHeading = () => {
    if (section.current?.contains(document.activeElement) || document.activeElement === document.body) {
      heading.current?.focus();
    }
  };
  const lookUp = useMutation({
    // Nothing is kept by itself while the user is writing.
    mutationFn: ({ isWriting }: { isWriting: boolean; of: number }) => lookUpReference(id, number.trim(), !isWriting),
    onSuccess: ({ found: fields, fits, is_kept: isKept }, { of }) => {
      if (isKept) {
        showReference(queryClient, id, fields);
        setResult('Found and kept.');
      }
      if (of !== turn.current) {
        return;
      }
      if (isKept) {
        toHeading();
        return;
      }
      setFound({ fields, fits });
      setStart((fieldsNow) => fieldsNow ?? { ...NOTHING, title });
    },
  });
  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text); // missing on plain http from another machine
      setResult(`${what} copied.`);
    } catch {
      setResult('Your browser did not allow copying.');
    }
  };
  const handleLookUp = (event: FormEvent) => {
    event.preventDefault();
    if (number.trim() && !lookUp.isPending) {
      setResult('');
      lookUp.mutate({ isWriting: start !== null, of: turn.current });
    }
  };
  const close = () => {
    open(null);
    lookUp.reset();
    toHeading();
  };

  const of = turn.current;
  const asking = (
    <form className="reference-ask" onSubmit={handleLookUp}>
      <label className="visually-hidden" htmlFor="reference-number">
        arXiv ID or DOI
      </label>
      <div className="reference-row">
        <input
          aria-describedby="reference-help"
          id="reference-number"
          maxLength={500}
          onChange={(event) => setTyped(event.target.value)}
          placeholder="arXiv ID or DOI"
          type="text"
          value={number}
        />
        <button className="plain-button" disabled={!number.trim()} type="submit">
          {lookUp.isPending ? 'Looking it up…' : 'Look it up'}
        </button>
        {start ? null : (
          <button className="plain-button" onClick={() => open({ ...NOTHING, title })} type="button">
            Write it myself
          </button>
        )}
      </div>
      <p id="reference-help">Only this number is sent, to arXiv or doi.org.</p>
      {lookUp.isError ? (
        <p className="library-problem" role="alert">
          {errorText(lookUp.error)}
        </p>
      ) : null}
    </form>
  );

  return (
    <section aria-labelledby="paper-reference" className="reference-form" ref={section}>
      <h2 id="paper-reference" ref={heading} tabIndex={-1}>
        Reference
      </h2>
      {start ? (
        <>
          {asking}
          <ReferenceForm
            found={found}
            kept={reference}
            onClose={close}
            onKept={(kept, isAll) => {
              showReference(queryClient, id, kept);
              if (of === turn.current && isAll) {
                close();
                setResult(kept ? 'Saved.' : reference ? 'Removed.' : 'Nothing was written, so nothing is kept.');
              }
            }}
            sourceId={id}
            start={start}
            title={title}
          />
        </>
      ) : reference ? (
        <>
          <p className="reference-text">{fullText(reference, title)}</p>
          <div className="reference-row">
            <button className="plain-button" onClick={() => void copy(fullText(reference, title), 'Reference')} type="button">
              Copy reference
            </button>
            <button className="plain-button" onClick={() => void copy(toBibtex(reference, title), 'BibTeX')} type="button">
              Copy BibTeX
            </button>
            <button className="plain-button" onClick={() => open(reference)} type="button">
              Change
            </button>
          </div>
        </>
      ) : (
        <>
          <p>No authors, year or DOI are kept for this paper yet. With them, your quotes and answers are copied with a real citation.</p>
          {asking}
        </>
      )}
      <p role="status">{result}</p>
    </section>
  );
}

type ReferenceFormProps = {
  /** What stands in it when it opens. */
  start: ApiReference;
  /** What is kept for the paper now. */
  kept: ApiReference | null;
  found: Found | null;
  title: string;
  sourceId: string;
  /** `isAll`: nothing was written since it was sent. */
  onKept: (kept: ApiReference | null, isAll: boolean) => void;
  onClose: () => void;
};

const same = (one: ApiReference, other: ApiReference) =>
  (Object.keys(NOTHING) as (keyof ApiReference)[]).every((name) => String(one[name]) === String(other[name]));
const toLines = (authors: string[]) => authors.join('\n');
const toAuthors = (lines: string) => lines.split('\n').map((name) => name.trim()).filter(Boolean);

function ReferenceForm({ start, kept, found, title, sourceId, onKept, onClose }: ReferenceFormProps) {
  const queryClient = useQueryClient();
  const [fields, setFields] = useState(start);
  const [authors, setAuthors] = useState(toLines(start.authors));
  const edits = useRef(0); // since it was filled
  // What the user last saw kept: anything else is not replaced without being shown first.
  const [before, setBefore] = useState(kept);
  const [offer, setOffer] = useState<Found | null>(null);
  const first = useRef<HTMLInputElement>(null);
  const said = useRef<HTMLParagraphElement>(null);
  const form = useRef<HTMLFormElement>(null);

  const fill = ({ fields: next }: Found) => {
    setFields((now) => ({ ...next, key: now.key })); // a thesis can cite by it already
    setAuthors(toLines(next.authors));
    edits.current = 0;
  };
  // At a button of this section, or at one that is gone: not in a field, and not somewhere else.
  const isWaiting = () => document.activeElement === document.body || Boolean(form.current?.parentElement?.contains(document.activeElement) && !form.current.contains(document.activeElement));
  useEffect(() => {
    if (!found) {
      first.current?.focus();
      return;
    }
    setOffer(found);
    if (edits.current === 0) {
      fill(found);
    }
  }, [found]);
  useEffect(() => {
    // To the words that say what was found, unless the user is at something else by now.
    if (offer && isWaiting()) {
      said.current?.focus();
    }
  }, [offer]);

  const save = useMutation({
    mutationFn: ({ next }: { next: ApiReference; at: number }) => keepReference(sourceId, next, before),
    onSuccess: (kept, { at }) => {
      setBefore(kept);
      onKept(kept, at === edits.current);
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.status === 409) {
        await queryClient.refetchQueries({ queryKey: ['sources'] });
        setBefore(referencesIn(queryClient)(sourceId) ?? null);
      }
    },
  });
  const isOther = save.error instanceof ApiError && save.error.status === 409;
  const change = (change: Partial<ApiReference>) => {
    edits.current += 1;
    setFields((others) => ({ ...others, ...change }));
  };
  const handleSave = (event: FormEvent) => {
    event.preventDefault();
    if (!save.isPending) {
      // Only now: at each letter, the "v1" of "v10" would go before its 0 is there.
      const next = { ...fields, authors: toAuthors(authors), doi: cleaned('doi', fields.doi), arxiv: cleaned('arxiv', fields.arxiv) };
      const isBare = same(next, { ...NOTHING, type: next.type, title }); // the title was there already
      save.mutate({ next: isBare ? NOTHING : next, at: edits.current });
    }
  };
  const isFilled = offer !== null && same({ ...offer.fields, key: fields.key }, { ...fields, authors: toAuthors(authors) });
  const message = offer
    ? [
        offer.fits ? '' : `That number is of “${offer.fields.title || 'a work without a title'}”. This paper is “${title}” here. Save it only when they are the same work.`,
        isFilled ? (offer.fits ? 'This is what was found. Check it, then save it.' : '') : `Found: ${fullText(offer.fields, title)}`,
      ].join(' ')
    : '';
  const handleRemove = () => {
    if (!save.isPending && window.confirm(`Remove the authors, year and the other details of this paper?\n\nIts citation key, “${before?.key}”, goes too.`)) {
      save.mutate({ next: NOTHING, at: edits.current });
    }
  };
  return (
    <form className="reference-form" onSubmit={handleSave} ref={form}>
      <p ref={said} role="status" tabIndex={-1}>
        {message}
      </p>
      {offer && !isFilled ? (
        <div className="reference-row">
          <button
            className="plain-button"
            onClick={() => {
              fill(offer);
              said.current?.focus(); // this button goes
            }}
            type="button"
          >
            Use it instead of what I wrote
          </button>
        </div>
      ) : null}
      <label>
        Title
        <input maxLength={1000} onChange={(event) => change({ title: event.target.value })} ref={first} type="text" value={fields.title} />
      </label>
      <label>
        Authors, one in each line, the family name first: Family, Given
        <textarea
          onChange={(event) => {
            edits.current += 1;
            setAuthors(event.target.value);
          }}
          rows={3}
          value={authors}
        />
      </label>
      <fieldset>
        <label>
          Kind
          <span className="quiet-select">
            <select onChange={(event) => change({ type: event.target.value as ApiReference['type'] })} value={fields.type}>
              {Object.entries(TYPES).map(([type, name]) => (
                <option key={type} value={type}>
                  {name}
                </option>
              ))}
            </select>
            <Icon name="down" />
          </span>
        </label>
        {FIELDS.map(({ name, label, longest, pattern, hint }) => (
          <label key={name}>
            {label}
            <input
              maxLength={longest}
              onChange={(event) => change({ [name]: event.target.value })}
              pattern={pattern}
              title={hint}
              type="text"
              value={fields[name]}
            />
          </label>
        ))}
      </fieldset>
      <p>Leave empty what you do not know: it is left out where the paper is cited.{before ? '' : ' Without a citation key, RCA gives one.'}</p>
      {save.isError ? (
        <p className="is-problem" role="alert">
          {isOther && before
            ? `Not saved. Meanwhile this was kept for the paper: ${fullText(before, title)} ${save.variables.next === NOTHING ? 'Remove it again if it is to go.' : 'Save again to put yours in its place.'}`
            : `Not saved: ${errorText(save.error)}`}
        </p>
      ) : null}
      {save.isSuccess ? <p role="status">Saved, but not what you wrote since.</p> : null}
      <div className="reference-row">
        <button className="main-button" type="submit">
          {save.isPending ? 'Saving…' : 'Save'}
        </button>
        <button className="plain-button" onClick={onClose} type="button">
          Cancel
        </button>
        {before ? (
          <button className="plain-button" onClick={handleRemove} type="button">
            Remove these details
          </button>
        ) : null}
      </div>
    </form>
  );
}
