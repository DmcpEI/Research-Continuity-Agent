import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import type { ApiSavedAnswer } from '../api/client';
import type { Message } from './useChat';
import { useSavedAnswers } from './useSavedAnswers';

const message = (id: string, role: Message['role']): Message => ({ id, role, content: `Words of ${id}`, timestamp: new Date(0) }) as Message;
const MESSAGES = [message('q1', 'user'), message('a1', 'assistant'), message('q2', 'user'), message('a2', 'assistant')];
const saved = (extra: Partial<ApiSavedAnswer> = {}): ApiSavedAnswer => ({ id: 'answer:x', conversation_id: 'c1', message_id: 'a2', has_tags: false, ...extra });

async function open(answers: ApiSavedAnswer[], messages = MESSAGES) {
  const server = { answers };
  const sent: { method: string; url: string; body: Record<string, { id: string }> | null }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method) {
        sent.push({ method: init.method, url, body: init.body ? JSON.parse(String(init.body)) : null });
      }
      return new Response(JSON.stringify(init?.method ? { id: 'answer:x' } : { answers: server.answers }));
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const hook = renderHook(() => useSavedAnswers('c1', messages), { wrapper });
  await waitFor(() => expect(client.getQueryData(['saved-answers'])).toBeDefined());
  return { server, sent, toggle: (id: string) => act(() => hook.result.current.toggleSaved(id)), ids: () => [...hook.result.current.savedIds] };
}

describe('Saving answers in the notebook (step 72a)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('keeps an answer with its own question', async () => {
    const { ids, sent, toggle } = await open([saved({ conversation_id: 'another', message_id: 'a1' })]);
    expect(ids()).toEqual([]); // the same message in another conversation is another answer
    await toggle('a2');
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ method: 'POST', body: { conversation_id: 'c1', question: { id: 'q2' }, answer: { id: 'a2' } } });
  });

  it('keeps an answer whose question was deleted without another one', async () => {
    const { sent, toggle } = await open([], [message('a1', 'assistant'), message('a2', 'assistant')]);
    await toggle('a2');
    expect(sent[0].body?.question).toBeNull();
  });

  it('takes one without tags out at once, and asks when it has tags', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { ids, server, sent, toggle } = await open([saved()]);
    expect(ids()).toEqual(['a2']);
    server.answers = [saved({ has_tags: true })]; // given in another window just now
    await toggle('a2');
    expect(confirm).toHaveBeenCalledWith('Take this answer and its tags out of your notebook?');
    expect(sent).toEqual([]);
    server.answers = [saved()];
    await toggle('a2');
    expect(sent.map(({ method, url }) => `${method} ${url}`)).toEqual(['DELETE /api/notebook/answers/answer:x']);
    expect(confirm).toHaveBeenCalledTimes(1);
  });

  it('says what becomes of an entry that rests on it', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
    const { sent, toggle } = await open([saved({ is_used: true })]);
    await toggle('a2');
    expect(confirm).toHaveBeenCalledWith('Take this answer out of your notebook? What you use it in keeps only its question.');
    expect(sent).toEqual([]);
  });

  it('does not save again what another window took out just now', async () => {
    const { ids, server, sent, toggle } = await open([saved()]);
    server.answers = [];
    await toggle('a2');
    expect(sent).toEqual([]);
    await waitFor(() => expect(ids()).toEqual([]));
  });
});
