import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError, getRuns, type RunsQuery } from '../../api/client';
import { AnswerBubble } from './AnswerBubble';
import { describeQuery, toRunsQuery } from './runsQuery';

vi.mock('../../api/client', async (original) => ({ ...(await original<object>()), getRuns: vi.fn() }));

const query: RunsQuery = {
  kind: 'best',
  measure: 'grasp_success',
  order: 'highest',
  where: [{ field: 'split', op: '=', value: 'unseen_mugs' }],
  runs: [],
  show: ['error'],
  unfinished: false,
};
const runs = {
  runs: [
    { id: 'src:experiment/kite', name: 'Kite' },
    { id: 'src:experiment/wren', name: 'Wren' },
  ],
  fields: [
    { name: 'grasp_success', values: ['0.94', '0.71'], is_measure: true },
    { name: 'latency_ms', values: ['64'], is_measure: true },
    { name: 'split', values: ['unseen_mugs', 'training_mugs'], is_measure: false },
  ],
};
type Props = React.ComponentProps<typeof AnswerBubble>;
const show = (props: Partial<Props> = {}) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AnswerBubble citations={[]} content="**Kite**" grounded id="a1" outcome="answered" runsQuery={query} trace={null} {...props} />
    </QueryClientProvider>,
  );
const open = async (onCompareRuns: Props['onCompareRuns'], props: Partial<Props> = {}) => {
  const user = userEvent.setup();
  show({ onCompareRuns, ...props });
  await user.click(screen.getByRole('button', { name: 'Change' }));
  await screen.findByRole('form', { name: 'What to compare' });
  return user;
};

describe('What a question about runs was read as (step 68)', () => {
  beforeEach(() => {
    vi.mocked(getRuns).mockReset().mockResolvedValue(runs);
  });

  it('is shown under the answer, which says that no model wrote it', () => {
    show();
    expect(screen.getByText('Looked for: highest grasp_success, split is unseen_mugs')).toBeInTheDocument();
    expect(screen.getByText(/not by the model/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Change' })).not.toBeInTheDocument(); // an older answer
  });

  it('can be changed: another value, order and condition, and the shown values stay', async () => {
    const compare = vi.fn().mockResolvedValue('a2');
    const user = await open(compare);
    expect(screen.getByRole('combobox', { name: 'What to show' })).toHaveFocus();
    await user.selectOptions(screen.getByRole('combobox', { name: 'Value to go by' }), 'latency_ms');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Order' }), 'lowest first');
    const limit = screen.getByRole('combobox', { name: 'split, limit of condition 1' });
    await user.clear(limit);
    await user.type(limit, 'training_mugs');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add a run to compare' }), 'Wren');
    await user.click(screen.getByRole('checkbox', { name: 'Also failed and running runs' }));
    await user.click(screen.getByRole('button', { name: 'Compare again' }));
    expect(compare).toHaveBeenCalledTimes(1);
    expect(compare.mock.calls[0].slice(0, 2)).toEqual(['a1', {
      kind: 'best',
      measure: 'latency_ms',
      order: 'lowest',
      where: [{ field: 'split', op: '=', value: 'training_mugs' }],
      runs: ['src:experiment/wren'],
      show: ['error'],
      unfinished: true,
    }]);
  });

  it('sends it once, however often the button is pressed', async () => {
    const compare = vi.fn(() => new Promise<string>(() => undefined));
    const user = await open(compare);
    await user.dblClick(screen.getByRole('button', { name: 'Compare again' }));
    expect(compare).toHaveBeenCalledTimes(1);
  });

  it('does not want the answer any more after "Cancel"', async () => {
    const compare = vi.fn((_id: string, _query: RunsQuery, _isWanted: () => boolean) => new Promise<string>(() => undefined));
    const user = await open(compare);
    await user.click(screen.getByRole('button', { name: 'Compare again' }));
    const isWanted = compare.mock.calls[0][2];
    expect(isWanted()).toBe(true);
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(isWanted()).toBe(false);
  });

  it('asks for what is missing before it compares', async () => {
    const compare = vi.fn();
    const user = await open(compare, { runsQuery: { ...query, measure: null, where: [] }, outcome: 'not_found' });
    await user.click(screen.getByRole('button', { name: 'Compare again' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a value to go by.');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Value to go by' }), 'latency_ms');
    await user.click(screen.getByRole('button', { name: 'Add a condition' }));
    await user.click(screen.getByRole('button', { name: 'Compare again' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Fill in each condition, or take it out.');
    await user.click(screen.getByRole('button', { name: 'Take out condition 1' }));
    await user.click(screen.getByRole('button', { name: 'Compare again' }));
    expect(compare).toHaveBeenCalledTimes(1);
  });

  it('says why it was not compared, and keeps what was chosen', async () => {
    const compare = vi.fn().mockRejectedValue(new ApiError(404, 'These runs are no longer in the library', ''));
    const user = await open(compare);
    await user.selectOptions(screen.getByRole('combobox', { name: 'Value to go by' }), 'latency_ms');
    await user.click(screen.getByRole('button', { name: 'Compare again' }));
    expect(await screen.findByText('Not compared: These runs are no longer in the library')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Value to go by' })).toHaveValue('latency_ms');
  });

  it('closes with Escape and gives the focus back', async () => {
    const user = await open(vi.fn());
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Change' })).toHaveFocus());
  });

  it('says when the runs cannot be read', async () => {
    vi.mocked(getRuns).mockRejectedValue(new ApiError(500, 'The library is locked', ''));
    const user = userEvent.setup();
    show({ onCompareRuns: vi.fn() });
    await user.click(screen.getByRole('button', { name: 'Change' }));
    expect(await screen.findByText(/Your runs cannot be read: The library is locked/)).toBeInTheDocument();
  });

  it('is left out when a saved answer holds something else', () => {
    expect(toRunsQuery(query)).toBe(query);
    for (const odd of [null, 3, {}, { ...query, kind: 'odd' }, { ...query, where: [null] }, { ...query, runs: 'x' }]) {
      expect(toRunsQuery(odd)).toBeUndefined();
    }
  });

  it('says "or" between two values of one condition', () => {
    const where: RunsQuery['where'] = ['1', '2'].map((value) => ({ field: 'seed', op: '=', value }));
    expect(describeQuery({ ...query, where }, String)).toBe('highest grasp_success, seed is 1, or seed is 2');
  });

  it('names the runs it is limited to', () => {
    const asked: RunsQuery = { ...query, kind: 'compare', where: [], runs: ['a', 'b'] };
    expect(describeQuery(asked, (id) => id.toUpperCase())).toBe('grasp_success, side by side, only A, B');
  });
});
