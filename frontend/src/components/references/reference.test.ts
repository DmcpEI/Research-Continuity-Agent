import type { ApiReference } from '../../api/client';
import { fullText, linkOf, shortCitation, toBibtex } from './reference';

const EMPTY: ApiReference = { type: 'misc', title: '', authors: [], year: '', venue: '', volume: '', number: '', pages: '', publisher: '', doi: '', arxiv: '', url: '', key: 'k' };
const ARTICLE: ApiReference = {
  ...EMPTY,
  type: 'article',
  title: 'Dense packing of 3D objects',
  authors: ['Wang, Fan', 'Hauser, Kris K.'],
  year: '2022',
  venue: 'IEEE Transactions on Robotics',
  volume: '38',
  number: '2',
  pages: '1160-1173',
  publisher: 'IEEE',
  doi: '10.1109/TRO_2021.3097261',
  key: 'wang2022dense',
};

describe('The reference of a paper as text (step 74a)', () => {
  it.each([
    [['Chen, L.'], '2022', 'Chen, 2022'],
    [['Chen, L.', 'Li, B.'], '2022', 'Chen and Li, 2022'],
    [['van den Berg, A.', 'Li, B.', 'Wu, C.'], '', 'van den Berg et al.'],
    [['{Robots, Inc.}'], '2022', 'Robots, Inc., 2022'],
    [['OpenAI'], '2023', 'OpenAI, 2023'],
    [[], '2022', ''],
  ])('names %j %s as %j', (authors, year, expected) => {
    expect(shortCitation({ ...EMPTY, authors, year })).toBe(expected);
  });

  it('has everything that is known in its place, and nothing for the rest', () => {
    expect(fullText(ARTICLE, 'x')).toBe(
      'Wang, F., & Hauser, K. K. (2022). Dense packing of 3D objects. IEEE Transactions on Robotics, 38(2), 1160–1173. https://doi.org/10.1109/TRO_2021.3097261',
    );
    expect(fullText({ ...ARTICLE, type: 'inproceedings', venue: 'ICRA', volume: '', number: '' }, 'x')).toContain('objects. In ICRA, pp. 1160–1173. IEEE. https');
    expect(fullText({ ...EMPTY, arxiv: '2210.17217' }, 'Why?')).toBe('Why? arXiv:2210.17217. https://arxiv.org/abs/2210.17217');
    expect(fullText({ ...EMPTY, year: '2020' }, 'Bags')).toBe('Bags (2020).');
    expect(fullText({ ...EMPTY, authors: ['King, Jr, Martin L.'] }, 'Bags')).toBe('King, M. L., Jr. Bags.');
    expect(fullText(null, 'Bags')).toBe('Bags');
  });

  it.each([
    ['Jean-Luc A.', 'J.-L. A.'],
    ['G.A.', 'G. A.'],
    ['J.-L.', 'J.-L.'],
    ['Ludwig van', 'L. van'],
    ['Élodie', 'É.'],
    ['伟', '伟'],
  ])('shortens %s to %s', (given, expected) => {
    expect(fullText({ ...EMPTY, authors: [`X, ${given}`], year: '2020' }, 'T')).toBe(`X, ${expected} (2020). T.`);
  });

  it('names the first of very many authors, and the last', () => {
    const authors = Array.from({ length: 30 }, (_, index) => `A${index}, B.`);
    const text = fullText({ ...EMPTY, authors }, 'T');
    expect(text).toMatch(/A18, B\., … A29, B\. T\.$/);
    expect(text).not.toContain('A19');
  });

  it('leads to the paper whatever is in its number', () => {
    const doi = '10.1002/(SICI)1097(19980815)17:15<1661::AID#3.0.CO;2-2';
    expect(linkOf({ ...EMPTY, doi })).toBe('https://doi.org/10.1002/(SICI)1097(19980815)17:15%3C1661::AID%233.0.CO;2-2');
    expect(linkOf({ ...EMPTY, url: 'https://a.org/b%20c<d' })).toBe('https://a.org/b%20c%3Cd');
  });
});

describe('The reference of a paper as BibTeX (step 74a)', () => {
  it('leaves out what is not known', () => {
    expect(toBibtex({ ...EMPTY, key: 'a' }, 'Bags')).toBe('@misc{a,\n  title = {{Bags}}\n}\n');
  });

  it('has the fields that styles print', () => {
    expect(toBibtex(ARTICLE, 'x')).toBe(`@article{wang2022dense,
  author = {Wang, Fan and Hauser, Kris K.},
  title = {{Dense packing of 3D objects}},
  year = {2022},
  journal = {IEEE Transactions on Robotics},
  volume = {38},
  number = {2},
  pages = {1160--1173},
  publisher = {IEEE},
  doi = {10.1109/TRO_2021.3097261}
}
`);
    expect(toBibtex({ ...ARTICLE, pages: '1160--1173' }, 'x')).toContain('pages = {1160--1173}');
    expect(toBibtex({ ...ARTICLE, pages: '3–9' }, 'x')).toContain('pages = {3--9}');
    expect(toBibtex({ ...ARTICLE, pages: '12:1--12:25' }, 'x')).toContain('pages = {12:1--12:25}');
    expect(toBibtex({ ...ARTICLE, pages: '10, 12--15, 18 – 20' }, 'x')).toContain('pages = {10, 12--15, 18--20}');
    expect(fullText({ ...ARTICLE, pages: '12:1--12:25' }, 'x')).toContain('12:1–12:25');
    const preprint = toBibtex({ ...EMPTY, arxiv: '2210.17217' }, 'Bags');
    expect(preprint).toContain('  howpublished = {arXiv:2210.17217},\n  url = {https://arxiv.org/abs/2210.17217}\n');
    expect(toBibtex({ ...ARTICLE, arxiv: '2210.17217' }, 'x')).toContain('  eprint = {2210.17217},\n  archivePrefix = {arXiv}\n');
    const thesis = toBibtex({ ...EMPTY, type: 'thesis', publisher: 'A University' }, 'x');
    expect(thesis).toContain('@phdthesis{k,');
    expect(thesis).toContain('school = {A University},\n  type = {Thesis}');
  });

  it('reads every name as the one it is', () => {
    const authors = ['García, José', '{Robots, Inc.}', 'Research and Development', 'Smith and Sons, A.', 'King, Jr, M.'];
    expect(toBibtex({ ...EMPTY, authors }, 'x')).toContain(
      'author = {García, José and {Robots, Inc.} and {Research and Development} and {Smith and Sons}, A. and King, Jr, M.}',
    );
  });

  it('has as many braces open as closed, and no sign that LaTeX reads', () => {
    const entry = toBibtex({ ...EMPTY, title: 'A {b & 50% of_c } } #1 $x$ ⎧ α \\', venue: 'V {', doi: '10.1234/a{b', url: 'https://a.org/{x' }, 'x');
    let depth = 0;
    for (const char of entry) {
      depth += char === '{' ? 1 : char === '}' ? -1 : 0;
      expect(depth).toBeGreaterThanOrEqual(0);
    }
    expect(depth).toBe(0);
    expect(entry).toContain('\\& 50\\% of\\_c');
  });
});
