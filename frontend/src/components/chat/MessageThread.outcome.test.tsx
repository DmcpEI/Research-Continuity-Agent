import { render, screen } from '@testing-library/react';
import { MessageThread } from './MessageThread';

describe('MessageThread answer outcome', () => {
  // jsdom has no scrollIntoView; the thread calls it after every render.
  const original = window.HTMLElement.prototype.scrollIntoView;
  beforeEach(() => {
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    window.HTMLElement.prototype.scrollIntoView = original;
  });

  it('shows a stored refusal as one', () => {
    render(
      <MessageThread
        conversationId="c1"
        isLoading={false}
        messages={[
          {
            id: 'm1',
            role: 'assistant',
            content: "I couldn't find evidence for this in your knowledge base.",
            outcome: 'not_found',
            grounded: false,
            timestamp: new Date(),
          },
        ]}
        onSend={async () => undefined}
      />,
    );

    expect(screen.getByText('Your library does not answer this.')).toBeInTheDocument();
  });

  it('shows the paper a stored answer was read as, and nothing for answers without one', () => {
    const stored = (id: string, namedPaper?: { description: string; title: string } | null) => ({
      id,
      role: 'assistant' as const,
      content: `Answer ${id}`,
      outcome: 'answered' as const,
      grounded: true,
      namedPaper,
      timestamp: new Date(),
    });
    render(
      <MessageThread
        conversationId="c1"
        isLoading={false}
        messages={[
          {
            ...stored('m1', { description: 'the Llama paper', title: 'Chapter-Llama' }),
            missingPapers: ['the BERT paper'],
          },
          stored('m2', null),
          stored('m3'),
        ]}
        onSend={async () => undefined}
      />,
    );

    expect(screen.getAllByText(/ read as: /)).toHaveLength(1);
    expect(screen.getAllByText(/No paper title in your library/)).toHaveLength(1);
  });

  it('shows the cut-off note for a stored answer only when the flag is true', () => {
    const stored = (id: string, cutOff: unknown) => ({
      id,
      role: 'assistant' as const,
      content: `Answer ${id} and then`,
      outcome: 'answered' as const,
      grounded: true,
      cutOff: cutOff as boolean,
      timestamp: new Date(),
    });
    render(
      <MessageThread
        conversationId="c1"
        isLoading={false}
        messages={[stored('m1', true), stored('m2', 'yes'), stored('m3', undefined)]}
        onSend={async () => undefined}
      />,
    );

    expect(
      screen.getAllByText('This answer was cut off at the length limit, so it may be incomplete.'),
    ).toHaveLength(1);
  });
});
