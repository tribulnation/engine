"""Built-in metrics: produced by the engine and shown by default.

Venue metrics are fed by the SDK Context middleware in `metrics/sdk.py`.
"""

from typing_extensions import Any, Literal

from . import diagram
from .decl import WIDE_LABEL_SETS, Bands, Counter, Explain, Gauge, Histogram, Metric

VENUE_LABELS = ('account', 'venue', 'market')

# Process scope

PROC_LOOP_LAG = Histogram(
  's',
  name='proc.loop_lag',
  scope='process',
  explain=Explain(
    text='How late the event loop wakes a 100 ms probe sleep. Any callback or '
    'coroutine step that holds the loop delays every task in the process by this much.',
    formula='woke_at - (slept_at + 0.1 s)',
    example=0.0008,
    diagram=diagram.latency(start='probe due', end='probe woke'),
  ),
  bands=Bands(on='p99', warn=0.05, bad=0.25),
)
PROC_CPU = Gauge(
  'ratio',
  name='proc.cpu',
  scope='process',
  explain=Explain(
    text='CPU time of the whole process as a share of one core, sampled every 2 s. '
    'Near 1 the event loop has no slack left.',
    formula='Δ process_time / Δ wall time',
    example=0.23,
    diagram=diagram.ratio(part='cpu time', whole='one core', window='2 s'),
  ),
  bands=Bands(on='mean', warn=0.7, bad=0.9),
)
PROC_RSS = Gauge(
  'bytes',
  name='proc.rss',
  scope='process',
  explain=Explain(
    text='Resident memory of the process (VmRSS), sampled every 2 s. A steady climb '
    'over hours is a leak.',
    formula='VmRSS from /proc/self/status',
    example=410e6,
    diagram=diagram.level(),
  ),
  bands=Bands(on='last', warn=2e9, bad=4e9),
)
PROC_GC_PAUSE = Histogram(
  's',
  name='proc.gc_pause',
  scope='process',
  explain=Explain(
    text='Garbage-collector pauses, all generations. The whole process stops for '
    'each one.',
    formula='gc stop - gc start',
    example=0.002,
    diagram=diagram.latency(start='gc start', end='gc stop'),
  ),
  bands=Bands(on='p99', warn=0.05, bad=0.2),
)
WORKER_RPC = Histogram(
  's',
  name='worker.rpc',
  scope='process',
  explain=Explain(
    text='Round trip of an RPC to a task on another worker, as the caller sees it.',
    formula='reply received - request sent',
    example=0.0004,
    diagram=diagram.latency(start='request sent', end='reply received'),
  ),
  bands=Bands(on='p99', warn=0.01, bad=0.1),
)
WORKER_REPLICA = Histogram(
  's',
  name='worker.replica',
  scope='process',
  explain=Explain(
    text='Delay from a State update on another worker to its replica here: how '
    'stale cross-worker reads can be.',
    formula='replica applied - update sent',
    example=0.0003,
    diagram=diagram.latency(start='update sent', end='replica applied'),
  ),
  bands=Bands(on='p99', warn=0.01, bad=0.1),
)
METRICS_DROPPED = Counter(
  'count',
  name='metrics.dropped',
  scope='process',
  explain=Explain(
    text='Metric values the engine refused: wrong label keys, NaN or inf, more than '
    'its label-set cap, unattributed code, or past max_series. The log names the '
    'metric once.',
    formula='dropped emits / s',
    example=0,
    diagram=diagram.rate(event='dropped value', window='10 s'),
  ),
  bands=Bands(on='rate', warn=0.01, bad=1),
)

StackStatusLabel = Literal[
  'applying', 'applied', 'drifted', 'paused', 'detached', 'failed', 'deleting'
]
"""`stacks.model.StackStatus`, repeated so metrics don't depend on stacks."""
STACKS_STATUS = Gauge(
  'count',
  name='stacks.status',
  scope='process',
  extra=('status', StackStatusLabel),
  explain=Explain(
    text='Stacks per status. Drifted, detached and failed stacks are not held as '
    'declared and need a look; paused ones are stopped on purpose.',
    formula='count of stacks with each status',
    example=4,
    diagram=diagram.level(),
  ),
)

# Task scope

