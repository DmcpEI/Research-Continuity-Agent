import { flushSync } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import type { AboutWords } from '../api/client';
import { useSharedConversations } from './useConversations';

/** Brings a question of the open conversation to the top. */
export const showQuestion = (messageId: string) =>
  document.getElementById(`turn-${messageId}`)?.scrollIntoView({ block: 'start' });

/** The ways from another page to Ask. */
export function useChatLinks() {
  const chats = useSharedConversations();
  const navigate = useNavigate();
  return {
    chats,
    /** A new conversation about one paper, or about words of it. */
    ask: (sourceId: string, about?: AboutWords) => {
      flushSync(() => {
        chats.startNew([sourceId], about);
        navigate('/');
      });
      document.getElementById('question')?.focus();
    },
    openQuestion: (conversationId: string, messageId: string) => {
      flushSync(() => {
        chats.select(conversationId);
        navigate('/');
      });
      showQuestion(messageId);
      document.getElementById('main')?.focus({ preventScroll: true });
    },
  };
}
