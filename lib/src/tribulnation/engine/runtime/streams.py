"""Owner-side Streams of one attempt: publishers fanning out to bounded inboxes."""

from typing_extensions import Generic, Protocol, TypeVar, cast
from dataclasses import dataclass, field
import weakref

from tribulnation.sdk.core import OverflowPolicy, StreamInbox
from tribulnation.engine.metrics.builtin import TASK_INBOX_DEPTH, TASK_INBOX_OVERFLOWS
from tribulnation.engine.metrics.registry import registry
from tribulnation.engine.process import Overflow

from .task import current, key_str

T = TypeVar('T')
T_contra = TypeVar('T_contra', contravariant=True)

_inboxes: 'weakref.WeakValueDictionary[int, LocalInbox[object]]' = (
  weakref.WeakValueDictionary()
)
"""Open inboxes of tasks, sampled for `task.inbox_depth` at every flush."""


def sample_inboxes():
  """Set each task's `task.inbox_depth` to the deepest of its open inboxes (a registry collector).

  Sampled, not set on push, so a drained inbox falls back to 0. Only tasks whose
  gauge is still live are set: never one whose attempt ended (`Registry.end`).
  """
  deepest: dict[str, int] = {}
  for inbox in list(_inboxes.values()):
    if inbox.task is not None and not inbox.closed:
      deepest[inbox.task] = max(deepest.get(inbox.task, 0), inbox.queue.qsize())
  for task, depth in deepest.items():
    if (task, TASK_INBOX_DEPTH, ()) in registry.data:
      TASK_INBOX_DEPTH.of(task).set(depth)


registry.collectors.append(sample_inboxes)


@dataclass(eq=False)
class LocalInbox(StreamInbox[T]):
  """The SDK's bounded inbox, failing with `Overflow` rather than a network error."""

  task: str | None = field(init=False, default=None)
  """Key of the subscribing task, for `task.inbox_depth` and `task.inbox_overflows`."""

  @classmethod
  def open(cls, queue_size: int, overflow: OverflowPolicy) -> 'LocalInbox[T]':
    """A new inbox; `new` builds an instance of `cls`, though typed as the base."""
    return cast('LocalInbox[T]', cls.new(queue_size, overflow))

  def push(self, item: T) -> bool:
    """Offer an item; a full `'fail'` inbox fails with `Overflow` and drops out."""
    if (
      not self.closed
      and self.overflow == 'fail'
      and self.queue.qsize() >= self.queue_size
    ):
      if self.task is not None:
        TASK_INBOX_OVERFLOWS.of(self.task).inc()
      self.fail(
        Overflow(f'subscriber fell behind by more than {self.queue_size} events')
      )
      return False
    return super().push(item)


class Inbox(Protocol[T_contra]):
  """Where a publisher delivers: a subscriber's `LocalInbox`, or a subscription
  from another worker (docs: internals/workers.md#replicas)."""

  def push(self, item: T_contra, /) -> bool:
    """Deliver an event; `False` once it accepts no more, e.g. after overflowing."""
    ...

  def fail(self, exc: Exception, /):
    """End the subscription with `exc`, after the events already delivered."""
    ...


@dataclass(eq=False)
class LocalPublisher(Generic[T]):
  """A Stream for one attempt, fanning events out to bounded inboxes."""

  inboxes: list[Inbox[T]] = field(default_factory=list)

  def publish(self, event: T, /):
    """Push to every subscriber; an overflowing `'fail'` inbox drops out."""
    for inbox in list(self.inboxes):
      if not inbox.push(event):
        self.unsubscribe(inbox)

  def subscribe(self, *, queue_size: int, overflow: OverflowPolicy) -> LocalInbox[T]:
    """A new inbox, receiving events from now on."""
    inbox = LocalInbox[T].open(queue_size, overflow)
    if registry.enabled and (attempt := current.get()) is not None:
      inbox.task = key_str(attempt.task.key)
      TASK_INBOX_DEPTH.of(inbox.task).set(
        0
      )  # opens the live gauge `sample_inboxes` updates
      TASK_INBOX_OVERFLOWS.of(inbox.task).inc(0)  # the series exists: 0, not "no data"
      _inboxes[id(inbox)] = inbox  # pyright: ignore[reportArgumentType]
    self.inboxes.append(inbox)
    return inbox

  def attach(self, inbox: Inbox[T], /):
    """Deliver to `inbox` from now on, e.g. a subscription from another worker."""
    self.inboxes.append(inbox)

  def unsubscribe(self, inbox: Inbox[T], /):
    """Stop delivering to `inbox`."""
    self.inboxes = [i for i in self.inboxes if i is not inbox]

  def close(self, error: Exception, /):
    """End every subscription with `error`, after buffered events."""
    for inbox in self.inboxes:
      inbox.fail(error)
    self.inboxes.clear()
