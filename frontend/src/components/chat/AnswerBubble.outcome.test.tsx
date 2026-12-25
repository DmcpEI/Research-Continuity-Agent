import { render, screen } from '@testing-library/react';
import { AnswerBubble } from './AnswerBubble';

type BubbleProps = Parameters<typeof AnswerBubble>[0];

function renderBubble(props: Partial<BubbleProps>) {
  return render(
    <AnswerBubble content="Some reply" citations={[]} grounded={false} trace={null} {...props} />,
  );
}

const CITED = 'Cites your library.';
const UNVERIFIED = 'Not verified: this answer names no passage to check it against.';
const passage = (id: string) => ({ node_id: id, text: 'T', text_sha256: 'a'.repeat(64) });

describe('The line above an answer', () => {
  it.each([
    ['src:pdf/a', 'src:pdf/b', 'Cites 3 passages from 2 papers.'],
    ['src:pdf/a', 'src:note/b', 'Cites 3 passages from 2 sources.'],
  ])('counts what the answer cites (%s, %s)', (one, other, line) => {
    renderBubble({
      outcome: 'answered',
      citations: [
        { source_id: one, title: 'A', excerpt: '', passages: [passage('chk:pdf/a:0001'), passage('chk:pdf/a:0002')] },
        { source_id: other, title: 'B', excerpt: '', passages: [passage('chk:x/b:0001')] },
      ],
    });
    expect(screen.getByText(line)).toBeInTheDocument();
  });

  it('says that a cited reply notes a gap', () => {
    renderBubble({
      outcome: 'partial',
      citations: [{ source_id: 'src:pdf/a', title: 'A', excerpt: '', passages: [passage('chk:pdf/a:0001')] }],
    });
    expect(
      screen.getByText('Cites 1 passage from 1 paper, and says that part of what you asked is not in them.'),
    ).toBeInTheDocument();
  });

  it('warns about an answer without a source, and about a statement whose source is made up', () => {
    renderBubble({ outcome: 'unverified' });
    expect(screen.getByText(UNVERIFIED)).toHaveClass('is-warn');
    renderBubble({ outcome: 'unverified', citations: [{ source_id: 'src:pdf/a', title: 'A', excerpt: '' }] });
    expect(screen.getByText(/a statement here cited a passage the model was not given/)).toHaveClass('is-warn');
  });

  it("shows a refusal as one, and RCA's own refusal text only once", () => {
    renderBubble({ outcome: 'not_found', content: "I couldn't find evidence for this in your knowledge base." });
    expect(screen.getByText('Your library does not answer this.')).toBeInTheDocument();
    expect(screen.queryByText(/find evidence/)).not.toBeInTheDocument();
    renderBubble({ outcome: 'not_found', content: 'The papers describe bags, not boxes.' });
    expect(screen.getByText('The papers describe bags, not boxes.')).toBeInTheDocument();
    expect(screen.queryByText(UNVERIFIED)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Copy with references' })).not.toBeInTheDocument();
  });

  it('shows no line on a reply about the chat itself', () => {
    const { container } = renderBubble({ outcome: 'conversational' });
    expect(container.querySelector('.verdict')).toBeNull();
    expect(screen.getByText('Some reply')).toBeInTheDocument();
  });

  it('shows a failed request as failed, not as an unverified answer', () => {
    renderBubble({ outcome: 'error' });
    expect(screen.getByText('The request failed.')).toBeInTheDocument();
    expect(screen.queryByText(UNVERIFIED)).not.toBeInTheDocument();
  });

  it.each([
    [undefined, true, CITED],
    [undefined, false, UNVERIFIED],
    // An outcome this build does not know falls back to the flag too.
    ['toString', true, CITED],
  ])('falls back to the grounded flag for outcome %s, %s', (outcome, grounded, line) => {
    renderBubble({ outcome: outcome as BubbleProps['outcome'], grounded });
    expect(screen.getByText(line)).toBeInTheDocument();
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

  it('shows how a follow-up was read, above an answer and above a refusal, and nothing else', () => {
    const trace = { read_as: 'What are the limits of SayPlan?' };
    renderBubble({ outcome: 'answered', grounded: true, trace });
    renderBubble({ outcome: 'not_found', grounded: false, trace });
    for (const damaged of [null, {}, { read_as: null }, { read_as: ' ' }, { read_as: ['x'] }]) {
      renderBubble({ outcome: 'answered', grounded: true, trace: damaged });
    }
    expect(screen.getAllByText(/^Read as:/).map((line) => line.textContent)).toEqual([
      'Read as: “What are the limits of SayPlan?”',
      'Read as: “What are the limits of SayPlan?”',
    ]);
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
    expect(screen.getByText(CITED)).toBeInTheDocument(); // what it says is still cited
  });

  it('says nothing under an answer that finished', () => {
    renderBubble({ outcome: 'answered', grounded: true });
    expect(screen.queryByText(NOTE)).not.toBeInTheDocument();
  });
});
