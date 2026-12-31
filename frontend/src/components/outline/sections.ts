import type { QueryClient } from '@tanstack/react-query';
import { type ApiLinked, type ApiOutline, type ApiSection, changeSection, getOutline } from '../../api/client';
import type { NotesTarget } from '../paper/useNotes';

/** Where react-query keeps all outlines, and one of them. */
export const OUTLINES_KEY = ['outlines'];
export const outlineKey = (id: string) => [...OUTLINES_KEY, id];

export const LEVELS = 4; // under the outline; the server refuses more

export const counted = (count: number, one: string) => `${count} ${one}${count === 1 ? '' : 's'}`;

type Line = { title: string; depth: number };

/** Sections written or pasted as lines: with "#" as in Markdown, with numbers as "2.1", or each further in than the one it is in. */
export function toLines(text: string): Line[] {
  const above: number[] = []; // how far in the lines are that this one can be under
  const lines = text.split(/\r\n|\r|\n/).flatMap((line) => {
    const [, space, mark = '', title] = /^(\s*)(#{1,6}\s+|[-*+•]\s+|(?:\d+\.)+\d*\s+|\d+(?:\.\d+)+\s+|\d+\)\s+)?(.*?)\s*$/.exec(line) ?? [];
    if (!title) {
      return [];
    }
    const start = space.replace(/\t/g, '    ').length;
    while (above.length > 0 && above[above.length - 1] >= start) {
      above.pop();
    }
    above.push(start);
    const numbers = mark.match(/\d+/g);
    return [{ title: title.slice(0, 500), depth: mark.startsWith('#') ? mark.trim().length : (numbers && numbers.length > 1) ? numbers.length : above.length }];
  });
  const least = Math.min(...lines.map(({ depth }) => depth));
  return lines.map(({ title, depth }) => ({ title, depth: depth - least + 1 }));
}

/** The number each section has in the text: "2.1". None for the outline itself. */
export function numbersOf(sections: readonly { depth: number }[]): string[] {
  const at: number[] = [];
  return sections.map(({ depth }) => {
    if (depth === 0) {
      return '';
    }
    at.length = depth;
    at[depth - 1] = (at[depth - 1] ?? 0) + 1;
    return at.join('.');
  });
}

/** A section and those in it. */
export const withThoseIn = <Section extends { id: string; depth: number }>(sections: readonly Section[], id: string): Section[] => {
  const start = sections.findIndex((section) => section.id === id);
  const next = sections.findIndex(({ depth }, index) => index > start && depth <= sections[start]?.depth);
  return start < 0 ? [] : sections.slice(start, next < 0 ? undefined : next);
};

export type SectionPlace = { parent: string; before?: string };

/** Where a section can go from where it is, by one step; what is left out cannot be done. */
export function stepsOf(sections: readonly ApiSection[], id: string): { up?: SectionPlace; down?: SectionPlace; in?: SectionPlace; out?: SectionPlace } {
  const section = sections.find((one) => one.id === id);
  if (!section?.parent) {
    return {};
  }
  const beside = (parent: string | null) => sections.filter((one) => one.parent === parent);
  const [own, parent] = [beside(section.parent), sections.find((one) => one.id === section.parent)];
  const at = own.indexOf(section);
  const deepest = Math.max(...withThoseIn(sections, id).map(({ depth }) => depth));
  const around = parent?.parent ? beside(parent.parent) : [];
  return {
    ...(at > 0 ? { up: { parent: section.parent, before: own[at - 1].id } } : {}),
    ...(at < own.length - 1 ? { down: { parent: section.parent, before: own[at + 2]?.id } } : {}),
    ...(at > 0 && deepest < LEVELS ? { in: { parent: own[at - 1].id } } : {}),
    ...(parent?.parent ? { out: { parent: parent.parent, before: around[around.indexOf(parent) + 1]?.id } } : {}),
  };
}

export type ItemPlace = { into: string; before?: string };

/** Where a thing goes by one step up or down: past the one beside it, or into the section before or after. */
export function stepOfItem(sections: readonly ApiSection[], id: string, item: string, by: -1 | 1): ItemPlace | undefined {
  const section = sections.findIndex((one) => one.id === id);
  const items = sections[section]?.items ?? [];
  const at = items.findIndex((one) => one.id === item);
  const next = sections[section + by];
  if (at < 0) {
    return undefined;
  }
  if (by < 0 ? at > 0 : at < items.length - 1) {
    return { into: id, before: items[by < 0 ? at - 1 : at + 2]?.id };
  }
  return next && { into: next.id, before: by < 0 ? undefined : next.items.find((one) => one.id !== item)?.id };
}

/** `there` with this one before that one, or last. */
function put<One extends { id: string }>(there: readonly One[], one: One, before?: string): One[] {
  const at = there.findIndex(({ id }) => id === before);
  const others = (part: readonly One[]) => part.filter(({ id }) => id !== one.id);
  return at < 0 ? [...others(there), one] : [...others(there.slice(0, at)), one, ...others(there.slice(at))];
}

/** The outline with one thing moved, put in or, without `to`, taken out: shown while the server does the same. */
export function withItem(outline: ApiOutline, item: ApiLinked, from?: string, to?: ItemPlace): ApiOutline {
  return {
    ...outline,
    sections: outline.sections.map((section) => {
      const left = section.id === from && from !== to?.into ? section.items.filter(({ id }) => id !== item.id) : section.items;
      return { ...section, items: section.id === to?.into ? put(left, item, to.before) : left };
    }),
  };
}

/** The same for a section, which takes those in it along. */
export function withSection(outline: ApiOutline, id: string, to: SectionPlace): ApiOutline {
  const own = withThoseIn(outline.sections, id);
  const others = outline.sections.filter((section) => !own.includes(section));
  const parent = others.find((section) => section.id === to.parent);
  if (!parent || own.length === 0) {
    return outline;
  }
  const deeper = parent.depth + 1 - own[0].depth;
  const moved = own.map((section, index) => ({ ...section, depth: section.depth + deeper, parent: index === 0 ? parent.id : section.parent }));
  const before = others.findIndex((section) => section.id === to.before);
  const at = before < 0 ? others.indexOf(parent) + withThoseIn(others, parent.id).length : before;
  return { ...outline, sections: [...others.slice(0, at), ...moved, ...others.slice(at)] };
}

/** What a section is to say, saved while it is typed like a note. */
export const textOfSection = (queryClient: QueryClient, outline: string, id: string): NotesTarget => {
  const find = (sections?: ApiSection[]) => sections?.find((section) => section.id === id);
  const shown = () => find(queryClient.getQueryData<ApiOutline>(outlineKey(outline))?.sections);
  return {
    key: `section ${id}`,
    sourceId: `section/${id}`,
    what: 'section',
    called: () => shown()?.title ?? 'that was removed',
    kept: () => shown()?.text ?? '',
    load: async () => find((await getOutline(id)).sections)?.text ?? '',
    save: async (text, text_before) => {
      await changeSection(id, { text, text_before });
      await queryClient.cancelQueries({ queryKey: OUTLINES_KEY }); // an older answer would put the old text back
      queryClient.setQueryData<ApiOutline>(
        outlineKey(outline),
        (now) => now && { ...now, sections: now.sections.map((section) => (section.id === id ? { ...section, text } : section)) },
      );
      void queryClient.invalidateQueries({ queryKey: OUTLINES_KEY }); // that answer could have had more
    },
  };
};
