"""SDK Context middleware feeding the `venue.*` built-ins.

`enter_attempt` (runtime/task.py) makes `ROOT` the SDK Context of attempt
code, so every `@SDK.method` call there passes through `middleware`. The SDK
applies a Context's middleware first element outermost: strategies may prepend their
retry middleware, `(RETRY, middleware)`, so each try is counted and timed
alone and RTT excludes the backoff.

Only the outermost counted coroutine call counts: `_timing` is set while one
is awaited, so calls nested in it pass through. A call on a receiver that
isn't counted (a resolver, a wrapper SDK class) leaves it unset, so the
market and exchange calls it makes are counted. Nesting isn't read from
`ctx.path`: a stream keeps its child Context across `yield`, so calls in an
`async for` body over a stream look nested there. Sync and async-generator
(stream) methods, resolvers and calls on other receivers are not counted.
"""

from typing_extensions import TYPE_CHECKING, Any, Callable, TypeVar
from collections.abc import Sized
from contextvars import ContextVar
import inspect

from tribulnation.sdk import (
  Context,
  Exchange,
  Market,
  OrderRejected,
  RateLimited,
  TradingMarkets,
  TradingVenue,
)

from . import builtin
from .registry import registry

if TYPE_CHECKING:
  from .decl import Counter

Fn = TypeVar('Fn', bound=Callable[..., Any])
_timing: ContextVar[bool] = ContextVar('venue_timing', default=False)
"""Set while an outermost SDK call is awaited."""
Labels = tuple[str | None, str | None, str | None]
"""(account, venue, market), the order of `builtin.VENUE_LABELS`."""

COUNTED: 'dict[str, tuple[Counter, str | None]]' = {
  'place_order': (builtin.VENUE_PLACED, None),
  'place_orders': (builtin.VENUE_PLACED, 'orders'),
  'replace_order': (builtin.VENUE_REPLACED, None),
  'replace_orders': (builtin.VENUE_REPLACED, 'orders'),
  'cancel_order': (builtin.VENUE_CANCELLED, None),
  'cancel_orders': (builtin.VENUE_CANCELLED, 'ids'),
}
"""Order counters by SDK method: +1 per call, or the length of the named batch parameter."""
WRITES = frozenset({*COUNTED, 'cancel_open_orders', 'cancel_all_after', 'set_leverage'})
"""Methods timed in `venue.write_rtt`; every other coroutine method is a read."""
BATCHES = frozenset({'place_orders', 'replace_orders', 'cancel_orders'})
"""Methods whose result is one entry per order: each Exception entry counts as a failure."""
RESOLVERS = frozenset({'venue', 'venues', 'exchange', 'exchanges', 'market'})
"""Methods that return SDK objects; with `*_exchange` and `*_market`, never counted."""


def is_resolver(name: str, /) -> bool:
  return name in RESOLVERS or name.endswith(('_exchange', '_market'))


def labels_of(args: tuple[Any, ...], kwargs: dict[str, Any], /) -> Labels | None:
  """(account, venue, market) by the receiver `args[0]`; None for a receiver that isn't counted.

  `Market`: its account, venue and id. `Exchange`, `TradingVenue`: account and
  venue. `TradingMarkets`: the account, from the first str argument before ':'.
  """
  obj = args[0] if args else None
  if isinstance(obj, Market):
    return attr(obj, 'account_id'), attr(obj, 'venue_id'), attr(obj, 'id')
  if isinstance(obj, (Exchange, TradingVenue)):
    return attr(obj, 'account_id'), attr(obj, 'venue_id'), None
  if isinstance(obj, TradingMarkets):
    first = next((v for v in (*args[1:], *kwargs.values()) if isinstance(v, str)), None)
    return (first.split(':', 1)[0] or None) if first else None, None, None
  return None


def attr(obj: object, name: str, /) -> str | None:
  try:
    value = getattr(obj, name, None)
  except Exception:
    return None
  return value if isinstance(value, str) else None


_signatures: dict[Any, inspect.Signature] = {}


