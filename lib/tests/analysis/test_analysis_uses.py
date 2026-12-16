"""The source scan of process modules: C013, C014, and W011 for each unchecked side of a requirement (docs: reference/cli.md#checking-a-configuration)."""

from pathlib import Path
import sys

import pytest

from analysis_helpers import desk

from tribulnation.engine import BaseParams, Process
from tribulnation.engine.analysis.check import check_config
from tribulnation.engine.analysis import source
from tribulnation.engine.analysis.source import local_bases, package_root


def findings(tmp_path: Path) -> list[tuple[str, str]]:
  """`(code, place)` of every finding of the set with the sloppy process."""
  with desk(tmp_path, extra=', "desk.sloppy:Sloppy"') as config:
    report = check_config(config)
  return [(d.code, d.place) for d in report.diagnostics]


def test_the_clean_set_has_no_findings(tmp_path: Path):
  with desk(tmp_path) as config:
    report = check_config(config)
  assert report.diagnostics == [] and report.ok


def test_undeclared_uses_in_a_method_a_helper_and_shutdown(tmp_path: Path):
  with desk(tmp_path, extra=', "desk.sloppy:Sloppy"') as config:
    report = check_config(config)
  c013 = [d for d in report.diagnostics if d.code == 'C013']
  assert [(d.place, d.line) for d in c013] == [
    ('desk/sloppy.py:31', 31),
    ('desk/sloppy.py:47', 47),
  ]
  shutdown, helper = c013
  assert shutdown.message == (
    'Feed.snapshot is called here, but no requirement on Feed declares it; '
    'add Feed.snapshot to calls=[...] of Sloppy.feed'
  )
  assert helper.message.startswith('Feed.trades is read here')
  assert shutdown.file == (tmp_path / 'desk' / 'sloppy.py').resolve()
  assert str(shutdown).startswith('desk/sloppy.py:31: error C013: ')


def test_each_unchecked_side_is_not_scanned_but_warned(tmp_path: Path):
  with desk(tmp_path, extra=', "desk.sloppy:Sloppy"') as config:
    report = check_config(config)
  w011 = [d for d in report.diagnostics if d.code == 'W011']
  assert [(d.place, d.severity) for d in w011] == [
    ('desk/sloppy.py:18', 'warning'),
    ('desk/sloppy.py:18', 'warning'),
  ]
  assert [d.message for d in w011] == [
    'Sloppy.book gives no calls=[...], so its calls are not checked; declare what '
    'Sloppy calls of OrderBook, or calls=[] for none',
    'Sloppy.book gives no reads=[...], so its reads are not checked; declare what '
    'Sloppy reads of OrderBook, or reads=[] for none',
  ]
  assert not any(d.code == 'C013' and d.line == 27 for d in report.diagnostics)


def test_bypasses_of_a_checked_handle(tmp_path: Path):
  found = findings(tmp_path)
  assert [p for c, p in found if c == 'C014'] == [
    'desk/sloppy.py:32',
    'desk/sloppy.py:33',
    'desk/sloppy.py:34',
    'desk/sloppy.py:35',
    'desk/sloppy.py:36',
  ]


BASE = """from tribulnation.engine import BaseParams, Handle, Process, StopReason

from .book import OrderBook
from .feed import Feed


class Taping:
  @Handle.require(Feed, calls=[], reads=[Feed.trades, Feed.live])
  def tape(self) -> str:
    return 'y'

  def peek(self):
    return self.tape.get(Feed.mid)


class Base(Taping, Process[BaseParams]):
  @Handle.require(Feed)
  def feed(self) -> str:
    return 'x'

  @Handle.require(OrderBook, reads=[])
  def book(self) -> str:
    return 'b'

  async def shutdown(self, reason: StopReason):
    self.feed.get(Feed.trades)
    self.tape._handle  # pyright: ignore[reportAttributeAccessIssue]
"""

CHILD = """from tribulnation.engine import Handle, Process, StopReason

from .base import Base
from .feed import Feed


def helper(p: 'Child'):
  p.feed.get(Feed.live)


class Child(Base, name='child'):
  @Handle.require(Feed, calls=[], reads=[Feed.mid])
  def feed(self) -> str:
    return 'x'

  @Process.loop(every=1)
  async def tick(self):
    self.feed.get(Feed.trades)
    self.tape.get(Feed.trades)
    h = self.feed
    h.get(Feed.live)
    helper(self)

  async def shutdown(self, reason: StopReason):
    await super().shutdown(reason)


class Plain(Base, name='plain'):
  pass
"""


