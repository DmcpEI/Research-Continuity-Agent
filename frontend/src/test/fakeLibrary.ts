import type { ConversationChange, KeptConversation } from '../api/client';

type Kept = { id: string; role?: string };
type Row = { about: Record<string, unknown>; messages: Kept[]; isDeleted: boolean; deletion?: string };

/** The conversations of the server (rca/store/conversations.py), in memory behind `fetch`. */
export class FakeLibrary {
  rows = new Map<string, Row>();
  sent: { id: string; change: ConversationChange }[] = [];
  isStopped = false;
  refuses?: string;
  fails?: string;
  /** Called after a change or a deletion was kept and before the reply arrives. */
  afterKeep: () => void | Promise<void> = () => undefined;
  private version = 0;

  list(): KeptConversation[] {
    return [...this.rows]
      .filter(([, row]) => !row.isDeleted && row.messages.length > 0)
      .map(([id, { about, messages }]) => ({ id, about, messages }));
  }

  ids = (): Record<string, string[]> =>
    Object.fromEntries(this.list().map(({ id, messages }) => [id, messages.map((item) => (item as { id: string }).id)]));

  fetch = async (url: string, init: RequestInit = {}): Promise<Response> => {
    const reply = (status: number, body: unknown = {}, headers = {}) =>
      new Response(status === 304 ? null : JSON.stringify(body), { status, headers });
    await new Promise((resolve) => setTimeout(resolve, 1)); // never at once, as over the network
    if (this.isStopped) {
      throw new TypeError('Failed to fetch');
    }
    const etag = `"${this.version}"`;
    if (url === '/api/conversations') {
      const isSame = (init.headers as Record<string, string>)['If-None-Match'] === etag;
      return isSame ? reply(304) : reply(200, { conversations: this.list() }, { ETag: etag });
    }
    if (url.includes('%2F')) {
      return reply(404); // no route has a slash in its ID
    }
    const id = decodeURIComponent(url.replace('/api/conversations/', ''));
    if (id === this.fails) {
      return reply(500);
    }
    const row = this.rows.get(id);
    if (init.method === 'DELETE') {
      const { seen, key } = JSON.parse(String(init.body ?? 'null')) ?? { seen: row?.messages.map((item) => item.id) ?? [] };
      if (key && row?.deletion === key) {
        return reply(200, { before: etag, after: etag });
      }
      const there = row?.messages ?? [];
      const said = there.filter((item) => item.role !== 'system');
      const kept = said.filter((item, at) => said[at + 1]?.role === 'assistant' && !seen.includes(said[at + 1].id));
      const left = there.filter((item) => !seen.includes(item.id) || kept.includes(item));
      this.rows.set(id, left.length > 0 ? { ...row!, messages: left, deletion: key } : { about: {}, messages: [], isDeleted: true, deletion: key });
    } else {
      const change = JSON.parse(String(init.body)) as ConversationChange;
      this.sent.push({ id, change });
      if (id === this.refuses) {
        return reply(422);
      }
      if (row?.isDeleted && change.is_old) {
        return reply(410);
      }
      const known = row && !row.isDeleted ? row : undefined;
      if (!known && !change.is_whole) {
        return reply(404);
      }
      const added = (change.messages ?? []) as Kept[];
      const before = known?.messages ?? [];
      const has = (list: { id: string }[], item: { id: string }) => list.some((other) => other.id === item.id);
      const turns = added.filter((item) => item.role !== 'system');
      const moved = turns.filter((item, at) =>
        item.role === 'user' ? turns[at + 1]?.role === 'assistant' : turns[at - 1]?.role === 'user',
      );
      const left = before.filter((item) => !change.removed?.includes(item.id) && (change.is_old || !has(moved, item)));
      this.rows.set(id, {
        about: known && (change.is_old || !change.about) ? known.about : { ...(known?.about.name ? { name: known.about.name } : {}), ...change.about! },
        messages: [...left, ...added.filter((item) => !has(left, item))],
        isDeleted: false,
        deletion: row?.deletion,
      });
    }
    this.version += 1;
    const after = `"${this.version}"`;
    await this.afterKeep();
    return reply(200, { before: etag, after });
  };
}
