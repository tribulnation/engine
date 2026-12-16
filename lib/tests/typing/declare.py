# pyright: strict, reportUnnecessaryTypeIgnoreComment=true
"""Type-level checks of declarations (docs: concepts/processes.md#loops-and-handlers); run `pyright tests/typing`, not pytest.

Every `# pyright: ignore[...]` marks an expected error: an unneeded one is an error itself.
"""

from typing_extensions import assert_type

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  State,
  Stream,
)
from tribulnation.engine.process.declare import BoundLoop


class OrderManager(Process[BaseParams]):
  """A target."""

  ready = State[bool](False)
  fills = Stream[int]()

  @Process.rpc(timeout=10)
  async def quote(self, size: int) -> int:
    """Rest a quote."""
    return size


class Router(Process[BaseParams]):
  """Another target."""

  liquidity = State[float](0.0)

  @Process.rpc
  async def route(self) -> None:
    """Route."""


class MakerParams(BaseParams):
  """Params of `Maker`."""

  market: str
  tick: float = 0.25


def router_every(router: Router) -> float:
  """Seconds for a Router."""
  return 1.0


class Maker(Process[MakerParams]):
  """Quotes and records fills."""

  @Handle.require(OrderManager, calls=[OrderManager.quote], reads=[OrderManager.fills])
  def om(self) -> str:
    """The quoted market's OrderManager."""
    return self.params.market

  @Handle.require(OrderManager, calls=[Router.route])  # pyright: ignore[reportArgumentType]
  def wrong(self) -> str:
    """An RPC of another process."""
    return self.params.market

  @Handle.require(Router, reads=[Router.liquidity])
  def router(self) -> str:
    """A key method's params are checked."""
    return self.params.markt  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]

  def quote_every(self) -> float:
    """A loop's `every` function is checked like any method."""
    return self.params.tick

  def typo_every(self) -> float:
    """A misspelled params field."""
    return self.params.tikc  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]

  def market_every(self) -> str:
    """Not seconds."""
    return self.params.market

  @Process.loop(every=quote_every, wake_on=[Router.liquidity])
  async def quote(self):
    """Quote through the handle."""
    assert_type(self.om, Handle[OrderManager])
    assert_type(await self.om.call(OrderManager.quote, 1), int)

  @Process.loop(every=1)
  async def hedge(self):
    """Wake `quote`; the loop attribute isn't callable."""
    assert_type(self.quote, BoundLoop)
    self.quote.wake()
    await self.quote.run_once()
    await self.quote()  # pyright: ignore[reportCallIssue]

  @Process.loop(every=typo_every)
  async def typo(self):
    """Timed by the misspelled function."""

  @Process.loop(every=lambda self: self.params.tikc)
  async def untyped(self):
    """A lambda's `self` is not typed, so its reads are not checked here (`tn engine check` runs it: C015)."""

  @Process.loop(every=market_every)  # pyright: ignore[reportArgumentType]
  async def market(self):
    """An `every` function must give a float."""

  @Process.loop(every=router_every)  # pyright: ignore[reportArgumentType]
  async def routed(self):
    """An `every` function of another process."""

  @Process.on(om, OrderManager.fills)
  async def record_fill(self, fill: int):
    """The value type matches the Stream's."""

  @Process.on(om, OrderManager.fills)  # pyright: ignore[reportArgumentType]
  async def wrong_fill(self, fill: str):
    """A value type the Stream doesn't carry."""


async def from_tests(maker: Maker):
  """Tests run a loop once and call a handler directly."""
  await maker.quote.run_once()
  maker.quote()  # pyright: ignore[reportCallIssue]
  await maker.record_fill(1)
  await maker.record_fill('x')  # pyright: ignore[reportArgumentType]
