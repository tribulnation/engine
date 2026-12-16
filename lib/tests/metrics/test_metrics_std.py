"""`std` metrics: complete definitions, and feeding them from a task through `.of(self)`."""

from typing_extensions import Any, cast
import asyncio

import pytest

from tribulnation.engine.metrics import registry, std
from tribulnation.engine.metrics.builtin import BUILTINS
from tribulnation.engine.metrics.decl import MAX_TEXT, WIDE_LABEL_SETS, problems
from tribulnation.engine.process import BaseParams, Process
from tribulnation.engine.runtime import Runtime

NAMES = {
  'fills': ('counter', 'count', 'OrderManager'),
  'fill.notional': ('counter', 'quote', 'OrderManager'),
  'fill.lag': ('histogram', 's', 'OrderManager'),
  'fill.lag_skewed': ('counter', 'count', 'OrderManager'),
  'fill_feed.down_s': ('gauge', 's', 'OrderManager'),
  'collateral.age': ('gauge', 's', 'AccountCollateral'),
  'book.age': ('gauge', 's', 'BookListener'),
  'collateral.margin_ratio': ('gauge', 'ratio', 'LiquidationWatch'),
}
EVERY = {'fill_feed.down_s': 5, 'collateral.age': 1, 'book.age': 5}


def test_the_catalogue_matches_the_spec():
  assert {m.name: (m.kind, m.unit, m.feeder) for m in std.STD} == NAMES
  assert {m.name: m.every for m in std.STD if isinstance(m.every, (int, float))} == EVERY
  assert callable(std.collateral_margin_ratio.every)
  assert not {m.name for m in std.STD} & {m.name for m in BUILTINS}
  assert all(m.cap == WIDE_LABEL_SETS for m in std.STD)
  assert all('venue' not in m.labels for m in std.STD)


def test_margin_ratio_clamp():
  assert std.margin_ratio(0, -5) == 0
  assert std.margin_ratio(10, 0) == std.MARGIN_RATIO_CAP
  assert std.margin_ratio(10, 40) == 0.25
  assert std.margin_ratio(10, 0.1) == std.MARGIN_RATIO_CAP


@pytest.mark.parametrize('metric', std.STD, ids=lambda m: m.name)
def test_every_definition_is_complete(metric: Any):
  assert problems(metric) is None
  explain = metric.explain
  assert explain is not None and explain.text and len(explain.text) <= MAX_TEXT
  assert explain.formula and explain.example is not None
  assert explain.diagram is not None and explain.diagram.check() is None
  assert metric.scope == 'task' and 'market' in metric.labels
  data = metric.definition()
  assert data['id'] == metric.name and data['owner'] is None
  assert 'diagram_default' not in data['explain']


class WatchParams(BaseParams):
  interval: float = 12
  warn_ratio: float = 0.4
  critical_ratio: float = 0.6


def test_margin_ratio_bands_and_every_come_from_the_feeder_params():
  metric = std.collateral_margin_ratio
  assert metric.definition()['bands']['warn'] is None
  res = metric.resolve(WatchParams())
  assert res.meta == {'every': 12, 'warn': 0.4, 'bad': 0.6}
  assert metric.resolve(None).meta == {'every': 30, 'warn': 0.5, 'bad': 0.75}
  assert metric.bands.state(0.5, *(res.meta[k] for k in ('warn', 'bad'))) == 'warn'


class Feeder(Process[WatchParams], name='m-feeder'):
  async def run(self):
    labels = {'account': 'a', 'market': 'a:perp:BTC'}
    std.fills.of(self).inc(**labels)
    std.fill_notional.of(self).inc(1200.5, quote='USDT', **labels)
    std.fill_lag.of(self).observe(0.03, **labels)
    std.fill_feed_down.of(self).bind(**labels).set(0)
    std.collateral_margin_ratio.of(self).set(0.3, account='a', market='a:perp')
    std.book_age.of(self).set(0.4, market='a:perp:BTC')
    std.fills.of(self).inc(account='a')  # wrong keys: dropped
    await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_a_task_feeds_std_through_of_self():
  registry.reset()
  registry.take()
  async with Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05) as rt:
    await rt.start(Feeder, 'f', WatchParams())
    await asyncio.sleep(0.05)
  rows = {(r[0], r[1]): r for r in registry.take()}
  fills = rows[('m-feeder/f', 'fills')]
  assert fills[3:6] == ('a', '', 'a:perp:BTC') and fills[8] == 1
  notional = rows[('m-feeder/f', 'fill.notional')]
  assert notional[8] == 1200.5 and notional[15] == {'quote': 'USDT'}
  assert rows[('m-feeder/f', 'fill.lag')][7] == 1
  assert rows[('m-feeder/f', 'fill_feed.down_s')][11] == 0
  margin = rows[('m-feeder/f', 'collateral.margin_ratio')]
  assert margin[3:6] == ('a', '', 'a:perp')
  assert {k: margin[15][k] for k in ('every', 'warn', 'bad')} == {'every': 12, 'warn': 0.4, 'bad': 0.6}
  assert rows[('m-feeder/f', 'book.age')][3:6] == ('', '', 'a:perp:BTC')
  assert rows[('', 'metrics.dropped')][8] == 1
  assert registry.take() == []  # the attempt ended: its gauges no longer repeat


def test_of_a_task_key():
  registry.reset()
  registry.take()
  std.fill_lag_skewed.of('om/a').inc(3, account='a', market='m')
  [row] = [r for r in registry.take() if r[1] == 'fill.lag_skewed']
  assert row[0] == 'om/a' and row[8] == 3


def test_book_age_bands_per_venue():
  """Rule 1.5: push-on-change books (HL, Aster, Lighter) get looser book.age bands, on the series row."""
  from tribulnation.engine.metrics import registry as reg
  from tribulnation.engine.metrics import std as std_mod

  from types import SimpleNamespace

  reg.reset()
  std_mod.book_age_of(SimpleNamespace(task_key='book-listener/x'), 'hyperliquid').set(30, market='m')  # type: ignore[arg-type]
  row = next(r for r in reg.take() if r[1] == 'book.age')
  assert (row[15]['warn'], row[15]['bad']) == std_mod.BOOK_AGE_BANDS['hyperliquid']
  quiet = std_mod.book_age_bands('hyperliquid')
  assert quiet[0] > std_mod.BOOK_AGE_DEFAULT[0] and std_mod.book_age_bands('sim_a') == std_mod.BOOK_AGE_DEFAULT


def test_coverage_reasons_per_account_and_market():
  """Rule 1.8: an account without an OrderManager says so, while another account has one."""
  from tribulnation.engine.manager.metrics_reasons import coverage, uncovered

  covered = coverage([('OrderManager', 'sim_a', {}), ('BookListener', 'x', {'market': 'sim_a:perp:BTC'})])
  fills = {'group': 'std', 'feeder': 'OrderManager', 'labels': ['account', 'market']}
  assert uncovered(fills, covered, {'sim_a', 'sim_b'}, set()) == {
    'no_data_by_account': {'sim_b': 'not covered by OrderManager'}
  }
  book = {'group': 'std', 'feeder': 'BookListener', 'labels': ['market']}
  got = uncovered(book, covered, set(), {'sim_a:perp:BTC', 'sim_b:perp:BTC'})
  assert got == {'no_data_by_market': {'sim_b:perp:BTC': 'no BookListener for this market'}}
