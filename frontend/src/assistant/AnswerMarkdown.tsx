import { memo } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import "./AnswerMarkdown.css";

// Navigation and actions belong to the authenticated evidence and card components.
// Keep link labels as text. Never load external images, embed HTML or add form fields.
const elements = [
  "p", "strong", "em", "del", "br", "hr", "ul", "ol", "li", "blockquote",
  "h1", "h2", "h3", "h4", "h5", "h6", "pre", "code",
  "table", "thead", "tbody", "tr", "th", "td",
];
const components: Components = {
  table: ({ children }) => (
    <div className="assistant-markdown-table" tabIndex={0} role="region" aria-label="回答表格">
      <table>{children}</table>
    </div>
  ),
};
const plugins = [remarkGfm];

export const AnswerMarkdown = memo(function AnswerMarkdown({ text, brief }: { text: string; brief?: boolean }) {
  return <div className="assistant-markdown" data-brief={brief || undefined}>
    <Markdown remarkPlugins={plugins} components={components} skipHtml
      allowedElements={elements} unwrapDisallowed>{text}</Markdown>
  </div>;
});
