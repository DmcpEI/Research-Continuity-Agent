import { flushSync } from 'react-dom';
import { Icon } from '../Icon';
import type { OpenSource } from '../viewer/openPassage';
import { SidePanel } from '../viewer/SidePanel';
import { toMarkerId } from './CitedAnswer';
import type { CitedText } from './citations';
import { PassageNotes } from './PassageNotes';

type PassagesPanelProps = {
  /** The answer whose passages these are, if there is one. */
  answer: { id: string; cited: CitedText } | null;
  isWaiting: boolean; // for an answer that is being written
  shown: { marker: number; times: number } | null;
  hidden: boolean; // under an open paper, so what was unfolded stays so
  onOpenSource: OpenSource;
  onClose: () => void;
};

/** The passages of one answer, in the panel beside the page. */
export function PassagesPanel({ answer, isWaiting, shown, hidden, onOpenSource, onClose }: PassagesPanelProps) {
  const handleClose = () => {
    flushSync(onClose);
    // "Show passages" is in the answer now; there is none while the answer is being written.
    // It can be far from what is being read, so the text stays where it is.
    (document.getElementById(`passages-of-${answer?.id}`) ?? document.getElementById('main'))?.focus({
      preventScroll: true,
    });
  };
  return (
    <SidePanel
      header={
        <>
          <span className="source-panel-title">Passages</span>
          <button
            aria-label="Close passages"
            className="icon-button"
            onClick={handleClose}
            title="Close passages"
            type="button"
          >
            <Icon name="close" />
          </button>
        </>
      }
      hidden={hidden}
      kind="passages"
    >
      {answer && answer.cited.notes.length > 0 ? (
        <PassageNotes
          key={answer.id}
          markerId={(marker) => toMarkerId(answer.id, marker)}
          markers={answer.cited.markers}
          notes={answer.cited.notes}
          onOpenSource={onOpenSource}
          shown={hidden ? null : shown} // shown again, and scrolled to, when the paper is closed
        />
      ) : (
        <p className="source-note">
          {!answer && isWaiting ? 'The passages this answer cites will stand here.' : 'No passages are cited here.'}
        </p>
      )}
    </SidePanel>
  );
}
