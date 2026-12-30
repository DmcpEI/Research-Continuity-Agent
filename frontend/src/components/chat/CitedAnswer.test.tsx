import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ApiCitation } from '../../api/client';
import { AnswerBubble } from './AnswerBubble';

const passage = (node_id: string, text: string, pages: [number, number] | null) => ({
  node_id,
  text,
  text_sha256: 'a'.repeat(64),
  page_start: pages?.[0] ?? null,
  page_end: pages?.[1] ?? null,
  revision_id: 'rev-1',
});

const citations: ApiCitation[] = [
  {
    source_id: 'src:pdf/grippers',
    title: 'All_About_Grippers',
    excerpt: 'x',
    passages: [
      passage('chk:pdf/grippers:0001', 'Unrelated opening. Suction grippers hold smooth boxes. The end of it.', [3, 4]),
      passage('chk:pdf/grippers:0002', 'Cups fail on porous cardboard boxes.', [5, 5]),
    ],
  },
  { source_id: 'src:note/ideas', title: 'Ideas', excerpt: 'y', passages: [passage('src:note/ideas', 'ried it. Try foam.', null)] },
];
const ANSWER =
  'Suction grippers hold boxes [[chk:pdf/grippers:0001]][[src:note/ideas]]. Great![[chk:pdf/grippers:0002]] Use `a [[chk:pdf/grippers:0002]]`.';

const onOpen = vi.fn();
const show = (content = ANSWER, props = {}) =>
  render(
    <AnswerBubble
      citations={citations}
      content={content}
      grounded
      onCitationClick={onOpen}
      outcome="answered"
      trace={null}
      {...props}
    />,
  );
const respond = (results: { node_id: string; status: string }[]) =>
  vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response(JSON.stringify({ results })));
const note = (number: number) => screen.getByRole('listitem', { name: `Passage ${number}` });
const marker = (number: number) => screen.getByRole('button', { name: `Show passage ${number}` });

