import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import type { NavigateFunction } from 'react-router-dom';
import { useState } from 'react';
import { useConversations } from '../../hooks/useConversations';
import { Sidebar } from './Sidebar';

let openPicker: () => void = () => undefined;
function Host() {
  const [open, setOpen] = useState(false);
  openPicker = () => act(() => setOpen(true)); // what the Tasks page does when a model is refused
  return <Sidebar chats={useConversations()} onPickerOpenChange={setOpen} pickerOpen={open} />;
}

const FALLBACK_MESSAGE = 'VectorStore using JSON fallback after Chroma failure: RuntimeError: down';

function renderWithStatus(status: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const body = url === '/api/status' ? status : { models: [], recommended: [], other: [], current: '' };
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/library']}>
        <Host />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const baseStatus = { papers: 1, chunks: 2, backend: 'ollama', model: 'gemma3:12b', ollama_connected: true };

describe('Sidebar vector-store warning', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows a degraded badge with the backend message when the API reports a fallback', async () => {
    renderWithStatus({ ...baseStatus, vector_backend: 'json', warnings: [FALLBACK_MESSAGE] });

    const summary = await screen.findByText('Vector search degraded');
    // Native disclosure: keyboard/touch reachable, full message available on expand.
    expect(summary.tagName).toBe('SUMMARY');
    expect(screen.getByText(FALLBACK_MESSAGE)).toBeInTheDocument();
    // Badge sits inside the polite live region, which has no aria-label override.
    const region = summary.closest('[role=status]') as HTMLElement;
    expect(region).toContainElement(summary);
    expect(region).not.toHaveAttribute('aria-label');
  });

  it('shows no badge when the API reports no warnings', async () => {
    renderWithStatus({ ...baseStatus, vector_backend: 'chroma', warnings: [] });
    expect(await screen.findByText('Ready')).toBeInTheDocument();
    expect(screen.queryByRole('group')).not.toBeInTheDocument(); // no <details>
  });

  it('shows no badge for an older API without the new fields', async () => {
    renderWithStatus(baseStatus);
    expect(await screen.findByText('Ready')).toBeInTheDocument();
    expect(screen.queryByRole('group')).not.toBeInTheDocument(); // no <details>
  });
});

describe('Sidebar agent model picker', () => {
  const NOT_CAPABLE = 'Selected model is not tool-calling capable for agent mode';
  let selectCalls: string[] = [];

  function renderAgentRoute() {
    selectCalls = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === '/api/agent/models/select') {
          selectCalls.push(JSON.parse(String(init?.body)).model);
          return new Response(JSON.stringify({ detail: NOT_CAPABLE }), { status: 400 });
        }
        const bodies: Record<string, unknown> = {
          '/api/status': { ...baseStatus, warnings: [] },
          '/api/agent/models': { models: ['qwen3.5:4b', 'gemma3:12b'], current: 'qwen3.5:4b', current_capable: true },
          '/api/agent/status': { model: 'qwen3.5:4b', tool_calling_capable: true, backend: 'ollama', ollama_connected: true },
          '/api/models': {
            models: ['qwen3.5:4b', 'gemma3:12b'],
            current: 'qwen3.5:4b',
            recommended: [
              { name: 'qwen3.5:4b', recommended: true, score: 30, reasons: [] },
              { name: 'gemma3:12b', recommended: true, score: 30, reasons: [] },
            ],
            other: [],
          },
        };
        return new Response(JSON.stringify(bodies[url] ?? {}), { status: 200 });
      }),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/agent']}>
          <Host />
          <NavigateGrabber />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  let navigate: NavigateFunction = () => undefined;
  function NavigateGrabber() {
    navigate = useNavigate();
    return null;
  }

  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it('opens on request and shows why a model was refused', async () => {
    renderAgentRoute();
    await screen.findByText('qwen3.5:4b');
    openPicker();
    const option = await screen.findByRole('button', { name: 'gemma3:12b' });
    option.click();
    expect(await screen.findByText(`gemma3:12b: ${NOT_CAPABLE}`)).toBeInTheDocument();
  });

  it('closes when a new question takes the focus', async () => {
    renderAgentRoute();
    act(() => navigate('/'));
    openPicker();
    const picker = screen.getByRole('button', { expanded: true });
    act(() => screen.getByRole('button', { name: 'New question' }).click()); // as the keyboard does it
    expect(picker).toHaveAttribute('aria-expanded', 'false');
  });

  it('forgets a refusal when the route changes', async () => {
    renderAgentRoute();
    await screen.findByText('qwen3.5:4b');
    openPicker();
    (await screen.findByRole('button', { name: 'gemma3:12b' })).click();
    await screen.findByText(`gemma3:12b: ${NOT_CAPABLE}`);
    act(() => navigate('/'));
    act(() => navigate('/agent'));
    openPicker();
    await screen.findByRole('button', { name: 'gemma3:12b' });
    expect(screen.queryByText(`gemma3:12b: ${NOT_CAPABLE}`)).not.toBeInTheDocument();
  });
});

describe('Sidebar agent model (step 62)', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  it('shows what the server keeps, and does not put back a choice an earlier version left here', async () => {
    const selects: string[] = [];
    let serverModel = 'qwen3.5:4b';
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url === '/api/agent/models/select') {
          selects.push(url);
        }
        const bodies: Record<string, unknown> = {
          '/api/status': { ...baseStatus, warnings: [] },
          '/api/agent/models': { models: ['qwen3.5:4b', 'qwen3.5:9b'], current: serverModel, current_capable: true },
          '/api/models': { models: [], current: '', recommended: [], other: [] },
        };
        return new Response(JSON.stringify(bodies[url] ?? {}), { status: 200 });
      }),
    );
    window.localStorage.setItem('rca-current-agent-model', 'qwen3.5:9b');
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/agent']}>
          <Host />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText('qwen3.5:4b');
    serverModel = 'qwen3.5:9b'; // changed in another window
    await client.invalidateQueries();
    await screen.findByText('qwen3.5:9b');
    expect(selects).toEqual([]);
  });
});
