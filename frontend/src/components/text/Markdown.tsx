import { type ComponentProps, useMemo } from 'react';
import ReactMarkdown, { type Components, type Options } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { type Formula, takeFormulas } from './formula';

type Node = {
  type: string;
  value?: string;
  url?: string;
  position?: { start: { offset?: number } };
  data?: { hName: string; hProperties: Record<string, string> };
  children?: Node[];
};

/** Makes each piece of code that stands for a formula a <math>, by where it starts. Where Markdown reads
 * no code (an indented block, an address), the formula is put back as it was written. */
function remarkFormulas({ formulas }: { formulas: Formula[] }) {
  const places = new Map(formulas.map(({ start }, index) => [start, index]));
  const putBack = (value: string) => formulas.reduce((text, { code, written }) => text.split(code).join(written), value);
  const visit = (node: Node) => {
    const index = node.type === 'inlineCode' ? places.get(node.position?.start.offset ?? -1) : undefined;
    if (index !== undefined) {
      node.type = 'formula';
      node.value = undefined;
      node.data = { hName: 'math', hProperties: { id: String(index) } };
      node.children = [];
    } else if (node.type === 'code' || node.type === 'html') {
      node.value = putBack(node.value ?? '');
    } else if (node.url) {
      node.url = putBack(node.url);
    }
    node.children?.forEach(visit);
  };
  return visit;
}

/**
 * An image as its description only. The model repeats what it reads, so a document could make it write
 * an image whose address carries what was asked to someone else's server.
 */
const NoImage = ({ alt }: ComponentProps<'img'>) => <>{alt}</>;

export const Link = ({ href, children }: ComponentProps<'a'>) => (
  <a href={href} rel="noreferrer" target="_blank">
    {children}
  </a>
);

type MarkdownProps = {
  children: string;
  components?: Components;
  remarkPlugins?: NonNullable<Options['remarkPlugins']>;
  rehypePlugins?: Options['rehypePlugins'];
};

/** Markdown from a model or a file: tables, formulas, no images. */
export function Markdown({ children, components, remarkPlugins = [], rehypePlugins }: MarkdownProps) {
  const { text, formulas } = useMemo(() => takeFormulas(children), [children]);
  const shown = useMemo(() => {
    const Drawn = ({ id }: { id?: string }) => formulas[Number(id)]?.drawn ?? null;
    return { img: NoImage, a: Link, ...components, math: Drawn } as Components;
  }, [components, formulas]);
  return (
    <ReactMarkdown
      components={shown}
      rehypePlugins={rehypePlugins}
      remarkPlugins={[remarkGfm, [remarkFormulas, { formulas }], ...remarkPlugins]}
    >
      {text}
    </ReactMarkdown>
  );
}
