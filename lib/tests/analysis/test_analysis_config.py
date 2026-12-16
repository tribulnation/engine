"""`engine.toml` checks against the process classes: C000-C015, W010, W011 (docs: reference/cli.md#checking-a-configuration)."""

from pathlib import Path

from analysis_helpers import desk

from tribulnation.engine.analysis.check import check_config
from tribulnation.engine.analysis.wire import Diagnostic


def task(process: str, id: str, args: str) -> str:
  """One `[[tasks]]` entry."""
  return f'[[tasks]]\nprocess = "{process}"\nid = "{id}"\nargs = {{{args}}}\n\n'


FEED = task('feed', 'hl::BTC', 'market = "hl::BTC"')
BOOK = task('order-book', 'book', 'feed = "hl::BTC"')
TRADER = task('trader', 't', 'market = "hl::BTC", book = "book", hedges = ["hl::ETH"]')


def check(tmp_path: Path, tasks: str, **options: object) -> list[Diagnostic]:
  """The findings of a config of the desk set with these tasks."""
  with desk(tmp_path, tasks, **options) as config:  # pyright: ignore[reportArgumentType]
    return check_config(config).diagnostics


def codes(found: list[Diagnostic]) -> list[str]:
  """The findings' codes."""
  return [d.code for d in found]


def test_c000_a_declaration_error_stops_everything(tmp_path: Path):
  broken = '''"""Broken."""

from tribulnation.engine import BaseParams, Process


class Broken(Process[BaseParams], name='broken'):
  """Loops must be async."""

  @Process.loop()
  def tick(self): ...
'''
  [found] = check(
    tmp_path, TRADER, extra=', "desk.broken:Broken"', files={'broken.py': broken}
  )
  assert (found.code, found.place) == ('C000', 'desk/broken.py:6')
  assert found.message == (
    'desk.broken:Broken: TypeError: Broken.tick: a loop body must be async def'
  )


KINDS = '''"""Stack kinds."""

import pydantic

from tribulnation.engine import Stack


class PairParams(pydantic.BaseModel):
  market: str


class Pair(Stack[PairParams], kind='pair'):
  pass
'''


def stacks(*targets: str) -> str:
  """An `[engine] stacks` line, which lands in the `[engine]` table before the tasks."""
  return (
    'stacks = [' + ', '.join(f'"{t}"' for t in targets) + ']\n\n' + FEED + BOOK + TRADER
  )


def test_stack_classes_import(tmp_path: Path):
  assert check(tmp_path, stacks('desk.kinds:Pair'), files={'kinds.py': KINDS}) == []


def test_c000_a_stacks_target_that_is_not_a_stack_class(tmp_path: Path):
  [found] = check(tmp_path, stacks('desk.trader:Trader'))
  assert (found.code, found.message) == (
    'C000',
    "desk.trader:Trader: TypeError: 'Trader' in 'desk.trader' must be a Stack subclass.",
  )


def test_c000_two_same_named_stack_classes_of_one_kind(tmp_path: Path):
  files = {'kinds.py': KINDS, 'other.py': KINDS}
  [found] = check(tmp_path, stacks('desk.kinds:Pair', 'desk.other:Pair'), files=files)
  assert found.code == 'C000'
  assert 'registered twice: by desk.kinds.Pair and desk.other.Pair' in found.message


def test_c000_a_stacks_target_that_names_no_kind(tmp_path: Path):
  [found] = check(tmp_path, stacks('tribulnation.engine:Stack'))
  assert (found.code, found.message) == (
    'C000',
    'tribulnation.engine:Stack: TypeError: Stack names no stack kind',
  )


def test_c001_args_fail_the_model(tmp_path: Path):
  args = 'market = "hl::BTC", book = "book", tick = -1'
  [found] = check(tmp_path, FEED + BOOK + task('trader', 't', args))
  assert (found.code, found.place) == ('C001', 'engine.toml: tasks[2] trader/t')
  assert found.message == 'args.tick: Input should be greater than 0'


