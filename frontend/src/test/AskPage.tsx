import { MemoryRouter } from 'react-router-dom';
import { ChatView } from '../components/chat/ChatView';
import { RecentQuestions } from '../components/shell/RecentQuestions';
import { useConversations } from '../hooks/useConversations';
import type { AnswerLength } from '../api/client';

/** The Ask page with its conversations, as App puts them together, without the model picker. */
export function AskPage({ defaultAnswerLength }: { defaultAnswerLength?: AnswerLength }) {
  const chats = useConversations();
  return (
    <MemoryRouter>
      <button onClick={() => chats.startNew()} type="button">
        New question
      </button>
      <button onClick={() => chats.forgetSource('src:pdf/gone')} type="button">
        gone from the library
      </button>
      <RecentQuestions chats={chats} onAskPage onOpen={() => undefined} />
      <ChatView chats={chats} defaultAnswerLength={defaultAnswerLength} />
    </MemoryRouter>
  );
}
