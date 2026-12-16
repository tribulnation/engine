// Markdown for docstrings and explanations, safe for `{@html}`: raw HTML in the source is
// escaped and shown as text, and links only keep http(s), mailto and relative targets.

import { Marked } from 'marked'

const ESCAPES: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }

export function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, c => ESCAPES[c])
}

const SAFE_HREF = /^(https?:|mailto:|#|\/|\.{0,2}\/)/i

const md = new Marked({
  breaks: true,
  renderer: {
    html({ text }) {
      return escapeHtml(text)
    },
    link({ href, title, tokens }) {
      const text = this.parser.parseInline(tokens)
      if (!SAFE_HREF.test(href.trim())) return text
      return `<a href="${escapeHtml(href)}"${title ? ` title="${escapeHtml(title)}"` : ''}>${text}</a>`
    },
    image({ text }) {
      return escapeHtml(text)
    },
  },
})

/** HTML for `content`, with any raw HTML in it escaped. */
export function renderMarkdown(content: string): string {
  return md.parse(content) as string
}
