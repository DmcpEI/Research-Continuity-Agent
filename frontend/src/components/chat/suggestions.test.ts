import type { ApiSourceSummary } from '../../api/client';
import { agentExamples, chatSuggestions, displayTitle, shortTitle } from './suggestions';

function source(id: string, title: string): ApiSourceSummary {
  return {
    id,
    title,
    kind: 'paper',
    chunk_count: 3,
    latest_path: null,
    content_sha256: null,
    latest_revision_created_at: null,
  };
}

describe('shortTitle', () => {
  it.each([
    ['AffordGrasp: In-Context Affordance Reasoning for Open-Vocabulary Task-Oriented Grasping', 'AffordGrasp'],
    ['Grammar-Aligned Decoding', 'Grammar-Aligned Decoding'],
    ['Notes: short', 'Notes: short'],
    ['Optimal Scene Graph Planning with Large Language Model Guidance', 'Optimal Scene Graph Planning with…'],
    // The part before the colon is too long itself.
    ['Multimodal Fusion and Vision-Language Models: A Survey for Robot Vision', 'Multimodal Fusion and…'],
    ['A ratio of 3:1 in packing, measured again and again over years', 'A ratio of 3:1 in packing, measured…'],
    [': a title that begins with its colon, which nobody would write', ': a title that begins with its…'],
    ['Re: the meeting about grippers and the shelves of next week', 'Re: the meeting about grippers and…'],
    ['Table 3: results of all the grippers over all the shelves', 'Table 3: results of all the…'],
    [`${'x'.repeat(35)}📦${'x'.repeat(9)}`, `${'x'.repeat(35)}…`],
    ['x'.repeat(60), `${'x'.repeat(36)}…`],
  ])('%s', (title, short) => {
    expect(shortTitle(title)).toBe(short);
  });
});

describe('displayTitle', () => {
  it('turns a filename-style title into words', () => {
    expect(displayTitle('Robotic_Grocery_Bagging__Structured_Perception ')).toBe(
      'Robotic Grocery Bagging Structured Perception',
    );
    expect(displayTitle('AI-Powered_Robotic_Systems_for_Intelligent_Retail_')).toBe(
      'AI-Powered Robotic Systems for Intelligent Retail',
    );
  });
});

describe('chatSuggestions', () => {
  it('asks about runs only when there are some (step 68)', () => {
    const run = { ...source('src:experiment/a', 'Kite'), kind: 'experiment' };
    expect(chatSuggestions([run])).toEqual(['Which of my experiments failed, and why?']);
    expect(agentExamples([run])[0]).toBe('List my experiment runs, and say which one is the latest.');
    expect(agentExamples([])).toHaveLength(1);
  });

  it('asks only about papers by name, not about notes', () => {
    const note = { ...source('src:note/a', 'Lab meeting'), kind: 'note' };
    expect(chatSuggestions([note, source('src:pdf/f', 'JamPacker')])).toEqual([
      'What problem does “JamPacker” address, and how?',
    ]);
    expect(chatSuggestions([note])).toEqual([]);
  });

  it('asks about up to three library titles, preferring readable ones', () => {
    const sources = [
      source('src:pdf/a', 'LLM-Pack_Intuitive_Grocery_Handling_for_Logistics_Applications'),
      source('src:pdf/b', `Language-Grounded_${'Very_Long_Title_'.repeat(6)}Manipulat`),
      source('src:pdf/c', 'Restockandstraighteningsystemforretailautomationusingcompliant'),
      source('src:pdf/d', 'AutoBag_Learning_to_Open_Plastic_Bags_and_Insert_Objects'),
      source('src:pdf/e', 'Grammar-Aligned_Decoding'),
      source('src:pdf/f', 'JamPacker'),
    ];
    expect(chatSuggestions(sources)).toEqual([
      'What problem does “LLM-Pack Intuitive Grocery Handling for Logistics Applications” address, and how?',
      'What problem does “AutoBag Learning to Open Plastic Bags and Insert Objects” address, and how?',
      'What problem does “Grammar-Aligned Decoding” address, and how?',
    ]);
  });

  it('falls back to any titles when none is readable, and skips blank or repeated ones', () => {
    const long = `Language-Grounded_${'Very_Long_Title_'.repeat(6)}`;
    const sources = [source('src:pdf/a', long), source('src:pdf/b', '  '), source('src:pdf/c', long)];
    expect(chatSuggestions(sources)).toEqual([`What problem does “${displayTitle(long)}” address, and how?`]);
  });

  it('suggests nothing for an empty library', () => {
    expect(chatSuggestions([])).toEqual([]);
  });
});

describe('agentExamples', () => {
  it('pairs one knowledge-base task from the library with one that works on any setup', () => {
    expect(agentExamples([source('src:pdf/a', 'Grammar-Aligned_Decoding')])).toEqual([
      'Search the knowledge base for “Grammar-Aligned Decoding” and say in one sentence what it is about.',
      'List the files in the workspace folder.',
    ]);
    expect(agentExamples([])).toEqual([
      'List the files in the workspace folder.',
    ]);
  });
});
