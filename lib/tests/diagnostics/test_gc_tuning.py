"""`tuned_gc`: thresholds at once, collect + freeze on the loop after the settle delay."""

import asyncio
import gc
import logging

import pytest

from tribulnation.engine import gc_tuning
from tribulnation.engine.diagnostics import Instrumentation
from tribulnation.engine.gc_tuning import format_gc_settings, freeze_gc, tuned_gc


@pytest.fixture(autouse=True)
def restore_gc(monkeypatch: pytest.MonkeyPatch):
  """Start unfrozen; afterwards unfreeze and restore the thresholds."""
  thresholds = gc.get_threshold()
  gc.unfreeze()
  monkeypatch.setattr(gc_tuning, 'frozen', 0)
  yield
  gc.unfreeze()
  gc.set_threshold(*thresholds)


def gc_tasks() -> list[asyncio.Task[object]]:
  """The pending freeze tasks on the running loop."""
  return [t for t in asyncio.all_tasks() if t.get_name() == 'gc-freeze']


@pytest.mark.asyncio
async def test_thresholds_apply_at_once_and_freeze_waits_for_the_delay(
  caplog: pytest.LogCaptureFixture,
):
  caplog.set_level(logging.INFO, logger='tribulnation.engine.diagnostics')

  async with tuned_gc(thresholds=(700, 10, 100), freeze=True, freeze_delay=0.05):
    assert gc.get_threshold() == (700, 10, 100)
    assert gc.get_freeze_count() == 0
    assert caplog.records[-1].getMessage().endswith(' (freeze in 0.05s)')
    running = [{'n': i} for i in range(1000)]  # objects of the started tasks

    await asyncio.sleep(0.2)

    assert gc.get_freeze_count() >= len(running)
    assert not gc_tasks()
    message = caplog.records[-1].getMessage()
    assert message.startswith('gc settings: thresholds=700/10/100 frozen=')
    assert not message.endswith('frozen=0')


@pytest.mark.asyncio
async def test_a_zero_delay_freezes_before_the_body():
  async with tuned_gc(thresholds=None, freeze=True, freeze_delay=0):
    assert gc.get_freeze_count() > 0
    assert gc_tuning.frozen > 0  # the worker's summary reports it
    assert not gc_tasks()


@pytest.mark.asyncio
async def test_freeze_is_cancelled_when_the_body_ends_first():
  async with tuned_gc(thresholds=None, freeze=True, freeze_delay=60):
    [task] = gc_tasks()

  assert task.cancelled()
  assert gc.get_freeze_count() == 0


@pytest.mark.asyncio
async def test_without_settings_nothing_changes():
  thresholds = gc.get_threshold()

  async with tuned_gc(thresholds=None, freeze=False, freeze_delay=0):
    await asyncio.sleep(0.01)
    assert not gc_tasks()

  assert gc.get_threshold() == thresholds
  assert gc.get_freeze_count() == 0


def test_format_gc_settings():
  gc.set_threshold(700, 10, 100)
  assert format_gc_settings().startswith('thresholds=700/10/100 frozen=')


@pytest.mark.asyncio
async def test_settings_report_the_count_stored_at_the_freeze(
  monkeypatch: pytest.MonkeyPatch,
):
  assert format_gc_settings().endswith(' frozen=0')
  running = [{'n': i} for i in range(2000)]  # objects of the started tasks
  await freeze_gc(delay=0)
  stored = gc_tuning.frozen
  assert stored >= len(running)

  def walk() -> int:
    raise AssertionError('get_freeze_count walks the permanent generation')

  monkeypatch.setattr(gc, 'get_freeze_count', walk)
  async with Instrumentation(interval=3600, metrics=False) as instrumentation:
    window = instrumentation.take()
  assert window['gc_settings'].endswith(f' frozen={gc_tuning.format_count(stored)}')
