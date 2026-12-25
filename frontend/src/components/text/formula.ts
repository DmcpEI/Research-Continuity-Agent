import { createElement, type ReactElement } from 'react';

/** Formulas as models write them (LaTeX), turned into MathML, which browsers draw themselves. */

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
const IGNORED = new Set(['!', 'left', 'right', 'big', 'Big', 'bigl', 'bigr', 'Bigl', 'Bigr', 'displaystyle', 'limits']);
const DOUBLE_STRUCK: Record<string, string> = { C: 'ℂ', H: 'ℍ', N: 'ℕ', P: 'ℙ', Q: 'ℚ', R: 'ℝ', Z: 'ℤ' };

/** Not `in`: a model may write \\constructor, which every object has. */
const has = (table: object, name: string) => Object.prototype.hasOwnProperty.call(table, name);

/** Latin letters in a style; the small ones stand right after the capitals. */
const styled = (text: string, capitals: number) =>
  text.replace(/[A-Za-z]/g, (letter) => {
    const place = letter.charCodeAt(0) - (letter > 'Z' ? 97 - 26 : 65);
    return (capitals === 0x1d538 && DOUBLE_STRUCK[letter]) || String.fromCodePoint(capitals + place);
  });

const el = (name: string, ...children: (ReactElement | string)[]) => createElement(name, null, ...children);
const row = (parts: ReactElement[]) => (parts.length === 1 ? parts[0] : el('mrow', ...parts));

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
  parts(isGroup: boolean): ReactElement[] {
    const found: ReactElement[] = [];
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

  private withScripts(base: ReactElement): ReactElement {
    let below: ReactElement | undefined;
    const above: ReactElement[] = [];
    let hasPower = false;
    for (;;) {
      this.skipSpace();
      const next = this.tokens[this.tokens.length - 1];
      if (next === "'") {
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
  private argument(): ReactElement {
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

  private atom(): ReactElement | null {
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
      // The last are private-use characters, of a citation's place (see citations.ts): it must stay.
      if (/[&$#%\uE000-\uF8FF]/.test(token)) {
        throw new Error('not in a formula');
      }
      return el('mo', { '-': '−', '*': '∗' }[token] ?? token);
    }
    const name = token.slice(1);
    if (has(SYMBOLS, name)) {
      return el('mi', SYMBOLS[name]);
    }
    if (has(OPERATORS, name)) {
      return el('mo', OPERATORS[name]);
    }
    if (FUNCTIONS.has(name)) {
      return el('mrow', el('mi', name), createElement('mspace', { width: '0.17em' }));
    }
    if (has(ACCENTS, name)) {
      return createElement('mover', { accent: 'true' }, this.argument(), el('mo', ACCENTS[name]));
    }
    if (WORDS.has(name)) {
      return el('mtext', this.words().replace(/^ | $/g, '\u00a0'));
    }
    if (has(STYLES, name)) {
      const inner = this.argument();
      const letters: unknown = inner.props.children;
      const capitals = STYLES[name];
      return capitals && inner.type === 'mi' && typeof letters === 'string' ? el('mi', styled(letters, capitals)) : inner;
    }
    if (name === 'frac' || name === 'dfrac' || name === 'tfrac') {
      return el('mfrac', this.argument(), this.argument());
    }
    if (name === 'sqrt') {
      return el('msqrt', this.argument());
    }
    if (SPACES.has(name)) {
      return createElement('mspace', { width: name.endsWith('quad') ? '1em' : '0.2em' });
    }
    if (IGNORED.has(name)) {
      if (name === 'left' || name === 'right') {
        this.skipSpace();
        if (this.tokens[this.tokens.length - 1] === '.') {
          this.tokens.pop(); // "no bracket on this side"
        }
      }
      return null;
    }
    throw new Error(`unknown command ${name}`);
  }
}

/** The formula as MathML, or null when some of it cannot be read: it is then better left as written. */
export function drawFormula(tex: string, isBlock = false): ReactElement | null {
  try {
    const parts = new Reader(tex).parts(false);
    return parts.length > 0 ? createElement('math', isBlock ? { display: 'block' } : null, ...parts) : null;
  } catch {
    return null;
  }
}

/** Not money ("$5 in May and 3$"), nor a sentence between two dollars. */
function looksLikeFormula(tex: string): boolean {
  const bare = tex.replace(/\\(?:text\w*|mathrm|operatorname|mbox)\s*\{[^{}]*\}|\\[a-zA-Z]+/g, ' x ');
  if (/[A-Za-z]{2,}\s+[A-Za-z]{2,}/.test(bare)) {
    return false;
  }
  return /[\\^_=<>+|(){}[\]/*-]/.test(tex) || /^\w{1,3}'*(?:\s*,\s*\w{1,3}'*)*$/.test(tex);
}

/** One formula: drawn, where it starts, as it was written and as the code that stands for it. */
export type Formula = { drawn: ReactElement; start: number; written: string; code: string };

const CODE = /(`{3,}|~{3,})[^]*?(?:\1|$)|(?<!`)(`+)(?!`)[^]*?(?<!`)\2(?!`)/.source;
const FORMULA = new RegExp(
  `${CODE}|` +
    [
      String.raw`(?<![\\$])\$\$([^$\x60]{1,2000}?)\$\$(?!\$)`,
      String.raw`(?<![\\$\w])\$(?![\s$])([^$\n\x60]{1,500}?)(?<![\s\\])\$(?![\dA-Z$])`,
      String.raw`(?<!\\)\\\(([^\n\x60]{1,500}?)\\\)`,
      String.raw`(?<!\\)\\\[([^\x60]{1,2000}?)\\\]`,
    ].join('|'),
  'g',
);

/**
 * The formulas of a Markdown text that can be drawn, and the text with each made a piece of code, so
 * that Markdown leaves its `_` and `*` alone. The text keeps its length: places in it stay right.
 */
export function takeFormulas(text: string): { text: string; formulas: Formula[] } {
  const formulas: Formula[] = [];
  const taken = text.replace(FORMULA, (whole: string, ...found) => {
    const [, , block, inline, inlineToo, blockToo, start] = found as [string, string, string, string, string, string, number];
    const tex = block ?? inline ?? inlineToo ?? blockToo;
    if (tex === undefined || /\n\s*\n/.test(tex) || text[start - 1] === '`' || text[start + whole.length] === '`') {
      return whole;
    }
    const drawn = looksLikeFormula(tex) ? drawFormula(tex, (block ?? blockToo) !== undefined) : null;
    if (!drawn) {
      return whole;
    }
    const mark = '`'.repeat((whole.length - tex.length) / 2);
    const code = `${mark}${tex.replace(/\n/g, ' ')}${mark}`;
    formulas.push({ drawn, start, written: whole, code });
    return code;
  });
  // A stray ` would pair with one of ours.
  const isStray = text.replace(FORMULA, '').includes('`');
  return isStray || formulas.length === 0 ? { text, formulas: [] } : { text: taken, formulas };
}
