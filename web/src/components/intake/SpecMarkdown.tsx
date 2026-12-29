"use client";

import MarkdownIt from "markdown-it";
import { useMemo } from "react";

// html: false escapes raw HTML in the source; linkify: false keeps bare text from becoming links.
const markdown = new MarkdownIt({ html: false, linkify: false });

// Tailwind's preflight flattens headings and lists, so the rendered elements are styled here.
const proseClass =
  "flex flex-col gap-3 text-sm leading-relaxed text-ink [&_h1]:text-lg [&_h1]:font-semibold [&_h2]:mt-2 [&_h2]:text-base [&_h2]:font-semibold [&_h3]:font-semibold [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5 [&_code]:font-mono [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-panel-raised [&_pre]:p-3 [&_a]:text-accent [&_a]:underline [&_blockquote]:border-l-2 [&_blockquote]:border-line [&_blockquote]:pl-3";

interface SpecMarkdownProps {
  source: string;
}

/** Renders spec Markdown. The only component in web/ that sets inner HTML. */
export function SpecMarkdown({ source }: SpecMarkdownProps) {
  const html = useMemo(() => markdown.render(source), [source]);
  // shortcut: trust boundary. The spec text is operator-written slot content, so markdown-it
  // with html: false (raw HTML escaped, its default link validation dropping javascript: and
  // similar URLs) is what keeps it inert. Markdown image syntax still renders an img that loads
  // its URL; add a sanitizer or an image rule if specs ever hold third-party text.
  return <div className={proseClass} dangerouslySetInnerHTML={{ __html: html }} />;
}
