"""`TradingEngine`: SDK gateway proxy plus task and stack clients."""

from dataclasses import dataclass
import asyncio

from typed_core import HttpClient
from tribulnation.sdk.gateway import ProxySDK

from .stacks import StackClient
from .tasks import TaskClient


@dataclass
class TradingEngine:
  """Full client for an engine deployment: SDK gateway proxy, task and stack management.

  Examples:
    ```python
    async with TradingEngine.at(
      'unix:///tmp/engine-gateway.sock', api_url='http://localhost:3121'
    ) as engine:
      market = await engine.sdk.market('dydx:perp:BTC-USD')
      await engine.task.start('hedger', 'btc', {'market': 'dydx:perp:BTC-USD'})
      plan = await engine.stacks.plan('btc', kind='pair', params={'market': 'btc'})
      await engine.stacks.apply(plan)
    ```
  """

  sdk: ProxySDK
  task: TaskClient
  stacks: StackClient

  @classmethod
  def at(cls, url: str, *, api_url: str | None = None) -> 'TradingEngine':
    """Create an engine client from the gateway URL.

    Args:
      url: SDK gateway URL (`unix://...` or `ws://...`).
      api_url: Task manager HTTP URL. Defaults to `url` with a WebSocket scheme
        converted to HTTP; Unix gateway URLs need it explicitly.
    """
    if api_url is None:
      api_url = url.replace('ws://', 'http://').replace('wss://', 'https://')
    return cls(
      ProxySDK.at(url),
      TaskClient(api_url, HttpClient()),
      StackClient(api_url, HttpClient()),
    )

  async def __aenter__(self) -> 'TradingEngine':
    """Open the gateway connection and the task and stack API clients."""
    await asyncio.gather(
      self.sdk.__aenter__(),
      self.task.__aenter__(),
      self.stacks.__aenter__(),
    )
    return self

  async def __aexit__(self, exc_type, exc_value, traceback):
    """Close the gateway connection and the task and stack API clients."""
    await asyncio.gather(
      self.sdk.__aexit__(exc_type, exc_value, traceback),
      self.task.__aexit__(exc_type, exc_value, traceback),
      self.stacks.__aexit__(exc_type, exc_value, traceback),
    )
