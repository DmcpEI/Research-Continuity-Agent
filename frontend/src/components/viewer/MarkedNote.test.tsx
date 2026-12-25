import { render } from '@testing-library/react';
import { MarkedNote } from './MarkedNote';

/** The note shown, with what stands between « and » as the passage to mark. */
function show(marked: string) {
  const start = marked.indexOf('«');
  const text = marked.replace(/[«»]/g, '');
  const { container } = render(<MarkedNote range={start < 0 ? null : [start, marked.indexOf('»') - 1]} text={text} />);
  const marks = [...container.querySelectorAll('mark')].map((mark) => mark.textContent);
  return { container, marks };
}

describe('MarkedNote', () => {
  it('formats headings, lists, tables and bold', () => {
    const { container, marks } = show('# Meeting\n\n- **Foam** seals\n- Tape\n\n| a | b |\n| - | - |\n| 1 | 2 |');
    expect(container.querySelector('h1')?.textContent).toBe('Meeting');
    expect(container.querySelectorAll('li')).toHaveLength(2);
    expect(container.querySelector('strong')?.textContent).toBe('Foam');
    expect(container.querySelectorAll('td')).toHaveLength(2);
    expect(marks).toEqual([]);
  });

  it.each([
    ['one sentence', 'Tape fails. «Foam seals them.» Glue too.', ['Foam seals them.']],
    ['across bold', 'So «foam **seals** the» boxes', ['foam ', 'seals', ' the']],
    ['across blocks', '# The «title\n\nFoam» seals', ['title', 'Foam']],
    ['a wrapped list item', '- Tape\n- Foam seals\n  «porous boxes» well', ['porous boxes']],
    ['after an escaped sign', '5 \\* 3 is «fifteen» here', ['fifteen']],
    ['in code', 'Run `uv «run» rca` now', ['run']],
    ['in a block of code', '```py\nx = 1\n«y = 2»\n```\nend', ['y = 2']],
    ['in a block of code that ends the note', 'Text\n\n```\nx = 1\n«y = 2»', ['y = 2']],
    ['after a character with two halves', '📦 «Foam» seals', ['Foam']],
    ['typed HTML', 'a <b>«bold»</b> word', ['bold']],
    ['a formula', 'The «set $x_1$ holds» n', ['set ', 'x1', ' holds']],
    ['the names at the top', '---\ntags: «foam»\n---\n\nText', ['foam']],
  ])('marks %s, and nothing else', (_, text, expected) => {
    expect(show(text).marks).toEqual(expected);
  });

  it('shows the names at the top as they are, not as a heading', () => {
    const { container } = show('---\ntitle: Foam\ntags: a, b\n---\n\nText');
    expect(container.querySelector('h1, h2, hr')).toBeNull();
    expect(container.querySelector('pre')?.textContent).toBe('title: Foam\ntags: a, b\n');
  });

  it('keeps the line ends of the note, and adds none between its blocks', () => {
    const { container } = show('Date: May\nPeople: two\n\n- a\n- b');
    expect(container.querySelector('p')?.textContent).toBe('Date: May\nPeople: two');
    expect(container.textContent).toBe('Date: May\nPeople: twoab');
  });

  it('links to the web only, loads no image and runs no HTML', () => {
    const { container } = show(
      '[web](https://example.org) [other](other.md) [top](#top) [bad](javascript:alert(1)) ![chart](https://example.org/a.png) <img src=x onerror=alert(1)>',
    );
    expect([...container.querySelectorAll('a')].map((link) => link.textContent)).toEqual(['web']);
    expect(container.querySelector('img')).toBeNull();
    expect(container.textContent).toContain('other top bad chart <img');
  });
});
