"""Periodic diagnostics: histogram quantiles, GC pause timing, CPU %, loop lag and the summary line."""

import asyncio
import gc
import itertools
import logging
import time

import pytest

from tribulnation.engine.diagnostics import (
  BOUNDS,
  Cpu,
  GcPauses,
  Histogram,
  Instrumentation,
  format_histogram,
  format_window,
  instrumented,
  latencies,
  latency,
)


class Clock:
  """A manual clock: `now` advances only when a test sets it."""

  def __init__(self, now: float = 0.0):
    self.now = now

  def __call__(self) -> float:
    return self.now


def test_histogram_quantiles_are_bucket_bounds_within_25_percent():
  histogram = Histogram()
  for ms in range(1, 101):
    histogram.record(ms / 1000)

  p50, p99 = histogram.quantile(0.5), histogram.quantile(0.99)
  assert p50 is not None and 0.050 <= p50 <= 0.050 * 1.25
  assert p99 is not None and 0.099 <= p99 <= 0.100
  assert histogram.quantile(1.0) == histogram.max == 0.1
  assert histogram.count == 100


def test_histogram_quantile_is_clamped_to_min_and_max():
  histogram = Histogram()
  histogram.record(0.0123)

  assert histogram.quantile(0.5) == 0.0123
  assert Histogram().quantile(0.5) is None


def test_histogram_keeps_negative_and_huge_values():
  histogram = Histogram()
  histogram.record(-0.004)
  histogram.record(500.0)

  assert histogram.quantile(0.01) == BOUNDS[0]  # first bucket: everything up to 50 µs
  assert histogram.quantile(1.0) == 500.0
  assert format_histogram(histogram).endswith('max=500.00s min=-4.0ms n=2')


def test_take_returns_the_window_and_resets():
  histogram = Histogram()
  histogram.record(0.002)

  window = histogram.take()

  assert (window.count, window.max) == (1, 0.002)
  assert histogram.count == 0 and histogram.quantile(0.5) is None
  histogram.record(0.001)
  assert window.count == 1


def test_gc_pauses_time_each_start_to_stop_per_generation():
  clock = Clock()
  pauses = GcPauses(clock=clock)

  pauses.callback('start', {'generation': 0})
  clock.now = 0.001
  pauses.callback('stop', {'generation': 0})
  pauses.callback('start', {'generation': 2})
  clock.now = 0.031
  pauses.callback('stop', {'generation': 2})
  pauses.callback('stop', {'generation': 1})  # no matching start: ignored

  gen0, gen1, gen2 = pauses.take()
  assert (gen0.count, gen0.max) == (1, pytest.approx(0.001))
  assert gen1.count == 0
  assert (gen2.count, gen2.max) == (1, pytest.approx(0.030))
  assert all(h.count == 0 for h in pauses.generations)


def test_gc_callback_sees_real_collections():
  pauses = GcPauses()
  gc.callbacks.append(pauses.callback)
  try:
    gc.collect(2)
  finally:
    gc.callbacks.remove(pauses.callback)

  assert pauses.take()[2].count == 1


def test_cpu_is_percent_of_one_core_per_read():
  wall, process, thread = Clock(), Clock(), Clock()
  cpu = Cpu(clock=wall, process_clock=process, thread_clock=thread)

  wall.now, process.now, thread.now = 10.0, 3.0, 2.0
  assert cpu.read() == (pytest.approx(30.0), pytest.approx(20.0))
  wall.now, process.now, thread.now = 20.0, 13.0, 2.0
  assert cpu.read() == (pytest.approx(100.0), pytest.approx(0.0))


@pytest.mark.asyncio
async def test_probe_records_a_blocked_loop_as_lag():
  async with Instrumentation(interval=3600, lag_interval=0.01) as instrumentation:
    await asyncio.sleep(0.03)
    time.sleep(0.05)  # hold the loop
    await asyncio.sleep(0.03)
    window = instrumentation.take()

  assert window['lag'].count >= 3
  assert window['lag'].max >= 0.04
  assert window['cpu'] >= 0 and window['loop_cpu'] >= 0


@pytest.mark.asyncio
async def test_probe_times_with_its_clock_not_the_loops():
  """Not `loop.time()`: uvloop's is cached per iteration in whole milliseconds."""
  ticks = itertools.count()
  clock = lambda: next(ticks) * 1.5

  async with Instrumentation(
    interval=3600, lag_interval=0.01, clock=clock
  ) as instrumentation:
    await asyncio.sleep(0.05)
    window = instrumentation.take()

  assert window['lag'].count >= 1
  assert window['lag'].max == pytest.approx(1.5 - 0.01)


def summaries(caplog: pytest.LogCaptureFixture) -> list[str]:
  """The diagnostics summary lines logged so far."""
  return [
    r.getMessage()
    for r in caplog.records
    if r.name == 'tribulnation.engine.diagnostics'
  ]


@pytest.mark.asyncio
async def test_report_logs_a_summary_per_interval(caplog: pytest.LogCaptureFixture):
  caplog.set_level(logging.INFO, logger='tribulnation.engine.diagnostics')
  feed = latency('test.feed')
  try:
    feed.record(0.003)
    async with instrumented(interval=0.05, lag_interval=0.01):
      # Wait for two summaries rather than a fixed time: a busy CI runner may log
      # fewer within one.
      async with asyncio.timeout(5):
        while len(summaries(caplog)) < 2:
          await asyncio.sleep(0.01)
  finally:
    del latencies['test.feed']

  lines = summaries(caplog)
  assert len(lines) >= 2
  assert lines[0].startswith('lag p50=')
  assert ' | cpu ' in lines[0] and ' | gc gen0=' in lines[0]
  assert ' thresholds=' in lines[0] and ' frozen=' in lines[0]
  assert ' | test.feed p50=3.0ms ' in lines[0]
  assert 'test.feed' not in lines[1]  # reset after each window, empty ones are left out
  assert not any(
    isinstance(getattr(cb, '__self__', None), GcPauses) for cb in gc.callbacks
  )


@pytest.mark.asyncio
async def test_disabled_instrumentation_runs_the_body_bare():
  callbacks = len(gc.callbacks)
  async with instrumented(interval=0, lag_interval=0.01):
    assert len(gc.callbacks) == callbacks


def test_format_window_sample_line():
  lag = Histogram()
  for value in (0.0002, 0.0003, 0.0125):
    lag.record(value)
  gen0, gen1, gen2 = Histogram(), Histogram(), Histogram()
  gen0.record(0.0004)
  gen2.record(0.0185)

  line = format_window({
    'lag': lag,
    'cpu': 23.44,
    'loop_cpu': 21.0,
    'rss': 245_100_000,
    'gc': (gen0, gen1, gen2),
    'gc_settings': 'thresholds=700/10/100 frozen=412.3k',
    'latencies': {'binance.recv-E': Histogram(), 'feed': gen2},
  })

  assert line == (
    'lag p50=0.4ms p90=12.5ms p99=12.5ms max=12.5ms n=3'
    ' | cpu 23.4% loop=21.0% rss=245.1MB'
    ' | gc gen0=1/0.4ms gen1=0/0.0ms gen2=1/18.5ms max=18.5ms'
    ' thresholds=700/10/100 frozen=412.3k'
    ' | feed p50=18.5ms p90=18.5ms p99=18.5ms max=18.5ms n=1'
  )
