import type { ApiNotebookItem } from '../../api/client';
import { useShowInNotebook, useShowOutline } from './entries';

/** The way back: the entries that rest on something, each opening in the notebook. */
export function UsedIn({ entries }: { entries: readonly { id: string; text: string }[] }) {
  const show = useShowInNotebook();
  if (entries.length === 0) {
    return null;
  }
  return (
    <p className="used-in">
      <span>Used in</span>
      {entries.map(({ id, text }) => (
        <button className="chip-button" key={id} onClick={() => show(id)} type="button">
          {text}
        </button>
      ))}
    </p>
  );
}

/** The sections of outlines something stands in, each opening there. */
export function StandsIn({ sections }: { sections: NonNullable<ApiNotebookItem['sections']> }) {
  const show = useShowOutline();
  if (sections.length === 0) {
    return null;
  }
  return (
    <p className="used-in">
      <span>In</span>
      {sections.map(({ id, title, outline, outline_title: of }) => (
        <button className="chip-button" key={id} onClick={() => show(outline, id)} title={of} type="button">
          {id === outline ? title : `${title} · ${of}`}
        </button>
      ))}
    </p>
  );
}
