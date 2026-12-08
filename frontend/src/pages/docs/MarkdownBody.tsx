import ReactMarkdown, { type Components, type Options } from 'react-markdown';
import remarkGfm from 'remark-gfm';

// The one place the Markdown stack is imported. The docs pages load this module lazily, so the
// stack is its own chunk, fetched when a docs page opens and not at startup.
const MarkdownBody = ({
  markdown,
  components,
  rehypePlugins,
}: {
  markdown: string;
  components: Components;
  rehypePlugins?: Options['rehypePlugins'];
}) => (
  <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={rehypePlugins} components={components}>
    {markdown}
  </ReactMarkdown>
);

export default MarkdownBody;
