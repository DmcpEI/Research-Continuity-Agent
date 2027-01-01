# RCA frontend: review and design system

2026-11-10. Based on reading `frontend/` and using every screen
of the built app in a browser at 1280×800 and 1440×900. Step F1 is done (section 6); the rest is
not implemented yet. The values themselves live in `frontend/src/styles/tokens.css`; this file
explains them.

## 1. What the UI is for

**What RCA is for** (2026-12-26): it helps a researcher find, understand, keep and connect what they read,
think, try and write. Everything kept can be traced to where it came from, and work can be taken up again
without rebuilding the reasoning. A feature belongs in RCA when it saves time finding something, helps to
understand it, keeps what would be lost, moves the research on, or makes a conclusion easier to trust.

RCA's claim is: a small local model answers from your papers, shows the passage it used, and says
so when the answer is not there. The UI has one job: **make the evidence and the outcome visible
faster than the user can doubt them.** Everything below is judged against that. A screen, colour or
animation that does not help the user ask, wait, check or manage sources is decoration.

## 2. What is there today (measured)

Stack: React 18, Vite 5, TypeScript, react-query, react-router, d3, react-markdown, vitest. One
global stylesheet, `src/styles/globals.css`, 1,554 lines.

| Thing | Today | Problem |
|---|---|---|
| Colours | 9 tokens declared, but 24 distinct hex values and 56 distinct `rgba()` values in use | No system: two accents (purple `#7c6af7` declared, blue `#5b8af0` actually used), two greens |
| Secondary text | `#6b6b7e` on `#0a0a0f` = 3.8:1, on surface 3.6:1 | Fails WCAG AA (4.5:1), and it is used at 10–11 px |
| Font sizes | 19 distinct, from 0.62rem (9.9 px) to 1.15rem | No scale; most UI text is under 12 px |
| Radii | 21 distinct | No scale |
| Padding / gap | 47 / 20 distinct values | No spacing scale; nothing aligns to a grid |
| Motion | 1 transition, 1 animation (three dots) | A 19 s wait shows only "Thinking..." |
| Focus | 3 `:focus` rules in the whole app | Keyboard users cannot see where they are |
| Reduced motion | not handled | |
| Tailwind | installed and configured, 0 utility classes, no `@tailwind` directive | Dead dependency; its config repeats the tokens and already disagrees with the CSS |
| Fonts | IBM Plex from Google Fonts by `@import` | A local-first app that calls Google on every load and loses its fonts offline |
| d3 | `import * as d3` for one graph | Whole library in a 443 kB bundle |
| Lint | none for the frontend | Only `tsc` guards it |
| Shared state | `window` CustomEvents and `localStorage` between `ChatView` and `StatusBar` | Hidden coupling; `StatusBar` has four effects that sync the model |

What already works and should stay: the three-zone shell (rail, work area, side panel), the status
bar as an instrument strip, IBM Plex as the typeface, the dark neutral base, the query trace idea,
the outcome badge. (Dated: the design agreed on 2026-12-25, section 3, replaces the first four.)

### Product problems seen while using it

1. **A citation does not show the evidence.** The chip is the raw ID
   (`src:pdf/robotic_grocery_bagging-structured_perception_for_...`). Clicking it opens the whole
   PDF at page 1. The API already returns `title` and `excerpt` for every citation; the UI drops
   both. Inline `[[...]]` markers are stripped, so no sentence is tied to a source, and stripping
   leaves " ." in the text.
2. **A missing PDF shows raw JSON** (`{"detail":"PDF file not found on disk"}`) in a white iframe.
   Cause found: that source was uploaded, and ingest stored a temp-directory path
   (`/var/folders/.../T/tmp.../x.pdf`) that no longer exists. 1 of 25 sources is affected.
