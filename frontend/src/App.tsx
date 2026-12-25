import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { Sidebar } from './components/shell/Sidebar';
import { ChatView } from './components/chat/ChatView';
import { type LibraryActions, LibraryView } from './components/library/LibraryView';
import { SettingsView } from './components/settings/SettingsView';
import { AgentView } from './components/agent/AgentView';
import { useConversations } from './hooks/useConversations';
import { useStatus } from './hooks/useStatus';

// Every answer changes the conversations; the other pages have nothing to redraw for it.
const Library = memo(LibraryView);
const Tasks = memo(AgentView);
const Settings = memo(SettingsView);

const PAGES = ['/', '/library', '/agent', '/settings'];

export default function App() {
  const { pathname } = useLocation();
  const { data: status } = useStatus();
  const chats = useConversations();
  const navigate = useNavigate();
  const library = useRef<LibraryActions>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  // A task can be refused after the user has gone to another page: that page's list stays shut.
  const onTasks = useRef(false);
  onTasks.current = pathname === '/agent';
  const openPicker = useCallback(() => setPickerOpen(onTasks.current), []);

  // A file dropped outside the Library would replace the app, and an answer on its way, with the file.
  useEffect(() => {
    const keepApp = (event: DragEvent) => {
      if (event.dataTransfer?.types.includes('Files')) {
        event.preventDefault();
      }
    };
    window.addEventListener('dragover', keepApp);
    window.addEventListener('drop', keepApp);
    return () => {
      window.removeEventListener('dragover', keepApp);
      window.removeEventListener('drop', keepApp);
    };
  }, []);

  if (!PAGES.includes(pathname)) {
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
          <ChatView
            chats={chats}
            defaultAnswerLength={status?.answer_length}
            // The file chooser opens only within the press itself, so not from the page shown next.
            onAddDemo={() => {
              library.current?.addDemo();
              navigate('/library');
            }}
            onAddFiles={() => {
              library.current?.chooseFiles();
              navigate('/library');
            }}
          />
        </div>
        <div className="page" hidden={pathname !== '/library'}>
          <Library actions={library} onSourceRemoved={chats.forgetSource} />
        </div>
        <div className="page" hidden={pathname !== '/agent'}>
          <Tasks onModelRefused={openPicker} />
        </div>
        <div className="page" hidden={pathname !== '/settings'}>
          <Settings isOpen={pathname === '/settings'} />
        </div>
      </main>
    </div>
  );
}
