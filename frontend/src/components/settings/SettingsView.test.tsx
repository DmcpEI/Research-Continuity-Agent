import type { ReactNode } from 'react';
import { onlineManager, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { makeQueryClient } from '../../queryClient';
import { useStatus } from '../../hooks/useStatus';
import { keepAliveValue, SettingsView } from './SettingsView';

const SETTINGS = {
  answer_length: 'balanced',
  facts_check_enabled: true,
  llm_keep_alive: '1m',
  enable_filesystem_tools: true,
  enable_downloads: true,
  backend: 'ollama',
  files_folder: '/work',
  data_folder: '/work/.rca',
};
const option = (name: string) => ({ name, recommended: true, score: 1, reasons: [] });
const paper = (id: string, extra: object = {}) => ({ id: `src:pdf/${id}`, title: `Paper ${id}`, kind: 'paper', ...extra });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

type Server = {
  settings?: object;
  sources?: object[];
  /** Replies before the server below does; undefined leaves it to that. */
  shown?: ReactNode;
  answer?: (call: string, body: Record<string, unknown>) => Response | Promise<Response> | undefined;
};

/** The page on a server that keeps what it is sent. */
function show({ settings = {}, sources = [], shown, answer }: Server = {}) {
  let kept: Record<string, unknown> = { ...SETTINGS, ...settings };
  const model = { answers: 'fast', tasks: 'fast' };
  const calls: { call: string; body: Record<string, unknown> }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const call = `${init?.method ?? 'GET'} ${url}`;
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      calls.push({ call, body });
      const own = await answer?.(call, body);
      if (own) {
        return own;
      }
      switch (call) {
        case 'PATCH /api/settings':
          kept = { ...kept, ...body };
          return json(kept);
        case 'GET /api/settings':
          return json(kept);
        case 'GET /api/models':
          return json({ models: [], current: model.answers, recommended: [option('fast')], other: [option('big'), option('plain')] });
        case 'GET /api/agent/models':
          return json({ models: ['fast', 'big'], current: model.tasks });
        case 'POST /api/models/select':
          model.answers = body.model;
          return json(body);
        case 'POST /api/agent/models/select':
          model.tasks = body.model;
          return json(body);
        case 'GET /api/sources':
          return json(sources);
        default:
          return json({ ingest_status: 'updated' });
      }
    }),
  );
  const client = makeQueryClient();
  client.setDefaultOptions({ ...client.getDefaultOptions(), queries: { ...client.getDefaultOptions().queries, retry: false } });
  const page = (isOpen: boolean) => (
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SettingsView isOpen={isOpen} />
        {shown}
      </MemoryRouter>
    </QueryClientProvider>
  );
  const { rerender } = render(page(true));
  const sent = (call: string) => calls.filter((made) => made.call === call).map(({ body }) => body);
  return { sent, calls, user: userEvent.setup(), reopen: () => (rerender(page(false)), rerender(page(true))) };
}

const StatusReader = () => (useStatus(), null);

/** The row a control stands in, with its "Saved". */
const rowOf = (control: HTMLElement) => within(control.closest('.setting') as HTMLElement);