def test_c001_unknown_args_whatever_the_model_allows(tmp_path: Path):
  args = 'market = "hl::BTC", book = "book", tik = 1'
  found = check(
    tmp_path,
    task('feed', 'hl::BTC', 'market = "hl::BTC", deep = 1')
    + BOOK
    + task('trader', 't', args),
  )
  assert [(d.code, d.message) for d in found] == [
    ('C001', "args.deep: FeedParams has no field 'deep' (fields: market, depth)"),
    (
      'C001',
      "args.tik: TraderParams has no field 'tik' (fields: market, book, hedges, backup, tick)",
    ),
  ]


def test_c002_a_task_reference_names_no_task(tmp_path: Path):
  args = 'market = "hl::BTC", book = "book", backup = "nobook", hedges = ["hl::ETH"]'
  [found] = check(tmp_path, FEED + BOOK + task('trader', 't', args))
  assert found.code == 'C002'
  assert found.message == (
    "args.backup names order-book task 'nobook', which nothing starts (order-book tasks: book)"
  )


def test_c003_a_hard_target_that_cannot_be_auto_started(tmp_path: Path):
  found = check(tmp_path, TRADER + FEED + BOOK)
  assert codes(found) == ['C003']
  assert found[0].message == (
    "require 'book' of trader needs order-book/book, which is not running and can't be "
    'auto-started: its key passes no params and OrderBook has required params (it is '
    'configured later, at tasks[2]: move it before)'
  )


def test_c004_key_params_differ_from_a_configured_task(tmp_path: Path):
  feed = task('feed', 'hl::BTC', 'market = "hl::BTC", depth = 5')
  [found] = check(tmp_path, feed + BOOK)
  assert (found.code, found.place) == ('C004', 'engine.toml: tasks[1] order-book/book')
  assert 'it is configured at tasks[0]' in found.message


def test_c005_two_dependents_auto_start_one_id_differently(tmp_path: Path):
  book = task('order-book', 'book', 'feed = "hl::ETH"')
  trader = task(
    'trader', 't', 'market = "hl::BTC", book = "book", hedges = ["hl::ETH"]'
  )
  [found] = check(tmp_path, book + trader)
  assert found.code == 'C005' and 'tasks[0] auto-starts it' in found.message


def test_c006_a_configured_id_differs_from_task_id(tmp_path: Path):
  [found] = check(tmp_path, task('feed', 'btc', 'market = "hl::BTC"'))
  assert found.code == 'C006'
  assert found.message.startswith("Feed.task_id() is 'hl::BTC' for these args")


ODD = '''"""Odd keys."""

from tribulnation.engine import BaseParams, Handle, Process

from .feed import Feed, FeedParams


class OddParams(BaseParams):
  """Params of `Odd`."""

  fail: bool = False


class Odd(Process[BaseParams], name='odd'):
  """Keys its feed under another id than the feed's `task_id()`."""

  @Handle.require(Feed, calls=[], reads=[])
  def feed(self) -> tuple[str, FeedParams]:
    """Feed `btc` on `hl::BTC`."""
    return 'btc', FeedParams(market='hl::BTC')

  async def run(self): ...


class Raising(Process[BaseParams], name='raising'):
  """Its key raises."""

  @Handle.require(Feed, calls=[], reads=[])
  def feed(self) -> str:
    """Raises."""
    raise KeyError('no feed')

  async def run(self): ...
'''


def test_c007_an_auto_started_id_differs_from_task_id(tmp_path: Path):
  [found] = check(
    tmp_path, task('odd', 'o', ''), extra=', "desk.odd:Odd"', files={'odd.py': ODD}
  )
  assert found.code == 'C007'
  assert found.message == (
    "require 'feed' auto-starts feed/btc, but Feed.task_id() is 'hl::BTC' for its params"
  )


