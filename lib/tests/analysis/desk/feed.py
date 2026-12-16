"""The Feed process."""

from decimal import Decimal

import pydantic

from tribulnation.engine import BaseParams, Process, RestartPolicy, State, Stream


class FeedParams(BaseParams):
  """Params of `Feed`."""

  model_config = pydantic.ConfigDict(extra='forbid')

  market: str
  """The market followed."""
  depth: int = 10
  """Levels followed."""


class Feed(Process[FeedParams], name='feed'):
  """Publishes a market's mid and trades."""

  restart = RestartPolicy(on='error', delay=1.0)

  def task_id(self) -> str | None:
    """The market: dependents key their requirements by it."""
    return self.params.market

  live = State[bool](False)
  """Connected to the venue."""
  mid = State[Decimal](Decimal(0))
  """The mid price."""

  @Process.derived
  def wide(self) -> bool:
    """Whether the mid is still unknown."""
    return self.mid() == 0

  trades = Stream[int]()
  """Trade sizes, as they print."""

  @Process.rpc(timeout=2)
  async def snapshot(self, depth: int = 5, *, fresh: bool = False) -> list[int]:
    """The book's top levels."""
    return [depth, int(fresh)]

  @Process.loop(every=1)
  async def poll(self):
    """Poll the venue."""
