"""Helpers of the analysis tests: a copy of the `desk` process set and a config over it."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import shutil
import sys

DESK = Path(__file__).with_name('desk')
"""The process set the tests check."""

CONFIG = """[engine]
processes = ["desk.trader:Trader"{extra}]

{tasks}
"""

TASKS = """[[tasks]]
process = "feed"
id = "hl::BTC"
args = {market = "hl::BTC"}

[[tasks]]
process = "order-book"
id = "book"
args = {feed = "hl::BTC"}

[[tasks]]
process = "trader"
id = "t"
args = {market = "hl::BTC", book = "book", hedges = ["hl::ETH"]}
"""


@contextmanager
def desk(
  tmp_path: Path,
  tasks: str = TASKS,
  *,
  extra: str = '',
  files: dict[str, str] | None = None,
) -> Iterator[Path]:
  """A copy of `desk/` (plus `files`) next to an `engine.toml` with these tasks; the config's path. The package is unimported afterwards."""
  shutil.copytree(DESK, tmp_path / 'desk', ignore=shutil.ignore_patterns('__pycache__'))
  for name, text in (files or {}).items():
    (tmp_path / 'desk' / name).write_text(text)
  config = tmp_path / 'engine.toml'
  config.write_text(CONFIG.format(extra=extra, tasks=tasks))
  try:
    yield config
  finally:
    for name in [m for m in sys.modules if m == 'desk' or m.startswith('desk.')]:
      del sys.modules[name]
    if str(tmp_path) in sys.path:
      sys.path.remove(str(tmp_path))
