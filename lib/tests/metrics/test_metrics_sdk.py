"""The SDK Context middleware feeding `venue.*`: the method table, labels per receiver,
outermost calls only, failures by class, retries inside metrics, over the sim's SimMarket."""

from typing_extensions import Any, cast
from contextvars import copy_context
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
import asyncio
import inspect
import time

import pytest

from tribulnation.sdk import (
  Context,
  Market,
  OrderNotFound,
  OrderRejected,
  PerpMarket,
  RateLimited,
  SDK,
)
from tribulnation.sdk.core.invocations import retry

from tribulnation.engine.metrics import registry
from tribulnation.engine.metrics import sdk as metrics_sdk
from tribulnation.engine.process import BaseParams, Process
from tribulnation.engine.runtime import Runtime, enter_attempt
from tribulnation.engine.runtime.task import current
from tribulnation.engine.sim import Fault, SimConfig, SimMarkets

M = 'a:perp:BTC'
QUOTE = {'type': 'POST_ONLY', 'qty': Decimal('0.1'), 'price': Decimal('59000')}


def sim_config() -> SimConfig:
  market = {'asset': 'BTC', 'basis_noise': '0', 'levels': 5}
  return SimConfig.model_validate({
    'seed': 3,
    'tick': 0.02,
    'assets': {'BTC': {'price': '60000', 'volatility': '0'}},
    'accounts': {'a': {'markets': {'BTC': market}}},
  })


def totals(rows: list[Any], task: str | None = None) -> dict[str, float]:
  """Counter sums and histogram counts by metric id, `venue.*` only."""
  out: dict[str, float] = {}
  for row in rows:
    if row[1].startswith('venue.') and (task is None or row[0] == task):
      value = row[7] if row[6] == 'histogram' else row[8]
      out[row[1]] = out.get(row[1], 0) + value
  return out


def attempt(task: str) -> Any:
  process, _, id = task.partition('/')
  return SimpleNamespace(
    task=SimpleNamespace(key=SimpleNamespace(process=process, id=id))
  )


async def in_task(task: str, body: Any) -> Any:
  """Run `body()` as attempt code of `task`, entered as the runtime enters it."""

  async def run():
    enter_attempt(attempt(task))
    return await body()

  return await asyncio.create_task(run(), context=copy_context())


@pytest.fixture(autouse=True)
def clean():
  registry.reset()
  registry.enabled = True
  yield
  registry.reset()


def sdk_methods(cls: type) -> dict[str, Any]:
  return {
    name: fn
    for name, fn in inspect.getmembers(cls, inspect.isfunction)
    if hasattr(fn, '__sdk_method__')
  }


def test_the_method_table_matches_the_sdk_market():
  """Every table entry is a coroutine method of the SDK markets; every write-looking method is in it."""
  methods: dict[str, Any] = {}
  for cls in (Market, PerpMarket):
    methods.update(sdk_methods(cls))
  writes = {
    'place_order',
    'place_orders',
    'replace_order',
    'replace_orders',
    'cancel_order',
    'cancel_orders',
    'cancel_open_orders',
    'cancel_all_after',
    'set_leverage',
  }
  assert metrics_sdk.WRITES == writes
  # SDK 4.7 added `cancel_all_after`; the SDK floor job runs an older SDK without it.
  present = writes if 'cancel_all_after' in methods else writes - {'cancel_all_after'}
  assert present <= {n for n, fn in methods.items() if inspect.iscoroutinefunction(fn)}
  looks_like_write = {
    n for n in methods if n.startswith(('place_', 'replace_', 'cancel_', 'set_'))
  }
  assert looks_like_write == present
  assert set(metrics_sdk.COUNTED) == writes - {
    'cancel_open_orders',
    'cancel_all_after',
    'set_leverage',
  }
  assert metrics_sdk.BATCHES == {n for n in writes if n.endswith('s') and n != 'cancel_open_orders'}
  # Batch sizes come from the bound parameter, which must exist on every surface.
  for name, (_, param) in metrics_sdk.COUNTED.items():
    if param is not None:
      assert param in inspect.signature(methods[name]).parameters
  for resolver in ('market', 'perp_market', 'exchange', 'spot_exchange', 'venue'):
    assert metrics_sdk.is_resolver(resolver)
  assert not metrics_sdk.is_resolver('markets_info') and not metrics_sdk.is_resolver('depth')


@pytest.mark.asyncio
async def test_labels_per_receiver():
  async with SimMarkets(sim_config()) as sim:
    market = await sim.market(M)
    exchange = await sim.exchange('a:perp')
    venue = await sim.venue('a')
    assert metrics_sdk.labels_of((market,), {}) == ('a', market.venue_id, M)
    assert metrics_sdk.labels_of((exchange,), {}) == ('a', exchange.venue_id, None)
    assert metrics_sdk.labels_of((venue,), {}) == ('a', venue.venue_id, None)
    assert metrics_sdk.labels_of((sim, M), {}) == ('a', None, None)
    assert metrics_sdk.labels_of((sim,), {'market_id': M}) == ('a', None, None)
  assert metrics_sdk.labels_of((object(),), {}) is None
  assert metrics_sdk.labels_of((), {}) is None


