import { describe, expect, it } from 'vitest'
import { renderMarkdown } from './markdown'

describe('renderMarkdown', () => {
  it('renders markdown', () => {
    expect(renderMarkdown('**bold** and `code`')).toContain('<strong>bold</strong>')
  })
  it('escapes raw HTML, block and inline', () => {
    const out = renderMarkdown('<script>alert(1)</script>\n\nhi <img src=x onerror=alert(1)> there')
    expect(out).not.toContain('<script')
    expect(out).not.toContain('<img')
    expect(out).toContain('&lt;script&gt;')
  })
  it('drops unsafe link targets but keeps the text', () => {
    expect(renderMarkdown('[x](javascript:alert(1))')).not.toContain('href')
    expect(renderMarkdown('[docs](https://example.com)')).toContain('href="https://example.com"')
  })
})
