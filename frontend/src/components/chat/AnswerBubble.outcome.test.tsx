import { render, screen } from '@testing-library/react';
import { AnswerBubble } from './AnswerBubble';

type BubbleProps = Parameters<typeof AnswerBubble>[0];

function renderBubble(props: Partial<BubbleProps>) {
  return render(
    <AnswerBubble content="Some reply" citations={[]} grounded={false} trace={null} {...props} />,
  );
}

describe('Answer outcome badge', () => {
  it('shows a cited answer as cited, not grounded (it checks citations, not support)', () => {
    renderBubble({ outcome: 'answered', grounded: true });
    expect(screen.getByText('✓ Cited')).toBeInTheDocument();
  });

  it('shows a cited reply that says part is missing as noting a gap, not as fully cited', () => {
    const { container } = renderBubble({ outcome: 'partial', grounded: true });
    const badge = container.querySelector('.grounded-badge');
    expect(badge).toHaveTextContent('Cited, gap noted');
    // the explanation is in the page for keyboard, touch and screen-reader users, not only a tooltip
    expect(
      screen.getByText('The answer cites your papers and says part of what you asked is not in them.'),
    ).toBeInTheDocument();
    expect(screen.getByText('◐')).toHaveAttribute('aria-hidden', 'true');
    expect(screen.queryByText('✓ Cited')).not.toBeInTheDocument();
  });

  it('shows an uncited answer as unverified', () => {
    renderBubble({ outcome: 'unverified' });
    expect(screen.getByText('⚠ Unverified')).toBeInTheDocument();
  });

  it('shows a refusal as "no evidence found", not as an unverified answer', () => {
    renderBubble({ outcome: 'not_found' });
    expect(screen.getByText('No evidence found')).toBeInTheDocument();
    expect(screen.queryByText('⚠ Unverified')).not.toBeInTheDocument();
  });

  it('shows no badge on a reply about the chat itself', () => {
    const { container } = renderBubble({ outcome: 'conversational' });
    expect(container.querySelector('.grounded-badge')).toBeNull();
    expect(screen.getByText('Some reply')).toBeInTheDocument();
  });

  it('shows a failed request as failed, not as an unverified answer', () => {
    renderBubble({ outcome: 'error' });
    expect(screen.getByText('Request failed')).toBeInTheDocument();
    expect(screen.queryByText('⚠ Unverified')).not.toBeInTheDocument();
  });

  it.each([
    [true, '✓ Cited'],
    [false, '⚠ Unverified'],
  ])('falls back to the grounded flag (%s) for messages saved without an outcome', (grounded, label) => {
    renderBubble({ grounded });
    expect(screen.getByText(label)).toBeInTheDocument();
  });

  it('falls back to the grounded flag for an outcome this build does not know', () => {
    renderBubble({ outcome: 'toString' as BubbleProps['outcome'], grounded: true });
    expect(screen.getByText('✓ Cited')).toBeInTheDocument();
  });
});

describe('Paper a description was read as', () => {
  it('names the paper above an answer and above a refusal, with the file name as words', () => {
    const namedPaper = { description: 'the Llama paper', title: 'Chapter-Llama_Efficient_Chaptering' };
    renderBubble({ outcome: 'answered', grounded: true, namedPaper });
    renderBubble({ outcome: 'not_found', grounded: false, namedPaper });
    expect(
      screen.getAllByText('“the Llama paper” read as: Chapter-Llama Efficient Chaptering'),
    ).toHaveLength(2);
  });

  it('says when no stored title matches a paper the question names', () => {
    renderBubble({ outcome: 'answered', grounded: true, missingPapers: ['the BERT paper', 'the CLIP paper'] });
    renderBubble({ outcome: 'answered', grounded: true, missingPapers: [] });
    // a damaged saved message must not take the chat down
    renderBubble({ outcome: 'answered', grounded: true, missingPapers: 'the SAM paper' as unknown as string[] });
    expect(
      screen.getAllByText('No paper title in your library matches “the BERT paper” or “the CLIP paper”.'),
    ).toHaveLength(1);
    expect(screen.queryAllByText(/No paper title/)).toHaveLength(1);
  });

  it('says nothing when no description named a paper', () => {
    renderBubble({ outcome: 'answered', grounded: true });
    expect(screen.queryByText(/read as/)).not.toBeInTheDocument();
  });
});

describe('Answer cut off at the length limit', () => {
  const NOTE = 'This answer was cut off at the length limit, so it may be incomplete.';

  it('says so under an answer the model stopped mid-way', () => {
    renderBubble({ outcome: 'answered', grounded: true, cutOff: true });
    expect(screen.getByText(NOTE)).toBeInTheDocument();
    expect(screen.getByText('✓ Cited')).toBeInTheDocument(); // what it says is still cited
  });

  it('says nothing under an answer that finished', () => {
    renderBubble({ outcome: 'answered', grounded: true });
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
  });
});