def test_base_classes_and_mixins_in_another_module(tmp_path: Path):
  """Child overrides feed; Plain inherits everything. Each line is one behaviour."""
  files = {'base.py': BASE, 'child.py': CHILD}
  extra = ', "desk.child:Child", "desk.child:Plain"'
  with desk(tmp_path, extra=extra, files=files) as config:
    found = check_config(config).diagnostics
  assert [(d.code, d.place) for d in found] == [
    ('C013', 'desk/base.py:13'),  # a mixin body, once for both classes
    ('C013', 'desk/base.py:26'),  # base body vs Child.feed; overridden, still scanned
    ('C014', 'desk/base.py:27'),  # once for both classes
    ('C013', 'desk/child.py:8'),  # a helper counts only the module's own requirements
    ('C013', 'desk/child.py:18'),  # self.feed counts only feed, though tape declares it
    # child.py:21, an alias, counts every requirement on Feed Child runs with: tape hides it
    ('W011', 'desk/base.py:22'),  # Base.book: once, at the owner
    ('W011', 'desk/base.py:18'),  # Base.feed: inherited by Plain, overridden by Child
    ('W011', 'desk/base.py:18'),
  ]
  assert found[1].message.endswith('to reads=[...] of Child.feed')


NESTED = """from tribulnation.engine import BaseParams, Handle, Process

from .feed import Feed


class Outer(Process[BaseParams], name='outer'):
  @Handle.require(Feed, calls=[], reads=[Feed.mid])
  def feed(self) -> str:
    return 'x'

  class Inner(Process[BaseParams], name='inner'):
    @Handle.require(Feed, calls=[], reads=[Feed.trades])
    def feed(self) -> str:
      return 'y'

    @Process.loop(every=1)
    async def tick(self):
      self.feed.get(Feed.trades)


Inner = Outer.Inner
"""


def test_a_nested_process_is_checked_against_its_own_requirements(tmp_path: Path):
  extra = ', "desk.nested:Outer", "desk.nested:Inner"'
  with desk(tmp_path, extra=extra, files={'nested.py': NESTED}) as config:
    assert check_config(config).diagnostics == []


def test_local_bases_leave_out_the_engine_stdlib_and_installed_packages():
  from collections import UserDict

  from pydantic import BaseModel

  class Local: ...

  class Proc(Process[BaseParams]): ...

  class Model(Local, BaseModel): ...

  class Mapping(Local, UserDict[str, int]): ...

  assert local_bases(Proc) == []
  assert local_bases(Model) == local_bases(Mapping) == [Local]


INSTALLED = """from tribulnation.engine import BaseParams, Handle, Process

from desk.feed import Feed


class Base(Process[BaseParams]):
  @Handle.require(Feed)
  def other(self) -> str:
    return 'y'
"""

OWN = """from tribulnation.engine import Handle, Process

from installed_base import Base
from .feed import Feed


class Own(Base, name='own'):
  @Handle.require(Feed, calls=[], reads=[Feed.mid])
  def feed(self) -> str:
    return 'x'

  @Process.loop(every=1)
  async def tick(self):
    self.feed.get(Feed.trades)
    self.other.get(Feed.trades)
"""


def test_installed_bases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
  """Another package's base is skipped: its unchecked requirement hides nothing,
  and a use on it isn't checked against another requirement. A base in the
  configured class's own wheel is scanned (a deployed strategy package), even where the
  standard library's folder holds site-packages (a Python without a venv)."""
  monkeypatch.setattr(source, 'stdlib', lambda: tmp_path / 'lib')
  packages = tmp_path / 'lib' / 'site-packages'
  (packages / 'wheelproj').mkdir(parents=True)
  (packages / 'installed_base.py').write_text(INSTALLED)
  (packages / 'wheelproj' / '__init__.py').write_text('')
  (packages / 'wheelproj' / 'base.py').write_text(INSTALLED)
  (packages / 'wheelproj' / 'procs.py').write_text(
    "from .base import Base\n\nclass Proc(Base, name='proc'): ...\n"
  )
  sys.path.insert(0, str(packages))
  try:
    extra = ', "desk.own:Own", "wheelproj.procs:Proc"'
    with desk(tmp_path, extra=extra, files={'own.py': OWN}) as config:
      found = check_config(config).diagnostics
  finally:
    sys.path.remove(str(packages))
    for name in ('installed_base', 'wheelproj', 'wheelproj.base', 'wheelproj.procs'):
      sys.modules.pop(name, None)
  assert [(d.code, d.place) for d in found] == [
    ('C013', 'desk/own.py:14'),
    ('W011', 'lib/site-packages/wheelproj/base.py:8'),
    ('W011', 'lib/site-packages/wheelproj/base.py:8'),
  ]


def test_a_pkgutil_namespace_is_not_a_package_root(tmp_path: Path):
  inner = tmp_path / 'ns' / 'proj'
  inner.mkdir(parents=True)
  (tmp_path / 'ns' / '__init__.py').write_text(
    "__path__ = __import__('pkgutil').extend_path(__path__, __name__)\n"
  )
  (inner / '__init__.py').write_text('')
  assert package_root(inner / 'm.py') == inner