describe('Settings (step 62)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    onlineManager.setOnline(true);
  });

  it.each([
    ['Usual length', 'detailed', { answer_length: 'detailed' }],
    ['Keep the model in memory after an answer', '1800', { llm_keep_alive: 1800 }],
    ['Keep the model in memory after an answer', '-1', { llm_keep_alive: -1 }],
  ])('saves %s as %s at once, and says so beside it', async (label, value, body) => {
    const { sent, user } = show();
    const select = await screen.findByRole('combobox', { name: label });
    await user.selectOptions(select, value);
    expect(await rowOf(select).findByText('Saved')).toHaveAttribute('role', 'status');
    expect(select).toHaveValue(value);
    expect(sent('PATCH /api/settings')).toEqual([body]);
    expect(screen.getAllByText('Saved')).toHaveLength(1);
  });

  it.each([
    ['Check answers that admit a gap', 'facts_check_enabled'],
    ['Tasks may read files', 'enable_filesystem_tools'],
    ['RCA may download papers', 'enable_downloads'],
  ])('turns "%s" off and on again', async (label, name) => {
    const { sent, user } = show();
    const box = await screen.findByRole('checkbox', { name: label });
    expect(box).toBeChecked();
    await user.click(box);
    await rowOf(box).findByText('Saved');
    expect(box).not.toBeChecked();
    await user.click(box);
    await waitFor(() => expect(sent('PATCH /api/settings')).toEqual([{ [name]: false }, { [name]: true }]));
    expect(box).toBeChecked();
  });

  it('keeps the last of two quick changes', async () => {
    const { sent, user } = show();
    const box = await screen.findByRole('checkbox', { name: 'RCA may download papers' });
    await user.dblClick(box);
    await waitFor(() => expect(sent('PATCH /api/settings')).toHaveLength(2));
    await rowOf(box).findByText('Saved');
    expect(box).toBeChecked();
  });

  it('sends the second of two quick changes only after the first, so the last one is kept', async () => {
    const answers: ((reply: Response) => void)[] = [];
    const answer = (call: string) =>
      call.startsWith('PATCH') ? new Promise<Response>((done) => answers.push(done)) : undefined;
    const { sent, user } = show({ answer });
    const length = await screen.findByRole('combobox', { name: 'Usual length' });
    await user.selectOptions(length, 'concise');
    await user.selectOptions(length, 'detailed');
    expect(sent('PATCH /api/settings')).toEqual([{ answer_length: 'concise' }]);
    answers[0](json({}));
    await waitFor(() => expect(sent('PATCH /api/settings')).toHaveLength(2));
    expect(length).toHaveValue('detailed');
    answers[1](json({}));
  });

  it('sends two quick picks of a model one after the other too, and shows the last', async () => {
    const answers: ((reply: Response) => void)[] = [];
    const answer = (call: string) =>
      call === 'POST /api/agent/models/select' ? new Promise<Response>((done) => answers.push(done)) : undefined;
    const { sent, user } = show({ answer });
    const tasks = await screen.findByRole('combobox', { name: 'Model for tasks' });
    await within(tasks).findByRole('option', { name: 'big' });
    await user.selectOptions(tasks, 'big');
    await user.selectOptions(tasks, 'fast');
    expect(sent('POST /api/agent/models/select')).toEqual([{ model: 'big' }]);
    expect(tasks).toHaveValue('fast');
    answers[0](json({ detail: 'cannot call tools' }, 400));
    await waitFor(() => expect(sent('POST /api/agent/models/select')).toHaveLength(2));
    answers[1](json({}));
    await rowOf(tasks).findByText('Saved');
    expect(tasks).toHaveValue('fast');
  });

  it('goes on showing the last choice when an earlier one fails', async () => {
    const answers: ((reply: Response) => void)[] = [];
    const answer = (call: string) =>
      call.startsWith('PATCH') ? new Promise<Response>((done) => answers.push(done)) : undefined;
    const { sent, user } = show({ answer });
    const length = await screen.findByRole('combobox', { name: 'Usual length' });
    await user.selectOptions(length, 'concise');
    await user.selectOptions(length, 'detailed');
    answers[0](json({ detail: 'disk full' }, 507));
    await waitFor(() => expect(sent('PATCH /api/settings')).toHaveLength(2));
    expect(length).toHaveValue('detailed');
    answers[1](json({}));
  });

  it('puts back every control when none of several quick changes was saved', async () => {
    const answer = (call: string) => {
      if (call.startsWith('PATCH') || down) {
        down = true;
        throw new TypeError('Failed to fetch');
      }
      return undefined;
    };
    let down = false;
    show({ answer });
    const files = await screen.findByRole('checkbox', { name: 'Tasks may read files' });
    const downloads = screen.getByRole('checkbox', { name: 'RCA may download papers' });
    fireEvent.click(files);
    fireEvent.click(downloads);
    await rowOf(files).findByRole('alert');
    await rowOf(downloads).findByRole('alert');
    expect(files).toBeChecked();
    expect(downloads).toBeChecked();
  });

  it('works without internet, as RCA is on this computer', async () => {
    const { sent, user } = show();
    const box = await screen.findByRole('checkbox', { name: 'Tasks may read files' });
    onlineManager.setOnline(false);
    await user.click(box);
    await rowOf(box).findByText('Saved');
    expect(sent('PATCH /api/settings')).toHaveLength(1);
  });

  it('asks again for what the rest of the page shows after a change', async () => {
    const { calls, user } = show({ shown: <StatusReader /> });
    const count = (call: string) => calls.filter((made) => made.call === call).length;
    const length = await screen.findByRole('combobox', { name: 'Usual length' });
    await waitFor(() => expect(count('GET /api/status')).toBe(1));
    await user.selectOptions(length, 'concise');
    await waitFor(() => expect(count('GET /api/status')).toBe(2));
  });

  it('puts the control back and says why when a setting was not saved', async () => {
    const answer = (call: string) =>
      call.startsWith('PATCH') ? json({ detail: 'The setting could not be saved: disk full' }, 500) : undefined;
    const { user } = show({ answer });
    const box = await screen.findByRole('checkbox', { name: 'Tasks may read files' });
    await user.click(box);
    expect(await rowOf(box).findByRole('alert')).toHaveTextContent('Not saved: The setting could not be saved: disk full');
    expect(box).toBeChecked();
    expect(screen.queryByText('Saved')).not.toBeInTheDocument();
  });

  it('changes the two models apart, and offers only models with tools for tasks', async () => {
    const { sent, user } = show();
    const answers = await screen.findByRole('combobox', { name: 'Model for answers' });
    const tasks = screen.getByRole('combobox', { name: 'Model for tasks' });
    await within(answers).findByRole('option', { name: 'plain' });
    await within(tasks).findByRole('option', { name: 'big' });
    expect(within(tasks).queryByRole('option', { name: 'plain' })).not.toBeInTheDocument();
    await user.selectOptions(answers, 'plain');
    await rowOf(answers).findByText('Saved');
    await user.selectOptions(tasks, 'big');
    await rowOf(tasks).findByText('Saved');
    expect(answers).toHaveValue('plain');
    expect(tasks).toHaveValue('big');
    expect(sent('POST /api/models/select')).toEqual([{ model: 'plain' }]);
    expect(sent('POST /api/agent/models/select')).toEqual([{ model: 'big' }]);
  });

  it('goes back to the model in use when another is refused', async () => {
    const answer = (call: string) =>
      call === 'POST /api/agent/models/select' ? json({ detail: 'cannot call tools' }, 400) : undefined;
    const { user } = show({ answer });
    const tasks = await screen.findByRole('combobox', { name: 'Model for tasks' });
    await within(tasks).findByRole('option', { name: 'big' });
    await user.selectOptions(tasks, 'big');
    expect(await rowOf(tasks).findByRole('alert')).toHaveTextContent('big is not used: cannot call tools');
    expect(tasks).toHaveValue('fast');
  });

  it('shows a time the list does not have', async () => {
    expect([keepAliveValue('5m'), keepAliveValue(60), keepAliveValue('-5m'), keepAliveValue(-1)]).toEqual(['300', '60', '-1', '-1']);
    show({ settings: { llm_keep_alive: '1h30m' } });
    expect(await screen.findByRole('combobox', { name: /Keep the model/ })).toHaveDisplayValue('1h30m');
  });

  it('has no memory setting for a backend that does not take one', async () => {
    show({ settings: { backend: 'openai_compatible' } });
    await screen.findByRole('combobox', { name: 'Usual length' });
    expect(screen.queryByRole('combobox', { name: /Keep the model/ })).not.toBeInTheDocument();
  });

  it('asks the server again each time it is opened', async () => {
    const { calls, reopen } = show();
    await screen.findByRole('combobox', { name: 'Usual length' });
    const asked = () => calls.filter(({ call }) => call === 'GET /api/settings').length;
    const before = asked();
    reopen();
    await waitFor(() => expect(asked()).toBeGreaterThan(before));
  });

  it('offers another try when the settings cannot be loaded', async () => {
    let up = false;
    show({ answer: (call) => (call === 'GET /api/settings' && !up ? json({}, 500) : undefined) });
    expect(await screen.findByRole('alert')).toHaveTextContent('The settings could not be loaded.');
    up = true;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('combobox', { name: 'Usual length' })).toBeInTheDocument();
  });

  it('says what is wrong in the library, and nothing when nothing is', async () => {
    show({ sources: [paper('a', { file_missing: true }), paper('b', { incomplete: true }), paper('c', { pages_without_text: 2 })] });
    expect(await screen.findByText(/^1 paper has lost its PDF/)).toBeInTheDocument();
    expect(screen.getByText(/^1 source was not added completely/)).toBeInTheDocument();
    expect(screen.getByText(/^1 paper has pages without text/)).toBeInTheDocument();
    expect(screen.queryByText('Nothing needs your attention.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /again$/ })).not.toBeInTheDocument();
  });

  it('reads old papers again one by one, stops when asked, and names what failed', async () => {
    const answers: ((reply: Response) => void)[] = [];
    const answer = (call: string) =>
      call === 'POST /api/sources/reread' ? new Promise<Response>((done) => answers.push(done)) : undefined;
    const old = ['a', 'b', 'c'].map((id) => paper(id, { outdated: true }));
    const { calls, sent, user } = show({ sources: [...old, paper('d')], answer });
    await user.click(await screen.findByRole('button', { name: 'Read 3 papers again' }));
    expect(await screen.findByText('Reading 1 of 3: Paper a')).toHaveFocus();
    expect(sent('POST /api/sources/reread')).toEqual([{ source_id: 'src:pdf/a' }]);
    answers[0](json({ detail: 'It is locked.' }, 422));
    await screen.findByText('Reading 2 of 3: Paper b');
    await user.click(screen.getByRole('button', { name: 'Stop' }));
    answers[1](json({ ingest_status: 'updated' }));
    expect(await screen.findByText('Stopped after reading 1 of 3 papers again.')).toBeInTheDocument();
    // What the library holds has changed.
    await waitFor(() => expect(calls.filter(({ call }) => call === 'GET /api/sources')).toHaveLength(2));
    expect(screen.getByRole('alert')).toHaveTextContent('Paper a: It is locked.');
    expect(sent('POST /api/sources/reread')).toHaveLength(2);
  });

  it('says when the server went away while papers were read again', async () => {
    const answer = (call: string) => {
      if (call === 'POST /api/sources/reread') {
        throw new TypeError('Failed to fetch');
      }
      return undefined;
    };
    const { user } = show({ sources: [paper('a', { outdated: true }), paper('b', { outdated: true })], answer });
    await user.click(await screen.findByRole('button', { name: 'Read 2 papers again' }));
    expect(await screen.findByText(/^Read 0 of 2 papers again\. RCA could not be reached for the rest\.$/)).toBeInTheDocument();
  });

  it('downloads a backup under the name the server gives it, or says why not', async () => {
    let full = true;
    const answer = (call: string) => {
      if (call !== 'GET /api/library/backup') {
        return undefined;
      }
      return full
        ? json({ detail: 'The backup could not be made: no space left' }, 507)
        : new Response('zip', { headers: { 'Content-Disposition': 'attachment; filename="rca-backup-2026-12-25.zip"' } });
    };
    const { user } = show({ answer });
    const saved: string[] = [];
    URL.createObjectURL = vi.fn(() => 'blob:x');
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(`${this.download} ${this.href}`);
    });
    const button = await screen.findByRole('button', { name: 'Download a backup' });
    await user.click(button);
    expect(await screen.findByText(/^No backup was made: .*no space left/)).toHaveAttribute('role', 'alert');
    full = false;
    await user.click(button);
    expect(await screen.findByText('Saved as rca-backup-2026-12-25.zip')).toBeInTheDocument();
    expect(saved).toEqual(['rca-backup-2026-12-25.zip blob:x']);
  });
});
