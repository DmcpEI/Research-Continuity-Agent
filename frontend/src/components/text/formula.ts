/** Formulas as models write them (LaTeX), turned into MathML, which browsers draw themselves. */

/** A piece of the page, as react-markdown takes it. */
export type Drawn = { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: Drawn[] };

const SYMBOLS: Record<string, string> = {
  alpha: 'α', beta: 'β', gamma: 'γ', delta: 'δ', epsilon: 'ϵ', varepsilon: 'ε', zeta: 'ζ', eta: 'η', theta: 'θ',
  vartheta: 'ϑ', iota: 'ι', kappa: 'κ', lambda: 'λ', mu: 'μ', nu: 'ν', xi: 'ξ', pi: 'π', rho: 'ρ', sigma: 'σ',
  tau: 'τ', upsilon: 'υ', phi: 'ϕ', varphi: 'φ', chi: 'χ', psi: 'ψ', omega: 'ω', Gamma: 'Γ', Delta: 'Δ',
  Theta: 'Θ', Lambda: 'Λ', Xi: 'Ξ', Pi: 'Π', Sigma: 'Σ', Upsilon: 'Υ', Phi: 'Φ', Psi: 'Ψ', Omega: 'Ω',
  ell: 'ℓ', infty: '∞', partial: '∂', nabla: '∇', emptyset: '∅', varnothing: '∅', hbar: 'ℏ', top: '⊤', bot: '⊥',
};
const OPERATORS: Record<string, string> = {
  times: '×', cdot: '⋅', cdots: '⋯', ldots: '…', dots: '…', in: '∈', notin: '∉', ni: '∋', le: '≤', leq: '≤',
  ge: '≥', geq: '≥', ne: '≠', neq: '≠', ll: '≪', gg: '≫', approx: '≈', sim: '∼', simeq: '≃', cong: '≅',
  equiv: '≡', propto: '∝', to: '→', rightarrow: '→', longrightarrow: '⟶', leftarrow: '←', gets: '←',
  leftrightarrow: '↔', Rightarrow: '⇒', implies: '⟹', Leftarrow: '⇐', Leftrightarrow: '⇔', iff: '⟺',
  mapsto: '↦', cap: '∩', cup: '∪', subset: '⊂', subseteq: '⊆', supset: '⊃', supseteq: '⊇', setminus: '∖',
  wedge: '∧', land: '∧', vee: '∨', lor: '∨', neg: '¬', lnot: '¬', forall: '∀', exists: '∃', pm: '±', mp: '∓',
  div: '÷', ast: '∗', star: '⋆', circ: '∘', oplus: '⊕', otimes: '⊗', odot: '⊙', langle: '⟨', rangle: '⟩',
  lfloor: '⌊', rfloor: '⌋', lceil: '⌈', rceil: '⌉', mid: '∣', parallel: '∥', perp: '⟂', sum: '∑', prod: '∏',
  int: '∫', models: '⊨', vdash: '⊢', '{': '{', '}': '}', '|': '‖', '#': '#', '%': '%', '&': '&', _: '_', $: '$',
};
const FUNCTIONS = new Set('arg argmax argmin cos cosh det dim exp inf ker lim ln log max min Pr sin sinh sup tan tanh'.split(' '));
const ACCENTS: Record<string, string> = {
  hat: '^', widehat: '^', tilde: '~', widetilde: '~', bar: '¯', overline: '¯', vec: '→', overrightarrow: '→',
  overleftarrow: '←', dot: '˙', ddot: '¨',
};
const WORDS = new Set('text textrm textbf textit textsf texttt mathrm operatorname mbox'.split(' '));
/** Where Unicode has the capitals of a style; null for one drawn as plain letters. */
const STYLES: Record<string, number | null> = {
  mathbf: 0x1d400, boldsymbol: 0x1d400, bm: 0x1d400, mathcal: 0x1d4d0, mathscr: 0x1d4d0, mathbb: 0x1d538,
  mathit: null, mathsf: null,
};
const SPACES = new Set([',', ';', ':', ' ', 'quad', 'qquad', 'space']);
const IGNORED = new Set(['!', 'big', 'Big', 'bigl', 'bigr', 'Bigl', 'Bigr', 'displaystyle']);
const DOUBLE_STRUCK: Record<string, string> = { C: 'ℂ', H: 'ℍ', N: 'ℕ', P: 'ℙ', Q: 'ℚ', R: 'ℝ', Z: 'ℤ' };

