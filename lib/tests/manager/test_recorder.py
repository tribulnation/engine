"""Recorder: logs reach the live handlers at once and the store in batches."""

from datetime import datetime, timezone
import asyncio

import pytest

from tribulnation.engine.config import DaemonConfig
from tribulnation.engine.manager.recorder import Recorder
from tribulnation.engine.manager.store import LogRecord, Store
from tribulnation.engine.runtime import LogEntry


def entry(n: int) -> LogEntry:
  """Log line `n` of task `process/task`."""
  return LogEntry(
    ts=datetime.now(timezone.utc),
    process='process',
    id='task',
    attempt=1,
    level='INFO',
    logger='test',
    msg=f'msg-{n}',
  )


def recording(
  store: Store, batch_interval: float, batch_size: int = 1000
) -> tuple[Recorder, list[int]]:
  """A started recorder, and the size of every batch it inserts."""
  logs = DaemonConfig.LogsConfig(batch_interval=batch_interval, batch_size=batch_size)
  recorder = Recorder(store, logs)
  batches: list[int] = []
  insert = store.insert_logs

  async def counted(records: list[LogRecord]):
    batches.append(len(records))
    await insert(records)

  store.insert_logs = counted
  recorder.start()
  return recorder, batches


@pytest.mark.asyncio
async def test_logs_are_live_at_once_and_stored_in_one_batch(tmp_path):
  async with Store(tmp_path / 'engine.db') as store:
    recorder, batches = recording(store, batch_interval=0.2)
    live: list[str] = []
    recorder.log_handlers.append(lambda e, _: live.append(e.msg))
    # A flush with nothing queued does not cut the next batch short.
    await recorder.flush_logs()

    for n in range(3):
      recorder.logged(entry(n))
      assert len(live) == n + 1
      await asyncio.sleep(0.02)
    assert batches == []
    await asyncio.sleep(0.25)
    assert batches == [3]
    await recorder.stop()


@pytest.mark.asyncio
async def test_flush_and_stop_write_queued_logs_at_once(tmp_path):
  async with Store(tmp_path / 'engine.db') as store:
    recorder, batches = recording(store, batch_interval=60)

    recorder.logged(entry(1))
    async with asyncio.timeout(1):
      await recorder.flush_logs()
    assert batches == [1]

    recorder.logged(entry(2))
    recorder.logged(entry(3))
    async with asyncio.timeout(1):
      await recorder.stop()
    assert batches == [1, 2]


@pytest.mark.asyncio
async def test_a_backlog_is_written_in_batches_of_batch_size(tmp_path):
  async with Store(tmp_path / 'engine.db') as store:
    recorder, batches = recording(store, batch_interval=60, batch_size=2)
    for n in range(5):
      recorder.logged(entry(n))
    async with asyncio.timeout(1):
      await recorder.flush_logs()
    assert batches == [2, 2, 1]
    assert len(await store.get_logs('process', 'task', limit=10)) == 5
    assert recorder.unstored_logs == 0
    await recorder.stop()
