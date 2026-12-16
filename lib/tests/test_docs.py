"""The docs in `docs/` and the README: links, anchors, `docs.yml`, the GitHub-only blocks, and
what the code and the docs say about each other.

`docs/` follows the SDK's docs conventions, so the landing site can render it the same way:
`docs.yml` orders siblings (the site's sidebar), and every page carries two generated blocks
for GitHub readers, which the site strips: a section bar at the top and a prev/next footer at
the bottom. Run `python lib/tests/test_docs.py --fix` to rewrite those blocks after moving,
adding or renaming a page.
"""

from pathlib import Path
import importlib
import os
import re
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / 'docs'
SOURCES = [ROOT / 'lib' / 'src', ROOT / 'lib' / 'tests', ROOT / 'strategies' / 'src', ROOT / 'strategies' / 'tests', ROOT / 'ui' / 'src']

GITHUB_START, GITHUB_END = '<!-- github-only -->', '<!-- /github-only -->'
NEXT_START, NEXT_END = '<!-- next -->', '<!-- /next -->'
NAV_RE = re.compile(rf'\A{re.escape(GITHUB_START)}.*?{re.escape(GITHUB_END)}\n*', re.DOTALL)
FOOTER_RE = re.compile(rf'\n*{re.escape(NEXT_START)}.*?{re.escape(NEXT_END)}\n*', re.DOTALL)
TITLE_RE = re.compile(r'^#\s+(.+?)\s*$', re.MULTILINE)
FENCE_RE = re.compile(r'^```.*?^```', re.MULTILINE | re.DOTALL)
CODE_RE = re.compile(r'`[^`\n]*`')
LINK_RE = re.compile(r'!?\[[^\]]*\]\(([^)\s]+)\)|href="([^"]+)"')
HEADING_RE = re.compile(r'^#{1,6}\s+(.+?)\s*$', re.MULTILINE)
DOCS_REF_RE = re.compile(r'docs: ([\w./-]+\.md(?:#[\w-]+)?(?:, [\w./-]+\.md(?:#[\w-]+)?)*)')
SYMBOL_RE = re.compile(r'`(tribulnation\.engine(?:\.\w+)+)`')


def reading_order(directory: Path = DOCS, entries: list[object] | None = None, prefix: Path = Path('.')) -> list[Path]:
  """Every page in sidebar order, as the landing site's renderer walks it; raises on a bad `docs.yml`."""
  if entries is None:
    entries = yaml.safe_load((DOCS / 'docs.yml').read_text()) or []
  listed: dict[str, list[object]] = {}
  for entry in entries:
    name, own = (entry, []) if isinstance(entry, str) else next(iter(dict(entry).items()))  # type: ignore[arg-type]
    target = directory / name
    if name == 'index.md' or name in listed or not (target.is_file() if name.endswith('.md') else target.is_dir()):
      raise ValueError(f'docs.yml ({prefix}): {name!r} is implicit, listed twice or does not exist')
    listed[name] = own or []
  contents = sorted(directory.iterdir(), key=lambda p: p.name)
  files = [p.name for p in contents if p.is_file() and p.suffix == '.md']
  names = [*listed, *(f for f in files if f != 'index.md' and f not in listed)]
  names += [p.name for p in contents if p.is_dir() and p.name not in listed]
  found = [prefix / 'index.md'] if 'index.md' in files else []
  for name in names:
    found += [prefix / name] if name.endswith('.md') else reading_order(directory / name, listed.get(name, []), prefix / name)
  return found


def title(path: Path) -> str:
  match = TITLE_RE.search((DOCS / path).read_text())
  return match.group(1) if match else path.stem.replace('-', ' ').title()


def section(path: Path) -> str | None:
  return path.parts[0] if len(path.parts) > 1 else None


def href(source: Path, target: Path) -> str:
  return os.path.relpath(target, source.parent).replace(os.sep, '/')


