import { type MouseEvent, type ReactNode, useState } from 'react';

type Kind = 'source' | 'passages';

// Kept while no panel is open, and shared by the pages.
const lastWidth: Partial<Record<Kind, number>> = {};

/** Wide enough to read a page or a passage, with room left for the text beside it. */
const startWidth: Record<Kind, () => number> = {
  source: () => Math.max(284, Math.min(600, window.innerWidth * 0.38)),
  passages: () => 380,
};

type SidePanelProps = {
  kind: Kind;
  /** Its name; none when what is inside has one of its own. */
  label?: string;
  header: ReactNode;
  hidden?: boolean;
  children: ReactNode;
};

/** The panel at the right edge of a page: a header, and a body that scrolls by itself. */
export function SidePanel({ kind, label, header, hidden, children }: SidePanelProps) {
  const [width, setWidth] = useState(() => lastWidth[kind] ?? startWidth[kind]());

  const handleResizeStart = (event: MouseEvent<HTMLDivElement>) => {
    event.preventDefault();

    const startX = event.clientX;
    const widest = Math.min(600, window.innerWidth * 0.45); // as max-width in the stylesheet
    const widthBefore = Math.min(width, widest);

    const handleMouseMove = (moveEvent: globalThis.MouseEvent) => {
      const nextWidth = Math.min(widest, Math.max(240, widthBefore + (startX - moveEvent.clientX)));
      lastWidth[kind] = nextWidth;
      setWidth(nextWidth);
    };

    const handleMouseUp = () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    };

    window.addEventListener('mousemove', handleMouseMove);
    window.addEventListener('mouseup', handleMouseUp);
  };

  const Panel = label ? 'aside' : 'div';
  return (
    <Panel aria-label={label} className="source-panel" hidden={hidden} style={{ width }}>
      <div className="source-panel-resize-handle" onMouseDown={handleResizeStart} />
      <div className="source-panel-header">{header}</div>
      <div className="source-panel-content">{children}</div>
    </Panel>
  );
}
