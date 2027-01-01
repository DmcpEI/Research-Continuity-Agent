import { memo, useCallback, useEffect, useRef, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { Sidebar } from './components/shell/Sidebar';
import { HomeView } from './components/home/HomeView';
import { ChatView } from './components/chat/ChatView';
import { type LibraryActions, LibraryView } from './components/library/LibraryView';
import { NotebookView } from './components/notebook/NotebookView';
import { SettingsView } from './components/settings/SettingsView';
import { AgentView } from './components/agent/AgentView';
import { ConversationsContext, useConversations } from './hooks/useConversations';
import { useStatus } from './hooks/useStatus';

// Every answer changes the conversations; the other pages have nothing to redraw for it.
const Home = memo(HomeView);
const Library = memo(LibraryView);
const Notebook = memo(NotebookView);
const Tasks = memo(AgentView);
const Settings = memo(SettingsView);

const PAGES = ['/', '/home', '/library', '/notebook', '/agent', '/settings'];

const toLibrary = (paper: string | null) => (paper ? `/library?paper=${encodeURIComponent(paper)}` : '/library');

export default function App() {
  const { pathname, search } = useLocation();
  const { data: status } = useStatus();
  const chats = useConversations();
  const navigate = useNavigate();
  const library = useRef<LibraryActions>(null);
  // The paper whose page is open in the Library. It stays open under the other pages.
  const lastPaper = useRef<string | null>(null);
  if (pathname === '/library') {
    lastPaper.current = new URLSearchParams(search).get('paper') || null;
  }
  // The same for the one thing shown in the notebook.
  const lastItem = useRef<string | null>(null);
  const lastOutline = useRef<string | null>(null); // '' for the list of them
  if (pathname === '/notebook') {
    lastItem.current = new URLSearchParams(search).get('item') || null;
    lastOutline.current = new URLSearchParams(search).get('outline');
  }
  // And for the page for a meeting: the day it starts at.
  const lastMeeting = useRef<string | null>(null);
  if (pathname === '/home') {
    lastMeeting.current = new URLSearchParams(search).get('meeting');
  }
  const openPaper = useCallback((id: string | null) => navigate(toLibrary(id)), [navigate]);
  const openSource = useCallback((id: string) => {
    library.current?.open(id);
    document.getElementById('main')?.focus({ preventScroll: true });
  }, []);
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
    <ConversationsContext.Provider value={chats}>
    <div className="app">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <Sidebar
        chats={chats}
        homeAt={pathname === '/home' || !lastMeeting.current ? undefined : `/home?meeting=${encodeURIComponent(lastMeeting.current)}`}
        libraryAt={pathname === '/library' ? undefined : toLibrary(lastPaper.current)}
        notebookAt={pathname === '/notebook' || !lastOutline.current ? undefined : `/notebook?outline=${encodeURIComponent(lastOutline.current)}`}
        onPickerOpenChange={setPickerOpen}
        pickerOpen={pickerOpen}
      />
      <main id="main" tabIndex={-1}>
        <div className="page" hidden={pathname !== '/'}>
          <ChatView
            chats={chats}
            defaultAnswerLength={status?.answer_length}
            // The file chooser opens only within the press itself, so not from the page shown next.
            onAddDemo={() => {
              library.current?.addDemo();
              openPaper(null);
            }}
            onAddFiles={() => {
              library.current?.chooseFiles();
              openPaper(null);
            }}
            onOpenPaper={openPaper}
          />
        </div>
        <div className="page" hidden={pathname !== '/home'}>
          <Home isOpen={pathname === '/home'} meeting={lastMeeting.current} onOpenSource={openSource} />
        </div>
        <div className="page" hidden={pathname !== '/library'}>
          <Library
            actions={library}
            onOpenPaper={openPaper}
            onSourceRemoved={chats.forgetSource}
            paperId={lastPaper.current}
          />
        </div>
        <div className="page" hidden={pathname !== '/notebook'}>
          <Notebook isOpen={pathname === '/notebook'} itemId={lastItem.current} outlineId={lastOutline.current} onOpenPaper={openPaper} />
        </div>
        <div className="page" hidden={pathname !== '/agent'}>
          <Tasks onModelRefused={openPicker} />
        </div>
        <div className="page" hidden={pathname !== '/settings'}>
          <Settings isOpen={pathname === '/settings'} />
        </div>
      </main>
    </div>
    </ConversationsContext.Provider>
  );
}
