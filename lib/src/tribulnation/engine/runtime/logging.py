"""Attribute Python log records to the attempt that emitted them."""

from typing_extensions import Any, Callable
from contextvars import copy_context
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import traceback

from .task import Attempt, current


@dataclass(frozen=True, kw_only=True)
class LogEntry:
  """One log record of a task."""

  ts: datetime
  process: str
  id: str
  attempt: int
  level: str
  logger: str
  msg: str


class AttemptLogHandler(logging.Handler):
  """Routes records emitted inside an attempt to the runtime's sink.

  Install once on the root logger. Records emitted outside any attempt are
  ignored, so unrelated logs stay out of task logs.
  """

  def __init__(self, sink: Callable[[Attempt, LogEntry], None]):
    super().__init__(logging.DEBUG)
    self.sink = sink

  def emit(self, record: logging.LogRecord):
    if (attempt := current.get()) is None:
      return
    msg = record.getMessage()
    if record.exc_info:
      msg += '\n' + ''.join(traceback.format_exception(*record.exc_info)).rstrip()
    self.sink(
      attempt,
      LogEntry(
        ts=datetime.fromtimestamp(record.created, timezone.utc),
        process=attempt.task.process.name,
        id=attempt.task.id,
        attempt=attempt.number,
        level=record.levelname,
        logger=record.name,
        msg=msg,
      ),
    )


def log_in(
  attempt: Attempt,
  logger: logging.Logger,
  level: int,
  msg: str,
  /,
  *args: object,
  exc_info: bool = False,
):
  """Log as if from inside `attempt`, so the record lands in its task's log."""

  def emit():
    current.set(attempt)
    logger.log(level, msg, *args, exc_info=exc_info)

  copy_context().run(emit)
