"""Histogram buckets: fixed bounds, quantiles, merging and the sparse blob format."""

from collections.abc import Iterable, Sequence
import math
import struct

from tribulnation.engine.diagnostics import BOUNDS

LINEAR_BUCKETS = 60
"""Linear buckets between a histogram's `range`, plus one under and one over."""

QUANTILES = (0.5, 0.9, 0.99)

Sparse = tuple[tuple[int, int], ...]
"""Nonzero slots as (index, count)."""

_PAIR = struct.Struct('<BI')


def log_bounds() -> tuple[float, ...]:
  """Upper bounds of `unit='s'` histograms: the diagnostics bounds, 50 µs to ~80 s, 25% apart."""
  return BOUNDS


def linear_bounds(lo: float, hi: float) -> tuple[float, ...]:
  """61 upper bounds: slot 0 is `<= lo` (under), the last slot `> hi` (over)."""
  step = (hi - lo) / LINEAR_BUCKETS
  return tuple(lo + step * i for i in range(LINEAR_BUCKETS + 1))


def quantile(
  counts: Sequence[int], bounds: Sequence[float], q: float, lo: float, hi: float
) -> float | None:
  """Nearest-rank quantile: the upper bound of the slot holding the rank, clamped to [lo, hi] (the samples' min and max).

  In the under slot it is the first bound, in the over slot the last: shown
  "<= lo" and ">= hi" (`clip` says which).
  """
  slot = quantile_slot(counts, q)
  if slot is None:
    return None
  if slot == 0:
    return bounds[0]
  if slot >= len(bounds):
    return bounds[-1]
  return min(max(bounds[slot], lo), hi)


def quantile_slot(counts: Sequence[int], q: float) -> int | None:
  """The slot holding the nearest rank of quantile `q`; None without samples."""
  total = sum(counts)
  if not total:
    return None
  rank = max(math.ceil(q * total), 1)
  seen = 0
  for i, n in enumerate(counts):
    seen += n
    if seen >= rank:
      return i
  return len(counts) - 1


def clip(counts: Sequence[int], q: float) -> str | None:
  """'under' or 'over' when quantile `q` sits in the under or over slot, else None."""
  slot = quantile_slot(counts, q)
  if slot is None:
    return None
  if slot == 0:
    return 'under'
  return 'over' if slot == len(counts) - 1 else None


def sparse(counts: Sequence[int]) -> Sparse:
  """The nonzero slots of a dense count list."""
  return tuple((i, n) for i, n in enumerate(counts) if n)


def dense(pairs: Iterable[tuple[int, int]], slots: int) -> list[int]:
  """A dense count list of `slots` from sparse pairs."""
  counts = [0] * slots
  for i, n in pairs:
    if 0 <= i < slots:
      counts[i] += n
  return counts


def merge(into: dict[int, int], pairs: Iterable[tuple[int, int]]):
  """Add sparse pairs into a slot -> count dict."""
  for i, n in pairs:
    into[i] = into.get(i, 0) + n


def pack(pairs: Iterable[tuple[int, int]]) -> bytes:
  """The stored blob: (u8 index, u32 count) per nonzero slot."""
  return b''.join(_PAIR.pack(i, n) for i, n in pairs)


def unpack(blob: bytes | None) -> Sparse:
  """Sparse pairs from a stored blob."""
  if not blob:
    return ()
  return tuple(_PAIR.iter_unpack(blob))
