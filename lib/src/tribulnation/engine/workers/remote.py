"""A replica attempt's RPCs and Stream subscriptions, which go to the worker that runs it (docs: internals/workers.md#replicas)."""

from typing_extensions import TYPE_CHECKING, Any
from dataclasses import dataclass, field

from tribulnation.engine.process import OverflowPolicy, Unavailable
from tribulnation.engine.runtime import Attempt, Key
from tribulnation.engine.runtime.streams import LocalInbox, LocalPublisher

from .protocol import Connection

if TYPE_CHECKING:
  from .replicas import Replicas


@dataclass(eq=False)
class RemoteAttempt:
  """Where a replica attempt's RPCs go: the worker that runs it."""

  replicas: 'Replicas'
  connection: Connection
  key: Key
  number: int

  async def call(
    self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], /
  ) -> Any:
    """Run RPC `method` on the attempt; cancelling asks that worker to cancel it."""
    return await self.replicas.call(self, method, args, kwargs)


@dataclass(eq=False)
class RemotePublisher(LocalPublisher[Any]):
  """A replica attempt's Stream: each subscription is one on the worker that runs it."""

  replicas: 'Replicas' = field(kw_only=True)
  remote: RemoteAttempt = field(kw_only=True)
  stream: str = field(kw_only=True)
  subscriptions: dict[int, LocalInbox[Any]] = field(default_factory=dict, kw_only=True)
  """Each inbox, by the id of its subscription on the other worker."""

  def subscribe(self, *, queue_size: int, overflow: OverflowPolicy) -> LocalInbox[Any]:
    """A new inbox, fed by a new subscription on the worker that runs the attempt."""
    inbox = LocalInbox[Any].open(queue_size, overflow)
    self.inboxes.append(inbox)
    self.subscriptions[self.replicas.subscribe(self.remote, self.stream, inbox)] = inbox
    return inbox

  def unsubscribe(self, inbox: Any, /):
    """Stop delivering to `inbox`, ending its subscription."""
    super().unsubscribe(inbox)
    for id, subscribed in list(self.subscriptions.items()):
      if subscribed is inbox:
        del self.subscriptions[id]
        self.replicas.unsubscribe(self.remote.connection, id)

  def close(self, error: Exception, /):
    """End every subscription with `error`."""
    for inbox in list(self.subscriptions.values()):
      self.unsubscribe(inbox)
      inbox.fail(error)
    super().close(error)


def close_publishers(attempt: Attempt, reason: str, /):
  """End every Stream subscription on a replica attempt."""
  error = Unavailable(reason)
  for publisher in attempt.publishers.values():
    publisher.close(error)
