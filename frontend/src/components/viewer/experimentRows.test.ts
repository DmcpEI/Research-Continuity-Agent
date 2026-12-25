import { experimentRows } from './experimentRows';

const pairs = (text: string) => experimentRows(text)?.map(({ name, value }) => [name, value]);
const stored = (value: unknown) => JSON.stringify(value, null, 2);

describe('experimentRows', () => {
  it('names each value with what it stands under', () => {
    expect(
      pairs(stored({ metrics: { accuracy: 0.81, 'by class': { box: 1 } }, name: 'Run "A"', ok: true, none: null })),
    ).toEqual([
      ['metrics.accuracy', '0.81'],
      ['metrics.by class.box', '1'],
      ['name', 'Run "A"'],
      ['ok', 'true'],
      ['none', 'none'],
    ]);
  });

  it('keeps numbers as the file has them', () => {
    expect(pairs('{\n  "a": 1.0,\n  "b": 1e-05,\n  "c": NaN,\n  "d": 12345678901234567890\n}')).toEqual([
      ['a', '1.0'],
      ['b', '1e-05'],
      ['c', 'NaN'],
      ['d', '12345678901234567890'],
    ]);
  });

  it('puts a list of values on one row, and a long one cut with its count', () => {
    expect(pairs(stored({ sizes: [1, 2], loss: Array.from({ length: 30 }, (_, i) => i), none: [], also: {} }))).toEqual([
      ['sizes', '1, 2'],
      ['loss', `${Array.from({ length: 20 }, (_, i) => i).join(', ')}, … (30 values)`],
      ['none', 'empty'],
      ['also', 'empty'],
    ]);
  });

  it('counts the parts of a list of groups, and of a mixed one', () => {
    expect(pairs(stored({ runs: [{ loss: 1 }, { loss: 2 }], mixed: [5, { a: 6 }, [7, 8]] }))).toEqual([
      ['runs[1].loss', '1'],
      ['runs[2].loss', '2'],
      ['mixed[1]', '5'],
      ['mixed[2].a', '6'],
      ['mixed[3]', '7, 8'],
    ]);
  });

  it('knows which lines a value takes', () => {
    const text = stored({ name: 'A', sizes: [1, 2] });
    expect(experimentRows(text)?.map(({ range }) => text.slice(...range))).toEqual(['"name": "A",', '1,\n    2']);
  });

  it.each(['', 'plain text', '{"a": 1}', '{\n  "a": 1', '{\n  "a": 1\n]', '[\n  1\n]', '{}', '{\n  "a": 1\n}\n{\n  "a": 2\n}'])(
    'makes no table of %j',
    (text) => {
      expect(experimentRows(text)).toBeNull();
    },
  );
});
