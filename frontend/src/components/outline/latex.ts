import type { Definition, FootnoteDefinition, List, Nodes, Parents, RootContent, Table } from 'mdast';
import { everyNode, readMarkdown } from '../notebook/readMarkdown';

const MATH: Record<string, string> = {
  α: '\\alpha', β: '\\beta', γ: '\\gamma', δ: '\\delta', ε: '\\varepsilon', ϵ: '\\epsilon', ζ: '\\zeta', η: '\\eta', θ: '\\theta', ϑ: '\\vartheta',
  ι: '\\iota', κ: '\\kappa', λ: '\\lambda', μ: '\\mu', ν: '\\nu', ξ: '\\xi', ο: 'o', π: '\\pi', ρ: '\\rho', σ: '\\sigma', ς: '\\varsigma', τ: '\\tau',
  υ: '\\upsilon', φ: '\\varphi', ϕ: '\\phi', χ: '\\chi', ψ: '\\psi', ω: '\\omega',
  Α: 'A', Β: 'B', Γ: '\\Gamma', Δ: '\\Delta', Ε: 'E', Ζ: 'Z', Η: 'H', Θ: '\\Theta', Ι: 'I', Κ: 'K', Λ: '\\Lambda', Μ: 'M', Ν: 'N', Ξ: '\\Xi', Ο: 'O',
  Π: '\\Pi', Ρ: 'P', Σ: '\\Sigma', Τ: 'T', Υ: '\\Upsilon', Φ: '\\Phi', Χ: 'X', Ψ: '\\Psi', Ω: '\\Omega',
  '−': '-', '×': '\\times', '÷': '\\div', '±': '\\pm', '∓': '\\mp', '·': '\\cdot', '⋅': '\\cdot', '∗': '*', '∘': '\\circ', '◦': '\\circ', '∙': '\\bullet',
  '≤': '\\le', '≥': '\\ge', '⩽': '\\le', '⩾': '\\ge', '≠': '\\neq', '≈': '\\approx', '≡': '\\equiv', '∼': '\\sim', '≃': '\\simeq', '≅': '\\cong', '∝': '\\propto',
  '≪': '\\ll', '≫': '\\gg', '≜': '\\stackrel{\\triangle}{=}', '≺': '\\prec', '≻': '\\succ', '∈': '\\in', '∉': '\\notin', '∋': '\\ni', '⊂': '\\subset', '⊃': '\\supset',
  '⊆': '\\subseteq', '⊇': '\\supseteq', '∪': '\\cup', '∩': '\\cap', '∅': '\\emptyset', '∖': '\\setminus', '∀': '\\forall', '∃': '\\exists', '¬': '\\neg',
  '∧': '\\wedge', '∨': '\\vee', '⊕': '\\oplus', '⊗': '\\otimes', '⊙': '\\odot', '⊥': '\\perp', '⊤': '\\top', '⊢': '\\vdash', '⊨': '\\models',
  '∥': '\\Vert', '‖': '\\Vert', '∣': '\\mid', '⟨': '\\langle', '⟩': '\\rangle', '〈': '\\langle', '〉': '\\rangle', '⌈': '\\lceil', '⌉': '\\rceil', '⌊': '\\lfloor', '⌋': '\\rfloor',
  '→': '\\rightarrow', '←': '\\leftarrow', '↔': '\\leftrightarrow', '↑': '\\uparrow', '↓': '\\downarrow', '↕': '\\updownarrow', '⇒': '\\Rightarrow', '⇐': '\\Leftarrow',
  '⇔': '\\Leftrightarrow', '↦': '\\mapsto', '⟶': '\\longrightarrow', '⟵': '\\longleftarrow', '↗': '\\nearrow', '↘': '\\searrow', '↙': '\\swarrow', '↖': '\\nwarrow',
  '∂': '\\partial', '∇': '\\nabla', '∆': '\\Delta', '∞': '\\infty', '√': '\\surd', '∑': '\\sum', '∏': '\\prod', '∫': '\\int', '∮': '\\oint', ℓ: '\\ell', ℏ: '\\hbar',
  ℜ: '\\Re', ℑ: '\\Im', ℵ: '\\aleph', '∠': '\\angle', '△': '\\triangle', '▷': '\\triangleright', '◁': '\\triangleleft', '⋆': '\\star', '★': '\\star', '☆': '\\star',
  '♢': '\\diamondsuit', '◇': '\\diamondsuit', '♣': '\\clubsuit', '♠': '\\spadesuit', '♥': '\\heartsuit', '♡': '\\heartsuit',
  '⎡': '[', '⎢': '[', '⎣': '[', '⎤': ']', '⎥': ']', '⎦': ']', '⎛': '(', '⎜': '(', '⎝': '(', '⎞': ')', '⎟': ')', '⎠': ')',
  '⎧': '\\{', '⎨': '\\{', '⎩': '\\{', '⎪': '|', '⎫': '\\}', '⎬': '\\}', '⎭': '\\}', '∴': '.\\raise1ex\\hbox{.}.', '∵': '\\raise1ex\\hbox{.}.\\raise1ex\\hbox{.}',
  '⋯': '\\cdots', '⋮': '\\vdots', '⋱': '\\ddots', '′': '{}^{\\prime}', '″': '{}^{\\prime\\prime}', '°': '{}^{\\circ}',
};

