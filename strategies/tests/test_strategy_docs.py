"""Each strategy has a docs page showing its full source, listed in `docs/strategies/index.md`."""

from pathlib import Path
import re

import pytest

from tribulnation.strategies import PROCESSES

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'strategies' / 'src' / 'tribulnation' / 'strategies'
DOCS = ROOT / 'docs' / 'strategies'
FENCE_RE = re.compile(r'^```python\n(.*?)^```$', re.MULTILINE | re.DOTALL)
MODULES = [target.partition(':')[0].rsplit('.', 1)[1] for target in PROCESSES]


@pytest.mark.parametrize('module', MODULES)
def test_page_shows_the_full_source(module: str):
  """`docs/strategies/<module>.md` has a Python block equal to the module's file."""
  page = DOCS / f'{module}.md'
  assert page.is_file(), f'missing docs page {page.relative_to(ROOT)}'
  source = (SOURCE / f'{module}.py').read_text()
  assert source in FENCE_RE.findall(page.read_text()), (
    f'{page.relative_to(ROOT)}: no python block matches {module}.py; paste the file in again'
  )


@pytest.mark.parametrize('module', MODULES)
def test_index_links_the_page(module: str):
  """The strategies index links every strategy's page."""
  assert f']({module}.md)' in (DOCS / 'index.md').read_text()
