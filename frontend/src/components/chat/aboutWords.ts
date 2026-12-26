import type { AboutWords } from '../../api/client';

// What the server takes with a question (SelectedText in rca/flows/generate_flow.py).
export const MAX_SELECTED = 4000;
export const MAX_AROUND = 8000;

/** The start of a text, never ending in half of a letter such as an italic x of a formula. */
export function startOf(text: string, count: number): string {
  const letters = [...text];
  return letters.length > count ? `${letters.slice(0, count).join('').trimEnd()}…` : text;
}

/** A question with the words it was about. It goes first: where this is shown or sent only the
 * start may be kept, and "Why?" without its words is better than the words without a question. */
export const withWords = (question: string, about: AboutWords | undefined, count = 300) =>
  about ? `${question} (about “${startOf(about.text, count)}”)` : question;
