import type { ApiStatus } from '../../api/client';

export type StatusWarning = { label: string; detail: string };

/** What the sidebar says when the backend reports degraded operation. */
export function statusWarning(status: ApiStatus | undefined): StatusWarning | null {
  // API payloads are outside data: tolerate a non-array or non-string entries.
  const raw: unknown = status?.warnings;
  const warnings = Array.isArray(raw)
    ? raw.filter((warning): warning is string => typeof warning === 'string' && warning.trim() !== '')
    : [];
  if (warnings.length === 0) {
    return null;
  }
  const label = status?.vector_backend === 'json' ? 'Vector search degraded' : 'Something needs attention';
  return { label, detail: warnings.join('\n') };
}

/** One line on whether a question can be answered now. `unreachable`: the last status call failed. */
export function health(status: ApiStatus | undefined, unreachable: boolean): { ok: boolean; text: string } {
  if (unreachable) {
    return { ok: false, text: 'RCA is not answering. Is its server running?' };
  }
  if (!status) {
    return { ok: true, text: 'Connecting…' };
  }
  if (status.backend === 'ollama' && !status.ollama_connected) {
    return { ok: false, text: 'Ollama is not running, so RCA cannot answer.' };
  }
  return { ok: true, text: 'Ready' };
}
