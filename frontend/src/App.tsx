import { Navigate, useLocation } from 'react-router-dom';
import { AppShell } from './components/shell/AppShell';
import { ChatView } from './components/chat/ChatView';
import { LibraryView } from './components/library/LibraryView';
import { AgentView } from './components/agent/AgentView';
import { useStatus } from './hooks/useStatus';

export default function App() {
  const { pathname } = useLocation();
  const { data: status } = useStatus();

  if (pathname !== '/' && pathname !== '/library' && pathname !== '/agent') {
    return <Navigate to="/" replace />;
  }

  return (
    <AppShell>
      <div className={`app-route-pane ${pathname === '/' ? 'is-visible' : 'is-hidden'}`}>
        <ChatView defaultAnswerLength={status?.answer_length} />
      </div>
      <div className={`app-route-pane ${pathname === '/library' ? 'is-visible' : 'is-hidden'}`}>
        <LibraryView />
      </div>
      <div className={`app-route-pane ${pathname === '/agent' ? 'is-visible' : 'is-hidden'}`}>
        <AgentView />
      </div>
    </AppShell>
  );
}
