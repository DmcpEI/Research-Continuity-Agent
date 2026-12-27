import { flushSync } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import type { AboutWords } from '../api/client';
import { useSharedConversations } from './useConversations';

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
      document.getElementById(`turn-${messageId}`)?.scrollIntoView({ block: 'start' });
      document.getElementById('main')?.focus({ preventScroll: true });
    },
  };
}