def rendered() -> dict[Path, str]:
  """Every page's text with its section bar and footer as they should be."""
  pages = reading_order()
  bar = [(Path('index.md'), 'Docs')] + [(p, title(p)) for p in pages if p.name == 'index.md' and len(p.parts) == 2]
  out: dict[Path, str] = {}
  for i, page in enumerate(pages):
    cells = [
      f'<b>{label}</b>' if section(page) == section(target) else f'<a href="{href(page, target)}">{label}</a>'
      for target, label in bar
    ]
    nav = '<table><tr>\n' + '\n'.join(f'<td align="center">{c}</td>' for c in cells) + '\n</tr></table>'
    links = []
    for other, prefix, suffix in ((pages[i - 1] if i else None, '← ', ''), (pages[i + 1] if i + 1 < len(pages) else None, '**Next:** ', ' →')):
      if other is not None:
        label, own = title(other), section(other)
        if own and own != section(page) and own.replace('-', ' ').lower() not in label.lower():
          label = f'{own.replace("-", " ").title()} {label}'
        links.append(f'{prefix}[{label}]({href(page, other)}){suffix}')
    body = NAV_RE.sub('', FOOTER_RE.sub('\n\n', (DOCS / page).read_text())).strip()
    out[page] = f'{GITHUB_START}\n{nav}\n{GITHUB_END}\n\n{body}\n\n{NEXT_START}\n\n---\n\n{" · ".join(links)}\n\n{NEXT_END}\n'
  return out


def slug(heading: str) -> str:
  """GitHub's anchor for a heading, which the site's renderer gives it too."""
  text = re.sub(r'!?\[([^\]]*)\]\([^)]*\)', r'\1', heading).lower()
  return re.sub(r'[^\w\- ]', '', text.replace('`', '')).replace(' ', '-')


def anchors(path: Path) -> set[str]:
  return {slug(h) for h in HEADING_RE.findall(FENCE_RE.sub('', path.read_text()))}


def markdown_files() -> list[Path]:
  return [ROOT / 'README.md', *sorted(DOCS.rglob('*.md'))]


def test_docs_yml_and_generated_blocks():
  stale = [str(p) for p, text in rendered().items() if (DOCS / p).read_text() != text]
  assert not stale, f'stale section bar or footer in {stale}: run `python lib/tests/test_docs.py --fix`'


@pytest.mark.parametrize('path', markdown_files(), ids=lambda p: str(p.relative_to(ROOT)))
def test_links_and_anchors(path: Path):
  broken = []
  for match in LINK_RE.finditer(CODE_RE.sub('', FENCE_RE.sub('', path.read_text()))):
    link = match.group(1) or match.group(2)
    if re.match(r'[a-z]+:', link):
      continue
    target, _, anchor = link.partition('#')
    resolved = (path.parent / target).resolve() if target else path
    if not resolved.exists() or (anchor and anchor not in anchors(resolved)):
      broken.append(link)
  assert not broken, f'{path.relative_to(ROOT)}: broken links {broken}'


def test_code_references_resolve():
  broken = []
  for source in SOURCES:
    for file in (f for f in source.rglob('*') if f.suffix in ('.py', '.ts', '.svelte', '.pyi')):
      for ref in (r for refs in DOCS_REF_RE.findall(file.read_text()) for r in refs.split(', ')):
        target, _, anchor = ref.partition('#')
        page = DOCS / target
        if not page.is_file() or (anchor and anchor not in anchors(page)):
          broken.append(f'{file.relative_to(ROOT)}: docs: {target}#{anchor}')
  assert not broken, '\n'.join(broken)


def test_named_symbols_import():
  missing = []
  for path in markdown_files():
    for dotted in set(SYMBOL_RE.findall(path.read_text())):
      parts = dotted.split('.')
      for split in range(len(parts), 1, -1):
        try:
          obj = importlib.import_module('.'.join(parts[:split]))
        except ImportError:
          continue
        try:
          for name in parts[split:]:
            obj = getattr(obj, name)
        except AttributeError:
          missing.append(f'{path.relative_to(ROOT)}: {dotted}')
        break
      else:
        missing.append(f'{path.relative_to(ROOT)}: {dotted}')
  assert not missing, missing


if __name__ == '__main__' and sys.argv[1:] == ['--fix']:
  for page, text in rendered().items():
    if (DOCS / page).read_text() != text:
      (DOCS / page).write_text(text)
      print(f'rewrote docs/{page}')
