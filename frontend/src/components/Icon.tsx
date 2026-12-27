const PATHS = {
  copy: 'M5.5 5.5V3.25c0-.4.35-.75.75-.75h6.5c.4 0 .75.35.75.75v6.5c0 .4-.35.75-.75.75H10.5M3.25 5.5h6.5c.4 0 .75.35.75.75v6.5c0 .4-.35.75-.75.75h-6.5a.75.75 0 0 1-.75-.75v-6.5c0-.4.35-.75.75-.75Z',
  find: 'M7 11.5a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9ZM10.25 10.25 13.5 13.5',
  rename: 'M10.75 2.75 13.25 5.25 5.5 13H3v-2.5l7.75-7.75Z',
  ask: 'M3.25 3h9.5c.4 0 .75.35.75.75v6.5c0 .4-.35.75-.75.75H8l-3 2.5V11H3.25a.75.75 0 0 1-.75-.75v-6.5c0-.4.35-.75.75-.75Z',
  highlight: 'M9.75 2.5 13 5.75 7.25 11.5H4V8.25L9.75 2.5ZM3 14h10',
  save: 'M4.75 2.5h6.5c.4 0 .75.35.75.75V13.5L8 10.5l-4 3V3.25c0-.4.35-.75.75-.75Z',
  check: 'm3 8.5 3.25 3.25L13 5',
  close: 'm4 4 8 8M12 4l-8 8',
  back: 'M9.5 3.5 5 8l4.5 4.5',
  down: 'm4.5 6.5 3.5 3.5 3.5-3.5',
  widen: 'M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5 9 7M2.5 13.5 7 9',
  narrow: 'M13 7H9V3M3 9h4v4M9 7l4.5-4.5M7 9l-4.5 4.5',
  openOutside: 'M9.5 2.5h4v4M13.5 2.5l-6 6M12 9.5v3.25c0 .4-.35.75-.75.75h-8a.75.75 0 0 1-.75-.75v-8c0-.4.35-.75.75-.75H6.5',
  panel: 'M3.25 3h9.5c.4 0 .75.35.75.75v8.5c0 .4-.35.75-.75.75h-9.5a.75.75 0 0 1-.75-.75v-8.5c0-.4.35-.75.75-.75ZM9.5 3v10',
  page: 'M4 2.5h8c.4 0 .75.35.75.75v9.5c0 .4-.35.75-.75.75H4a.75.75 0 0 1-.75-.75v-9.5c0-.4.35-.75.75-.75ZM5.75 5.5h4.5M5.75 8h4.5M5.75 10.5h2.5',
  remove: 'M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.5 8.5h6l.5-8.5M7 7v3.5M9 7v3.5',
};

/** A line drawing in the colour of its text. The button around it says what it does. */
export function Icon({ name }: { name: keyof typeof PATHS }) {
  return (
    <svg
      aria-hidden="true"
      className="icon"
      fill="none"
      height="16"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
      strokeWidth="1.25"
      viewBox="0 0 16 16"
      width="16"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
