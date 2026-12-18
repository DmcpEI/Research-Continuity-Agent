import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ApiCitation, ApiCitedPassage } from '../../api/client';
import { CitedPassages } from './CitedPassages';

const passage = (node_id: string, text: string, pages: [number, number] | null) => ({
  node_id,
  text,
  text_sha256: 'a'.repeat(64),
  page_start: pages ? pages[0] : null,
  page_end: pages ? pages[1] : null,
  revision_id: 'rev-1',
});

const citations: ApiCitation[] = [
  {
    source_id: 'src:pdf/grippers',
    title: 'Grippers',
    excerpt: 'x',
    passages: [
      passage('chk:pdf/grippers:0001', 'Suction grippers hold boxes.', [3, 4]),
      passage('chk:pdf/grippers:0002', 'Cups fail on porous cardboard.', [5, 5]),
    ],
  },
  {
    source_id: 'src:note/ideas',
    title: 'Ideas',
    excerpt: 'y',
    passages: [passage('src:note/ideas', 'Try foam pads.', null)],
  },
];

function respond(results: { node_id: string; status: string }[]) {
  return vi
    .spyOn(globalThis, 'fetch')
    .mockResolvedValue(new Response(JSON.stringify({ results }), { status: 200 }));
}

describe('Cited passages', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows each cited passage with its paper and pages, without asking the server', () => {
    const fetchSpy = respond([]);
    render(<CitedPassages citations={citations} />);

    expect(screen.getByText('Cited passages (3)')).toBeInTheDocument();
    expect(screen.getByText('Suction grippers hold boxes.')).toBeInTheDocument();
    expect(screen.getByText('Grippers · pp. 3–4')).toBeInTheDocument();
    expect(screen.getByText('Grippers · p. 5')).toBeInTheDocument();
    expect(screen.getByText('Ideas')).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('checks the passages once when opened and says which changed or are gone', async () => {
    const fetchSpy = respond([
      { node_id: 'chk:pdf/grippers:0001', status: 'changed' },
      { node_id: 'chk:pdf/grippers:0002', status: 'same' },
      { node_id: 'src:note/ideas', status: 'removed' },
    ]);
    const user = userEvent.setup();
    render(<CitedPassages citations={citations} />);

    await user.click(screen.getByText('Cited passages (3)'));

    expect(await screen.findByText(/has changed since this answer/)).toBeInTheDocument();
    expect(screen.getByText('This passage is no longer in your library.')).toBeInTheDocument();
    expect(screen.getAllByRole('status')).toHaveLength(2);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe('/api/passages/check');
    expect(JSON.parse(String(init?.body))).toEqual({
      passages: [
        { node_id: 'chk:pdf/grippers:0001', text_sha256: 'a'.repeat(64) },
        { node_id: 'chk:pdf/grippers:0002', text_sha256: 'a'.repeat(64) },
        { node_id: 'src:note/ideas', text_sha256: 'a'.repeat(64) },
      ],
    });

    await user.click(screen.getByText('Cited passages (3)'));
    await user.click(screen.getByText('Cited passages (3)'));
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('says when the check failed, and tries again on the next open', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response('boom', { status: 500 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ results: [] }), { status: 200 }));
    const user = userEvent.setup();
    render(<CitedPassages citations={citations} />);

    await user.click(screen.getByText('Cited passages (3)'));
    expect(await screen.findByText('Could not check whether these passages changed.')).toBeInTheDocument();

    await user.click(screen.getByText('Cited passages (3)'));
    await user.click(screen.getByText('Cited passages (3)'));
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.queryByText('Could not check whether these passages changed.')).not.toBeInTheDocument(),
    );
  });

  it('shows nothing for answers saved without passages, or with malformed ones', () => {
    const { container } = render(
      <CitedPassages
        citations={[
          { source_id: 'src:pdf/old', title: 'Old', excerpt: 'x' },
          {
            source_id: 'src:pdf/bad',
            title: 'Bad',
            excerpt: 'x',
            passages: [{ node_id: 3, text: null }] as unknown as ApiCitedPassage[],
          },
        ]}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('leaves out a saved passage the server would refuse, so the others are still checked', async () => {
    // One bad hash made the server refuse the whole request: every passage said "Could not check".
    const fetchSpy = respond([{ node_id: 'chk:pdf/grippers:0001', status: 'changed' }]);
    const user = userEvent.setup();
    render(
      <CitedPassages
        citations={[
          {
            source_id: 'src:pdf/grippers',
            title: 'Grippers',
            excerpt: 'x',
            passages: [
              passage('chk:pdf/grippers:0001', 'Suction grippers hold boxes.', [3, 4]),
              { ...passage('chk:pdf/grippers:0002', 'Edited by hand.', null), text_sha256: 'bad' },
              passage(`chk:pdf/${'x'.repeat(400)}:0001`, 'Too long an id.', null),
            ],
          },
        ]}
      />,
    );

    await user.click(screen.getByText('Cited passages (1)'));

    expect(await screen.findByText(/has changed since this answer/)).toBeInTheDocument();
    expect(screen.queryByText('Edited by hand.')).not.toBeInTheDocument();
    const body = JSON.parse(String(fetchSpy.mock.calls[0][1]?.body));
    expect(body.passages.map((p: { node_id: string }) => p.node_id)).toEqual(['chk:pdf/grippers:0001']);
  });
});
