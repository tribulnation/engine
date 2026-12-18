"""Loop stall sampler: what the event-loop thread runs while the loop is blocked."""

from collections import Counter
from dataclasses import dataclass, field
import logging
import math
import os
import sys
import threading
import time

logger = logging.getLogger('tribulnation.engine.diagnostics')

THRESHOLD = 0.05
"""Seconds past the lag probe's due time before the loop counts as stalled."""
POLL = 0.01
"""Seconds between checks of the probe's due time."""
PERIOD = 0.005
"""Seconds between stack samples during a stall."""
LOG_INTERVAL = 10.0
"""At most one stall line per this many seconds."""


@dataclass(eq=False)
class StallSampler:
  """Daemon thread that samples the loop thread's stack while the lag probe is late.

  The probe of `diagnostics.Instrumentation` sets `due` (`time.monotonic`) before
  each sleep and `lag` when it wakes. Create it on the event-loop thread.
  """

  due: float | None = None
  lag: float = 0.0
  loop_thread: int = field(default_factory=threading.get_ident)
  stopped: threading.Event = field(default_factory=threading.Event)
  thread: threading.Thread | None = None

  def start(self):
    """Start the sampling thread."""
    self.thread = threading.Thread(
      target=self.watch, name='diagnostics-stalls', daemon=True
    )
    self.thread.start()

  def close(self):
    """Stop the sampling thread and wait for it."""
    self.stopped.set()
    if self.thread is not None:
      self.thread.join()

  def watch(self):
    """Until `close`: wait for a stall, sample it until the probe wakes, log one WARNING."""
    cpu_id = None
    if hasattr(time, 'pthread_getcpuclockid'):
      cpu_id = time.pthread_getcpuclockid(self.loop_thread)
    logged_at = -math.inf
    while not self.stopped.wait(POLL):
      due, now = self.due, time.monotonic()
      if due is None or now - due <= THRESHOLD or now - logged_at < LOG_INTERVAL:
        continue
      stacks: Counter[str] = Counter()
      cpu_start = time.clock_gettime(cpu_id) if cpu_id is not None else 0.0
      while self.due == due and not self.stopped.is_set():
        frame, frames = sys._current_frames().get(self.loop_thread), []
        while frame is not None and len(frames) < 12:
          path = frame.f_code.co_filename.replace(os.sep, '/').split('/')
          frames.append(
            f'{"/".join(path[-2:])}:{frame.f_lineno}:{frame.f_code.co_name}'
          )
          frame = frame.f_back
        del frame  # a held frame keeps its locals alive
        stacks[';'.join(reversed(frames))] += 1
        self.stopped.wait(PERIOD)
      sampled = time.monotonic() - now
      if stacks and not self.stopped.is_set():
        cpu = ''
        if cpu_id is not None:
          share = (time.clock_gettime(cpu_id) - cpu_start) / sampled
          cpu = f' loop thread on CPU {share:.0%} over {sampled * 1e3:.0f}ms,'
        ((stack, n),) = stacks.most_common(1)
        logger.warning(
          'loop stall %.1fms:%s %d of %d samples in %s',
          self.lag * 1e3,
          cpu,
          n,
          stacks.total(),
          stack,
        )
        logged_at = time.monotonic()
