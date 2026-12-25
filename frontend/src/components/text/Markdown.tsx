import { Component, type ComponentProps, type ReactNode, useMemo } from 'react';
import ReactMarkdown, { type Components, type Options } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { remarkFormulas } from './formula';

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

/** The heading over footnotes is there for a screen reader only. */
const FOOTNOTES = { footnoteLabelProperties: { className: ['visually-hidden'] } };

type AsTypedProps = { text: string; instead: ReactNode; children: ReactNode };

/** Shows the text as typed when it cannot be formatted: thousands of quotes in quotes are too deep. */
class AsTyped extends Component<AsTypedProps, { text: string; failed: boolean }> {
  state = { text: this.props.text, failed: false };

  static getDerivedStateFromProps({ text }: AsTypedProps, state: { text: string }) {
    return text === state.text ? null : { text, failed: false };
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.instead : this.props.children;
  }
}

type MarkdownProps = {
  children: string;
  components?: Components;
  remarkPlugins?: NonNullable<Options['remarkPlugins']>;
  rehypePlugins?: Options['rehypePlugins'];
  /** Shown when the text cannot be formatted; without it, the text as typed. */
  instead?: ReactNode;
};

/** Markdown from a model or a file: tables, formulas, no images. */
export function Markdown({ children, components, remarkPlugins = [], rehypePlugins, instead }: MarkdownProps) {
  const shown = useMemo<Components>(() => ({ img: NoImage, a: Link, ...components }), [components]);
  return (
    <AsTyped instead={instead ?? <p className="as-typed">{children}</p>} text={children}>
      <ReactMarkdown
        components={shown}
        rehypePlugins={rehypePlugins}
        remarkPlugins={[remarkGfm, remarkFormulas, ...remarkPlugins]}
        remarkRehypeOptions={FOOTNOTES}
      >
        {children}
      </ReactMarkdown>
    </AsTyped>
  );
}
