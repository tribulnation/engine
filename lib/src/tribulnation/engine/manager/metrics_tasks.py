"""Task lifecycle metrics from the recorder's handlers, no IPC: up, restarts, errors, log warnings and errors."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import logging
import time

from typing_extensions import Any

from tribulnation.engine.config import DaemonConfig

from tribulnation.engine.metrics.builtin import (
  BUILTINS,
  METRICS_DROPPED,
  TASK_ERRORS,
  TASK_LOG_ERRORS,
  TASK_LOG_WARNINGS,
  TASK_RESTARTS,
  TASK_UP,
)
from tribulnation.engine.metrics.registry import Flusher, registry
from tribulnation.engine.metrics.std import STD
from tribulnation.engine.process import Process, TaskInfo
from tribulnation.engine.runtime import LogEntry

from .metrics_sink import MetricsSink
from .metrics_store import MetricsStore, metrics_path
from .recorder import FINAL, Recorder

log = logging.getLogger(__name__)

RESTART_GAP = 5.0
"""Seconds between a stop and the next start that count as one restart."""
ZERO_EVERY = 60.0
"""Seconds between repeats of a running task's lifecycle zeros: often enough for a flat 0 history."""
KNOWN = {m.name: m for m in (*BUILTINS, *STD)}
"""Built-in and std metrics by id."""


@dataclass(eq=False)
class TaskMetrics:
  """Recorder change and log handler; also a registry collector that repeats `task.up` every flush."""

  up: dict[str, float] = field(default_factory=dict)
  """1 or 0 per active task."""
  attempts: dict[str, tuple[int, int]] = field(default_factory=dict)
  """(start, attempt) last seen per task."""
  failed: dict[str, tuple[int, int]] = field(default_factory=dict)
  """(start, attempt) last counted in `task.errors`, per task."""
  ended: dict[str, float] = field(default_factory=dict)
  """Monotonic time each task last reached a final status."""
  zeroed: dict[str, float] = field(default_factory=dict)
  """Monotonic time of each active task's last lifecycle zeros."""

  def changed(self, info: TaskInfo, start: int):
    key = f'{info.process}/{info.id}'
    if info.status in FINAL:
      self.up.pop(key, None)
      self.zeroed.pop(key, None)
      self.ended[key] = time.monotonic()
      TASK_UP.of(key).set(0)
      registry.end(key)  # emitted once more, then no longer repeated
    else:
      if key not in self.up:
        # A real 0 from the first start: "no restarts" is known, not missing.
        self.zero(key)
      self.up[key] = 1.0 if info.status == 'running' else 0.0
      TASK_UP.of(key).set(self.up[key])
    previous = self.attempts.get(key)
    if previous is not None and previous[0] == start and previous[1] >= 1:
      if info.attempt > previous[1]:
        TASK_RESTARTS.of(key).inc(info.attempt - previous[1])
    elif previous is not None and previous[0] != start:
      # A new start right after a stop: `restart` (API, sim kill) stops then launches.
      if time.monotonic() - self.ended.pop(key, float('-inf')) <= RESTART_GAP:
        TASK_RESTARTS.of(key).inc()
    attempt = (start, info.attempt)
    self.attempts[key] = attempt
    # The supervisor reports a failed attempt as `starting` before the next
    # attempt begins (same attempt number), or as a final `error`. Later
    # statuses carry that error as a stale value: they don't count.
    ended = info.status == 'error' or (
      info.status == 'starting' and previous == attempt
    )
    if info.error is not None and ended and info.attempt >= 1:
      if self.failed.get(key) != attempt:
        self.failed[key] = attempt
        TASK_ERRORS.of(key).inc()

  def zero(self, key: str):
    """A real 0 for the task's lifecycle counters: "none" is known, not missing."""
    self.zeroed[key] = time.monotonic()
    for metric in (TASK_RESTARTS, TASK_ERRORS, TASK_LOG_WARNINGS, TASK_LOG_ERRORS):
      metric.of(key).inc(0)

  def logged(self, entry: LogEntry, start: int | None):
    level = entry.level.upper()
    if level == 'WARNING':
      TASK_LOG_WARNINGS.of(f'{entry.process}/{entry.id}').inc()
    elif level in ('ERROR', 'CRITICAL'):
      TASK_LOG_ERRORS.of(f'{entry.process}/{entry.id}').inc()

  def collect(self):
    now = time.monotonic()
    for key, up in self.up.items():
      TASK_UP.of(key).set(up)
      if now - self.zeroed[key] > ZERO_EVERY:
        self.zero(key)
    for key in [k for k, t in self.ended.items() if now - t > RESTART_GAP]:
      if key not in self.up:
        self.ended.pop(key)
        self.attempts.pop(key, None)
        self.failed.pop(key, None)


