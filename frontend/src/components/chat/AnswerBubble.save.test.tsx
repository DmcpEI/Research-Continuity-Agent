import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '../../api/client';
import { AnswerBubble } from './AnswerBubble';

type Props = React.ComponentProps<typeof AnswerBubble>;
const bubble = (props: Partial<Props>) => (
  <AnswerBubble citations={[]} content="It slips." grounded id="a1" onCitationClick={vi.fn()} outcome="answered" trace={null} {...props} />
);
const button = () => screen.getByRole('button', { name: 'Save in the notebook' });

describe('Saving an answer (step 72a)', () => {
  it('sends it once however often it is pressed, and shows that it is saved', async () => {
    let finish: () => void = () => undefined;
    const save = vi.fn(() => new Promise<void>((done) => (finish = done)));
    const { rerender } = render(bubble({ onToggleSaved: save }));
    expect(button()).toHaveAttribute('aria-pressed', 'false');
    await userEvent.dblClick(button());
    expect(save.mock.calls).toEqual([['a1']]);
    await act(async () => finish());
    rerender(bubble({ onToggleSaved: save, isSaved: true }));
    expect(button()).toHaveAttribute('aria-pressed', 'true');
    await userEvent.click(button());
    expect(save).toHaveBeenCalledTimes(2);
  });

  it('says when it was not saved, and can be pressed again', async () => {
    const save = vi.fn().mockRejectedValueOnce(new ApiError(500, 'The disk is full.', '')).mockResolvedValue(undefined);
    render(bubble({ onToggleSaved: save }));
    await userEvent.click(button());
    expect(await screen.findByText('Not saved: The disk is full.')).toBeInTheDocument();
    await userEvent.click(button());
    expect(screen.queryByText(/Not saved/)).not.toBeInTheDocument();
  });

  it.each(['not_found', 'conversational', 'error'] as const)('is not there for %s: nothing was answered', (outcome) => {
    render(bubble({ onToggleSaved: vi.fn(), outcome }));
    expect(screen.queryByRole('button', { name: 'Save in the notebook' })).not.toBeInTheDocument();
  });
});
