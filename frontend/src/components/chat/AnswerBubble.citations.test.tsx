import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { AnswerBubble, stripCitationMarkers } from './AnswerBubble';

describe('Citation rendering conformance', () => {
  it('CIT-001: renders valid source chips and supports click', async () => {
    const onCitationClick = vi.fn();
    const user = userEvent.setup();

    render(
      <AnswerBubble
        content="Grounded answer"
        citations={[{ source_id: 'src:pdf/paper_a', title: 'paper_a', excerpt: 'x' }]}
        grounded={true}
        trace={null}
        onCitationClick={onCitationClick}
      />,
    );

    const chip = screen.getByRole('button', { name: 'src:pdf/paper_a' });
    expect(chip).toBeInTheDocument();

    await user.click(chip);
    expect(onCitationClick).toHaveBeenCalledWith('src:pdf/paper_a');
  });

  it('CIT-002: deduplicates repeated source IDs', () => {
    render(
      <AnswerBubble
        content="Answer"
        citations={[
          { source_id: 'src:pdf/paper_a', title: 'a', excerpt: 'x' },
          { source_id: 'src:pdf/paper_a', title: 'a-dup', excerpt: 'y' },
          { source_id: 'src:pdf/paper_b', title: 'b', excerpt: 'z' },
        ]}
        grounded={true}
        trace={null}
      />,
    );

    expect(screen.getAllByRole('button')).toHaveLength(2);
  });

  it('CIT-004: removes inline [[...]] markers while preserving chips', () => {
    render(
      <AnswerBubble
        content={'Result [[src:pdf/paper_a]] with details [[chk:pdf/paper_a:0009]]'}
        citations={[{ source_id: 'src:pdf/paper_a', title: 'a', excerpt: 'x' }]}
        grounded={true}
        trace={null}
      />,
    );

    expect(screen.getByText('Result with details')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'src:pdf/paper_a' })).toBeInTheDocument();
  });

  it('CIT-004b: removes loose source markers from displayed answer text', () => {
    render(
      <AnswerBubble
        content={'Result [src:pdf/paper_a] with details [chk:pdf/paper_a:0009]'}
        citations={[{ source_id: 'src:pdf/paper_a', title: 'a', excerpt: 'x' }]}
        grounded={true}
        trace={null}
      />,
    );

    expect(screen.getByText('Result with details')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'src:pdf/paper_a' })).toBeInTheDocument();
  });

  it('CIT-005: ignores malformed IDs safely and keeps valid entries', () => {
    render(
      <AnswerBubble
        content="Answer"
        citations={[
          { source_id: '', title: 'empty', excerpt: 'x' },
          { source_id: 'paper_a', title: 'bad-prefix', excerpt: 'y' },
          { source_id: 'src:pdf/paper_a', title: 'good', excerpt: 'z' },
        ]}
        grounded={true}
        trace={null}
      />,
    );

    expect(screen.getAllByRole('button')).toHaveLength(1);
  });

  it('CIT-009: citation chip is keyboard operable', async () => {
    const onCitationClick = vi.fn();
    const user = userEvent.setup();

    render(
      <AnswerBubble
        content="Answer"
        citations={[{ source_id: 'src:pdf/paper_a', title: 'a', excerpt: 'x' }]}
        grounded={true}
        trace={null}
        onCitationClick={onCitationClick}
      />,
    );

    await user.tab();
    expect(screen.getByRole('button', { name: 'src:pdf/paper_a' })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(onCitationClick).toHaveBeenCalledWith('src:pdf/paper_a');
  });
});

describe('A reply cut off by the length limit', () => {
  it('does not show the half-written marker it ends with', () => {
    const { container } = render(
      <AnswerBubble
        content="Bags fail when grasped twice. [[chk:pdf/bag_all_you_need:0002]] Another failure\n[[chk:pdf/bag_all_you_need_learning_a_gen"
        citations={[]}
        grounded={false}
        trace={null}
      />,
    );
    const prose = container.querySelector('.answer-prose') as HTMLElement;
    expect(prose).toHaveTextContent('Bags fail when grasped twice. Another failure');
    expect(prose.textContent).not.toContain('chk:');
  });
});

describe('Ordinary text ending in a bracket', () => {
  it.each(['Index it as arr[i', 'See the footnote [^1', 'Options: [a, b'])('keeps %j', (content) => {
    const { container } = render(<AnswerBubble content={content} citations={[]} grounded={false} trace={null} />);
    expect(container.querySelector('.answer-prose')).toHaveTextContent(content);
  });
});

describe('A reply full of unclosed single-bracket markers', () => {
  it('is cleaned in linear time and still drops its real marker', () => {
    // Each "[src:" used to scan to the end of the text: 20,000 of them took seconds.
    const content = `Packing works. ${'[src:'.repeat(20_000)} done [src:pdf/a_b]`;

    const started = performance.now();
    const shown = stripCitationMarkers(content);

    expect(performance.now() - started).toBeLessThan(500);
    expect(shown).not.toContain('[src:pdf/a_b]');
  });
});

describe('The streamed draft of a reply that cites passages by number (step 25)', () => {
  it.each([
    ['Packing works [[1, 3]] well.', 'Packing works  well.'],
    ['Packing works [[2]][[1,2]].', 'Packing works .'],
    ['Packing works [[1', 'Packing works'],
    ['Packing works [[1, ', 'Packing works'],
    ['Packing works [[12]', 'Packing works'],
  ])('hides the markers in %j', (draft, shown) => {
    expect(stripCitationMarkers(draft)).toBe(shown);
  });

  it.each(['As shown in [1', 'See [12] and [3'])('keeps a paper reference in %j', (draft) => {
    expect(stripCitationMarkers(draft)).toBe(draft);
  });

  it('CIT-010: shows the passages a citation kept, under the chips', () => {
    render(
      <AnswerBubble
        content="Grounded answer"
        citations={[
          {
            source_id: 'src:pdf/paper_a',
            title: 'Paper A',
            excerpt: 'x',
            passages: [
              { node_id: 'chk:pdf/paper_a:0002', text: 'The cited passage.', text_sha256: 'a'.repeat(64), page_start: 2, page_end: 2 },
            ],
          },
        ]}
        grounded={true}
        trace={null}
      />,
    );

    expect(screen.getByText('Cited passages (1)')).toBeInTheDocument();
    expect(screen.getByText('The cited passage.')).toBeInTheDocument();
    expect(screen.getByText('Paper A · p. 2')).toBeInTheDocument();
  });
});
