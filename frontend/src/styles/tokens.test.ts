/// <reference types="vite/client" />
// @ts-expect-error: Node's types are not installed; only this test reads files.
import { readdirSync, readFileSync } from 'node:fs';
import indexHtml from '../../index.html?raw';
import globalsCss from './globals.css?raw';
import tokensCss from './tokens.css?raw';

// Read from disk, not imported with ?raw: that import takes the place of the real module in the
// coverage report, which then counted 19 of 27 files as one line (step 61).
const sources: Record<string, string> = Object.fromEntries(
  (readdirSync('src', { recursive: true }) as string[])
    .filter((path) => /\.tsx?$/.test(path) && !/\.test\./.test(path))
    .map((path) => [`../${path}`, readFileSync(`src/${path}`, 'utf8') as string]),
);

// A tripwire for the usual forms, not a full CSS colour parser: hex (also `%23` in data URIs),
// colour functions and the common names. `url(#id)` is a reference, not a colour.
const RAW_COLOUR =
  /(?<!url\()(?:#|%23)[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(|(?<![\w-])(?:white|black|red|green|blue|orange|yellow|purple|gr[ae]y)(?![\w-])/i;
const RAW_LENGTH =
  /(?<![\w-])-?\d*\.?\d+(?:px|rem|em|pt|pc|cm|mm|in|q|vh|vw|vmin|vmax|ch|ex|%)(?![\w-])|(?<![\w-])(?:xx?-small|small|medium|large|xx?-large|smaller|larger)(?![\w-])/i;
// Zero durations (reduced motion) are allowed; any other literal duration is raw.
const RAW_DURATION = /(?<![\w.-])(?!0*\.?0+m?s\b)\d*\.?\d+(?:e[+-]?\d+)?m?s\b/i;
// Custom properties count too: a token defined outside tokens.css is a raw value with a name.
const SCALED_PROPERTIES =
  /^(?:--[\w-]+|font|font-size|font-family|letter-spacing|padding(?:-\w+)?|margin(?:-\w+)?|gap|row-gap|column-gap|border-radius|transition(?:-\w+)?|animation(?:-\w+)?)$/;

type Declaration = { property: string; value: string; line: number };

// A declaration starts after `{`, `;` or `}` and ends at `;` or `}`, so one-line rules, nested
// rules and values that span lines are all seen. `;{}` inside url() or strings are not
// separators, and @import is dropped up to its own `;`.
function declarations(css: string): Declaration[] {
  const blank = (text: string) => text.replace(/[^\n]/g, ' ');
  const cleaned = css
    .replace(/\/\*[\s\S]*?\*\//g, blank)
    .replace(/url\([^)]*\)|"[^"\n]*"|'[^'\n]*'/g, (text) => text.replace(/[;{}]/g, ' '))
    .replace(/@import[^;\n]*;/g, blank);
  const found: Declaration[] = [];
  for (const match of cleaned.matchAll(
    /[{};]\s*(-{0,2}[a-zA-Z][\w-]*)\s*:\s*([^;{}]+?)\s*(?=[;}])/g,
  )) {
    const start = (match.index ?? 0) + match[0].indexOf(match[1]);
    found.push({
      property: match[1].toLowerCase(),
      value: match[2].replace(/\s+/g, ' '),
      line: cleaned.slice(0, start).split('\n').length,
    });
  }
  return found;
}

const describeAll = (found: Declaration[]) =>
  found.map(({ property, value, line }) => `globals.css:${line} ${property}: ${value}`);

function rawColours(css: string): string[] {
  return describeAll(
    declarations(css).filter(({ property, value }) => property !== 'content' && RAW_COLOUR.test(value)),
  );
}

function offScale(css: string): string[] {
  return describeAll(
    declarations(css)
      .filter(({ property }) => SCALED_PROPERTIES.test(property))
      // A quoted string in one of these properties is a font name.
      .filter(({ value }) => RAW_LENGTH.test(value) || RAW_DURATION.test(value) || /['"]/.test(value)),
  );
}

describe('design tokens', () => {
  it('keeps every colour in globals.css behind a token', () => {
    expect(rawColours(globalsCss)).toEqual([]);
  });

  it('keeps type, spacing, radius and motion in globals.css on the scale', () => {
    expect(offScale(globalsCss)).toEqual([]);
  });

  it('keeps colour literals out of components', () => {
    const offenders = Object.entries(sources).flatMap(([path, text]) =>
      text
        .split('\n')
        .map((line, index) => ({ line, index }))
        .filter(({ line }) => /['"`]#[0-9a-f]{3,8}['"`]/i.test(line))
        .map(({ index }) => `${path}:${index + 1}`),
    );
    expect(offenders).toEqual([]);
  });

  it.each([
    ['one-line rule', '.a { color: #ff0000; }'],
    ['value over several lines', '.a {\n  box-shadow: 0 0 0 1px var(--border),\n    0 2px 4px rgba(0, 0, 0, 0.5);\n}'],
    ['named colour', '.a { color: red; }'],
    ['oklch()', '.a { background: oklch(70% 0.1 200); }'],
    ['custom property with a digit', '.a { --text-4: #ff0000; }'],
    ['after an @import on the same line', '@import url(x.css); .a { color: #f00; }'],
    ['after a nested rule', '.a { .b { gap: var(--s-1); } color: #f00; }'],
    ['inside a data URI', `.a { background: url("data:image/svg+xml;utf8,<svg fill='#ff0000'/>"); }`],
    ['percent-encoded in a data URI', `.a { background: url("data:image/svg+xml;utf8,<svg fill='%23ff0000'/>"); }`],
  ])('sees a raw colour: %s', (_, css) => {
    expect(rawColours(css)).toHaveLength(1);
  });

  it.each([
    ['font shorthand, any case', '.a { FONT: 600 10px/1.2 monospace; }'],
    ['animation duration', '.a { animation: spin 900ms linear; }'],
    ['animation delay', '.a { animation-delay: 0.2s; }'],
    ['exponent duration', '.a { animation: pulse 1e3ms; }'],
    ['transition-duration', '.a { transition-duration: 300ms; }'],
    ['pt', '.a { font-size: 9pt; }'],
    ['percent font size', '.a { font-size: 70%; }'],
    ['keyword font size', '.a { font-size: x-small; }'],
    ['viewport unit', '.a { padding: 2vw; }'],
    ['custom property with a digit', '.a { --s-5: 20px; padding: var(--s-5); }'],
  ])('sees an off-scale value: %s', (_, css) => {
    expect(offScale(css)).toHaveLength(1);
  });

  it('accepts tokens, zero durations, the font import and colour words in names', () => {
    const css = [
      "@import url('https://example.test/css?family=A:wght@400;600&display=swap');",
      '.a:hover { color: var(--text); transition: color var(--t-fast); }',
      '.b { animation-duration: 0ms; transition-duration: 0s; animation-delay: calc(var(--t-loop) / 5); }',
      '.c { color: var(--green); animation: red-pulse var(--t-loop); grid-area: blue-box; }',
      '.d { fill: url(#fade); content: "Black box"; border-radius: var(--r-full); }',
    ].join('\n');
    expect(rawColours(css)).toEqual([]);
    expect(offScale(css)).toEqual([]);
  });
});

// Each colour token is written once as light-dark(light, dark).
const PAIRS = [...tokensCss.matchAll(/--([\w-]+):\s*light-dark\(([^,]+),\s*(.+?)\);/g)];
type Rgba = [number, number, number, number];

function parseColour(text: string): Rgba {
  const hex = text.match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i);
  if (hex) {
    return [parseInt(hex[1], 16), parseInt(hex[2], 16), parseInt(hex[3], 16), 1];
  }
  const rgb = text.match(/^rgb\((\d+) (\d+) (\d+) \/ ([\d.]+)\)$/);
  if (!rgb) {
    throw new Error(`not a colour this test can read: ${text}`);
  }
  return [Number(rgb[1]), Number(rgb[2]), Number(rgb[3]), Number(rgb[4])];
}

const over = ([r, g, b, alpha]: Rgba, under: Rgba): Rgba => [
  r * alpha + under[0] * (1 - alpha),
  g * alpha + under[1] * (1 - alpha),
  b * alpha + under[2] * (1 - alpha),
  1,
];

/** WCAG 2 contrast ratio of two opaque colours. */
function contrast(one: Rgba, other: Rgba): number {
  const luminance = (colour: Rgba) => {
    const [r, g, b] = colour.slice(0, 3).map((channel) => {
      const c = channel / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [light, dark] = [luminance(one), luminance(other)].sort((a, b) => b - a);
  return (light + 0.05) / (dark + 0.05);
}

describe.each([
  ['light', 2],
  ['dark', 3],
] as const)('%s theme', (_, group) => {
  const colours = Object.fromEntries(PAIRS.map((pair) => [pair[1], parseColour(pair[group].trim())]));
  const surfaces = ['bg', 'surface', 'raised'];
  const below = (minimum: number, pairs: [string, string, Rgba][]) =>
    pairs
      .map(([text, where, ground]) => ({ text, where, ratio: contrast(colours[text], ground) }))
      .filter(({ ratio }) => !(ratio >= minimum))
      .map(({ text, where, ratio }) => `${text} on ${where}: ${ratio.toFixed(2)}`);

  it('keeps text readable on every surface', () => {
    const inks = ['text', 'text-2', 'text-3', 'accent', 'ok', 'warn', 'danger'];
    expect(
      below(4.5, inks.flatMap((ink) => surfaces.map((s): [string, string, Rgba] => [ink, s, colours[s]]))),
    ).toEqual([]);
  });

  it('keeps text readable on tinted rows, badges and buttons', () => {
    // Outcome tints also sit on hovered rows and in menus (raised); the accent tint does not.
    const tinted = [
      ...['text', 'text-2', 'text-3', 'accent'].map((ink) => ({ ink, tint: 'accent-soft', on: ['bg', 'surface'] })),
      ...['ok', 'warn', 'danger'].map((ink) => ({ ink, tint: `${ink}-soft`, on: surfaces })),
    ].flatMap(({ ink, tint, on }) =>
      on.map((s): [string, string, Rgba] => [
        ink,
        `${tint} over ${s}`,
        over(colours[tint], colours[s]),
      ]),
    );
    const marks = ['orange', 'purple', 'green', 'pink', 'teal', 'indigo', 'brown', 'grey'].map((kind): [string, string, Rgba] => [
      'mark-ink',
      `mark-${kind}`,
      colours[`mark-${kind}`],
    ]);
    expect(below(4.5, [...tinted, ['btn-text', 'btn', colours.btn], ['text', 'mark', colours.mark], ...marks])).toEqual([]);
  });

  it('keeps the edges of inputs and the focus ring visible', () => {
    const edges = ['border-strong', 'accent'];
    expect(
      below(3, edges.flatMap((edge) => surfaces.map((s): [string, string, Rgba] => [edge, s, colours[s]]))),
    ).toEqual([]);
  });
});

describe('theme and type rules', () => {
  it('gives every colour token a light and a dark value', () => {
    const single = declarations(tokensCss)
      .filter(({ value }) => RAW_COLOUR.test(value) && !/light-dark\(/.test(value))
      .map(({ property }) => property);
    expect(PAIRS.length).toBeGreaterThan(15);
    expect(single).toEqual([]);
    expect(tokensCss).toMatch(/color-scheme:\s*light dark;/);
  });

  it('loads nothing from another host', () => {
    // `//host/…` counts too. In components only what the browser fetches by itself.
    expect(`${globalsCss}${tokensCss}${indexHtml}`).not.toMatch(/@import|https?:\/\/(?!www\.w3\.org)|["'(=]\s*\/\//);
    const fetched = Object.entries(sources).filter(([, text]) => /\b(?:src|srcSet|href)=[{"'`]+(?:https?:)?\/\//.test(text));
    expect(fetched.map(([path]) => path)).toEqual([]);
  });

  it('writes text only in the inks whose contrast is checked above', () => {
    const inks = /^(?:inherit|var\(--(?:text|text-2|text-3|accent|ok|warn|danger|btn-text|mark-ink)\))$/;
    const other = declarations(globalsCss).filter(({ property, value }) => property === 'color' && !inks.test(value));
    expect(describeAll(other)).toEqual([]);
    // The browser's own placeholder grey is under 4.5:1 on the inputs.
    expect(globalsCss).toMatch(/::placeholder\s*\{[^}]*color: var\(--text-3\);[^}]*opacity: 1;/);
  });

  it('takes every font from a token, and sets quoted passages in the serif', () => {
    const fonts = declarations(globalsCss).filter(({ property }) => /^font(?:-family)?$/.test(property));
    expect(describeAll(fonts.filter(({ value }) => !/^(?:inherit|var\(--font-(?:sans|quote|mono)\))$/.test(value)))).toEqual([]);
    expect(globalsCss).toMatch(/\.note-quote \{[^}]*var\(--font-quote\)/);
  });

  it('uses monospace only for code, IDs and raw tool data', () => {
    const users = [...globalsCss.matchAll(/([^{}]+)\{[^{}]*var\(--font-mono\)[^{}]*\}/g)].map((rule) =>
      rule[1].trim(),
    );
    expect(users.sort()).toEqual([
      '.agent-tool-block pre',
      '.answer-prose code',
      '.source-file.is-data', // an experiment's JSON
    ]);
  });

  it('never hides an empty status line: a hidden one takes no focus and is not announced', () => {
    // jsdom does not apply the stylesheet, so no component test can see this.
    const hidden = [...globalsCss.matchAll(/([^{}]*status:empty[^{}]*)\{[^{}]*display: none/g)].map((rule) => rule[1].trim());
    expect(hidden).toEqual([]);
  });

  it('writes labels as words, not in spaced capitals', () => {
    expect(globalsCss).not.toMatch(/text-transform|small-caps/);
    expect(tokensCss).not.toMatch(/--tracking/);
  });
});
