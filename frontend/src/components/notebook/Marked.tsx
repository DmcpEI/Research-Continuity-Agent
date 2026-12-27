import { excerpt } from './matches';

type MarkedProps = { text: string; words: string; length: number; before?: number };

/** The start of a text, or the part of it around the words searched for, with those marked. */
export function Marked({ text, words, length, before }: MarkedProps) {
  return excerpt(text, words, length, before).map(({ text: part, isMatch }, index) =>
    isMatch ? <mark key={index}>{part}</mark> : part,
  );
}