def batch_size(
  fn: Any, args: tuple[Any, ...], kwargs: dict[str, Any], param: str, /
) -> int:
  """The length of parameter `param` as bound for this call (`market_id` may come first), else 1."""
  if param in kwargs:
    value = kwargs[param]
  else:
    sig = _signatures.get(fn)
    if sig is None:
      if len(_signatures) > 256:
        _signatures.clear()
      sig = _signatures[fn] = inspect.signature(fn)
    value = sig.bind_partial(*args, **kwargs).arguments.get(param)
  return len(value) if isinstance(value, Sized) and not isinstance(value, str) else 1


def current_task() -> str | None:
  """The running attempt's task key, `maker/btc`; None outside one."""
  from tribulnation.engine.runtime.task import current

  attempt = current.get()
  if attempt is None:
    return None
  key = attempt.task.key
  return f'{key.process}/{key.id}'


def failed(exc: BaseException, task: str, labels: Labels, /):
  """Count one failure in exactly one of rate limited, rejected or errors."""
  if isinstance(exc, RateLimited):
    metric = builtin.VENUE_RATE_LIMITED
  elif isinstance(exc, OrderRejected):
    metric = builtin.VENUE_REJECTED
  else:
    metric = builtin.VENUE_ERRORS
  registry.count((task, metric, labels), metric, 1)


def record(
  name: str,
  n: int,
  rtt: float,
  labels: Labels,
  result: Any,
  exc: BaseException | None,
):
  """Count one outermost call (one try) of the running task; never raises."""
  try:
    task = current_task()
    if task is None:
      return registry.drop(builtin.VENUE_CALLS, 'unattributed venue call')
    count = registry.count
    count((task, builtin.VENUE_CALLS, labels), builtin.VENUE_CALLS, 1)
    if (counted := COUNTED.get(name)) is not None:
      count((task, counted[0], labels), counted[0], n)
    rtt_metric = builtin.VENUE_WRITE_RTT if name in WRITES else builtin.VENUE_READ_RTT
    registry.observe((task, rtt_metric, labels), rtt_metric, rtt)
    if exc is not None:
      failed(exc, task, labels)
    elif name in BATCHES and isinstance(result, (list, tuple)):
      for item in result:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(item, Exception):
          failed(item, task, labels)
  except Exception:
    pass


def middleware(fn: Fn, ctx: Context) -> Fn:
  """The `venue.*` middleware: outermost coroutine calls on markets, exchanges and venues.

  The SDK applies it at every call, so the cheap exits come first and allocate
  nothing: inside a counted call, disabled, outside a span, a resolver, or a
  sync or stream method.
  """
  if _timing.get() or not registry.enabled or not ctx.path:
    return fn
  name = ctx.path[-1]
  if is_resolver(name) or not inspect.iscoroutinefunction(fn):
    return fn
  param = (COUNTED.get(name) or (None, None))[1]
  mono = registry.clock.mono

  async def timed(*args: Any, **kwargs: Any) -> Any:
    if _timing.get():
      return await fn(*args, **kwargs)
    try:
      labels = labels_of(args, kwargs)
      n = 1 if param is None or labels is None else batch_size(fn, args, kwargs, param)
    except Exception as exc:
      labels = None
      registry.drop(builtin.VENUE_CALLS, f'labels of {name}: {type(exc).__name__}')
    if labels is None:
      # Not counted (e.g. a wrapper SDK class): leave `_timing` unset, so the
      # market and exchange calls it makes are counted themselves.
      return await fn(*args, **kwargs)
    token = _timing.set(True)
    try:
      t0 = mono()
      try:
        result = await fn(*args, **kwargs)
      except Exception as exc:
        record(name, n, mono() - t0, labels, None, exc)  # pyright: ignore[reportPossiblyUnboundVariable]
        raise
      record(name, n, mono() - t0, labels, result, None)  # pyright: ignore[reportPossiblyUnboundVariable]
      return result
    finally:
      _timing.reset(token)

  return timed  # type: ignore[return-value]


ROOT = Context(middleware=(middleware,), path=())
"""The root SDK Context of attempt code."""
