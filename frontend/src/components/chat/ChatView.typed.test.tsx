import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AskPage } from '../../test/AskPage';
import { FakeLibrary } from '../../test/fakeLibrary';

const at = '2026-12-27T10:00:00.000Z';
const kept = { about: { title: 'Kept', timestamp: at }, messages: [{ id: 'q', role: 'user', content: 'Kept?', timestamp: at }], is_whole: true };

describe('What is typed while conversations are read', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it.each(['the list arrives', 'another window deletes the conversation'])('stays when %s', async (what) => {
    const library = new FakeLibrary();
    await library.fetch('/api/conversations/c', { method: 'PUT', body: JSON.stringify(kept) });
    window.localStorage.setItem(
      'rca-conversations',
      JSON.stringify({ conversations: [], messagesByConversation: {}, activeConversationId: 'c' }),
    );
    let arrive = () => {};
    const arrived = new Promise<void>((resolve) => (arrive = resolve));
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      if (!url.startsWith('/api/conversations')) {
        return new Response('[]');
      }
      await arrived;
      return library.fetch(url, init);
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AskPage />
      </QueryClientProvider>,
    );
    const user = userEvent.setup();
    const box = () => screen.getByRole('textbox', { name: 'Ask a question' });
    if (what === 'the list arrives') {
      await user.type(box(), 'My long question');
      act(arrive);
      expect(await screen.findByRole('button', { name: 'Kept' })).toBeInTheDocument();
    } else {
      act(arrive);
      await screen.findByRole('heading', { name: 'Kept?' });
      await user.type(box(), 'My long question');
      await library.fetch('/api/conversations/c', { method: 'DELETE' });
      act(() => void window.dispatchEvent(new Event('focus')));
      await vi.waitFor(() => expect(screen.queryByRole('button', { name: 'Kept' })).not.toBeInTheDocument());
    }
    expect(box()).toHaveValue('My long question');
  });
});