describe('Passages beside an answer (step 59)', () => {
  const original = Element.prototype.scrollIntoView;
  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
    respond([]);
  });
  afterEach(() => {
    Element.prototype.scrollIntoView = original;
    vi.restoreAllMocks();
    onOpen.mockReset();
  });

  it('draws a formula and keeps the number after it, or inside it', () => {
    const { container } = show('The set $H_c$ [[chk:pdf/grippers:0001]] and $r = \\text{high [[chk:pdf/grippers:0002]]}$.');
    expect(container.querySelector('.answer-prose math')?.textContent).toBe('Hc');
    expect(marker(1)).toBeInTheDocument();
    expect(marker(2)).toBeInTheDocument();
  });

  it('names a paper by its short name, unless two would read the same', () => {
    const paper = (id: string, title: string): ApiCitation => ({
      source_id: `src:pdf/${id}`,
      title,
      excerpt: 'x',
      passages: [passage(`chk:pdf/${id}:0001`, 'Suction grippers hold smooth boxes.', [6, 6])],
    });
    const long = 'In-Context Affordance Reasoning for Task-Oriented Grasping in Clutter';
    const text = 'One [[chk:pdf/a:0001]]. Two [[chk:pdf/b:0001]].';
    const { unmount } = show(text, { citations: [paper('a', `AffordGrasp: ${long}`), paper('b', 'SayPlan: Grounding Large Language Models')] });
    expect(within(note(1)).getByRole('button', { name: 'Open AffordGrasp, p. 6' })).toHaveTextContent(/^AffordGrasp, p\.\s6$/);
    expect(within(note(1)).getByTitle(`AffordGrasp: ${long}`)).toBeInTheDocument();
    unmount();

    show(text, { citations: [paper('a', `AffordGrasp: ${long}`), paper('b', 'AffordGrasp: A second look at grasping in clutter')] });
    expect(within(note(1)).getByRole('button', { name: `Open AffordGrasp: ${long}, p. 6` })).toBeInTheDocument();
    expect(within(note(2)).getByRole('button', { name: /A second look/ })).toBeInTheDocument();
    cleanup();

    // Two copies of one paper: the title would not tell them apart either.
    show(text, { citations: [paper('a', `AffordGrasp: ${long}`), paper('b', `AffordGrasp: ${long}`)] });
    expect(within(note(2)).getByRole('button', { name: 'Open AffordGrasp, p. 6' })).toBeInTheDocument();
  });

  it('shows a number at each marker, and none of them as Markdown or in code', () => {
    const { container } = show();
    const prose = container.querySelector('.answer-prose') as HTMLElement;
    expect(within(prose).getAllByRole('button').map((button) => button.textContent)).toEqual(['1', '2', '3']);
    expect(prose.querySelector('img')).toBeNull(); // "!" before a link would make an image
    expect(prose.querySelector('code')).toHaveTextContent(/^a$/);
    expect(prose.textContent).not.toMatch(/chk:|src:/);
  });

  it('loses no text to Markdown around a marker', () => {
    const { container } = show(
      '- [[chk:pdf/grippers:0001]]: 45%\n\nFact [[chk:pdf/grippers:0002]](Table)\n\n**Fig. 3.**[[chk:pdf/grippers:0002]] shows',
    );
    const prose = container.querySelector('.answer-prose') as HTMLElement;
    expect(prose.textContent?.replace(/\u2060/g, '')).toMatch(/1: 45%\s+Fact2\(Table\)\s+Fig\. 3\.2 shows/);
    expect(prose.querySelector('strong')).toHaveTextContent('Fig. 3.');
  });

  it('fetches no image an answer names', () => {
    const { container } = show('See ![the plot](https://example.test/p.png?q=secret) here [[chk:pdf/grippers:0001]].');
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('.answer-prose')).toHaveTextContent('See the plot here');
  });

  it('gives no number to a link the model wrote itself', () => {
    show('Made up [x](#marker-0) and [Smith 2020](#marker-), real [[chk:pdf/grippers:0001]].');
    expect(screen.getAllByRole('button', { name: /^Show passage/ })).toHaveLength(1);
    expect(screen.getByRole('link', { name: 'Smith 2020' })).toBeInTheDocument();
  });

  it('shortens a long closest sentence until the whole passage is asked for', async () => {
    const long = `Suction grippers hold boxes ${'very firmly and '.repeat(40)}well.`;
    show(undefined, { citations: [{ ...citations[0], passages: [passage('chk:pdf/grippers:0001', long, null)] }] });
    const mark = () => note(1).querySelector('mark')?.textContent ?? '';
    expect(mark().length).toBeLessThan(410);
    expect(mark()).toMatch(/ …$/);
    await userEvent.setup().click(within(note(1)).getByRole('button', { name: 'Whole passage' }));
    expect(mark()).toBe(long);
  });

  it.each([
    // [the passage, its text, what is shown of it]
    ['chk:pdf/grippers:0001', 'not every suction gripper holds smooth boxes.', '…not every suction gripper holds smooth boxes.'],
    ['chk:pdf/grippers:0001', '83 suction grippers hold smooth boxes.', '…83 suction grippers hold smooth boxes.'],
    ['chk:pdf/grippers:0001', 'Well then. All suction grippers hold smooth boxes.', 'All suction grippers hold smooth boxes.'],
    ['chk:pdf/grippers:0001', 'no foam cups.', '…no foam cups.'], // nothing close, so unmarked
    ['chk:pdf/grippers:0000', 'all suction grippers hold smooth boxes.', 'all suction grippers hold smooth boxes.'],
    ['chk:pdf/grippers:0000', 'no foam cups.', 'no foam cups.'],
    ['src:pdf/grippers', 'all suction grippers hold smooth boxes.', 'all suction grippers hold smooth boxes.'],
  ])('says where a passage starts inside its source, and leaves no word out: %s, %s', async (id, text, shown) => {
    show(`Suction grippers hold smooth boxes [[${id}]].`, {
      citations: [{ ...citations[0], passages: [passage(id, text, null)] }],
    });
    const quote = () => note(1).querySelector('blockquote')?.textContent;
    expect(quote()).toBe(shown);
    await userEvent.setup().click(within(note(1)).getByRole('button', { name: 'Whole passage' }));
    expect(quote()).toBe(text); // as it is stored
  });

  it('every number shows its own passage, again on a second press', async () => {
    const user = userEvent.setup();
    show();
    for (const number of [1, 2, 3]) {
      await user.click(marker(number));
      expect(note(number)).toHaveFocus();
      expect(note(number)).toHaveClass('is-lit');
    }
    expect(document.querySelectorAll('.is-lit')).toHaveLength(1);
    await user.click(marker(3));
    marker(3).focus();
    await user.click(marker(3));
    expect(note(3)).toHaveFocus();
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledTimes(5);
  });

  it('goes back from a passage to its place in the text', async () => {
    const user = userEvent.setup();
    show();
    marker(2).focus();
    await user.keyboard('{Enter}');
    await user.click(within(note(2)).getByRole('button', { name: 'Back to the text from passage 2' }));
    expect(marker(2)).toHaveFocus();
  });

  it('marks the closest sentence, and shows the whole passage on request', async () => {
    const user = userEvent.setup();
    show();
    expect(note(1).querySelector('mark')).toHaveTextContent('Suction grippers hold smooth boxes.');
    expect(note(1)).not.toHaveTextContent('Unrelated opening.');
    expect(note(2).querySelector('mark')).toBeNull(); // nothing close: the start, unmarked
    expect(note(2)).toHaveTextContent('ried it. Try foam.');
    await user.click(within(note(1)).getByRole('button', { name: 'Whole passage' }));
    expect(note(1)).toHaveTextContent('Unrelated opening. Suction grippers hold smooth boxes. The end of it.');
  });

  it('opens the source of a passage at the sentence marked beside the answer', async () => {
    show();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Open All About Grippers, pp. 3–4' }));
    expect(onOpen).toHaveBeenLastCalledWith('src:pdf/grippers', {
      text: citations[0].passages?.[0].text,
      quote: 'Suction grippers hold smooth boxes.',
      page: 3,
    });
    await userEvent.setup().click(screen.getByRole('button', { name: 'Open Ideas' }));
    expect(onOpen).toHaveBeenLastCalledWith('src:note/ideas', { text: 'ried it. Try foam.', quote: '', page: null });
  });

  it('asks once whether the passages changed, when the reader turns to them', async () => {
    const fetchSpy = respond([
      { node_id: 'chk:pdf/grippers:0001', status: 'changed' },
      { node_id: 'src:note/ideas', status: 'removed' },
    ]);
    const user = userEvent.setup();
    show();
    expect(fetchSpy).not.toHaveBeenCalled();
    await user.click(marker(1));
    expect(await within(note(1)).findByText(/has changed since this answer/)).toBeInTheDocument();
    expect(within(note(2)).getByText('This passage is no longer in your library.')).toBeInTheDocument();
    await user.click(marker(2));
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(JSON.parse(String(fetchSpy.mock.calls[0][1]?.body)).passages).toEqual(
      ['chk:pdf/grippers:0001', 'src:note/ideas', 'chk:pdf/grippers:0002'].map((node_id) => ({
        node_id,
        text_sha256: 'a'.repeat(64),
      })),
    );
  });

  it('says when that check failed, and tries again the next time', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response('boom', { status: 500 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ results: [] })));
    const user = userEvent.setup();
    show();
    await user.click(marker(1));
    const failure = 'Could not check whether these passages changed.';
    expect(await screen.findByText(failure)).toBeInTheDocument();
    await user.click(marker(2));
    await waitFor(() => expect(screen.queryByText(failure)).not.toBeInTheDocument());
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('copies the answer with its references, and says so', async () => {
    const user = userEvent.setup();
    show('Boxes hold [[chk:pdf/grippers:0002]].');
    await user.click(screen.getByRole('button', { name: 'Copy with references' }));
    expect(await screen.findByText('Copied.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Copied.')).not.toBeInTheDocument(), { timeout: 3000 }); // can be copied again
    expect(await navigator.clipboard.readText()).toContain('Boxes hold[1].\n\nReferences\n[1] All About Grippers, p. 5');
    vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('denied'));
    await user.click(screen.getByRole('button', { name: 'Copy with references' }));
    expect(await screen.findByText('Your browser did not allow copying.')).toBeInTheDocument();
  });

  it('says which passages are my own words, and opens a highlight at its words', async () => {
    const user = userEvent.setup();
    const highlight = { ...passage('src:pdf/grippers#highlight-3f', 'Foam. Cups fail on porous boxes', [5, 5]), note: 'Try foam cups' };
    const notes = passage('src:pdf/grippers#notes-0', 'Compare with our arm.', null);
    const week = { ...passage('chk:note/log:0003', 'Foam tore.', null), under: 'Thesis › Week 3' };
    show('Cups fail on porous boxes [[src:pdf/grippers#highlight-3f]]. B [[src:pdf/grippers#notes-0]]. C [[chk:note/log:0003]]. D [[chk:pdf/grippers:0002]].', {
      citations: [
        { ...citations[0], passages: [highlight, notes, citations[0].passages?.[1]] },
        { source_id: 'src:note/log', title: 'Log', excerpt: '', passages: [week] },
      ],
    });
    expect(within(note(1)).getByText('Your highlight')).toBeInTheDocument();
    expect(within(note(1)).getByText('Foam. Cups fail on porous boxes')).toBeInTheDocument(); // all its words
    expect(within(note(1)).getByText('Try foam cups')).toBeInTheDocument();
    expect(within(note(2)).getByText('Your notes on this paper')).toBeInTheDocument();
    expect(within(note(3)).getByText('Your note, Thesis › Week 3')).toBeInTheDocument();
    expect(within(note(4)).queryByText(/^Your/)).not.toBeInTheDocument();

    await user.click(within(note(1)).getByRole('button', { name: /^Open/ }));
    expect(onOpen).toHaveBeenLastCalledWith('src:pdf/grippers', { text: 'Foam. Cups fail on porous boxes', quote: '', page: 5 });
    await user.click(within(note(2)).getByRole('button', { name: /^Open/ }));
    expect(onOpen).toHaveBeenLastCalledWith('src:pdf/grippers', undefined);

    // A reader of the copy must not take my words for the paper's.
    await user.click(screen.getByRole('button', { name: 'Copy with references' }));
    const copied = await navigator.clipboard.readText();
    expect(copied).toContain('[1] Your highlight: All About Grippers, p. 5');
    expect(copied).toContain('[2] Your notes on this paper: All About Grippers');
    expect(copied).toContain('[3] Your note, Thesis › Week 3: Log');
    expect(copied).toContain('[4] All About Grippers, p. 5');
  });

  it('shows no notes for an answer without sources', () => {
    show('Fact.', { citations: [] });
    expect(screen.queryByRole('complementary', { name: 'Passages cited' })).not.toBeInTheDocument();
  });

  it('says what an entry of the notebook is, how it stood, and that it changed since', async () => {
    const id = 'chk:entry/abc:0000';
    const under = 'decision, taken back, written down on 3 October 2026';
    respond([{ node_id: id, status: 'changed' }]);
    show(`Not any more, by the paper on boxes [[${id}]].`, {
      citations: [{ source_id: 'src:entry/abc', title: 'Use foam', excerpt: '', passages: [{ ...passage(id, 'Use foam\nIt tore on box 9.\nIt rests on:\n- paper “Boxes”', null), under }] }],
    });
    const user = userEvent.setup();
    await user.click(marker(1));
    expect(note(1)).toHaveTextContent(`Your ${under}`);
    expect(note(1).querySelector('blockquote')?.textContent).toBe('Use foam\nIt tore on box 9.');
    await user.click(within(note(1)).getByRole('button', { name: 'Whole passage' }));
    expect(note(1).querySelector('blockquote')).toHaveTextContent('It rests on: - paper “Boxes”');
    expect(await within(note(1)).findByText('You changed this entry since this answer. Open it to see how it stands now.')).toBeInTheDocument();
    await user.click(within(note(1)).getByRole('button', { name: 'Open Use foam' }));
    expect(onOpen.mock.lastCall?.[0]).toBe('src:entry/abc');
  });
});
