import { type FormEvent, useId, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { type ApiLinked, type ApiNotebookItem, type ApiOffer, changeTags, errorText, removeSavedAnswer } from '../../api/client';
import { refreshAfter, refreshNotebook, USED_ANSWER } from '../../hooks/useSavedAnswers';
import { useChatLinks } from '../../hooks/useChatLinks';
import { AnswerBubble } from '../chat/AnswerBubble';
import { toRunsQuery } from '../chat/runsQuery';
import { displayTitle } from '../chat/suggestions';
import { isEntry } from '../entries/entries';
import { EntryItem } from '../entries/EntryItem';
import { StandsIn, UsedIn } from '../entries/UsedIn';
import { UseIn } from '../entries/UseIn';
import { Icon } from '../Icon';
import { toDay } from '../paper/paperWork';
import { labelOf, useLabels } from '../../hooks/useLabels';
import { KindDot } from '../viewer/KindDot';
import type { OpenSource } from '../viewer/openPassage';
import { isDay, toSaved } from './markdown';
import { Marked } from './Marked';
import { withoutMarks } from './matches';

type NotebookItemProps = {
  item: ApiNotebookItem;
  /** What is searched for, to be seen in it. */
  words: string;
  knownTags: string[];
  /** The only one shown: open from the start. */
  isAlone: boolean;
  /** Goes to where it was made; a saved answer and an entry open here. */
  onOpen: () => void;
  onOpenLinked: (linked: ApiLinked) => void;
  onEdit: () => void;
  onExport: () => void;
  offer?: ApiOffer;
  onOpenSource: OpenSource;
  onTag: (tag: string) => void;
  /** Why it did not open. */
  problem: string;
};

export function NotebookItem({ item, words, knownTags, isAlone, onOpen, onOpenLinked, onEdit, onExport, offer, onOpenSource, onTag, problem }: NotebookItemProps) {
  const [isWhole, setWhole] = useState(isAlone);
  const labels = useLabels();
  const { kind, highlight_kind, titles, page, at, question, about, note, text } = item;
  const isAnswer = kind === 'answer';
  const from = isAnswer
    ? titles.length > 1
      ? `${titles.length} sources`
      : displayTitle(titles[0] ?? '')
    : displayTitle(titles[0] ?? '');
  const usedIn = item.used_in ?? [];
  const foot = (
    <>
      <p className="notebook-problem" role="status">
        {problem}
      </p>
      <UsedIn entries={usedIn} />
      <StandsIn sections={item.sections ?? []} />
      <div className="notebook-foot">
        <Tags item={item} knownTags={knownTags} onTag={onTag} />
        <UseIn item={item.id} />
      </div>
    </>
  );
  if (isEntry(item)) {
    return (
      <li className="notebook-item">
        <EntryItem entry={item} isWhole={isWhole} offer={offer} onEdit={onEdit} onExport={onExport} onOpenLinked={onOpenLinked} onToggle={() => setWhole(!isWhole)} words={words} />
        {foot}
      </li>
    );
  }
  return (
    <li className="notebook-item">
      <button aria-expanded={isAnswer ? isWhole : undefined} className="notebook-open" onClick={isAnswer ? () => setWhole(!isWhole) : onOpen} type="button">
        <span className="notebook-facts">
          <span className="highlight-kind">
            <KindDot kind={highlight_kind} />
            {highlight_kind ? (labelOf(labels, 'highlight', highlight_kind)?.name ?? 'Highlight') : isAnswer ? 'Saved answer' : 'Note'}
          </span>
          <span className="notebook-from">
            <Marked length={200} text={from} words={words} />
          </span>
          <span>{[page && `p. ${page}`, isDay(at) && toDay(at)].filter(Boolean).join(', ')}</span>
        </span>
        {isAnswer ? (
          <span className="notebook-question">
            <Marked length={400} text={question || 'Answer without its question'} words={words} />
          </span>
        ) : null}
        {about ? (
          <span className="notebook-about">
            <Marked length={300} text={about} words={words} />
          </span>
        ) : null}
        {isAnswer && isWhole ? null : (
          <span className={kind === 'highlight' ? 'notebook-words is-quote' : 'notebook-words'}>
            <Marked length={kind === 'highlight' ? 600 : 300} text={kind === 'highlight' ? text : withoutMarks(text)} words={words} />
          </span>
        )}
        {note?.trim() ? (
          <span className="highlight-note">
            <Marked length={400} text={note.trim()} words={words} />
          </span>
        ) : null}
      </button>
      {isWhole ? <SavedAnswer item={item} onOpenSource={onOpenSource} /> : null}
      {foot}
    </li>
  );
}

const NO_CITATIONS: never[] = [];

/** A saved answer as it was read, with its passages; they say when the library has them no more. */
function SavedAnswer({ item, onOpenSource }: { item: ApiNotebookItem; onOpenSource: OpenSource }) {
  const queryClient = useQueryClient();
  const { chats, openQuestion } = useChatLinks();
  const { question, answer } = toSaved(item);
  const { conversation_id: conversationId = '' } = item;
  const isThere =
    chats.conversations.some(({ id }) => id === conversationId) &&
    chats.messagesByConversation[conversationId]?.some(({ id }) => id === question?.id);
  const remove = useMutation({
    mutationFn: () => removeSavedAnswer(item.id),
    onSuccess: () => refreshNotebook(queryClient),
  });
  if (!answer) {
    return <p className="library-empty">This answer cannot be shown.</p>;
  }
  return (
    <div className="notebook-answer">
      <AnswerBubble
        choice={question}
        citations={answer.citations ?? NO_CITATIONS}
        content={answer.content}
        cutOff={answer.cutOff === true}
        grounded={Boolean(answer.grounded)}
        id={`saved-${item.id}`}
        missingPapers={answer.missingPapers}
        namedPaper={answer.namedPaper}
        runsQuery={toRunsQuery(answer.runsQuery)}
        onCitationClick={onOpenSource}
        outcome={answer.outcome}
        trace={answer.trace ?? null}
      />
      <p className="notebook-made">
        {['Answered', typeof answer.model === 'string' && `by ${answer.model}`, isDay(answer.timestamp) && `on ${toDay(answer.timestamp)}`]
          .filter(Boolean)
          .join(' ')}
        {isThere && question ? (
          <button className="chip-button" onClick={() => openQuestion(conversationId, question.id)} type="button">
            Show in its conversation
          </button>
        ) : null}
        <button
          className="chip-button"
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(`Take this answer out of your notebook?${item.used_in?.length || item.sections?.length ? USED_ANSWER : ''}`)) {
              remove.mutate();
            }
          }}
          type="button"
        >
          Remove
        </button>
        {remove.isError ? <span role="alert">{`Not removed: ${errorText(remove.error)}`}</span> : null}
      </p>
    </div>
  );
}