/** Not `in`: a model may write \\constructor, which every object has. */
const has = (table: object, name: string) => Object.prototype.hasOwnProperty.call(table, name);

/** Latin letters in a style; the small ones stand right after the capitals. */
const styled = (text: string, capitals: number) =>
  text.replace(/[A-Za-z]/g, (letter) => {
    const place = letter.charCodeAt(0) - (letter > 'Z' ? 97 - 26 : 65);
    return (capitals === 0x1d538 && DOUBLE_STRUCK[letter]) || String.fromCodePoint(capitals + place);
  });

const element = (tagName: string, properties: Record<string, unknown>, ...children: (Drawn | string)[]): Drawn => ({
  type: 'element',
  tagName,
  properties,
  children: children.map((child) => (typeof child === 'string' ? { type: 'text', value: child } : child)),
});
const el = (name: string, ...children: (Drawn | string)[]) => element(name, {}, ...children);
const textOf = ({ value, children }: Drawn): string => value ?? (children ?? []).map(textOf).join('');
/** Brackets grow with what is between them only after \\left and \\right; else "|x|²" gets one tall bar. */
const BRACKET = /^[()[\]{}|‖⟨⟩⌊⌋⌈⌉]$/;
const sign = (text: string, grows = false) => (BRACKET.test(text) ? element('mo', { stretchy: String(grows) }, text) : el('mo', text));
const row = (parts: Drawn[]) => (parts.length === 1 ? parts[0] : el('mrow', ...parts));

class Reader {
  private tokens: string[];
  constructor(tex: string) {
    this.tokens = tex.match(/\\[a-zA-Z]+|\\[^]|\s+|\d+(?:\.\d+)?|[A-Za-z]+|[^]/gu) ?? [];
    this.tokens.reverse(); // read from the end, so that taking one is cheap
  }

  private skipSpace() {
    while (/^\s/.test(this.tokens[this.tokens.length - 1] ?? '')) {
      this.tokens.pop();
    }
  }

  /** The parts up to the closing brace, or to the end of the formula. */
  parts(isGroup: boolean): Drawn[] {
    const found: Drawn[] = [];
    for (;;) {
      this.skipSpace();
      const next = this.tokens[this.tokens.length - 1];
      if (next === undefined || next === '}') {
        if ((next === '}') !== isGroup) {
          throw new Error('braces do not match');
        }
        this.tokens.pop();
        return found;
      }
      const base = next === '^' || next === '_' ? el('mrow') : this.atom();
      if (base) {
        found.push(this.withScripts(base));
      }
    }
  }

  private withScripts(base: Drawn): Drawn {
    let below: Drawn | undefined;
    const above: Drawn[] = [];
    let hasPower = false;
    for (;;) {
      this.skipSpace();
      const next = this.tokens[this.tokens.length - 1];
      if (next === '\\limits') {
        this.tokens.pop(); // the browser places them
      } else if (next === "'") {
        this.tokens.pop();
        above.push(el('mo', '′'));
      } else if (next === '^' && !hasPower) {
        this.tokens.pop();
        hasPower = true;
        above.push(this.argument());
      } else if (next === '_' && !below) {
        this.tokens.pop();
        below = this.argument();
      } else if (next === '^' || next === '_') {
        throw new Error('two of the same script');
      } else {
        break;
      }
    }
    if (below && above.length > 0) {
      return el('msubsup', base, below, row(above));
    }
    return below ? el('msub', base, below) : above.length > 0 ? el('msup', base, row(above)) : base;
  }

  /** What a command or a script applies to: a group in braces, or one sign ("x_10" is x₁0). */
  private argument(): Drawn {
    this.skipSpace();
    const next = this.tokens.pop();
    if (next === undefined || next === '}' || next === '^' || next === '_') {
      throw new Error('something is missing');
    }
    if (next === '{') {
      return row(this.parts(true));
    }
    if (/^[A-Za-z\d]{2}/.test(next)) {
      this.tokens.push(next.slice(1), next[0]);
    } else {
      this.tokens.push(next);
    }
    return this.atom() ?? el('mrow');
  }

  /** The text of a group as it is written. */
  private words(): string {
    this.skipSpace();
    if (this.tokens.pop() !== '{') {
      throw new Error('no text');
    }
    let text = '';
    for (;;) {
      const next = this.tokens.pop();
      if (next === '}') {
        return text;
      }
      if (next === undefined || next === '{' || /^\\[a-zA-Z]/.test(next)) {
        throw new Error('not only text');
      }
      text += next.replace(/^\\/, '');
    }
  }