def test_batch_size_from_the_bound_parameter():
  async def place_orders(self: Any, market_id: str, /, orders: Any, *, settings: Any = {}): ...

  size = metrics_sdk.batch_size
  assert size(place_orders, (None, 'a:perp:BTC', [1, 2, 3]), {}, 'orders') == 3
  assert size(place_orders, (None, 'a:perp:BTC'), {'orders': [1]}, 'orders') == 1
  assert size(place_orders, (None, 'a:perp:BTC'), {}, 'orders') == 1


def test_enter_attempt_sets_the_root_context():
  def run():
    marker = attempt('p/a')
    enter_attempt(marker)
    assert current.get() is marker
    ctx = Context.current()
    assert ctx is metrics_sdk.ROOT and ctx.path == ()
    assert ctx.middleware == (metrics_sdk.middleware,)

  copy_context().run(run)


def test_enter_attempt_with_metrics_off_sets_no_context():
  """Off: attempt code has no SDK Context, so SDK calls skip the middleware machinery."""

  def run():
    marker = attempt('p/a')
    enter_attempt(marker)
    assert current.get() is marker and Context.current() is None

  registry.enabled = False
  try:
    copy_context().run(run)
  finally:
    registry.enabled = True


def test_middleware_inside_a_counted_call_returns_fn_itself():
  async def fn() -> None: ...

  ctx = metrics_sdk.ROOT.child('ping')
  assert metrics_sdk.middleware(fn, ctx) is not fn
  token = metrics_sdk._timing.set(True)  # pyright: ignore[reportPrivateUsage]
  try:
    assert metrics_sdk.middleware(fn, ctx) is fn
  finally:
    metrics_sdk._timing.reset(token)  # pyright: ignore[reportPrivateUsage]
  assert metrics_sdk.middleware(fn, metrics_sdk.ROOT.child('market')) is fn  # a resolver


@pytest.mark.asyncio
async def test_sim_market_calls_count_once_with_market_labels():
  async with SimMarkets(sim_config()) as sim:
    market = await sim.market(M)
    registry.take()

    async def body():
      await market.depth(levels=1)
      await market.place_orders([QUOTE, QUOTE])
      await market.cancel_open_orders()  # a write; its open_orders and cancel_orders are nested

    await in_task('maker/btc', body)
    rows = registry.take()
  got = totals(rows, 'maker/btc')
  assert got == {
    'venue.calls': 3,
    'venue.read_rtt': 1,
    'venue.placed': 2,
    'venue.write_rtt': 2,
  }
  placed = next(r for r in rows if r[1] == 'venue.placed')
  assert placed[3:6] == ('a', market.venue_id, M)


@pytest.mark.asyncio
async def test_trading_markets_calls_count_by_account_and_resolvers_never():
  async with SimMarkets(sim_config()) as sim:
    registry.take()

    async def body():
      await sim.market(M)  # a resolver
      await sim.place_orders(M, [QUOTE, QUOTE, QUOTE])
      await sim.cancel_open_orders(M)

    await in_task('maker/btc', body)
    rows = registry.take()
  got = totals(rows, 'maker/btc')
  assert got == {'venue.calls': 2, 'venue.placed': 3, 'venue.write_rtt': 2}
  assert {r[3:6] for r in rows if r[1] == 'venue.calls'} == {('a', '', '')}


@pytest.mark.asyncio
async def test_rejects_rate_limits_and_errors_by_class():
  async with SimMarkets(sim_config()) as sim:
    market = await sim.market(M)

    async def body():
      with sim.faults.active(Fault(kind='reject')):
        with pytest.raises(OrderRejected):
          await market.place_order(QUOTE)
      with sim.faults.active(Fault(kind='reject', count=1)):
        first, _ = await market.place_orders([QUOTE, QUOTE])
        assert isinstance(first, OrderRejected)
      with sim.faults.active(Fault(kind='rate_limit', method='open_orders')):
        with pytest.raises(RateLimited):
          await market.open_orders()
      with pytest.raises(OrderNotFound):
        await market.cancel_order('no-such-order')

    registry.take()
    await in_task('maker/btc', body)
    got = totals(registry.take(), 'maker/btc')
  assert got['venue.rejected'] == 2
  assert got['venue.rate_limited'] == 1
  assert got['venue.errors'] == 1
  assert got['venue.placed'] == 3
  assert got['venue.cancelled'] == 1


class Probe(SDK):
  account_id = 'a'
  venue_id = 'v'
  id = 'a:perp:X'
  fails = 0

  @SDK.method
  async def ping(self) -> int:
    await asyncio.sleep(0.001)
    if self.fails:
      self.fails -= 1
      raise ConnectionError('flaky')
    return 1

  @SDK.method
  async def nested(self) -> int:
    return await self.ping()

  @SDK.method
  async def watch(self):
    for i in range(2):
      yield i


Market.register(Probe)  # counted like a Market


class Other(SDK):
  def __init__(self, probe: Probe):
    self.probe = probe

  @SDK.method
  async def wrap(self) -> int:
    return await self.probe.ping()


