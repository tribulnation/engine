"""The `stacks.status` gauge: how many stacks are in each status, from the stacks' handlers."""

from collections import Counter
from dataclasses import dataclass

from typing_extensions import TYPE_CHECKING, get_args

from tribulnation.engine.metrics.builtin import STACKS_STATUS
from tribulnation.engine.stacks.model import StackState, StackStatus

if TYPE_CHECKING:
  from .stacks import Stacks

STATUSES: tuple[StackStatus, ...] = get_args(StackStatus)


@dataclass(eq=False)
class StackMetrics:
  """Sets `stacks.status` for every status on each change: a real 0, not "no data"."""

  stacks: 'Stacks'

  def open(self):
    """Count the loaded stacks, then follow every change and removal."""
    self.stacks.handlers.append(self.changed)
    self.stacks.removed_handlers.append(self.removed)
    self.count()

  def close(self):
    """Stop following the stacks."""
    if self.changed in self.stacks.handlers:
      self.stacks.handlers.remove(self.changed)
    if self.removed in self.stacks.removed_handlers:
      self.stacks.removed_handlers.remove(self.removed)

  def changed(self, state: StackState, /):
    self.count()

  def removed(self, name: str, /):
    self.count()

  def count(self):
    """Set the gauge of each status to its number of stacks."""
    counts = Counter(state.status for state in self.stacks.states.values())
    gauge = STACKS_STATUS.of()
    for status in STATUSES:
      gauge.set(counts[status], status=status)