  private atom(): Drawn | null {
    const token = this.tokens.pop() ?? '';
    if (token === '{') {
      return row(this.parts(true));
    }
    if (/^\d/.test(token)) {
      return el('mn', token);
    }
    if (/^\p{L}/u.test(token)) {
      return el('mi', token); // one letter is drawn slanted, a name of several upright
    }
    if (!token.startsWith('\\')) {
      if (/[&$#%]/.test(token)) {
        throw new Error('not in a formula');
      }
      return token === '~' ? element('mspace', { width: '0.3em' }) : sign({ '-': '−', '*': '∗' }[token] ?? token);
    }
    const name = token.slice(1);
    if (has(SYMBOLS, name)) {
      return el('mi', SYMBOLS[name]);
    }
    if (has(OPERATORS, name)) {
      return sign(OPERATORS[name]);
    }
    if (FUNCTIONS.has(name)) {
      return el('mrow', el('mi', name), element('mspace', { width: '0.17em' }));
    }
    if (has(ACCENTS, name)) {
      return element('mover', { accent: 'true' }, this.argument(), el('mo', ACCENTS[name]));
    }
    if (WORDS.has(name)) {
      return el('mtext', this.words().replace(/^ | $/g, '\u00a0'));
    }
    if (has(STYLES, name)) {
      const inner = this.argument();
      const capitals = STYLES[name];
      return capitals && inner.tagName === 'mi' ? el('mi', styled(textOf(inner), capitals)) : inner;
    }
    if (name === 'frac' || name === 'dfrac' || name === 'tfrac') {
      return el('mfrac', this.argument(), this.argument());
    }
    if (name === 'sqrt') {
      this.skipSpace();
      if (this.tokens[this.tokens.length - 1] === '[') {
        throw new Error('a root of another degree');
      }
      return el('msqrt', this.argument());
    }
    if (SPACES.has(name)) {
      return element('mspace', { width: name.endsWith('quad') ? '1em' : '0.2em' });
    }
    if (IGNORED.has(name)) {
      return null;
    }
    if (name === 'left' || name === 'right') {
      this.skipSpace();
      const next = this.tokens.pop() ?? '';
      const bracket = has(OPERATORS, next.slice(1)) ? OPERATORS[next.slice(1)] : next;
      if (bracket !== '.' && !BRACKET.test(bracket)) {
        throw new Error('no bracket');
      }
      return bracket === '.' ? null : sign(bracket, true); // "." is no bracket on this side
    }
    throw new Error(`unknown command ${name}`);
  }
}

/** The formula as MathML, or null when some of it cannot be read: it is then better left as written. */
export function drawFormula(tex: string, isBlock = false): Drawn | null {
  try {
    const parts = new Reader(tex).parts(false);
    return parts.length > 0 ? element('math', isBlock ? { display: 'block' } : {}, ...parts) : null;
  } catch {
    return null;
  }
}

/** Whether what stands between two dollars is a formula: not prices, a path, a template or a sentence. */
function looksLikeFormula(tex: string): boolean {
  if (/^\s|\s$/.test(tex)) {
    return false;
  }
  const bare = tex
    .replace(/\\(?:text\w*|mathrm|operatorname|mbox)\s*\{[^{}]*\}|\\[a-zA-Z]+/g, ' \\ ')
    .replace(/[_^]\s*\{[^{}]*\}/g, '');
  // "loss = \\frac…" holds a word and is a formula; two words in a row are text. "dx" is no word.
  const isSure = /\\[a-zA-Z]|[_^]\s*\{|\s=\s/.test(tex);
  const hasWord =
    /[A-Za-z]{2,}\s+[A-Za-z]{2,}/.test(bare) || (!isSure && /(?:^|[\s(])(?!d[a-z]\b)[a-z]{2,}(?=[\s)]|$)/.test(bare));
  const isAmount = /^\d[\d.,]*\s*[-+/(\s]/.test(tex) && !/[\\^_=<>]/.test(tex); // "5/h", "0.50 (input) / 1"
  if (hasWord || isAmount || /^(?:\/|\{\w+\})/.test(tex)) {
    return /^\w{1,3}$/.test(tex);
  }
  return /[\\^_=<>+|(){}[\]/*-]/.test(tex) || /^\w{1,3}'*(?:\s*,\s*\w{1,3}'*)*$/.test(tex);
}

// Only what the Markdown parser gives a construct and what it takes back; its types are not a dependency.
type Code = number | null;
type State = (code: Code) => State | undefined;
type Token = { formula?: { tex: string; isBlock: boolean; drawn: Drawn } };
type Effects = { enter: (type: string) => Token; exit: (type: string) => Token; consume: (code: Code) => void };
type Compile = { enter: (node: object, token: Token) => void; exit: (token: Token) => void };

const DOLLAR = 36;
const LONGEST = 2000;
const LONG = 20; // signs; a longer one may have to scroll in a narrow column
const isLineEnd = (code: Code) => code !== null && code < -2;
/** Line ends, tabs and the start of a text are negative or missing codes: a space. */
const toText = (code: Code) => (code === null || code < 0 ? ' ' : String.fromCharCode(code));

/**
 * `$…$` and `$$…$$` as a part of Markdown, read by the parser itself. So code, links, table cells and
 * the ">" of a quote are settled before, and what is no formula stays exactly as it was.
 */
function tokenizeFormula(this: { previous: Code }, effects: Effects, ok: State, nok: State): State {
  const before = toText(this.previous);
  let token: Token;
  let tex = '';
  let opening = 0;
  let closing = 0;

  // The parser wants each line end as a token of its own, and the rest in tokens beside it.
  let isInData = false;
  const consume = (code: Code) => {
    if (isInData && isLineEnd(code)) {
      effects.exit('formulaData');
      isInData = false;
    }
    if (isLineEnd(code)) {
      effects.enter('lineEnding');
      effects.consume(code);
      effects.exit('lineEnding');
      return;
    }
    if (!isInData) {
      effects.enter('formulaData');
      isInData = true;
    }
    effects.consume(code);
  };
  const take = (code: Code, next: State): State => {
    tex += toText(code);
    consume(code);
    return next;
  };
  const start: State = (code) => {
    if (/[\w$^)\]}]/.test(before)) {
      return nok(code);
    }
    token = effects.enter('formula');
    return open(code);
  };
  const open: State = (code) => {
    if (code === DOLLAR && opening < 2) {
      opening += 1;
      consume(code);
      return open;
    }
    return inside(code);
  };
  const inside: State = (code) => {
    if (code === DOLLAR) {
      return close(code);
    }
    // A private-use character is the place of a citation (see citations.ts), which must stay one.
    if (code === null || tex.length > LONGEST || /[`\uE000-\uF8FF]/.test(toText(code))) {
      return nok(code);
    }
    return take(code, toText(code) === '\\' ? escaped : inside);
  };
  const escaped: State = (code) => (code === null || code < 0 ? inside(code) : take(code, inside));
  const close: State = (code) => {
    if (code === DOLLAR && closing < opening) {
      closing += 1;
      consume(code);
      return close;
    }
    const isBlock = opening === 2;
    if (closing < opening || /[\w${(]/.test(toText(code)) || !looksLikeFormula(isBlock ? tex.trim() : tex)) {
      return nok(code);
    }
    const drawn = drawFormula(tex, isBlock);
    if (!drawn) {
      return nok(code);
    }
    token.formula = { tex, isBlock, drawn };
    effects.exit('formulaData');
    effects.exit('formula');
    return ok(code);
  };
  return start;
}

function enterFormula(this: Compile, token: Token) {
  const { tex, isBlock, drawn } = token.formula!;
  const kind = isBlock ? ['is-block'] : textOf(drawn).length > LONG ? ['is-long'] : [];
  const mark = isBlock ? '$$' : '$';
  this.enter(
    {
      type: 'formula',
      value: `${mark}${tex}${mark}`, // for the description of an image, which is text only
      data: { hName: 'span', hProperties: { className: ['formula', ...kind] }, hChildren: [drawn] },
    },
    token,
  );
}

function exitFormula(this: Compile, token: Token) {
  this.exit(token);
}

/** The remark plugin: adds formulas to what the parser knows, as remark-gfm adds tables. */
export function remarkFormulas(this: unknown) {
  const data = (this as { data: () => Record<string, object[] | undefined> }).data();
  (data.micromarkExtensions ??= []).push({ text: { [DOLLAR]: { name: 'formula', tokenize: tokenizeFormula } } });
  (data.fromMarkdownExtensions ??= []).push({ enter: { formula: enterFormula }, exit: { formula: exitFormula } });
}