// In these fonts: that of Latin letters.
const WORDS: Record<string, string> = {
  '\\': '\\textbackslash{}', '~': '\\textasciitilde{}', '^': '\\textasciicircum{}', '`': '\\textasciigrave{}',
  '’': "'", '‘': '\\textquoteleft{}', '“': '\\textquotedblleft{}', '”': '\\textquotedblright{}', '„': '\\quotedblbase{}', '‚': '\\quotesinglbase{}',
  '–': '\\textendash{}', '—': '\\textemdash{}', '―': '\\textemdash{}', '‐': '-', '‑': '-', '…': '\\ldots{}', '•': '\\textbullet{}', '●': '\\textbullet{}', '▪': '\\textbullet{}',
  '■': '\\rule{1ex}{1ex}', '□': '[\\,]', '✓': '\\ensuremath{\\surd}', '✔': '\\ensuremath{\\surd}', '✗': '\\ensuremath{\\times}', '✘': '\\ensuremath{\\times}',
  '†': '\\dag{}', '‡': '\\ddag{}', '§': '\\S{}', '¶': '\\P{}', '©': '\\copyright{}', '®': '\\textregistered{}', '™': '\\texttrademark{}', '€': '\\texteuro{}',
  '´': "\\'{}", '¨': '\\"{}', '˜': '\\~{}', ˆ: '\\^{}', ˇ: '\\v{}', '¯': '\\={}', '˙': '\\.{}', '˘': '\\u{}', '¸': '\\c{}', µ: '\\ensuremath{\\mu}',
  '\u00a0': '~', '\u00ad': '\\-', ª: '\\textordfeminine{}', º: '\\textordmasculine{}',
};

/** Over the letter before, when there is no letter that has it. */
const ACCENTS: Record<string, string> = {
  '\u0300': '`', '\u0301': "'", '\u0302': '^', '\u0303': '~', '\u0304': '=', '\u0306': 'u', '\u0307': '.', '\u0308': '"', '\u030a': 'r', '\u030b': 'H', '\u030c': 'v', '\u0327': 'c', '\u0328': 'k',
};

// What every LaTeX with this preamble has: ASCII, Latin-1 and nearly all of Latin Extended-A.
const isKnown = (char: string) => /[\n -~¡-ſ]/.test(char) && !/[ĦħĸĿŀŉŦŧſ]/.test(char);
const isUnseen = (char: string) => /[\ufffc\p{Cc}\p{Cf}\p{Co}\p{Cn}\p{Cs}\p{M}]/u.test(char);

