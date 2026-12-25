import { QueryClient } from '@tanstack/react-query';

/** RCA's server is on this computer: a browser that says it is offline can still reach it. By
 *  default every request would wait, without a word, until the internet is back. */
export const makeQueryClient = () =>
  new QueryClient({ defaultOptions: { queries: { networkMode: 'always' }, mutations: { networkMode: 'always' } } });
