import { memo, useCallback, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { Sidebar } from './components/shell/Sidebar';
import { ChatView } from './components/chat/ChatView';
import { LibraryView } from './components/library/LibraryView';
import { AgentView } from './components/agent/AgentView';
import { useConversations } from './hooks/useConversations';
import { useStatus } from './hooks/useStatus';

// Every answer changes the conversations; the other pages have nothing to redraw for it.
const Library = memo(LibraryView);
const Tasks = memo(AgentView);

export default function App() {
  const { pathname } = useLocation();
  const { data: status } = useStatus();
  const chats = useConversations();
  const [pickerOpen, setPickerOpen] = useState(false);
  const openPicker = useCallback(() => setPickerOpen(true), []);

  if (pathname !== '/' && pathname !== '/library' && pathname !== '/agent') {
    return <Navigate to="/" replace />;
  }

  // Hidden pages stay mounted, so a running question, an upload or a filter survives a visit elsewhere.
  return (
    <div className="app">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <Sidebar chats={chats} onPickerOpenChange={setPickerOpen} pickerOpen={pickerOpen} />
      <main id="main" tabIndex={-1}>
        <div className="page" hidden={pathname !== '/'}>
          <ChatView chats={chats} defaultAnswerLength={status?.answer_length} />
        </div>
        <div className="page" hidden={pathname !== '/library'}>
          <Library onSourceRemoved={chats.forgetSource} />
        </div>
        <div className="page" hidden={pathname !== '/agent'}>
          <Tasks onModelRefused={openPicker} />
        </div>
      </main>
    </div>
  );
}