function Tags({ item: { id, tags }, knownTags, onTag }: { item: ApiNotebookItem; knownTags: string[]; onTag: (tag: string) => void }) {
  const queryClient = useQueryClient();
  const listId = useId();
  const [typed, setTyped] = useState<string | null>(null); // null: nothing is being added
  const field = useRef<HTMLInputElement>(null);
  const adder = useRef<HTMLButtonElement>(null);
  const change = useMutation({
    mutationFn: (tag: { add?: string[]; remove?: string[] }) => changeTags(id, tag),
    // Taking a saved answer out in Ask first asks about its tags.
    onSettled: refreshAfter(queryClient),
  });
  const close = () => {
    flushSync(() => setTyped(null));
    adder.current?.focus();
  };
  const add = (event: FormEvent) => {
    event.preventDefault();
    if (typed?.trim()) {
      change.mutate({ add: [typed] }, { onSuccess: () => setTyped((now) => (now === typed ? '' : now)) });
    } else {
      close();
    }
  };
  return (
    <div className="notebook-tags">
      {tags.map((tag) => (
        <span className="notebook-tag" key={tag}>
          <button onClick={() => onTag(tag)} title={`Show everything tagged “${tag}”`} type="button">
            {tag}
          </button>
          <button
            aria-label={`Take off the tag ${tag}`}
            onClick={() => {
              change.mutate({ remove: [tag] });
              adder.current?.focus(); // this button goes with the tag
            }}
            type="button"
          >
            <Icon name="close" />
          </button>
        </span>
      ))}
      {typed === null ? (
        <button
          className="text-button"
          onClick={() => {
            flushSync(() => setTyped(''));
            field.current?.focus();
          }}
          ref={adder}
          type="button"
        >
          Add tag
        </button>
      ) : (
        <form onSubmit={add}>
          <input
            aria-label="New tag"
            list={listId}
            maxLength={60}
            onBlur={() => (typed.trim() ? undefined : setTyped(null))}
            onChange={(event) => setTyped(event.target.value)}
            onKeyDown={(event) => (event.key === 'Escape' ? close() : undefined)}
            placeholder="Tag, then Enter"
            ref={field}
            value={typed}
          />
          <datalist id={listId}>
            {knownTags
              .filter((tag) => !tags.includes(tag))
              .map((tag) => (
                <option key={tag} value={tag} />
              ))}
          </datalist>
        </form>
      )}
      {change.isError ? (
        <span className="is-problem" role="alert">
          {errorText(change.error)}
        </span>
      ) : null}
    </div>
  );
}
