import { flushSync } from 'react-dom';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import type { Conversations } from '../../hooks/useConversations';
import { useOffers } from '../../hooks/useOffers';
import { useStatus } from '../../hooks/useStatus';
import { ModelPicker } from './ModelPicker';
import { RecentQuestions } from './RecentQuestions';
import { health, statusWarning } from './statusWarning';

type SidebarProps = {
  chats: Conversations;
  pickerOpen: boolean;
  onPickerOpenChange: (open: boolean) => void;
  /** Where the Library was left: a paper open there is open again. */
  libraryAt?: string;
  /** The same for an outline open in the Notebook, and the page for a meeting on Home. */
  notebookAt?: string;
  homeAt?: string;
};

const PAGES = [
  { to: '/home', name: 'Home' },
  { to: '/', name: 'Ask' },
  { to: '/library', name: 'Library' },
  { to: '/notebook', name: 'Notebook' },
  { to: '/agent', name: 'Tasks' },
  { to: '/settings', name: 'Settings' },
];

export function Sidebar({ chats, pickerOpen, onPickerOpenChange, libraryAt, notebookAt, homeAt }: SidebarProps) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const { data: status, isError } = useStatus();
  const warning = statusWarning(status);
  const { ok, text } = health(status, isError);
  const offers = useOffers();
  const goToAsk = () => navigate('/');

  return (
    <aside aria-label="Sidebar" className="sidebar">
      <p className="sidebar-name">RCA</p>
      <nav aria-label="Pages">
        {PAGES.map(({ to, name }) => (
          <NavLink end key={to} to={(to === '/library' && libraryAt) || (to === '/notebook' && notebookAt) || (to === '/home' && homeAt) || to}>
            {name}
            {to === '/notebook' && offers.length > 0 ? (
              <span aria-label={`${offers.length} open ${offers.length === 1 ? 'question' : 'questions'} may be answered now`} className="nav-count" role="img">
                {offers.length}
              </span>
            ) : null}
          </NavLink>
        ))}
      </nav>
      <button
        className="sidebar-new"
        onClick={() => {
          flushSync(() => {
            chats.startNew();
            goToAsk();
            onPickerOpenChange(false); // the focus leaves it, so Escape would not close it
          });
          document.getElementById('question')?.focus();
        }}
        type="button"
      >
        New question
      </button>
      <RecentQuestions chats={chats} onAskPage={pathname === '/'} onOpen={goToAsk} />
      <footer className="sidebar-foot">
        <ModelPicker
          chatModel={chats.active.pickedModel}
          disabled={pathname !== '/agent' && chats.pendingConversationId !== null}
          forTasks={pathname === '/agent'}
          onChatModel={chats.pickModel}
          onOpenChange={onPickerOpenChange}
          open={pickerOpen}
        />
        {/* Always mounted, so a problem that appears later is announced. */}
        <div className="sidebar-health" role="status">
          <span className={ok ? undefined : 'is-problem'}>{text}</span>
          {warning ? (
            <details>
              <summary>{warning.label}</summary>
              <p>{warning.detail}</p>
            </details>
          ) : null}
        </div>
      </footer>
    </aside>
  );
}
