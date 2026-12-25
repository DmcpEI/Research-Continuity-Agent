import { type CSSProperties, type KeyboardEvent, type MouseEvent, type ReactNode, useEffect, useState } from 'react';

type Kind = 'source' | 'passages';

const NARROWEST = 240;
// The sidebar (224 px) and 320 px of the page beside it stay, or 55% of a small window; as
// --panel-widest in the stylesheet.
const widest = () => Math.round(Math.max(NARROWEST, window.innerWidth * 0.45, window.innerWidth - 544));

// Kept while no panel is open, and shared by the pages.
const lastWidth: Partial<Record<Kind, number>> = {};

/** Wide enough to read a page or a passage, with room left for the text beside it. */
const startWidth: Record<Kind, () => number> = {
  source: () => Math.max(284, Math.min(760, window.innerWidth * 0.45)),
  passages: () => 380,
};

type SidePanelProps = {
  kind: Kind;
  /** Its name; none when what is inside has one of its own. */
  label?: string;
  header: ReactNode;
  hidden?: boolean;
  /** Over the whole page beside the sidebar, which keeps its place under it. */
  isFullWidth?: boolean;
  children: ReactNode;
};

/** The panel at the right edge of a page: a header, and a body that scrolls by itself. */
export function SidePanel({ kind, label, header, hidden, isFullWidth = false, children }: SidePanelProps) {
  const [chosen, setChosen] = useState(() => lastWidth[kind] ?? startWidth[kind]());
  const [limit, setLimit] = useState(widest);
  const width = Math.min(chosen, limit); // the window can be smaller than when it was chosen

  useEffect(() => {
    const handleWindowResize = () => setLimit(widest());
    window.addEventListener('resize', handleWindowResize);
    return () => window.removeEventListener('resize', handleWindowResize);
  }, []);

  const resize = (next: number) => {
    lastWidth[kind] = Math.min(limit, Math.max(NARROWEST, next));
    setChosen(lastWidth[kind]);
  };

  const handleResizeStart = (event: MouseEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const handleMouseMove = (moveEvent: globalThis.MouseEvent) => resize(width + (startX - moveEvent.clientX));
    const handleMouseUp = () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    };
    window.addEventListener('mousemove', handleMouseMove);
    window.addEventListener('mouseup', handleMouseUp);
  };

  const handleKeyDown = (event: KeyboardEvent) => {
    const step = { ArrowLeft: 32, ArrowRight: -32 }[event.key];
    if (step) {
      event.preventDefault();
      resize(width + step);
    }
  };

  const Panel = label ? 'aside' : 'div';
  return (
    <Panel
      aria-label={label}
      className={`source-panel${isFullWidth ? ' is-full-width' : ''}`}
      hidden={hidden}
      style={{ '--panel-width': `${chosen}px` } as CSSProperties}
    >
      {isFullWidth ? null : (
        <div
          aria-label="Width of the panel"
          aria-orientation="vertical"
          aria-valuemax={limit}
          aria-valuemin={NARROWEST}
          aria-valuenow={Math.round(width)}
          className="source-panel-resize-handle"
          onKeyDown={handleKeyDown}
          onMouseDown={handleResizeStart}
          role="separator"
          tabIndex={0}
        />
      )}
      <div className="source-panel-header">{header}</div>
      <div className="source-panel-content">{children}</div>
    </Panel>
  );
}
