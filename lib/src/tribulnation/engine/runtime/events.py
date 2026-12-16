"""What the runtime tells others: wake-ups, status changes, logs, control actions, States, Stream events."""

from typing_extensions import Any, Callable
from contextvars import Context
from dataclasses import dataclass, field
from datetime import datetime
import asyncio
import logging
import time

from tribulnation.engine.process import TaskInfo

from .control import Action, ControlAction
from .logging import LogEntry
from .task import Attempt, Task, key_str, now

logger = logging.getLogger('tribulnation.engine.runtime')


@dataclass(frozen=True)
class StateUpdate:
  """A dashboard (`ui`) State of an attempt was set, or reset to its default."""

  process: str
  id: str
  attempt: int
  name: str
  """Attribute name of the State."""
  value: Any
  """The value as set; not copied or serialized."""
  updated_at: datetime


@dataclass(frozen=True)
class StreamUpdate:
  """An attempt published an event on a `ui` Stream."""

  process: str
  id: str
  attempt: int
  name: str
  """Attribute name of the Stream."""
  event: object
  """The event as published; not copied or serialized."""
  ts: float
  """Unix time it was published."""


@dataclass(eq=False)
class Events:
  """Runtime notifications, for waiters inside the runtime and handlers outside it."""

  change_handlers: list[Callable[[TaskInfo], None]] = field(default_factory=list)
  """Called on every status change."""
  log_handlers: list[Callable[[LogEntry], None]] = field(default_factory=list)
  """Called with every log record of a task."""
  control_handlers: list[Callable[[ControlAction], None]] = field(default_factory=list)
  """Called with every attributed control action."""
  state_handlers: list[Callable[[StateUpdate], None]] = field(default_factory=list)
  """Called on every set or reset of a `ui` State."""
  stream_handlers: list[Callable[[StreamUpdate], None]] = field(default_factory=list)
  """Called with every event published on a `ui` Stream."""
  attempt_handlers: list[Callable[[Attempt], None]] = field(default_factory=list)
  """Called with every new attempt, once its States are reset; e.g. to replicate
  them to other workers."""
  update_handlers: list[Callable[[Attempt, str], None]] = field(default_factory=list)
  """Called on every update of a State or Derived value, `ui` or not, with its
  attempt and name; e.g. to replicate it to other workers."""
  changed: asyncio.Event = field(default_factory=asyncio.Event)
  """Set, then replaced, on any change that may make requirements hold."""

  def notify(self):
    """Wake everything waiting for requirements to hold."""
    self.changed.set()
    self.changed = asyncio.Event()

  def status(self, task: Task, /):
    """A task's status changed."""
    self.notify()
    info = task.info()
    for handler in self.change_handlers:
      call(handler, info)

  def record(
    self, action: Action, task: Task, actor: str, /, *, cause: str | None = None
  ):
    """Attribute a control action, in the task's log and to control handlers.

    Args:
      action: What was done.
      task: The task it was done to.
      actor: Who did it.
      cause: The required task whose explicit stop cascaded to this one.
    """
    entry = ControlAction(
      action=action, key=key_str(task.key), actor=actor, ts=now(), cause=cause
    )
    Context().run(logger.info, '%s', entry)
    self.log(
      LogEntry(
        ts=entry.ts,
        process=task.process.name,
        id=task.id,
        attempt=task.attempts,
        level='INFO',
        logger=logger.name,
        msg=str(entry),
      )
    )
    for handler in self.control_handlers:
      call(handler, entry)

  def state(self, attempt: Attempt, name: str, /):
    """A State or Derived value of `attempt` changed; tell handlers if it's `ui`."""
    if not self.state_handlers or not attempt.task.process.members.states[name].ui:
      return
    task, cell = attempt.task, attempt.cells[name]
    self.publish_state(
      StateUpdate(
        process=task.process.name,
        id=task.id,
        attempt=attempt.number,
        name=name,
        value=cell.value,
        updated_at=cell.updated_at,
      )
    )

  def publish_state(self, update: StateUpdate, /):
    """Send a `ui` State update to every State handler."""
    for handler in self.state_handlers:
      call(handler, update)

  def publish_stream(self, update: StreamUpdate, /):
    """Send a `ui` Stream event to every Stream handler."""
    if not self.stream_handlers:
      return
    for handler in self.stream_handlers:
      call(handler, update)

  def attempt(self, attempt: Attempt, /):
    """A new attempt's States were reset."""
    for handler in self.attempt_handlers:
      call(handler, attempt)

  def update(self, attempt: Attempt, name: str, /):
    """A State or Derived value of `attempt` was updated."""
    for handler in self.update_handlers:
      call(handler, attempt, name)

  def log(self, entry: LogEntry, /):
    """Send a log entry to every log handler."""
    for handler in self.log_handlers:
      call(handler, entry)


@dataclass(eq=False)
class Tap:
  """A `ui` Stream's subscriber that hands every event to the Stream handlers.

  Attached to the attempt's publisher, it never falls behind and never ends
  the subscription: handlers only enqueue, and drop what they can't keep.
  """

  events: Events
  attempt: Attempt
  name: str
  """Attribute name of the Stream."""

  def push(self, item: object, /) -> bool:
    """Publish `item` to the Stream handlers; always accepts."""
    if self.events.stream_handlers:
      task = self.attempt.task
      self.events.publish_stream(
        StreamUpdate(
          process=task.process.name,
          id=task.id,
          attempt=self.attempt.number,
          name=self.name,
          event=item,
          ts=time.time(),
        )
      )
    return True

  def fail(self, exc: Exception, /):
    """The attempt ended; nothing to tell handlers."""


def call(handler: Callable[..., None], /, *args: Any):
  """Call a handler; a failure is logged outside any attempt, never raised.

  Handlers run inside status changes and log calls, so raising would break the
  task or the code that logged.
  """
  try:
    handler(*args)
  except Exception:
    Context().run(logger.exception, 'event handler %r failed', handler)
