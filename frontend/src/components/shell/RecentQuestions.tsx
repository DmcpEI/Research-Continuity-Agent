import { type FormEvent, type KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { Icon } from '../Icon';
import { Marked } from '../notebook/NotebookItem';
import { toSearched, toWords } from '../notebook/matches';
import { type Conversation, type Conversations, nameOf } from '../../hooks/useConversations';
import { showQuestion } from '../../hooks/useChatLinks';
import { findConversations, type Found, toSaid } from './findConversations';

type RecentQuestionsProps = {
  chats: Conversations;
  // The open conversation is marked only while its page is on screen.
  onAskPage: boolean;
  onOpen: () => void;
};

const AT_ONCE = 50; // results drawn: marking their words takes longer than finding them

const askedAt = (conversation: Conversation) =>
  new Date(conversation.timestamp).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

/** The conversations, newest first, each under its name or first question; or those found. */
export function RecentQuestions({ chats, onAskPage, onOpen }: RecentQuestionsProps) {
  const [search, setSearch] = useState('');
  const [count, setCount] = useState(AT_ONCE);
  const [renamedId, setRenamedId] = useState<string | null>(null);
  // Its row gets the focus when it is drawn: what had it is gone.
  const focusId = useRef<string | null>(null);
  const field = useRef<HTMLInputElement>(null);

  const isFinding = search.trim() !== '';
  const { conversations, messagesByConversation } = chats;
  const asked = useMemo(
    () =>
      conversations
        .filter((conversation) => conversation.messageCount > 0)
        .sort((left, right) => new Date(right.timestamp).getTime() - new Date(left.timestamp).getTime()),
    [conversations],
  );
  const said = useMemo(() => (isFinding ? toSaid(messagesByConversation) : {}), [isFinding, messagesByConversation]);
  const found: Found[] = useMemo(
    () => (isFinding ? findConversations(search, asked, said) : asked.map((conversation) => ({ conversation }))),
    [isFinding, search, asked, said],
  );
  const shown = isFinding ? found.slice(0, count) : found;
  useEffect(() => {
    if (focusId.current) {
      focusId.current = null; // under its new name it is not among those found
      field.current?.focus();
    }
    if (renamedId && !shown.some(({ conversation }) => conversation.id === renamedId)) {
      setRenamedId(null); // deleted in another window: it may come back, its field may not
    }
  });

  const find = (words: string) => {
    setSearch(words);
    setCount(AT_ONCE);
  };

  const undo = () => {
    focusId.current = chats.lastDeleted?.id ?? null;
    chats.undoRemove();
  };

  const open = ({ conversation, said: place }: Found) => {
    flushSync(() => {
      chats.select(conversation.id);
      onOpen();
    });
    if (place) {
      showQuestion(place.questionId);
    }
  };

  return (
    <section aria-labelledby="recent-questions" className="recent">
      <h2 id="recent-questions">Recent questions</h2>
      {chats.reading === 'failed' ? (
        <p className="recent-empty" role="status">
          Your earlier questions cannot be read. Trying again…
        </p>
      ) : asked.length === 0 && chats.reading === 'done' ? (
        <p className="recent-empty">Questions you ask appear here.</p>
      ) : null}
      {asked.length > 0 || isFinding ? (
        <label className="recent-find">
          <Icon name="find" />
          <input
            aria-label="Find in your questions and answers"
            maxLength={1000}
            onChange={(event) => find(event.target.value)}
            onFocus={() => toSaid(messagesByConversation)} // kept there, so the first letter does not wait for it
            onKeyDown={(event) => {
              if (event.key === 'Escape' && !event.nativeEvent.isComposing) {
                find('');
              }
            }}
            placeholder="Find"
            ref={field}
            type="search"
            value={search}
          />
        </label>
      ) : null}
      {/* Always mounted, so a screen reader hears the change. */}
      <p className="recent-empty" hidden={!isFinding} role="status">
        {!isFinding
          ? ''
          : found.length === 0
            ? 'Nothing found. Try fewer words, or the start of a word.'
            : `${found.length} found`}
      </p>
      <ul>
        {shown.map((item) => {
          const { conversation } = item;
          const { id } = conversation;
          const name = nameOf(conversation);
          if (id === renamedId) {
            return (
              <li key={id}>
                <NameField
                  name={name}
                  onDone={(typed, isKeyed) => {
                    if (typed !== null) {
                      chats.rename(id, typed);
                    }
                    if (isKeyed) {
                      focusId.current = id;
                    }
                    setRenamedId(null);
                  }}
                />
                {/* Without it the rows below would move away under the click that leaves the field. */}
                <Excerpt item={item} search={search} />
              </li>
            );
          }
          return (
            <li key={id}>
              <button
                aria-current={onAskPage && id === chats.active.id ? 'true' : undefined}
                className="recent-open"
                ref={(button) => {
                  if (button && focusId.current === id) {
                    focusId.current = null;
                    button.focus();
                  }
                }}
                onClick={() => open(item)}
                title={`${name}\n${askedAt(conversation)}`}
                type="button"
              >
                <span>{isFinding ? <Marked length={300} text={name} words={search} /> : name}</span>
                <Excerpt item={item} search={search} />
              </button>
              <span className="recent-tools">
                <button aria-label={`Rename “${name}”`} onClick={() => setRenamedId(id)} title="Rename" type="button">
                  <Icon name="rename" />
                </button>
                <button
                  aria-label={`Delete “${name}”`}
                  // The answer on its way would have nowhere to go.
                  disabled={id === chats.pendingConversationId}
                  // The second click of a double-click lands on the row that moved up.
                  onClick={(event) => {
                    if (event.detail <= 1) {
                      chats.remove(id);
                    }
                  }}
                  title="Delete"
                  type="button"
                >
                  <Icon name="close" />
                </button>
              </span>
            </li>
          );
        })}
        {shown.length < found.length ? (
          <li>
            <button
              className="recent-open"
              onClick={() => {
                focusId.current = found[shown.length].conversation.id;
                setCount(count + AT_ONCE);
              }}
              type="button"
            >
              Show more
            </button>
          </li>
        ) : null}
      </ul>
      {/* Always mounted, so a screen reader hears the change. */}
      <div className="recent-undo" role="status">
        {chats.lastDeleted ? (
          <>
            <span>Deleted “{nameOf(chats.lastDeleted)}”.</span>
            {/* The row that had the focus is gone. */}
            <button autoFocus key={chats.lastDeleted.id} onClick={undo} type="button">
              Undo
            </button>
          </>
        ) : null}
      </div>
    </section>
  );
}

/** Where the words were said, when the name does not have them all. */
function Excerpt({ item: { conversation, said }, search }: { item: Found; search: string }) {
  return said && !hasAll(nameOf(conversation), search) ? (
    <small>
      <Marked before={16} length={90} text={said.text} words={search} />
    </small>
  ) : null;
}

const hasAll = (text: string, search: string): boolean => {
  const searched = toSearched(text);
  return toWords(search).every((word) => searched.includes(word));
};

/** The name of a conversation while it is changed. `onDone` gets nothing when it stays as it was. */
function NameField({ name, onDone }: { name: string; onDone: (typed: string | null, isKeyed: boolean) => void }) {
  const field = useRef<HTMLInputElement>(null);
  const opened = useRef(name); // another window may give it a new one meanwhile
  // Taking the field away is leaving it too.
  const isDone = useRef(false);
  const finish = (typed: string | null, isKeyed: boolean) => {
    if (!isDone.current) {
      isDone.current = true;
      onDone(typed === opened.current ? null : typed, isKeyed);
    }
  };
  return (
    <form
      className="recent-name"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        finish(field.current?.value ?? null, true);
      }}
    >
      <input
        aria-label={`New name for “${name}”`}
        autoFocus
        defaultValue={name}
        maxLength={200}
        onBlur={(event) => finish(event.target.value, false)}
        onFocus={(event) => event.target.select()}
        onKeyDown={(event: KeyboardEvent) => {
          if (event.key === 'Escape' && !event.nativeEvent.isComposing) {
            finish(null, true);
          }
        }}
        ref={field}
      />
    </form>
  );
}
