"""Tribulnation Engine: process runtime, task manager, and SDK gateway integration.

Quick-start::

    # 1. Define a process:
    from tribulnation.engine import BaseParams, Process, RestartPolicy, State

    class HedgerParams(BaseParams):
      market: str

    class Hedger(Process[HedgerParams]):
      restart = RestartPolicy(on='error', delay=5.0)
      connected = State[bool](False)

      async def run(self):
        market = await self.sdk.market(self.params.market)
        async with market.depth_stream() as books:
          self.connected.set(True)
          async for book in books: ...

    # 2. Run it in-process against any SDK (e.g. the gateway's `ProxySDK`):
    from tribulnation.engine import Runtime

    async with Runtime(sdk) as runtime:
      await runtime.start(Hedger, 'btc', HedgerParams(market='hl::BTC'))
      await runtime.wait()

    # 3. Or control a running deployment (`tn engine start`):
    from tribulnation.engine import TradingEngine

    async with TradingEngine.at(
      'unix:///tmp/engine-gateway.sock', api_url='http://localhost:3121'
    ) as engine:
      await engine.task.start('hedger', 'btc', {'market': 'hl::BTC'})
"""

from .process import (
  AlreadyRunning,
  BaseParams,
  ControlError,
  DependencyCycle,
  Derived,
  Handle,
  Overflow,
  ParamsConflict,
  PlacementConflict,
  Process,
  Requirement,
  RequirementAll,
  RestartLimit,
  RestartPolicy,
  RPC,
  Stale,
  State,
  Status,
  StopReason,
  Stream,
  TaskInfo,
  TaskIdMismatch,
  TaskOf,
  Tasks,
  Unavailable,
  UndeclaredUse,
  Unit,
  UnmetDependency,
  params_model,
  wake_on,
)
from .runtime import Runtime
from .workers import Coordinator
from .manager import (
  AccountId,
  AssetId,
  ExchangeId,
  Manager,
  MarketId,
  MarketSpec,
  Store,
  load_process,
  load_stack,
)
from .client import StackClient, TaskClient, TradingEngine
from .stacks.kinds import Stack
from .stacks.model import (
  DesiredTask,
  Finding,
  LiveTask,
  StackSpec,
)
from .config import DaemonConfig, EngineConfig

__all__ = [
  'AlreadyRunning',
  'BaseParams',
  'ControlError',
  'DependencyCycle',
  'Derived',
  'Handle',
  'Overflow',
  'ParamsConflict',
  'PlacementConflict',
  'Process',
  'Requirement',
  'RequirementAll',
  'RestartLimit',
  'RestartPolicy',
  'RPC',
  'Stale',
  'State',
  'Status',
  'StopReason',
  'Stream',
  'TaskInfo',
  'TaskIdMismatch',
  'TaskOf',
  'Tasks',
  'Unavailable',
  'UndeclaredUse',
  'Unit',
  'UnmetDependency',
  'params_model',
  'wake_on',
  'Runtime',
  'Coordinator',
  'Manager',
  'AccountId',
  'AssetId',
  'ExchangeId',
  'MarketId',
  'MarketSpec',
  'Store',
  'load_process',
  'load_stack',
  'TaskClient',
  'StackClient',
  'TradingEngine',
  'Stack',
  'DesiredTask',
  'Finding',
  'LiveTask',
  'StackSpec',
  'DaemonConfig',
  'EngineConfig',
]
