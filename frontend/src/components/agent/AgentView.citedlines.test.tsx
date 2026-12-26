import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../../test/render';
import { sendAgent } from '../../api/client';
import { AgentView } from './AgentView';

vi.mock('../../api/client', async () => {
  const actual = await vi.importActual<typeof import('../../api/client')>('../../api/client');
  return { ...actual, sendAgent: vi.fn() };
});
const jampacker = 'src:pdf/jampacker_an_efficient_and_reliable_robotic_bin_packing_system_for_cuboid_objects';
vi.mock('../../hooks/useSources', () => ({
  useSources: () => ({ data: [{ id: jampacker, title: 'JamPacker_An_Efficient_System', kind: 'paper' }], isSuccess: true }),
}));

const reply = (answer: string) =>
  ({
    answer,
    trace: {
      query: 'q', iterations: 2, tool_calls: [], model: 'qwen3.5:4b', prompt_tokens: 0,
      completion_tokens: 0, total_latency_ms: 1, stopped_reason: 'final_answer', warnings: [],
    },
    error: null,
    model: 'qwen3.5:4b',
  }) as never;

const PAPER = 'chk:pdf/jampacker_an_efficient_and_reliable_robotic_bin_packing_system_for_cuboid_objects';

describe('Agent answer lines that cite the same paper', () => {
  beforeEach(() => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response('{"pages":[],"found":[]}'));
  });
  afterEach(() => {
    vi.mocked(sendAgent).mockReset();
    vi.restoreAllMocks();
    localStorage.clear();
  });

  // A real qwen3.5:4b answer (step 31c): three facts from three passages of one paper. Every line
  // after the first was hidden because its paper had already been cited.
  it('shows every line of the answer, and the paper once in the sources', async () => {
    vi.mocked(sendAgent).mockResolvedValueOnce(
      reply(
        [
          'Three facts about how JamPacker packs boxes:',
          `1. It computes internal corner points to use small vacant spaces. [[${PAPER}:0000]]`,
          `2. It plans placements as a dependency graph of objects. [[${PAPER}:0020]]`,
          `3. A fault recovery module adjusts placements on the go. [[${PAPER}:0006]]`,
        ].join('\n'),
      ),
    );
    const user = userEvent.setup();
    render(<AgentView onModelRefused={() => undefined} />);

    await user.type(screen.getByRole('textbox', { name: 'Describe a task' }), 'How does JamPacker pack?{Enter}');

    expect(await screen.findByText(/computes internal corner points/)).toBeInTheDocument();
    expect(screen.getByText(/dependency graph of objects/)).toBeInTheDocument();
    expect(screen.getByText(/fault recovery module/)).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Show passage 1' })).toHaveLength(3);
    // Its source opens; before, the citation of a task did nothing.
    await user.click(screen.getByRole('button', { name: 'Open JamPacker An Efficient System' }));
    expect(screen.getByRole('link', { name: 'Open PDF' }).getAttribute('href')).toContain('/src:pdf/jampacker_');
    await user.click(screen.getByRole('button', { name: 'Close source' }));
    expect(screen.queryByRole('region', { name: 'Pages' })).not.toBeInTheDocument();
  });

  it('gives no number to a source the library does not have', async () => {
    vi.mocked(sendAgent).mockResolvedValueOnce(reply(`Real [[${PAPER}:0000]]. Made up [[chk:pdf/nonexistent_paper:0004]].`));
    const user = userEvent.setup();
    render(<AgentView onModelRefused={() => undefined} />);
    await user.type(screen.getByRole('textbox', { name: 'Describe a task' }), 'JamPacker?{Enter}');
    expect(await screen.findAllByRole('button', { name: /^Show passage/ })).toHaveLength(1);
    expect(screen.queryByText(/nonexistent/)).not.toBeInTheDocument();
  });

  // The max-iterations and no-tool fallback answers paste raw search hits (rca/agent/tools.py), each
  // with a `source_id: src:...` line for the model. The removed line filter happened to hide those.
  it('does not show the source_id lines of pasted search hits', async () => {
    vi.mocked(sendAgent).mockResolvedValueOnce(
      reply(
        [
          'RESULT 1',
          `cite_as: [[${PAPER}:0000]]`,
          'source_id: src:pdf/jampacker_an_efficient_and_reliable_robotic_bin_packing_system_for_cuboid_objects',
          'JamPacker computes internal corner points.',
        ].join('\n'),
      ),
    );
    const user = userEvent.setup();
    render(<AgentView onModelRefused={() => undefined} />);

    await user.type(screen.getByRole('textbox', { name: 'Describe a task' }), 'JamPacker?{Enter}');

    expect(await screen.findByText(/computes internal corner points/)).toBeInTheDocument();
    expect(screen.queryByText(/source_id:/)).not.toBeInTheDocument();
  });
});
