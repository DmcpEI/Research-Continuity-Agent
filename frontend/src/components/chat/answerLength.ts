import type { AnswerLength } from '../../api/client';

// Step 34. Its own module: chat tests mock api/client and MessageThread whole.
export const ANSWER_LENGTH_LABELS: Record<AnswerLength, string> = {
  concise: 'Concise',
  balanced: 'Balanced',
  detailed: 'Detailed',
};

export const ANSWER_LENGTHS: readonly AnswerLength[] = ['concise', 'balanced', 'detailed'];
