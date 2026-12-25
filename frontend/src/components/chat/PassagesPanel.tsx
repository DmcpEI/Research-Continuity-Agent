import { flushSync } from 'react-dom';
import type { OpenSource } from '../viewer/openPassage';
import { SidePanel } from '../viewer/SidePanel';
import { toMarkerId } from './CitedAnswer';
import type { CitedText } from './citations';
import { PassageNotes } from './PassageNotes';

type PassagesPanelProps = {
  /** The answer whose passages these are; none while it is being written. */
  answer: { id: string; cited: CitedText } | null;
  shown: { marker: number; times: number } | null;
  hidden: boolean; // under an open paper, so what was unfolded stays so
  onOpenSource: OpenSource;
  onClose: () => void;
};

/** The passages of one answer, in the panel beside the page. */
export function PassagesPanel({ answer, shown, hidden, onOpenSource, onClose }: PassagesPanelProps) {
  const handleClose = () => {
    flushSync(onClose);
    // "Show passages" is in the answer now; there is none while the answer is being written.
    (document.getElementById(`passages-of-${answer?.id}`) ?? document.getElementById('main'))?.focus();
  };
  return (
    <SidePanel
      header={
        <>
          <span className="source-panel-title">Passages</span>
          <button aria-label="Close passages" className="source-panel-close-btn" onClick={handleClose} type="button">
            Close
          </button>
        </>
      }
      hidden={hidden}
      kind="passages"
    >
      {answer ? (
        <PassageNotes
          key={answer.id}
          markerId={(marker) => toMarkerId(answer.id, marker)}
          markers={answer.cited.markers}
          notes={answer.cited.notes}
          onOpenSource={onOpenSource}
          shown={hidden ? null : shown} // shown again, and scrolled to, when the paper is closed
        />
      ) : (
        <p className="source-note">The passages this answer cites will stand here.</p>
      )}
    </SidePanel>
  );
}
