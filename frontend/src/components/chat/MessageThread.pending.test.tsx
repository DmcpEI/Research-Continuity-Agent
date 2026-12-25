import { act, fireEvent, render, screen } from '@testing-library/react';
import type { Message } from '../../hooks/useChat';
import { MessageThread } from './MessageThread';

describe('Pending block while a question runs', () => {
  const original = window.HTMLElement.prototype.scrollIntoView;
  beforeEach(() => {
    vi.useFakeTimers();
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    vi.useRealTimers();
    window.HTMLElement.prototype.scrollIntoView = original;
  });

  it('shows the current stage in words, the seconds so far, and a Stop button', () => {
    const onStop = vi.fn();
    const started = Date.now();
    const { rerender } = render(
      <MessageThread conversationId="c1" messages={[]} isLoading onSend={vi.fn()} stage="retrieving" startedAt={started} onStop={onStop} />,
    );
    expect(screen.getByText('Searching your library')).toBeInTheDocument();
    expect(screen.getByText('0 s')).toBeInTheDocument();

    act(() => vi.advanceTimersByTime(3000));
    rerender(
      <MessageThread conversationId="c1" messages={[]} isLoading onSend={vi.fn()} stage="generating" startedAt={started} onStop={onStop} />,
    );
    expect(screen.getByText('Writing the answer')).toBeInTheDocument();
    expect(screen.getByText('3 s')).toBeInTheDocument();
    expect(screen.queryByText(/Thinking/)).not.toBeInTheDocument();

    // In the input bar, in place of Ask, so it stays put while the draft grows above it.
    const stopButton = screen.getByRole('button', { name: 'Stop' });
    expect(stopButton.closest('form')).not.toBeNull();
    expect(screen.queryByRole('button', { name: 'Ask' })).not.toBeInTheDocument();
    stopButton.click();
    expect(onStop).toHaveBeenCalledTimes(1);
  });

  it('shows a stage name it does not know as plain progress, not an empty label', () => {
    render(
      <MessageThread conversationId="c1" messages={[]} isLoading onSend={vi.fn()} stage={'reranking' as never} startedAt={Date.now()} />,
    );
    expect(screen.getByText('Working')).toBeInTheDocument();
  });
});

describe('Draft while the answer is written', () => {
  const original = window.HTMLElement.prototype.scrollIntoView;
  beforeEach(() => {
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = original;
  });

  it('shows the draft under the stage, without citation markers', () => {
    render(
      <MessageThread
        conversationId="c1"
        messages={[]}
        isLoading
        onSend={vi.fn()}
        stage="generating"
        startedAt={Date.now()}
        draft="JamPacker packs boxes. [[chk:pdf/jampacker:0003]] It [src:pdf/jampacker] plans [[chk:pdf/jam"
      />,
    );
    expect(screen.getByText('Writing the answer')).toBeInTheDocument();
    const draft = screen.getByTestId('thread-draft');
    expect(draft).toHaveTextContent('JamPacker packs boxes. It plans');
    expect(draft.textContent).not.toContain('chk:');
    expect(draft.textContent).not.toContain('src:');
  });

  it('fetches no image a draft names', () => {
    render(
      <MessageThread conversationId="c1" messages={[]} isLoading onSend={vi.fn()} startedAt={0} draft="See ![a plot](https://example.test/p.png)" />,
    );
    expect(screen.getByTestId('thread-draft')).toHaveTextContent('See a plot');
    expect(screen.getByTestId('thread-draft').querySelector('img')).toBeNull();
  });

  it('shows no draft block before the first piece arrives', () => {
    render(<MessageThread conversationId="c1" messages={[]} isLoading onSend={vi.fn()} stage="generating" startedAt={Date.now()} draft="" />);
    expect(screen.queryByTestId('thread-draft')).not.toBeInTheDocument();
  });
});

describe('Where the page stands', () => {
  const original = window.HTMLElement.prototype.scrollIntoView;
  const scrolled: string[] = [];
  beforeEach(() => {
    scrolled.length = 0;
    window.HTMLElement.prototype.scrollIntoView = function (this: HTMLElement, options?: unknown) {
      scrolled.push(`${this.querySelector('h2')?.textContent} ${JSON.stringify(options)}`);
    };
  });
  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = original;
  });

  const user = (id: string, content: string) => ({ id, role: 'user' as const, content, timestamp: new Date(0) });
  const reply = { id: 'a2', role: 'assistant' as const, content: 'Done.', outcome: 'answered' as const, timestamp: new Date(0) };
  const thread = (messages: Message[], draft = '', isLoading = true) => (
    <MessageThread conversationId="c1" messages={messages} isLoading={isLoading} onSend={vi.fn()} startedAt={0} draft={draft} />
  );

  it('puts a new question at the top, then stays while its answer is written and arrives', () => {
    const first = [user('u1', 'First?')];
    const both = [...first, user('u2', 'Second?')];
    const { rerender } = render(thread(first));
    rerender(thread(both));
    expect(scrolled).toEqual(['First? {"block":"start"}', 'Second? {"block":"start"}']);
    rerender(thread(both, 'Jam'));
    rerender(thread(both, 'JamPacker packs'));
    rerender(thread([...both, reply], '', false));
    expect(scrolled).toHaveLength(2);
    expect(screen.getByText('The answer is ready.')).toHaveAttribute('role', 'status');
  });

  it('does not call an answer ready that failed, was stopped, or belongs to another conversation', () => {
    const asked = [user('u1', 'First?')];
    const end = (outcome: 'error' | 'stopped') => {
      const { rerender, unmount } = render(thread(asked));
      rerender(thread([...asked, { ...reply, outcome }], '', false));
      const said = screen.getAllByRole('status').map((item) => item.textContent);
      unmount();
      return said;
    };
    expect(end('error')).toContain('The request failed.');
    expect(end('stopped').join('')).toBe('');

    const { rerender } = render(thread(asked));
    rerender(
      <MessageThread conversationId="c2" messages={[...asked, reply]} isLoading={false} onSend={vi.fn()} startedAt={0} />,
    );
    expect(screen.queryByText('The answer is ready.')).not.toBeInTheDocument();
  });

  it('keeps what is typed with its conversation', () => {
    const at = (conversationId: string) => (
      <MessageThread conversationId={conversationId} messages={[]} isLoading={false} onSend={vi.fn()} />
    );
    const { rerender } = render(at('c1'));
    const box = () => screen.getByRole('textbox', { name: 'Ask a question' });
    fireEvent.change(box(), { target: { value: 'half a question' } });
    rerender(at('c2'));
    expect(box()).toHaveValue('');
    rerender(at('c1'));
    expect(box()).toHaveValue('half a question');
  });
});