@pytest.mark.asyncio
async def test_metrics_sit_inside_retry():
  """Prepended retry: each try is a call, a failed try counts its error, RTT excludes backoff."""
  probe = Probe()
  probe.fails = 2

  async def body():
    cur = Context.current() or Context()
    retried = replace(
      cur, middleware=(retry(base_delay=0.05, jitter=None, log=None),) + cur.middleware
    )
    with retried.use():
      assert await probe.ping() == 1

  registry.take()
  await in_task('p/a', body)
  rows = registry.take()
  got = totals(rows, 'p/a')
  assert got == {'venue.calls': 3, 'venue.read_rtt': 3, 'venue.errors': 2}
  [rtt] = [r for r in rows if r[1] == 'venue.read_rtt']
  assert rtt[10] < 0.05  # max: one try, never the 0.05 s + 0.1 s of backoff


@pytest.mark.asyncio
async def test_appended_retry_counts_one_call():
  """`.retried()` appends: metrics then sit outside retry and see one call (a strategy that prepends sees each try)."""
  probe = Probe()
  probe.fails = 1

  async def body():
    cur = Context.current() or Context()
    with cur.add(retry(base_delay=0.01, jitter=None, log=None)).use():
      await probe.ping()

  registry.take()
  await in_task('p/a', body)
  got = totals(registry.take(), 'p/a')
  assert got == {'venue.calls': 1, 'venue.read_rtt': 1}


@pytest.mark.asyncio
async def test_unattributed_calls_are_dropped():
  async def body():
    current.set(None)
    await Probe().ping()

  registry.take()
  await in_task('p/a', body)
  rows = registry.take()
  assert totals(rows) == {}
  assert [r[8] for r in rows if r[1] == 'metrics.dropped'] == [1]


@pytest.mark.asyncio
async def test_other_receivers_run_uncounted_but_what_they_call_counts():
  """A wrapper SDK class isn't counted itself, and doesn't hide the market calls it makes."""

  async def body():
    await Other(Probe()).wrap()

  registry.take()
  await in_task('p/a', body)
  assert totals(registry.take()) == {'venue.calls': 1, 'venue.read_rtt': 1}


@pytest.mark.asyncio
async def test_calls_outside_attempt_code_are_not_seen():
  async with SimMarkets(sim_config()) as sim:
    market = await sim.market(M)
    registry.take()
    await market.depth(levels=1)
    assert totals(registry.take()) == {}


QUOTE_CYCLES = asyncio.Queue[None]()
"""One item per finished place/cancel cycle of `Quoting`."""


class Quoting(Process[BaseParams], name='m-quoting'):
  async def run(self):
    market = await self.sdk.market(M)
    while True:
      await market.place_orders([QUOTE])
      await market.cancel_orders([o.id for o in await market.open_orders()])
      QUOTE_CYCLES.put_nowait(None)
      await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_runtime_enters_it_for_every_attempt():
  async with SimMarkets(sim_config()) as sim:
    registry.take()
    async with Runtime(cast(Any, sim), waiting_timeout=1.0, auto_stop_grace=0.05) as rt:
      await rt.start(Quoting, 'q', BaseParams())
      for _ in range(3):  # three cycles, however slow the host: not a fixed sleep
        await asyncio.wait_for(QUOTE_CYCLES.get(), timeout=10)
    rows = registry.take()
  got = totals(rows, 'm-quoting/q')
  assert {(r[3], r[5]) for r in rows if r[1].startswith('venue.')} == {('a', M)}
  assert got['venue.placed'] >= 3
  assert got['venue.cancelled'] == got['venue.placed']
  assert got['venue.write_rtt'] + got['venue.read_rtt'] == got['venue.calls']
  assert got['venue.read_rtt'] >= 3  # open_orders; sdk.market() is a resolver


@pytest.mark.asyncio
async def test_calls_in_a_stream_loop_body_count():
  """A stream keeps its child Context across `yield`: calls in the loop body still count, nested ones don't."""
  probe = Probe()

  async def body():
    await probe.ping()
    async for _ in probe.watch():
      await probe.ping()
    await probe.nested()

  registry.take()
  await in_task('p/a', body)
  got = totals(registry.take(), 'p/a')
  assert got['venue.calls'] == 4


class Fast(SDK):
  account_id = 'a'
  venue_id = 'v'
  id = 'a:perp:X'

  @SDK.method
  async def ping(self) -> int:
    return 1


Market.register(Fast)


@pytest.mark.asyncio
async def test_middleware_overhead_is_small():
  """Overhead budget: one frame and two clock reads per outermost call, plus `Context.child`."""
  probe = Fast()
  n = 5000

  async def loop() -> float:
    t0 = time.perf_counter()
    for _ in range(n):
      await probe.ping()
    return (time.perf_counter() - t0) / n

  # Best of interleaved rounds: other tests run in parallel (pytest-xdist), and a
  # single round measures their load as much as the middleware.
  bare = timed = float('inf')
  for _ in range(5):
    bare = min(bare, await loop())
    timed = min(timed, await in_task('p/a', loop))
  assert timed - bare < 25e-6, f'{(timed - bare) * 1e6:.1f} µs per call'
