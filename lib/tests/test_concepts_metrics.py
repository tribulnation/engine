"""The sample of `docs/concepts/metrics.md`: the page shows `docs/concepts/src/metrics/` verbatim,
and the project runs on the simulator.
"""

from typing_extensions import Iterator
from pathlib import Path
import re
import shutil
import sys

import pytest

from tribulnation.engine.metrics import Counter, Gauge, Histogram
from tribulnation.engine.sim.harness import simulate

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / 'docs' / 'concepts' / 'metrics.md'
SOURCE = ROOT / 'docs' / 'concepts' / 'src' / 'metrics'
FENCE_RE = re.compile(r'^```python\n(.*?)^```$', re.MULTILINE | re.DOTALL)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
  """A copy of the sample project; its `watch` module is dropped before and after."""
  sys.modules.pop('watch', None)
  shutil.copytree(SOURCE, tmp_path, dirs_exist_ok=True)
  yield tmp_path / 'engine.sim.toml'
  sys.modules.pop('watch', None)
  if str(tmp_path) in sys.path:
    sys.path.remove(str(tmp_path))


def test_page_shows_the_sample():
  """The page's Python block is a run of whole lines of `watch.py`."""
  (block,) = FENCE_RE.findall(PAGE.read_text())
  assert block in (SOURCE / 'watch.py').read_text()


@pytest.mark.asyncio
async def test_sample_runs_and_declares_its_metrics(project: Path):
  """Both tasks run, and `Watch` declares one metric of each kind."""
  async with simulate(project) as run:
    await run.until(lambda: run.status('watch', 'eth') == 'running')
    assert run.status('watch', 'btc') == 'running'
    watch = sys.modules['watch'].Watch
    kinds = {name: type(vars(watch)[name]) for name in ('books', 'spread', 'read_time')}
    assert kinds == {'books': Counter, 'spread': Gauge, 'read_time': Histogram}
