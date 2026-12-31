import { labelOf, useLabels } from '../../hooks/useLabels';

/** The colour of a highlight's category; nothing for what has none. */
export function KindDot({ kind }: { kind?: string }) {
  const label = labelOf(useLabels(), 'highlight', kind);
  return label ? <span className={`highlight-dot is-${label.colour}`} /> : null;
}