function charOf(char: string): string {
  const own = MATH[char] ? `\\ensuremath{${MATH[char]}}` : (WORDS[char] ?? (/[#$%&_{}]/.test(char) ? `\\${char}` : ''));
  if (own || isKnown(char)) {
    return own || char;
  }
  if (/\s/.test(char)) {
    return ' ';
  }
  const plain = char.normalize('NFKC'); // a letter of a formula, two joined letters, a small number
  return plain !== char ? Array.from(plain, charOf).join('') : isUnseen(char) ? '' : char;
}

/** Words as LaTeX prints them, whatever is in them. */
export const asLatex = (text: string): string =>
  text
    .normalize('NFC')
    // It would join these into a dash, a quotation mark or an arrow head.
    .split(/(?<=([-<>,']))(?=\1)/)
    .filter((_, index) => index % 2 === 0)
    .map((part) =>
      part
        .split(/(\p{L}[\u0300-\u0328])/u)
        .map((piece, index) => {
          const accent = index % 2 === 1 ? ACCENTS[piece.slice(-1)] : '';
          return accent ? `\\${accent}{${charOf(piece.slice(0, -1))}}` : Array.from(piece, charOf).join('');
        })
        .join(''),
    )
    .join('{}');

const LEVELS = ['section', 'subsection', 'subsubsection', 'paragraph', 'subparagraph'];
const NESTED = 4; // LaTeX refuses more

/** A heading, 1 for a section. */
export const heading = (title: string, depth: number) => `\\${LEVELS[Math.min(depth, LEVELS.length) - 1]}{${asLatex(title)}}`;

// A place where a line can end, short of the edge. The space is only there when it does.
const BREAK = '\\hspace{0pt plus 4em}\\penalty0\\hspace{0pt plus -4em}';
const LINE = 60; // about as many letters as stand in one, at least

/** The same, and what has no space for long, such as a key or an address, can go on in the next line: else it goes over
 * the edge of the page. `room`: how many letters stand in a line. In a cell of a table that is few, and LaTeX itself
 * divides the words. */
function asLines(text: string, room: number): string {
  const piece = Math.max(2, Math.min(12, Math.floor(room / 2)));
  return text
    .split(new RegExp(`(\\S{${room},})`))
    .map((part, index) =>
      index % 2 === 0 || (part.length < LINE && /^\P{L}?\p{L}+\P{L}?$/u.test(part))
        ? asLatex(part)
        : part.split(new RegExp(`(\\S{${piece}})(?=[^\\s\\p{M}])`, 'u')).filter(Boolean).map(asLatex).join(BREAK),
    )
    .join('');
}

/** What a list that does not begin at 1 says itself. */
const numberOf = ({ ordered, start }: List, index: number) => (ordered && (start ?? 1) !== 1 ? `[${(start ?? 1) + index}.]` : '');

/** Its words alone. */
const wordsOf = (node: Nodes): string =>
  everyNode(node)
    .map((one) => ('value' in one ? one.value : 'alt' in one ? (one.alt ?? '') : one.type === 'paragraph' ? ' ' : ''))
    .join('')
    .replace(/\s+/g, ' ')
    .trim();

/** Markdown as the body of a LaTeX document. */
export function toLatex(markdown: string): string {
  const root = readMarkdown(markdown);
  const definitions = new Map<string, Definition>();
  const footnotes = new Map<string, FootnoteDefinition>();
  const cited = new Set<string>();
  for (const node of everyNode(root)) {
    // As in Markdown: of two with the same name the first counts.
    if (node.type === 'definition' && !definitions.has(node.identifier)) {
      definitions.set(node.identifier, node);
    } else if (node.type === 'footnoteDefinition' && !footnotes.has(node.identifier)) {
      footnotes.set(node.identifier, node);
    } else if (node.type === 'linkReference' || node.type === 'imageReference') {
      cited.add(node.identifier);
    }
  }
  const firstNotes = new Set(footnotes.values());
  // The footnotes of a block that LaTeX would lose, or not read, where they are cited; they come after it.
  let after: string[] | null = null;
  let isInNote = false;
  let room = LINE;

  const inline = ({ children }: Parents, nested: number): string =>
    children.reduce((text, node) => {
      const next = render(node, nested);
      // It refuses a new line where there is none yet.
      return text + (node.type === 'break' && !/[^\s{}]/.test(text) ? '\\leavevmode' : '') + next;
    }, '');
  const blocks = ({ children }: Parents, nested: number): string => (children as RootContent[]).map((node) => render(node, nested)).filter(Boolean).join('\n\n');
  const link = (node: Parents, url: string | undefined, nested: number) => {
    const text = inline(node, nested);
    const key = /^cite:([\w:.+/-]+)$/.exec(url ?? '')?.[1];
    if (key) {
      const pages = text.replace(/\. /g, '.~');
      return `\\cite${pages ? `[${pages.includes(']') ? `{${pages}}` : pages}]` : ''}{${key}}`;
    }
    if (!url || !/^(?:https?:|mailto:)/i.test(url)) {
      return text;
    }
    const target = url.replace(/[^!-~]|[\\{}^`"<>|]/gu, encodeURIComponent).replace(/[%#&]/g, '\\$&');
    return `\\href{${target}}{${text}}`;
  };
  const group = (name: string, inside: string) => `\\begin{${name}}\n${inside}\n\\end{${name}}`;

  function table({ children: rows }: Table, nested: number): string {
    const columns = Math.max(...rows.map(({ children }) => children.length));
    const letters = Math.max(1, (70 * (1 - 0.15 * nested)) / columns); // about so many in a line of a cell
    room = Math.min(LINE, Math.max(4, Math.floor(letters * 0.7)));
    const [head, ...body] = rows.map(({ children }) => Array.from({ length: columns }, (_, at) => (children[at] ? inline(children[at], nested) : '')));
    // It divides no word that is the first of a cell, unless something stands before it.
    const isLong = new RegExp(`^\\S{${room},}`);
    const begin = (cell: string) => (isLong.test(cell) ? '{}\\hspace{0pt}' : '{}');
    room = LINE;
    const heights = rows.map(({ children }) => Math.max(1, ...children.map((cell) => Math.ceil(wordsOf(cell).length / letters))));
    // LaTeX breaks no row over two pages, and prints what is wider than the page beside it.
    if (columns > 8 || Math.max(...heights) > 30) {
      const names = rows[0].children.map((cell) => asLatex(wordsOf(cell)));
      const named = (cell: string, at: number) => (cell ? `${names[at] ? `\\textbf{${names[at]}}: ` : ''}${cell}` : '');
      const isHeadShown = body.length === 0 || head.some((cell) => cell.includes('\\footnotemark'));
      return [...(isHeadShown ? [head] : []), ...body.map((cells) => cells.map(named))].map((cells) => cells.filter(Boolean).join('\n\n')).join('\n\n\\noindent\\hrulefill\n\n');
    }
    // Nor a table: each is some rows, with columns as wide as in the others.
    const lines = [`${head.map((cell) => (cell ? `${begin(cell).slice(2)}\\textbf{${cell}}` : '{}')).join(' & ')} \\\\ \\hline`, ...body.map((cells) => `${cells.map((cell) => `${begin(cell)}${cell}`).join(' & ')} \\\\`)];
    const pieces: string[][] = [];
    let height = Infinity;
    lines.forEach((line, index) => {
      height += heights[index];
      if (height > 15) {
        pieces.push([]);
        height = heights[index];
      }
      pieces[pieces.length - 1].push(line);
    });
    const width = (0.94 / columns - 0.02).toFixed(3);
    return pieces.map((piece) => `\\noindent\\begin{tabular}{*{${columns}}{p{${width}\\linewidth}}}\n${piece.join('\n')}\n\\end{tabular}`).join('\n\n');
  }

  function footnote(note: FootnoteDefinition): string {
    if (isInNote) {
      return ` (${asLines(wordsOf(note), room)})`; // LaTeX prints no note of a note
    }
    const around = room;
    isInNote = true;
    room = LINE;
    const text = blocks(note, NESTED);
    isInNote = false;
    room = around;
    if (!after) {
      return `\\footnote{${text}}`;
    }
    after.push(text);
    return '\\footnotemark{}';
  }

  /** One block, with its footnotes where LaTeX prints them. */
  function block(node: RootContent): string {
    const holds = everyNode(node).some((one) => ['table', 'strong', 'emphasis', 'delete', 'link', 'linkReference', 'heading'].includes(one.type) && everyNode(one).some(({ type }) => type === 'footnoteReference'));
    after = holds ? [] : null;
    const text = render(node, 0);
    const notes = after ?? [];
    after = null;
    const back = notes.length > 1 ? `\\addtocounter{footnote}{-${notes.length - 1}}` : '';
    return [text, ...notes.map((note, index) => `${index > 0 ? '\\stepcounter{footnote}' : back}\\footnotetext{${note}}`)].filter(Boolean).join('\n\n');
  }

  function render(node: Nodes, nested: number): string {
    switch (node.type) {
      case 'text':
        return asLines(node.value.replace(/\s*\n\s*/g, ' '), room);
      case 'html':
        return asLines(node.value, room);
      case 'inlineCode':
        return `\\texttt{${asLines(node.value.replace(/\n/g, ' '), room)}}`;
      case 'code':
        // As lines of text, not `verbatim`: that has no Greek letters, and ends at its own name.
        return group('flushleft', `\\ttfamily\\small\n${[...(node.meta ? [`${node.lang} ${node.meta}`] : []), ...node.value.split('\n')].map((line) => `\\mbox{}${asLines(line.replace(/\t/g, '    '), room).replace(/ (?= )|^ /g, '~')}`).join('\\\\{}\n')}`);
      case 'strong':
        return `\\textbf{${inline(node, nested)}}`;
      case 'emphasis':
        return `\\emph{${inline(node, nested)}}`;
      case 'delete':
        return `[struck out: ${inline(node, nested)}]`;
      case 'break':
        return '\\\\{}\n';
      case 'link':
        return link(node, node.url, nested);
      case 'linkReference':
        return link(node, definitions.get(node.identifier)?.url, nested);
      case 'image':
      case 'imageReference':
        return asLatex(node.alt || 'Image');
      case 'footnoteReference': {
        const note = footnotes.get(node.identifier);
        footnotes.delete(node.identifier); // once; one can also point at itself
        return note ? footnote(note) : '';
      }
      case 'footnoteDefinition':
        return firstNotes.has(node) ? '' : blocks(node, nested); // it is where it is cited
      case 'definition':
        return cited.has(node.identifier) && definitions.get(node.identifier) === node ? '' : asLines(`[${node.label ?? node.identifier}]: ${node.url}${node.title ? ` "${node.title}"` : ''}`, room);
      case 'heading':
        return `\\textbf{${inline(node, nested)}}`;
      case 'thematicBreak':
        return '\\noindent\\hrulefill';
      case 'blockquote':
        return nested < NESTED ? group('quote', blocks(node, nested + 1)) : blocks(node, nested);
      case 'list':
        return nested < NESTED
          ? group(node.ordered ? 'enumerate' : 'itemize', node.children.map((item, index) => `\\item${numberOf(node, index)} {}${render(item, nested + 1)}`).join('\n'))
          : node.children.map((item, index) => `${node.ordered ? `${(node.start ?? 1) + index}.` : '\\textendash{}'} ${render(item, nested)}`).join('\n\n');
      case 'listItem':
        return `${typeof node.checked === 'boolean' ? (node.checked ? '[x] ' : '[\\,] ') : ''}${blocks(node, nested)}`;
      case 'table':
        return table(node, nested);
      case 'root':
        return blocks(node, nested);
      default:
        return 'children' in node ? inline(node, nested) : '';
    }
  }
  const parts = root.children.map(block);
  // Footnotes nothing points at would be lost. One of them can point at the next.
  for (const [name, note] of footnotes) {
    footnotes.delete(name);
    parts.push(...note.children.map(block));
  }
  return parts.filter(Boolean).join('\n\n');
}

/** A whole document that every LaTeX can read, with no package that is not in the smallest one. */
export function latexDocument(title: string, body: string): string {
  const unknown = [...new Set(Array.from(title + body).filter((char) => !isKnown(char)))].map((char) => {
    const code = (char.codePointAt(0) as number).toString(16).toUpperCase().padStart(4, '0');
    return `  \\DeclareUnicodeCharacter{${code}}{[U+${code}]}`;
  });
  return `% Made with RCA. To use it in a document of your own, take what is between
% \\maketitle and \\end{document}; the preamble needs the packages below.
\\documentclass{article}
\\usepackage{iftex}
\\ifPDFTeX
  \\usepackage[utf8]{inputenc}
  \\usepackage[T1]{fontenc}
  \\usepackage{textcomp}
${unknown.length > 0 ? `  % Letters that pdfLaTeX does not have; XeLaTeX and LuaLaTeX print them with a font that does.\n${unknown.join('\n')}\n` : ''}\\fi
\\usepackage[hidelinks]{hyperref}
\\emergencystretch=3em
\\title{${asLatex(title)}}
\\author{}
\\date{}
\\begin{document}
\\maketitle

${body}

\\end{document}
`;
}
