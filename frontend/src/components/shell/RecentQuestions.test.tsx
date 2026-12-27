import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { Conversations } from '../../hooks/useConversations';
import { RecentQuestions } from './RecentQuestions';

const rename = vi.fn();
const list = (...conversations: { id: string; title: string; name?: string }[]) => {
  const all = conversations.map((item) => ({ ...item, timestamp: '2026-12-27T10:00:00Z', messageCount: 2 }));
  const chats = { conversations: all, active: all[0] ?? {}, messagesByConversation: {}, reading: 'done', lastDeleted: null, pendingConversationId: null, rename };
  return <RecentQuestions chats={chats as unknown as Conversations} onAskPage onOpen={() => undefined} />;
};
const A = { id: 'a', title: 'Question A' };
const B = { id: 'b', title: 'Question B' };

describe('Renaming while another window changes the same (step 72a-2)', () => {
  beforeEach(() => rename.mockClear());

  it('does not take away the name another window gave when the field is left as it was', async () => {
    const { rerender } = render(list(A, B));
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Rename “Question A”' }));
    rerender(list({ ...A, name: 'Chapter 3' }, B));
    await user.click(document.body);
    expect(rename).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Chapter 3' })).toBeInTheDocument();
  });

  it('does not open the field again when a conversation deleted elsewhere comes back', async () => {
    const { rerender } = render(list(A, B));
    await userEvent.setup().click(screen.getByRole('button', { name: 'Rename “Question A”' }));
    rerender(list(B));
    rerender(list(A, B));
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Question A' })).toBeInTheDocument();
  });
});
