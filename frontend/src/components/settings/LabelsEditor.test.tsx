import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import type { ApiLabel, ApiLabels } from '../../api/client';
import { DEFAULT_LABELS, tagsOf } from '../../hooks/useLabels';
import { forgetNotes } from '../paper/useNotes';
import { LabelsEditor } from './LabelsEditor';

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

/** The editor on a server that keeps what it is sent. */
function open(path = '/settings', change: (labels: ApiLabels) => void = () => undefined, wait: () => Promise<void> | undefined = () => undefined) {
  const labels = structuredClone(DEFAULT_LABELS);
  change(labels);
  const calls: [string, unknown][] = [];
  const refuse: { with?: () => Response | Promise<Response> } = {};
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET';
      if (method === 'GET') {
        await wait();
        return json(labels);
      }
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      calls.push([`${method} ${url}`, body]);
      if (refuse.with) {
        return refuse.with();
      }
      const [, of, id] = /^\/api\/labels\/(\w+)\/?([^?]*)/.exec(url) as unknown as [string, keyof ApiLabels, string];
      const list = labels[of];
      const at = list.findIndex((label) => label.id === id);
      if (method === 'POST') {
        list.push({ id: 'new', used: 0, ...body });
      } else if (method === 'DELETE') {
        list.splice(at, 1);
      } else {
        const { place = at, ...rest } = body;
        const [label] = list.splice(at, 1);
        list.splice(place, 0, { ...label, ...rest } as ApiLabel);
      }
      return json({ id });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <LabelsEditor isOpen />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const names = () => within(screen.getByRole('list')).getAllByRole('textbox').map((field) => (field as HTMLInputElement).value);
  return { calls, client, labels, refuse, names, user: userEvent.setup() };
}
const field = (name: string, one = 'category') => screen.findByRole('textbox', { name: `Name of the ${one} ${name}` });
const button = (name: string) => screen.getByRole('button', { name });

afterEach(() => {
  forgetNotes('template/meeting');
  vi.unstubAllGlobals();
});

