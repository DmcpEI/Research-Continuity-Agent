import { useShowInNotebook } from './entries';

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
