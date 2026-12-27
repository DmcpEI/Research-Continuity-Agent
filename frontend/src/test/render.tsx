import type { ReactElement, ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render as renderBare } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

/** With a query client and a router, as the app has them: the pages of a paper ask for its highlights,
 * and those lead to the notebook. `hasRouter`: `ui` brings one of its own. */
export function render(ui: ReactElement, { hasRouter = false } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      {hasRouter ? children : <MemoryRouter>{children}</MemoryRouter>}
    </QueryClientProvider>
  );
  return renderBare(ui, { wrapper });
}