3. **The wait is blind.** 19 s with three dots, no stage, no elapsed time, no way to stop.
4. **The side panel leads with a graph.** 25 overlapping labels; it answers no question the user
   has. "Concepts" are words from the title (`robotic`, `grocery`, `bagging`). A refusal still
   fills "Active sources".
5. **Titles are filenames**: `LLM-Pack_Intuitive_Grocery_Handling_for_Logistics_Applications`,
   repeated underneath as the `src:` ID. "Updated" is "Unknown" for 24 of 25 rows, each with a
   green dot that means nothing.
6. **The primary Library action is below the fold.** "+ Add sources" is the last table row.
7. **Dead ends in the navigation.** Settings is "coming soon". The empty-chat suggestions ("What
   changed in my retrieval quality over the last week?") cannot be answered from a paper library.
8. **Lines are too long to read.** The answer runs about 110 characters per line at 14.7 px.
9. **The trace repeats the query on every row** instead of showing where the time went.
10. **Single-line `<input>`** for questions; the status bar says "Ollama connected" when the API is
    down; the page title is "RCA Frontend"; no favicon.

## 3. Design system

Rewritten 2026-12-25 for the direction agreed on the mock-up of every screen
([docs/mockups/redesign.html](mockups/redesign.html), example data): **an annotated paper.** The
page is white, the ink is near black, and the evidence sits next to the sentence it supports.

- **Two voices, two typefaces.** RCA's words are sans serif; words quoted from a source are serif,
  always. The reader can tell who is speaking without a label.
- **One link colour, one marker.** The only strong colour on a page is a yellow marker, which
  only ever covers the words of a passage that a citation points to.
- **Text before boxes.** Questions are headings and answers are text. Space and a thin line separate
  things; cards inside cards, pills and letter tiles are being removed (steps 58 to 61).
- **Labels are words.** No spaced capitals, no monospace labels, no icon without a name.

One file, `src/styles/tokens.css`, holds every value. Components use tokens only: a raw hex, a raw
pixel size or a new radius in a component rule is a review failure. Plain CSS custom properties;
no CSS framework.

### Colour

Light and dark follow the system. Each colour is written once with both values,
`--bg: light-dark(#ffffff, #191c1c)`, so a theme can never miss one. This needs Chrome 123,
Safari 17.5 or Firefox 120.

| Token | For |
|---|---|
| `--bg` / `--surface` / `--raised` | the page / sidebar, panels, inputs / hover, menus |
| `--border` / `--border-strong` | dividers / edges of inputs, at least 3:1 |
| `--text` / `--text-2` / `--text-3` | main / secondary / captions |
| `--accent`, `-soft`, `-line` | links, focus ring, what is selected |
| `--btn` / `--btn-text` | the one main button of a screen |
| `--ok`, `--warn`, `--danger`, each with `-soft`, `-line` | outcomes and health only, always with words |

Every text colour is at least 4.5:1 on every surface and tint it sits on, in both themes.
`tokens.test.ts` computes it from the file and refuses text in any other colour, so a value that is
too pale fails the build. Opacity is not checked: do not fade text with it.

### Type

Fonts that are already on the machine; nothing is downloaded and the page makes no request to
another host. A computer without the first font uses the next one.

| Token | Font | For |
|---|---|---|
| `--font-sans` | Helvetica Neue, Segoe UI, Roboto, Arial | RCA's own words |
| `--font-quote` | Charter, Iowan Old Style, Cambria, Georgia | words quoted from a source |
| `--font-mono` | the system's monospace | code, IDs, raw tool data |

| Token | Size / line | Use |
|---|---|---|
| `--fs-xs` | 12 / 16 | captions, table headers. The minimum. |
| `--fs-sm` | 13 / 20 | controls, rows |
| `--fs-md` | 14 / 20 | default UI text |
| `--fs-read` | 16 / 26 | answers and questions; column capped at `68ch` |
| `--fs-lg` | 20 / 28 | page titles |

Weights: 400 and 600 only. Numbers that change or line up use `tabular-nums`, not monospace.

### Space, shape, depth

- Spacing scale, 4 px base: `--s-half` 2 (hairline gaps inside pills only), `--s-1` 4, `--s-2` 8, `--s-3` 12, `--s-4` 16, `--s-6` 24, `--s-8` 32,
  `--s-12` 48. Nothing in between, and no `%` or viewport units in padding, margin or gap (use
  `aspect-ratio` for proportional boxes). `tokens.test.ts` enforces this, with custom properties
  outside `tokens.css` counted as raw values.
- Radius: `--r-sm` 4 (chips, badges inside text), `--r-md` 8 (inputs, buttons, cards, menus),
  `--r-full` (pills, dots).
- Depth: borders, not shadows. One shadow token, for things that float (model picker, row menu).
- Control heights: 28 (dense: sidebar rows, chips), 36 (default), 44 (the question box).

### Frame

One sidebar with words, 224 px, on every page: the pages (Home, Ask, Library, Notebook, Tasks, Settings), New question, the
recent questions, and at the bottom the model in use with one line on whether RCA can answer now.
The open page is the only filled row. There is no top bar and no status bar. A page keeps its state
while another one is open. Deleting a question is one click, with Undo in the same place.
Rename and Delete lie over the end of the row the pointer is on, so names have the full width.
"Find" above the questions is a row with a lens, not a boxed field: it is used less than the list.
What it finds shows the words around the first match under the name, and opens at that question.

### Home

- One column of 760 px with three parts: "Go on", "Open", "What happened". A part without anything is left out or says so
  in one line; an empty library gets one sentence and one button.
- Each line is one button over its whole width and opens its place. The words on the right say what it is and when.
- A day is a heading ("Today", "Yesterday", then the date) with two columns: what was done, and on what. A narrow window
  has them under each other. More than five things in a group: the first four and "Show all n".
- A name takes two lines at most; a whole question can be one.
- "Page for a meeting" shows the page as it will be copied. Above it are the day it starts at and one box for each part
  that has something, with how much.

### A paper

- A page of its own at `/library?paper=<id>`, so Back and reload work. It opens from the title in the Library and from the head of
  the open paper in Ask. The Library link in the sidebar returns to it from another page, and to the list from the page itself.
- At the left, 640 px: what to do ("Ask about this paper", reading status), then Summary, My notes, My highlights, Questions about it. At the
  right the same reader as everywhere, open by itself when the window has 1100 px, until it is opened or closed by hand.
- A summary is written only when asked for. Each statement ends in its page as a small bordered button that opens the
  reader there with the words marked. An empty field says "Not stated in the passages RCA read." Under it stands who wrote it,
  when, and that it can misread.
- Notes have no Save button: they are saved while typing pauses, on leaving the field and on leaving the page. "Saved" stands under
  them, or why not, with "Try again"; what could not be saved is still there on the next visit, is named on the list (with its text, to copy, when what it was about is gone), and the browser asks
  before the tab closes. Notes changed in another window are not replaced: the page says so and offers "Keep both".
- Selected words get a bar: Highlight, Ask about this, Copy quote. "Highlight" keeps them at once, and the bar becomes its card: the
  categories by name with a pencil that leads to where they are changed, a note that saves itself like the others, the same two actions, Remove (asks only when there is a note; the
  words stay selected, so Highlight brings them back). The card stands over the words when the view has room: what comes next is still to be read.
- A highlight has the colour of its category and, in the margin on its side of the page, the first letter of its name on a 24 px button (two
  letters where two categories begin alike), with a folded corner when there is a note. Names there would lie on the text: a margin is about 50 px in the panel. The colours are pale, differ from
  the yellow of a citation and the blue of a selection, and are the same in both themes, because the page is white in both.
- The reader opens where one stopped reading; a passage or a highlight opens at its words and leaves that place alone.
- "My highlights" shows kind, words (three lines at most), note and page. Words that are not found in the PDF any more have no button
  to the paper but their full text, Copy and Remove.
- Experiments have no page: they open beside the list. So does a note that RCA read from the user's own folder, which it never writes to.

### Note (step 72d)
- A page to write on, not a form: the title and the text have no boxes. Enter in the title goes to the text, and the text grows with what is written.
- The bar at the top stays in view: back to the Library, "Write" and "Read", and whether it is saved. A new note opens to be written, one that is there to be read, formatted. "Write" puts the caret at the end.
- Nothing is kept before something is typed. There is no Save button, as for the notes on a paper. When another window changed the note, "Save mine" saves this text and keeps the other one under "Earlier versions".
- Templates do not stand in front of an empty page: "New note" opens it, and under the text are the templates until something is typed.
  Pressing one fills the page and puts the caret at the first thing to fill in; pressing it again empties the page.
- "Earlier versions" stands under the note only when there are some: when each was saved and its length. One opens in its place, with "Go back to this version"; the text there was stays in the list.
- Before one that was written in RCA is removed, the question says that there is no other copy.

### Overview of a note (step 72e)
- Beside the note, so that both can be read at once; under it where the page is narrower than 940 px. Four views in one row of quiet buttons: Main lines, All lines, By topic, Changes.
- A line is one button. Pressed, it is marked in the note, and under it stands what can be done: another kind, "Add to Notebook". Nothing of that is there before, or every line would have a row of boxes.
- Under a line stands small what it stood under in the note (a day, the point above it): "11 fine, 19 lost" says nothing alone.
- It says once, under the lines, which model read the note and that it can misjudge. No sparkles, no "AI".

### Notebook

- One list, newest first: highlights, notes, saved answers, and questions, ideas and decisions. An entry says its kind in words, its source, page and day, then the words
  themselves: a paper's in the quote typeface, the reader's own in that of the app. The whole entry is the button.
- Find, Kind, Source and Tag stand in one row and act at once. The words looked for are marked, and a long text shows the part they are in.
  "Nothing matches" comes with "Show all"; an empty notebook says how something gets into it.
- A highlight or a note file opens in the panel at the right, a note on a paper opens the paper's page, a saved answer opens in its place in
  the list. What cannot be opened says why, under that entry.
- "Save" under an answer is a bookmark beside "Copy", filled when saved; pressed again it takes the answer out, and asks first only
  when it has tags or is used somewhere.
- A question, idea or decision opens in the list: its details, "Rests on" with a line for each thing (a click opens it, the cross takes it
  off), status, Edit, Export and Remove. What is gone is a line without a button. "Used in" is the way back, wherever the thing is shown.
- "Export with what they rest on" stands on the line with the count, only when a filter is on and something listed rests on something: all of
  the notebook has it already. An entry on its own always takes it along.
- An answer that cites an entry says "Your decision, taken back, written down on …" beside it, and its button opens it here.
- "Use in…" opens under the thing itself: one field that finds an entry or names a new one, and a button for each kind.
- Its sections come first in that list, the one used last at the top. What stands in a section says so on its own line ("In"), and that opens it there.
- "Everything" and "Outlines" are two tabs of one page (step 72c). An outline reads as the text it is to become: numbered titles, under each what
  it is to say, then its things as on an entry. "Add" and "Write" stand under each section; the rest is behind "More", and the buttons of a
  line show when it is pointed at or reached. What is not there to be pointed at (touch) always shows them.
- Everything that can be dragged can also be moved by a button, and the focus goes along. A title is a field that looks like the title.
- The reference of a paper is one paragraph that reads as it will be pasted, with its buttons under it (step 74a). Its form opens in its place, not in a
  dialog: the paper stays in view to copy from. A record that does not fit is told in words above the filled form, and only Save keeps it.
- An entry is written in a dialog over the page, so that no search or filter can take the form away. Escape asks when something was written.
  Shown alone (`/notebook?item=`), an entry is open and the filters are away; "Show all" leads back to the list as it was.

### Settings

- One column, 720 px, a heading per group. A row is the label with a line on what it does at the
  left, the control at the right. Native selects and checkboxes, no switches.
- No Save button: a change is saved at once, and "Saved" stands beside the control that changed. When it
  could not be saved the control goes back and the reason stands under the label.
- Settings hold for new questions; the question box and the sidebar choose for one conversation. The
  first line of the page says so.
- Categories and statuses: one list at a time under tabs. A row is the colour, the name (a field that looks like text until it is pressed),
  what the status counts as, how many things have it, up, down and remove. Order goes by buttons, not by dragging, so also by keyboard,
  and the focus stays on the button. One that is in use opens a line that asks where its things go. Eight colours by name, no free choice:
  the letters stay readable on each, and yellow and light blue are taken. Templates for notes are the last list: "Text" opens what one
  says under its row, saved on leaving the field, and removing one asks first, because its text goes with it.
- Work that changes the library (reading papers again) says how many, how long, and offers Stop.

### Ask

- The question is a heading. One line says what was checked ("Cites 3 passages from 1 paper."), in
  words, never "supported". A refusal is that line in bold and is neutral, not amber.
- The answer is 16 px text, 560 px wide (about 75 characters), in the middle of the page. Citations
  are numbers in reading order.
- The passages stand in a panel at the right edge (380 px, drag to change), full height, with its own
  scroll and Close. It shows the last answer, or the one a number was pressed in; closed, it stays
  closed until it is asked for. It opens when a question is asked, so the text never moves while it
  is read, and stays with one line when that answer cites nothing. Otherwise it is not shown when there
  is nothing to put in it. Below 1,100 px the passages stand
  under the answer.
- Each passage shows the sentence closest to the statement it is cited for: the sentence or table
  rows with its exact numbers first, then the one that shares most words. That is a reading aid, not proof: the whole passage is one press away.
  Nothing is marked when no sentence is close, when the closest gives other scores (decimals,
  percentages) than the statement, or when its value is in several places that no word tells apart.
- Formulas are drawn as MathML by `components/text/formula.ts`, in the text's own colour; what it cannot read
  stays as written.
- An action is never an underlined word: that is for links to the web. Icons (`components/Icon.tsx`) for what every
  app has, with a tooltip and the same words for a screen reader; quiet buttons with a word for the rest.
- Under each passage stands its source by a short name and the page ("AffordGrasp, p. 6"): what is before
  the colon of the title, else its first words. The full title is in the tooltip.
- A paper opens over the passages, in the same panel; "Back to passages" returns to what was pressed.
  With a paper open, another number goes to that passage's page.
- A passage opens on its page: pictures of the pages in one scroll, the same words marked in yellow. A
  whole paper opens in the same reader, without marks; a Markdown note opens formatted, a `.txt` note as typed, an experiment as a table over its file. "Open PDF" gives the file to
  the browser, which can search it.
- Words of a page are selected by whole words, in light blue-green: yellow is only for what RCA marks. What
  can be done with them stands in a small bar at the end that moves: ask about them, copy them as a quote. Words asked about stand over the question, in the box and in
  the conversation, with a line at their left like a quotation. With the mouse the page never moves by
  itself, except when one holds the pointer past its edge; by keyboard the moving end stays in view.
- Over the pages: the page in view, which can be typed, and the zoom (100 to 300%, kept for the next
  paper). At 100% a page fits the panel and is at most 960 px wide. What is read stays in the middle when
  the zoom or the width changes. "Open PDF" opens at the page in view.
- The panel of a source opens at 45% of the window (at most 760 px) and can take all but the sidebar and
  320 px (in a small window, 45%). "Full width" lays it over the page, which keeps its place. The edge shows a grip; it is dragged,
  or moved with the arrow keys.
- Pressing a number lights its passage and moves the focus there; the passage's number goes back.
- A new question goes to the top of the page. The page then stays still while the answer grows.
- What applies to the next question stands in the box in plain words: the sources it is asked of ("All
  25 sources", "AffordGrasp", "3 of 25 sources") and "Balanced answer", a native menu. Neither has a border
  or a line under it.
- The sources open as a list inside the box, above the question, with a search field and a box to tick at
  each. It draws at most 100 rows and says so. Escape or "Done" closes it and goes back to its button.
- The list that chooses sources starts with where to look: Everything, Papers, My notes. One of them or
  ticked sources, never both; the pressed one has a filled ground, no underline.
- A passage that is the reader's own says so in words above it ("Your highlight", "Your note, Dissertation ›
  Week 3"), also in "Copy with references", so that it is not taken for the paper's. A highlight shows its
  words as the quote and the reader's note under them.
- A question asked of chosen sources says which under it, and keeps saying so when the choice changes. If they do
  not answer it, "Search everything" asks it again of the whole library. When every chosen source was
  removed, Ask is blocked with the reason: the choice is never widened unasked. "Retry" asks what the failed
  question was asked of. A follow-up only builds on turns asked of the chosen sources, and the suggestions
  are about those.
- The question box takes several lines; Enter asks, Shift+Enter breaks the line. The next question
  can be typed, not sent, while one is running.

### Alignment (the "by eye" rules)

- **One reading column.** Question, answer, pending line and the text in the question box share the same
  left edge; the edges of the box stand outside it.
- **Text aligns to text, not box to box.** A bordered element is pulled out by its own padding so
  its text sits on the column edge. The answer has no card: its parts are separated by space.
- **Rows share a baseline grid.** Page headers and panel headers are all 48 px tall, so their
  text baselines line up.
- **Icons are optically centred**, 16 px in a 28 px target, stroke 1.5, all drawn the same way.
  Text glyphs used as icons (`✓`, `⚠`, `↗`, `›`, `+`) become SVGs, because glyphs sit on the text
  baseline and render differently per font.
- Numbers in tables are right-aligned with `font-variant-numeric: tabular-nums`.

### Interaction states

Hover is a neutral tint (`--raised`). Selected or current is the accent (`--accent-soft`, plus an
accent bar or border where the row needs it). The two never share a colour, so the user can tell
"under the pointer" from "chosen". Destructive actions use `--danger`, not `--warn`.

### Motion

Motion is feedback. If it does not tell the user that something was received, is progressing, or
where something went, it is removed.

| Token | Value | Use |
|---|---|---|
| `--t-fast` | 120 ms ease-out | hover, press, colour, focus ring |
| `--t-base` | 200 ms ease-out | a panel, menu or disclosure opening; a new message arriving |
| `--t-slow` | 600 ms ease-out | one-shot highlight on the passage a citation points to |
| `--t-loop` | 1 s | one cycle of a looping indicator (the thinking dots; delays are fractions of it) |

`@media (prefers-reduced-motion: reduce)` sets every duration to 0 and stops looping animations.

### States every component must have

A component is not done until each of these is designed, not defaulted:
**rest, hover, focus-visible, active, disabled, busy, empty, error.** Focus is one rule for the
whole app: `:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }`.

| Where | Empty | Busy | Error |
|---|---|---|---|
| Chat thread | Three questions that work on this library, built from real titles; with no papers, "Add papers" and, second, five demo papers from arXiv | Pending block: current stage, elapsed seconds, Stop | "The request failed.", the reason in plain words, Retry |
| Answer | n/a | n/a | The line above the answer is the state |
| Passages panel | Not shown; after a question that cites nothing, "No passages are cited here." until the next question or conversation | "The passages this answer cites will stand here." | "Could not check whether these passages changed." |
| Source panel | not shown | "Looking for the passage…", "Opening the paper…" | The kept text, passage marked, and why the PDF is not shown |
| Library | Each tab says what goes in it and which files it takes | "Loading your library…"; "Adding 2 of 5: name" with Stop | One line per file that was refused, with the reason; "Try again" when the list cannot be loaded |
| Paper | What a summary holds and that it takes half a minute; "None yet." and which questions are listed | "Reading the paper and writing its summary. You can leave this page." with the seconds | The reason in one line; the earlier summary stays. "Not saved: reason" with "Try again" under the notes |
| Settings | "Nothing needs your attention." | "Checking…", "Reading 2 of 24: title" with Stop, "Making it…" | The control goes back to what holds, with the reason under its label |
| Agent | Clickable example tasks that work | Live step list (tool, argument, result size) | Stop reason in words |
| Sidebar foot | "Ready" | "Loading the list of models…" | "RCA is not answering", or what is wrong in words |

Skeletons are for content whose shape is known (table rows, passage list). An answer has no known
shape, so the pending block shows stages instead.

## 4. Recommendations, ranked

1. **Done in step 59.** **Make the citation show the passage.** Render each `[[...]]` marker as a numbered link at its
   place in the sentence. Under the answer, a numbered source list: paper title, then the excerpt
   the API already sends. Clicking a number scrolls to and flashes that passage in the side panel
   (`--t-slow`). This is the product claim made visible, and it is the screenshot for the README.
2. **Done in step 59; in a panel since step 63g.** **Side panel becomes Evidence, not Graph.** Default tab: the passages behind the selected
   answer, then "Open PDF". The graph and "Concepts" are gone (step 56).
3. **An honest pending state.** Now: elapsed seconds and the typical time for this model, plus
   Stop. With plan step 11 (stage events from the server): the real stage list, each with its
   time as it finishes. Never a timer-driven fake.
4. **Adopt the tokens.** Add `tokens.css`, replace every colour, size, radius and space in
   `globals.css` with a token, delete Tailwind and its config. No visual redesign in this commit;
   it only snaps values to the scale. Largest diff, lowest risk, and every later step is smaller
   because of it.
5. **Reading column and alignment rules** from section 3. 16 px answers, 68ch, one left edge.
6. **Outcome language everywhere.** The badge words and colours from `AnswerOutcome` are the only
   status vocabulary: the same states in chat (five since step 22 added `partial`, "Cited, gap noted"), in the trace, in the eval views if they come
   to React. "Grounded" becomes "Cited" (plan decision 5). A refusal is neutral, never amber.
7. **Trace as a timing bar.** One row per stage: name, a bar proportional to its share, ms. Query
   variants and hit lists behind a disclosure. It shows the project's "measured" character in the
   product itself.
8. **Done in step 61**, with tabs for papers, notes and experiments, and IDs nowhere. **Library that reads like a library.** Human titles (at least underscores to spaces; better,
   the PDF's own title at ingest), ID in a detail line only on hover or selection, no dot and a
   dash when the date is unknown, "Add sources" as the header button plus drop-anywhere, and a
   visible flag on a source whose file is gone.
9. **Done**, Settings with content in step 62. **Remove dead ends.** Drop Settings from the rail until it has content. Replace the
   suggestions. Title "RCA", a favicon.
10. **Done in step 59.** **Question box**: auto-growing `<textarea>`, Enter sends, Shift+Enter breaks the line.
11. **Agent screen uses the same parts**: same column, same question box, same pending block, its
    trace in the same side-panel slot as Evidence. One layout learned once.
12. ~~Replace window events with one small React context.~~ Done in step 58 without a context: the
    conversations live in one hook in `App`, and each question carries its conversation's model.
13. ~~Fonts served locally.~~ Done in step 57 with fonts already on the machine.

## 5. Anti-recommendations

- **Do not adopt a component library or Tailwind now** (shadcn, MUI, Radix themes). The app has
  about 15 components. A rewrite changes 1,500 lines of CSS for no visible gain and adds
  dependencies to defend in an interview. Tokens plus six plain primitives (Button, Badge, Chip,
  Panel, Field, Skeleton) are enough.
- **Do not polish the knowledge graph.** It is the most "demo" part and the least useful. Effort
  there is taken from the citation path.
- **No typewriter effect on an answer that already arrived**, and no staged progress driven by a
  timer. Both are the UI claiming something that is not true, in a project whose point is that it
  does not do that. Real token streaming later is fine.
- **No gradients, glows, glass or animated backgrounds.** The outcome colours must be the only
  saturated things on the screen or they stop meaning anything.
- **Do not use green or amber for decoration.** Not for "Updated", not for the active nav item.
- **Do not add a second accent.** Selected, link and focus are the same colour on purpose.
- **No placeholder screens or disabled features in the navigation.**
- **No mobile layout.** It is a desktop tool beside a PDF. Support down to 1024 px wide by
  collapsing the side panel; below that, nothing.
- **No theme picker.** Follow the system setting.
- **No Storybook, no visual-regression service.** Vitest plus the browser check is proportionate.
- **Do not upgrade React or Vite as part of this.** Separate change, no user gain.
- **Do not put more data in mono or uppercase** to look technical. It reads slower.

## 6. Steps

Each is one commit, checked with `npm run typecheck && npm run build && npm test` and in the
browser at 1280×800, in both colour schemes once the light theme exists.

| # | Step | Proof |
|---|---|---|
| F1 | **Done.** `tokens.css`; snap `globals.css` to it; delete Tailwind; one `:focus-visible` rule; reduced motion. Local fonts moved to after question 3; the graph was removed in step 56. | `tokens.test.ts` (colours, scaled properties incl. `font`, `animation*` and `transition*`, colour literals in components; fails on the old files). Browser audit of Chat, Library and Agent: every HTML text element at least 4.5:1, smallest 12 px, focus ring present. Before: 34 text elements under 4.5:1 on Agent, smallest 9.9 px |
| F2 | Reading column, 16 px answers, alignment rules, answer without nested cards | Screenshot; measured line length ≤ 75 characters |
| F3 | Numbered inline citations, source list with title and excerpt | vitest: marker `[[chk:..]]` renders link "1" and the excerpt; no " ." left behind |
| F4 | Evidence tab in the side panel; missing-PDF message | vitest for empty, loaded and missing-file states; live check with the affected source |
| F5 | Pending block with elapsed time and Stop (client side; aborts the fetch) | vitest with fake timers; live |
| F6 | Trace as timing bars | vitest: bar widths sum to 100% |
| F7 | **Done** in step 61 (no skeleton rows: the list loads in a few ms). Library: titles, header "Add files", drop target, no meaningless dot | vitest; live upload of one PDF into a temp data directory |
| F8 | Remove Settings link, new suggestions, textarea, title and favicon, "API unreachable" | vitest; live with the server stopped |
| F9 | Agent screen on the shared parts; model/pending context replaces window events | Existing tests unchanged; live |
| F10 | **Done** in step 57. Light theme | Contrast test over both token sets |

F3 and F4 come before plan step 6 in value: they are the difference between "cites" and "shows".
Backend work these need: store uploaded PDFs under the data directory, not a
temp path (F4); page number in chunk metadata so "Open PDF" can jump to the page (after F4); stage
events (plan step 11, upgrades F5).

## 7. Questions for you

1. ~~The graph: keep as a Library view, or delete with d3?~~ Deleted with d3 in step 56 (2026-12-25). The empty Settings
   page went too; a real one came in step 62.
2. ~~Dark and light, or dark only?~~ Both, following the system (step 57).
3. ~~Plex served from the repo, or system fonts?~~ System fonts, no files added (step 57).
4. **May I add a frontend linter** (one dev dependency)? Not required for any step above.