def resolver(processes: 'Callable[[], Mapping[str, type[Process[Any]]]]'):
  """A metric's definition by id: built-in and std by name, plug-ins as `<process>:<name>`."""

  def resolve(metric: str) -> dict[str, Any] | None:
    if (known := KNOWN.get(metric)) is not None:
      return known.definition()
    process, _, name = metric.partition(':')
    cls = processes().get(process)
    member = None if cls is None else cls.members.metrics.get(name)
    if cls is None or member is None:
      return None
    return member.definition(doc=attribute_doc(member))

  return resolve


def attribute_doc(metric: Any, /) -> str | None:
  """The docstring under a metric's class attribute, by AST."""
  from tribulnation.engine.analysis.metrics import metric_doc

  try:
    return metric_doc(metric)
  except Exception:
    return None


@dataclass(eq=False)
class ManagerMetrics:
  """The manager's metrics: its sink and store, its own registry's flusher, task lifecycle and worker frames."""

  config: 'DaemonConfig.MetricsConfig'
  db: str
  """The engine db path; metrics go to `<stem>.metrics.db`."""
  processes: 'Callable[[], Mapping[str, type[Process[Any]]]]'
  runtime: Any
  recorder: Recorder
  tasks: TaskMetrics = field(default_factory=TaskMetrics)
  sink: MetricsSink | None = None
  flusher: Flusher | None = None

  async def open(self):
    """Start storing, unless disabled; a failing metrics db disables metrics only."""
    registry.enabled = self.config.enabled
    registry.max_keys = self.config.max_series
    if not self.config.enabled:
      return
    store = MetricsStore(metrics_path(self.db), self.config)
    sink = MetricsSink(store, resolve=resolver(self.processes))
    try:
      await sink.open()
    except Exception:
      log.exception('metrics store %s failed to open: metrics disabled', store.path)
      registry.enabled = False  # no flusher drains the registry: stop accumulating too
      registry.reset()
      return
    self.sink = sink
    self.recorder.change_handlers.append(self.tasks.changed)
    self.recorder.log_handlers.append(self.tasks.logged)
    registry.collectors.append(self.tasks.collect)
    if (handlers := getattr(self.runtime, 'metrics_handlers', None)) is not None:
      handlers.append(sink.receive)
    METRICS_DROPPED.of().inc(0)  # the series exists from the start: 0, not "no data"
    self.flusher = Flusher(lambda ts, rows: sink.receive(registry.process, ts, rows))
    await self.flusher.__aenter__()

  async def close(self):
    sink, self.sink = self.sink, None
    if sink is None:
      return
    self.recorder.change_handlers.remove(self.tasks.changed)
    self.recorder.log_handlers.remove(self.tasks.logged)
    if self.tasks.collect in registry.collectors:
      registry.collectors.remove(self.tasks.collect)
    if (handlers := getattr(self.runtime, 'metrics_handlers', None)) is not None:
      handlers.remove(sink.receive)
    if self.flusher is not None:
      await self.flusher.__aexit__()
      self.flusher = None
    await sink.close()
