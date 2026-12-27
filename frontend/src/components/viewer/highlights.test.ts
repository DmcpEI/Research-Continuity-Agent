import { QueryClient } from '@tanstack/react-query';
import type { ApiHighlight, ApiHighlights } from '../../api/client';
import { highlightsKey, showHighlights, withHighlight } from './highlights';

const at = (id: string, page: number, word: number): ApiHighlight => ({
  id,
  kind: 'method',
  note: '',
  text: id,
  page,
  place: { first_page: page, first_word: word, last_page: page, last_word: word },
  created_at: '2026-12-26T10:00:00+00:00',
});
const KEY = highlightsKey('a');

describe('Showing what was kept of a highlight (step 66a-2)', () => {
  it('puts a new one in reading order, and counts them in the list of papers', async () => {
    const client = new QueryClient();
    client.setQueryData(KEY, { highlights: [at('first', 1, 5), at('last', 3, 0)], is_pdf_read: true });
    client.setQueryData(['sources'], [{ id: 'a', highlight_count: 2 }, { id: 'b', highlight_count: 1 }]);
    await showHighlights(client, 'a', withHighlight(at('new', 1, 9)));
    expect(client.getQueryData<ApiHighlights>(KEY)?.highlights.map(({ id }) => id)).toEqual(['first', 'new', 'last']);
    expect(client.getQueryData(['sources'])).toEqual([{ id: 'a', highlight_count: 3 }, { id: 'b', highlight_count: 1 }]);
  });

  it('is not undone by an answer that was on its way', async () => {
    const client = new QueryClient();
    client.setQueryData(KEY, { highlights: [], is_pdf_read: true });
    let answer = (_old: ApiHighlights) => undefined as void;
    const asked = client
      .fetchQuery({ queryKey: KEY, queryFn: () => new Promise<ApiHighlights>((resolve) => (answer = resolve)) })
      .catch(() => undefined);
    await showHighlights(client, 'a', withHighlight(at('new', 1, 0)));
    answer({ highlights: [], is_pdf_read: true });
    await asked;
    expect(client.getQueryData<ApiHighlights>(KEY)?.highlights).toHaveLength(1);
  });

  it('asks again for the list, and for the papers, when it had not come', async () => {
    const client = new QueryClient();
    client.setQueryData(['sources'], [{ id: 'a', highlight_count: 0 }]);
    const stale = vi.spyOn(client, 'invalidateQueries');
    await showHighlights(client, 'a', withHighlight(at('new', 1, 0)));
    expect(stale.mock.calls.map(([filter]) => filter?.queryKey)).toEqual([['notebook'], KEY, ['sources']]);
  });
});