describe('Categories and statuses (step 66a-3)', () => {
  it('renames on Enter or when the field is left, once, and goes back on Escape', async () => {
    const { calls, names, user } = open();
    await user.type(await field('Method'), ' used{Enter}');
    await waitFor(() => expect(names()[1]).toBe('Method used'));
    expect(screen.getByRole('status')).toHaveTextContent('Renamed to “Method used”.');
    await user.clear(await field('Result'));
    await user.type(await field('Result'), 'Finding');
    await user.tab();
    await waitFor(() => expect(names()[2]).toBe('Finding'));
    await user.type(await field('Important'), 'x{Escape}');
    await user.clear(await field('Limitation')); // no name is no change
    await user.tab();
    expect(names()).toEqual(['Important', 'Method used', 'Finding', 'Limitation']);
    expect(calls).toEqual([
      ['PATCH /api/labels/highlight/method', { name: 'Method used' }],
      ['PATCH /api/labels/highlight/result', { name: 'Finding' }],
    ]);
  });

  it('adds a category in a colour that is still free', async () => {
    const { calls, names, user } = open();
    await field('Method');
    expect(button('Add')).toBeDisabled();
    await user.type(screen.getByRole('textbox', { name: 'New category' }), ' To cite {Enter}');
    await waitFor(() => expect(names()).toContain('To cite'));
    expect(calls).toEqual([['POST /api/labels/highlight', { name: 'To cite', colour: 'teal' }]]);
    expect(screen.getByRole('textbox', { name: 'New category' })).toHaveValue('');
  });

  it('says why a name is refused, and keeps what was typed', async () => {
    const { refuse, user } = open();
    refuse.with = () => json({ detail: 'There is one with the name “Method” already.' }, 422);
    await field('Method');
    await user.type(screen.getByRole('textbox', { name: 'New category' }), 'method{Enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent('Not saved: There is one with the name “Method” already.');
    expect(screen.getByRole('textbox', { name: 'New category' })).toHaveValue('method');
  });

  it('changes a colour, by its name too', async () => {
    const { calls, user } = open();
    await field('Method');
    await user.click(button('Colour of Method: purple'));
    const colours = within(screen.getByRole('group', { name: 'Colours for Method' }));
    expect(colours.getByRole('button', { name: 'purple' })).toHaveAttribute('aria-pressed', 'true');
    await user.click(colours.getByRole('button', { name: 'brown' }));
    expect(await screen.findByRole('button', { name: 'Colour of Method: brown' })).toBeInTheDocument();
    expect(calls).toEqual([['PATCH /api/labels/highlight/method', { colour: 'brown' }]]);
  });

  it('moves one up and down, and leaves the focus on the button', async () => {
    const { calls, names, user } = open();
    await field('Method');
    await user.click(button('Move Method up'));
    await waitFor(() => expect(names().slice(0, 2)).toEqual(['Method', 'Important']));
    expect(screen.getByRole('status')).toHaveTextContent('“Method” is 1 of 4 now.');
    expect(button('Move Method up')).toHaveFocus();
    expect(button('Move Method up')).toHaveAttribute('aria-disabled', 'true');
    await user.click(button('Move Method up')); // it is the first already
    expect(calls).toEqual([['PATCH /api/labels/highlight/method', { place: 0 }]]);
  });

  it('removes one that nothing has at once, and asks where the others go', async () => {
    const { calls, names, user } = open('/settings', ({ highlight }) => (highlight[0].used = 12));
    await field('Method');
    await user.click(button('Remove Method'));
    await waitFor(() => expect(names()).toEqual(['Important', 'Result', 'Limitation']));
    expect(screen.getByRole('list')).toHaveFocus();

    await user.click(button('Remove Important'));
    const choice = screen.getByRole('combobox', { name: '12 highlights have it. Move them to' });
    expect(within(choice).queryByRole('option', { name: 'Important' })).not.toBeInTheDocument();
    expect(button('Remove')).toBeDisabled();
    expect(calls).toHaveLength(1);
    await user.selectOptions(choice, 'Result');
    await user.click(button('Remove'));
    await waitFor(() => expect(names()).toEqual(['Result', 'Limitation']));
    expect(calls[1][0]).toBe('DELETE /api/labels/highlight/important?to=result');
  });

  it('can leave papers without a reading status, and a list empty', async () => {
    const { calls, user } = open('/settings?list=reading', (labels) => {
      labels.reading = [{ id: 'read', name: 'Read', used: 1 }];
    });
    await field('Read', 'reading status');
    await user.click(button('Remove Read'));
    await user.selectOptions(screen.getByRole('combobox', { name: '1 paper has it. Move it to' }), 'None');
    await user.click(button('Remove'));
    await waitFor(() => expect(screen.queryByRole('listitem')).not.toBeInTheDocument());
    expect(calls).toEqual([['DELETE /api/labels/reading/read?to=', null]]);
    expect(screen.getByRole('textbox', { name: 'New reading status' })).toBeInTheDocument();
  });

  it('opens the list that was asked for, and gives a new status its meaning', async () => {
    const { calls, user } = open('/settings?list=decision');
    expect(await field('To decide', 'status')).toBeInTheDocument();
    expect(button('Decisions')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('heading', { name: 'Categories, statuses and templates' })).toHaveFocus();
    expect(screen.queryByRole('button', { name: /Colour/ })).not.toBeInTheDocument();
    expect(screen.getByText('counts as dropped')).toBeInTheDocument();
    await user.type(screen.getByRole('textbox', { name: 'New status' }), 'Final');
    await user.selectOptions(screen.getByRole('combobox', { name: 'Counts as' }), 'Done');
    await user.click(button('Add'));
    await waitFor(() => expect(calls).toEqual([['POST /api/labels/decision', { name: 'Final', means: 'done' }]]));
  });

  it('sends one change at a time: a second press counts from what is shown', async () => {
    const { calls, refuse, user } = open();
    await field('Method');
    let answer: (reply: Response) => void = () => undefined;
    refuse.with = () => new Promise<Response>((resolve) => (answer = resolve));
    await user.dblClick(button('Move Important down'));
    expect(calls).toHaveLength(1);
    answer(json({}));
  });

  it('drops no name that is written while another change is being saved', async () => {
    const { calls, names, refuse, user } = open();
    const method = await field('Method');
    let answer: () => void = () => undefined;
    refuse.with = () => new Promise<Response>((resolve) => (answer = () => resolve(json({}))));
    await user.type(method, ' used{Enter}');
    await user.type(await field('Result'), ' found');
    await user.click(button('Remove Limitation')); // which leaves the field
    expect(names()).toEqual(['Important', 'Method used', 'Result found', 'Limitation']); // not back to the old ones
    refuse.with = undefined;
    answer();
    await waitFor(() => expect(names()).toEqual(['Important', 'Method', 'Result found']));
    expect(calls.map(([call]) => call)).toEqual([
      'PATCH /api/labels/highlight/method', // once, though the field was left after Enter
      'PATCH /api/labels/highlight/result',
      'DELETE /api/labels/highlight/limitation',
    ]);
  });

  it('keeps a refused name in its field, and says so when another list is open by then', async () => {
    const { refuse, user } = open();
    refuse.with = () => json({ detail: 'There is one with the name “Result” already.' }, 422);
    const method = await field('Method');
    await user.clear(method);
    await user.type(method, 'Result{Enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent('Not saved: There is one with the name “Result” already.');
    expect(method).toHaveValue('Result');
    await user.type(method, 's');
    await user.click(button('Ideas')); // the field is left, so it is sent
    expect(await screen.findByRole('alert')).toHaveTextContent('Not saved');
  });

  it('forgets in another list what was about to be removed in this one', async () => {
    const { user } = open('/settings?list=question', (labels) => {
      labels.question[2].used = 2;
      labels.idea[2].used = 3; // the same ID
    });
    await field('Answered', 'status');
    await user.click(button('Remove Dropped'));
    await user.selectOptions(screen.getByRole('combobox', { name: /Move them to/ }), 'Answered');
    await user.click(button('Ideas'));
    expect(await field('Worked', 'status')).toBeInTheDocument();
    expect(screen.queryByRole('combobox', { name: /Move them to/ })).not.toBeInTheDocument();
  });

  it('opens on the first list when the address names none', async () => {
    open('/settings?list=constructor');
    expect(await field('Method')).toBeInTheDocument();
  });

  it('adds one once, however often Enter is pressed', async () => {
    const { calls, refuse, user } = open();
    await field('Method');
    let answer: () => void = () => undefined;
    refuse.with = () => new Promise<Response>((resolve) => (answer = () => resolve(json({}))));
    const typed = screen.getByRole('textbox', { name: 'New category' });
    await user.type(typed, 'To cite{Enter}{Enter}');
    answer();
    await waitFor(() => expect(typed).toHaveValue(''));
    await user.type(typed, 'Next{Enter}'); // the first is done
    expect(calls.map(([, body]) => (body as { name: string }).name)).toEqual(['To cite', 'Next']);
    answer();
  });

  it('waits for the end of a word that is being composed', async () => {
    const { calls } = open();
    const method = await field('Method');
    fireEvent.change(method, { target: { value: 'ほう' } });
    fireEvent.keyDown(method, { key: 'Enter', isComposing: true });
    fireEvent.change(method, { target: { value: '方法' } });
    fireEvent.keyDown(method, { key: 'Enter' });
    expect(await field('方法')).toBeInTheDocument();
    expect(calls.map(([, body]) => body)).toEqual([{ name: '方法' }]);
  });
});

describe('The letters in the margin', () => {
  const tags = (...names: string[]) => Object.values(tagsOf(names.map((name, index) => ({ id: String(index), name, used: 0 }))));
  it('are the first ones, and two where categories begin alike', () => {
    expect(tags('Important', 'Method', 'Result', 'Limitation')).toEqual(['I', 'M', 'R', 'L']);
    expect(tags('Method', 'Model', 'metric')).toEqual(['M', 'Mo', 'Me']);
    expect(tags('To cite', 'To check')).toEqual(['T', 'To']);
    expect(tags('A', 'a.', '📌 Pin', 'ß')).toEqual(['A', 'A.', '📌', 'S']);
    expect(tags('AA', 'A A', 'A')).toHaveLength(3);
  });

  it('shows a new name though the text of the template is saved while the list is asked for', async () => {
    let slow: Promise<void> | undefined;
    const { labels, user } = open(
      '/settings?list=template',
      (all) => all.template.push({ id: 'meeting', name: 'Meeting', used: 0, text: '# Meeting' }),
      () => slow,
    );
    await user.click(await screen.findByRole('button', { name: 'Text of Meeting' }));
    let answer = () => {};
    slow = new Promise((resolve) => (answer = resolve));
    const name = await field('Meeting', 'template');
    fireEvent.change(name, { target: { value: 'Lecture' } });
    fireEvent.blur(name);
    await screen.findByText('Renamed to “Lecture”.'); // and the list is asked for again
    const text = screen.getByRole('textbox', { name: /Text of the template/ });
    fireEvent.change(text, { target: { value: '# Talk' } });
    fireEvent.blur(text);
    await waitFor(() => expect(labels.template[0].text).toBe('# Talk'));
    slow = undefined;
    answer();
    expect(await field('Lecture', 'template')).toBeInTheDocument();
  });

  it('says what is not saved of a template that was removed in another window', async () => {
    const { client, labels, refuse, user } = open('/settings?list=template', (all) =>
      all.template.push({ id: 'meeting', name: 'Meeting', used: 0, text: '# Meeting' }),
    );
    await user.click(await screen.findByRole('button', { name: 'Text of Meeting' }));
    const text = screen.getByRole('textbox', { name: 'Text of the template Meeting' });
    labels.template.length = 0;
    refuse.with = () => json({ detail: 'This template was removed. Choose another one.' }, 404);
    fireEvent.change(text, { target: { value: '# Talk' } });
    fireEvent.blur(text);
    void client.invalidateQueries();
    expect(await screen.findByText(/The text of your template “Talk” is not saved: This template was removed/)).toBeInTheDocument();
    expect(screen.getByText('# Talk')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy it' })).toBeInTheDocument();
  });

  it('changes, adds and removes templates for notes (step 72d)', async () => {
    const { calls, refuse, names, user } = open('/settings?list=template', (labels) =>
      labels.template.push({ id: 'meeting', name: 'Meeting', used: 0, text: '# Meeting' }),
    );
    await field('Meeting', 'template');
    expect(screen.queryByText('not used')).not.toBeInTheDocument();
    const text = () => screen.getByRole('textbox', { name: 'Text of the template Meeting' });
    await user.click(button('Text of Meeting'));
    expect(text()).toHaveFocus();
    fireEvent.change(text(), { target: { value: '# Talk {date}' } });
    refuse.with = () => json({ detail: 'Busy.' }, 503);
    await user.click(button('Ideas')); // leaves the field and the list
    await waitFor(() => expect(calls).toHaveLength(1));
    await user.click(button('Templates'));
    await waitFor(() => expect(calls).toHaveLength(2)); // tried again by itself
    // Still there, open and with the reason, and asked about before the page goes.
    expect(await screen.findByText(/Not saved: Busy\./)).toBeInTheDocument();
    expect(text()).toHaveValue('# Talk {date}');
    expect(fireEvent(window, new Event('beforeunload', { cancelable: true }))).toBe(false);
    // Another window changed it meanwhile: both stay.
    refuse.with = () => json({ detail: 'This was changed in another window.' }, 409);
    await user.click(await screen.findByRole('button', { name: 'Try again' }));
    refuse.with = undefined;
    await user.click(await screen.findByRole('button', { name: 'Keep both' }));
    expect(await screen.findByText('Saved')).toBeInTheDocument();
    expect(calls[calls.length - 1]).toEqual([
      'PATCH /api/labels/template/meeting',
      { text: '# Meeting\n\n# Talk {date}', text_before: '# Meeting' },
    ]);
    expect(fireEvent(window, new Event('beforeunload', { cancelable: true }))).toBe(true);
    const sent = calls.length;
    fireEvent.blur(text());
    expect(calls).toHaveLength(sent); // nothing new

    await user.type(screen.getByRole('textbox', { name: 'New template' }), 'Diary{Enter}');
    await waitFor(() => expect(names()).toContain('Diary'));
    expect(calls[calls.length - 1]).toEqual(['POST /api/labels/template', { name: 'Diary', text: '# Diary {date}\n\n' }]);

    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    try {
      await user.click(button('Remove Diary'));
      expect(names()).toContain('Diary');
      await user.click(button('Remove Diary'));
      await waitFor(() => expect(names()).not.toContain('Diary'));
    } finally {
      confirm.mockRestore();
    }
  });
});