def test_c012_a_key_method_raises(tmp_path: Path):
  [found] = check(
    tmp_path,
    task('raising', 'r', ''),
    extra=', "desk.odd:Raising"',
    files={'odd.py': ODD},
  )
  assert found.code == 'C012'
  assert found.message == "key method Raising.feed raised KeyError: 'no feed'"


def test_c008_a_duplicate_task(tmp_path: Path):
  found = check(tmp_path, FEED + FEED)
  assert [(d.code, d.place) for d in found] == [
    ('C008', 'engine.toml: tasks[1] feed/hl::BTC')
  ]


def test_c009_a_task_configured_after_its_auto_start(tmp_path: Path):
  [found] = check(tmp_path, BOOK + FEED)
  assert found.code == 'C009' and 'move this task before tasks[0]' in found.message


def test_c010_one_market_with_two_multipliers(tmp_path: Path):
  first = task('trader', 'a', 'market = "hl::BTC", book = "book"')
  second = task(
    'trader', 'b', 'market = {market = "hl::BTC", multiplier = "10"}, book = "book"'
  )
  [found] = [
    d for d in check(tmp_path, FEED + BOOK + first + second) if d.code != 'W010'
  ]
  assert found.code == 'C010' and found.place == 'engine.toml: tasks[3] trader/b'


def test_c011_an_unknown_process(tmp_path: Path):
  [found] = check(tmp_path, task('nope', 'x', ''))
  assert found.code == 'C011'


def test_w010_a_require_all_with_no_ids(tmp_path: Path):
  [found] = check(
    tmp_path, FEED + BOOK + task('trader', 't', 'market = "hl::BTC", book = "book"')
  )
  assert (found.code, found.severity) == ('W010', 'warning')
  assert found.message == "require_all 'hedges' of trader/t returns no feed ids"


def test_the_configured_set_is_clean(tmp_path: Path):
  with desk(tmp_path) as config:
    report = check_config(config)
  assert report.ok and report.diagnostics == [] and report.tasks == 3
  assert [p.name for p in report.processes] == ['trader', 'order-book', 'feed']


PACER = '''"""Timed by params."""

from tribulnation.engine import BaseParams, Process


class PacerParams(BaseParams):
  """Params of `Pacer`."""

  pace: float = 1.0


class Pacer(Process[PacerParams], name='pacer'):
  """Loops timed by functions of self."""

  def tick_every(self) -> float:
    """Seconds between ticks."""
    return self.params.pace

  @Process.loop(every=tick_every)
  async def tick(self): ...

  @Process.loop(every=lambda self: self.params.pase)
  async def typo(self): ...

  @Process.loop(every=lambda self: self.id)
  async def ids(self): ...
'''


def test_c015_an_every_function_fails_for_the_tasks_params(tmp_path: Path):
  found = check(
    tmp_path,
    TRADER + task('pacer', 'p', 'pace = 0'),
    extra=', "desk.pacer:Pacer"',
    files={'pacer.py': PACER},
  )
  pacer = [d for d in found if d.code == 'C015']
  assert [(d.place, d.message) for d in pacer] == [
    (
      'engine.toml: tasks[1] pacer/p',
      'Pacer.tick: every gave 0.0; it must be a finite number greater than 0',
    ),
    (
      'engine.toml: tasks[1] pacer/p',
      "Pacer.typo: every raised AttributeError: 'PacerParams' object has no attribute 'pase'",
    ),
    (
      'engine.toml: tasks[1] pacer/p',
      "Pacer.ids: every gave 'p'; it must be a finite number greater than 0",
    ),
  ]


def test_c015_an_every_function_runs_only_on_params_and_id(tmp_path: Path):
  reads_handles = PACER.replace('self.params.pase', 'self.tasks')
  found = check(
    tmp_path,
    task('pacer', 'p', ''),
    extra=', "desk.pacer:Pacer"',
    files={'pacer.py': reads_handles},
  )
  assert [d.message for d in found if d.code == 'C015'][0].startswith(
    'Pacer.typo: every raised AttributeError: key functions may only read '
    "self.params and self.id; 'tasks' is not available"
  )
