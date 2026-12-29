"use client";

import MarkdownIt from "markdown-it";
import { useMemo } from "react";

// html: false escapes raw HTML in the source; linkify: false keeps bare text from becoming links.
const markdown = new MarkdownIt({ html: false, linkify: false });
// No images: spec text comes from interview answers (voice included), and a remote image would
// make the operator's browser fetch whatever URL an answer names. `![alt](url)` renders as "!"
// followed by an ordinary link, which loads nothing until clicked.
markdown.disable("image");
// Every link opens in a new tab. The bearer lives in memory only and the drawer holds unsaved
// answers in state, so a same-tab navigation would drop both. noreferrer also keeps the console
// address out of the target's logs. markdown-it has no default link_open rule.
markdown.renderer.rules.link_open = (tokens, idx, options, _env, self) => {
  const token = tokens[idx];
  if (token !== undefined) {
    token.attrSet("target", "_blank");
    token.attrSet("rel", "noopener noreferrer");
  }
  return self.renderToken(tokens, idx, options);
};

// Tailwind's preflight flattens headings and lists, so the rendered elements are styled here.
const proseClass =
  "flex flex-col gap-3 text-sm leading-relaxed text-ink [&_h1]:text-lg [&_h1]:font-semibold [&_h2]:mt-2 [&_h2]:text-base [&_h2]:font-semibold [&_h3]:font-semibold [&_ul]:list-disc [&_ul]:pl-5 [&_ol]:list-decimal [&_ol]:pl-5 [&_code]:font-mono [&_pre]:overflow-x-auto [&_pre]:rounded-md [&_pre]:bg-panel-raised [&_pre]:p-3 [&_a]:text-accent [&_a]:underline [&_blockquote]:border-l-2 [&_blockquote]:border-line [&_blockquote]:pl-3";

interface SpecMarkdownProps {
  source: string;
}

/** Renders spec Markdown. The only component in web/ that sets inner HTML. */
export function SpecMarkdown({ source }: SpecMarkdownProps) {
  const html = useMemo(() => markdown.render(source), [source]);
  // shortcut: trust boundary. Spec text is interview answer content, typed or spoken, so treat it
  // as untrusted. What keeps it inert is markdown-it with html: false (raw HTML escaped), its
  // default link validation (javascript: and similar URLs dropped) and the image rule turned
  // off (no img, so nothing loads by itself). There is no general sanitizer: add one before
  // enabling any rule that emits markup or fetches a URL.
  return <div className={proseClass} dangerouslySetInnerHTML={{ __html: html }} />;
}