TASK_UP = Gauge(
  'bool',
  name='task.up',
  explain=Explain(
    text='1 while the task is running, 0 while starting, waiting, stopping or failed.',
    formula='status == running',
    example=1,
    diagram=diagram.level(),
  ),
  bands=Bands(on='last', warn=0.5, bad=0.5, worse='lower'),
)
TASK_RESTARTS = Counter(
  'count',
  name='task.restarts',
  explain=Explain(
    text='New attempts of a running task: policy restarts after an error and '
    'recoveries after a dependency was lost.',
    formula='attempts started after the first / s',
    example=0.0003,
    diagram=diagram.rate(event='restart', window='1 h'),
  ),
  bands=Bands(on='rate', warn=0.0005, bad=0.003),
)
TASK_ERRORS = Counter(
  'count',
  name='task.errors',
  explain=Explain(
    text='Attempts that ended with an error.',
    formula='attempts ended in error / s',
    example=0,
    diagram=diagram.rate(event='failed attempt', window='1 h'),
  ),
  bands=Bands(on='rate', warn=0.0005, bad=0.003),
)
TASK_LOG_WARNINGS = Counter(
  'count',
  name='task.log_warnings',
  explain=Explain(
    text='WARNING log records of the task.',
    formula='warning records / s',
    example=0.02,
    diagram=diagram.rate(event='warning', window='10 s'),
  ),
  bands=Bands(on='rate', warn=0.2, bad=2),
)
TASK_LOG_ERRORS = Counter(
  'count',
  name='task.log_errors',
  explain=Explain(
    text='ERROR and CRITICAL log records of the task.',
    formula='error records / s',
    example=0,
    diagram=diagram.rate(event='error', window='10 s'),
  ),
  bands=Bands(on='rate', warn=0.02, bad=0.5),
)
TASK_LOOP_TIME = Histogram(
  's',
  name='task.loop_time',
  explain=Explain(
    text="Duration of each run of the task's @loop bodies, all loops together. "
    'Includes awaits, so a slow venue call shows here.',
    formula='body end - body start',
    example=0.004,
    diagram=diagram.latency(start='body start', end='body end'),
  ),
  bands=Bands(on='p99', warn=0.5, bad=5),
)
TASK_HANDLER_TIME = Histogram(
  's',
  name='task.handler_time',
  explain=Explain(
    text="Duration of each call of the task's @on handlers, all handlers together. "
    'A Stream handler slower than its event rate fills its inbox.',
    formula='handler return - handler call',
    example=0.0005,
    diagram=diagram.latency(start='event in', end='handler done'),
  ),
  bands=Bands(on='p99', warn=0.1, bad=1),
)
TASK_INBOX_DEPTH = Gauge(
  'count',
  name='task.inbox_depth',
  explain=Explain(
    text='Events queued in the stream inboxes the task subscribes to, at each push; '
    'the window keeps the max. At the queue size a fail inbox overflows.',
    formula='inbox.qsize() after push',
    example=3,
    diagram=diagram.level(),
  ),
  bands=Bands(on='max', warn=200, bad=800),
)
TASK_INBOX_OVERFLOWS = Counter(
  'count',
  name='task.inbox_overflows',
  explain=Explain(
    text="Stream subscriptions that overflowed their queue (overflow='fail') and "
    'ended the subscriber with Overflow.',
    formula='Overflow failures / s',
    example=0,
    diagram=diagram.rate(event='overflow', window='1 h'),
  ),
  bands=Bands(on='rate', warn=0.0001, bad=0.001),
)


# Venue (fed by the SDK middleware in metrics/sdk.py)

VENUE_NOTE = (
  ' Counted per SDK call made by task code, each retry try included; under the '
  'gateway it includes the socket hop.'
)


def venue_counter(name: str, text: str, event: str, **kw: Any) -> Counter:
  return Counter(
    'count',
    name=name,
    labels=VENUE_LABELS,
    cap=WIDE_LABEL_SETS,
    explain=Explain(
      text=text,
      formula=f'{event} / s',
      example=0.5,
      diagram=diagram.rate(event=event, window='1 min'),
    ),
    **kw,
  )


VENUE_CALLS = venue_counter(
  'venue.calls',
  'Every counted venue call (order writes and reads) of the task.' + VENUE_NOTE,
  'call',
)
VENUE_PLACED = venue_counter(
  'venue.placed',
  'Orders sent for placement: place_order counts 1, place_orders the batch size. '
  'Rejected orders count too.',
  'order placed',
)
VENUE_REPLACED = venue_counter(
  'venue.replaced',
  'Orders sent for replacement (native amend or the SDK cancel + place): '
  'replace_order counts 1, replace_orders the batch size.',
  'order replaced',
)
VENUE_CANCELLED = venue_counter(
  'venue.cancelled',
  'Orders sent for cancellation: cancel_order counts 1, cancel_orders the number '
  'of ids. cancel_open_orders is a write but not counted here.',
  'cancel sent',
)
VENUE_ERRORS = venue_counter(
  'venue.errors',
  'Failed calls and failed batch entries that are neither rate limited nor '
  'rejected: network errors, 5xx, timeouts, unknown orders.',
  'failed call',
  bands=Bands(on='rate', warn=0.01, bad=0.1),
)
VENUE_RATE_LIMITED = venue_counter(
  'venue.rate_limited',
  'Calls and batch entries refused with RateLimited.',
  'rate limited',
  bands=Bands(on='rate', warn=0.001, bad=0.05),
)
VENUE_REJECTED = venue_counter(
  'venue.rejected',
  'Orders the venue refused (OrderRejected), per call or batch entry. Aster IOC '
  'misses raise OrderRejected too.',
  'rejection',
)


def venue_rtt(name: str, text: str, warn: float, bad: float) -> Histogram:
  return Histogram(
    's',
    name=name,
    labels=VENUE_LABELS,
    cap=WIDE_LABEL_SETS,
    explain=Explain(
      text=text,
      formula='reply received - call made (one try, no backoff)',
      example=0.025,
      diagram=diagram.latency(start='call made', end='reply received'),
    ),
    bands=Bands(on='p99', warn=warn, bad=bad),
  )


VENUE_WRITE_RTT = venue_rtt(
  'venue.write_rtt',
  'Round trip of writes: place, replace and cancel orders, cancel_open_orders, '
  'cancel_all_after, set_leverage. Each retry try is timed alone; backoff is excluded.',
  0.5,
  2,
)
VENUE_READ_RTT = venue_rtt(
  'venue.read_rtt',
  'Round trip of reads, every coroutine SDK call that is not a write. Each retry '
  'try is timed alone; backoff is excluded.',
  1,
  5,
)


BUILTINS: tuple[Metric, ...] = tuple(
  v for v in dict(globals()).values() if isinstance(v, Metric)
)
"""Every built-in, in declaration order."""

GROUPS = {
  'proc': 'engine',
  'worker': 'engine',
  'metrics': 'engine',
  'stacks': 'engine',
  'task': 'tasks',
  'venue': 'venues',
}


def group_of(metric: Metric, /) -> str:
  """The page section of a built-in: engine, tasks or venues."""
  return GROUPS.get(metric.name.split('.', 1)[0], 'engine')
