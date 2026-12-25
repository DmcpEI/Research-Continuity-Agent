import type { PropsWithChildren } from 'react';
import { LeftRail } from './LeftRail';
import { StatusBar } from './StatusBar';

export function AppShell({ children }: PropsWithChildren) {
  return (
    <div className="app-shell">
      <LeftRail />
      <main className="app-main">{children}</main>
      <StatusBar />
    </div>
  );
}
