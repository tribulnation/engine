#!/usr/bin/env python3
"""Sample CPU, memory, threads, and file descriptors for a process tree."""

from __future__ import annotations

from argparse import ArgumentParser
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep, strftime
import os


CLK_TCK = os.sysconf(os.sysconf_names['SC_CLK_TCK'])
PAGE_SIZE = os.sysconf(os.sysconf_names['SC_PAGE_SIZE'])


@dataclass
class ProcSample:
  pid: int
  utime: int
  stime: int
  rss: int
  vms: int
  threads: int
  fds: int

  @property
  def cpu_ticks(self) -> int:
    return self.utime + self.stime


def main() -> None:
  parser = ArgumentParser(description=__doc__)
  parser.add_argument('pid', type=int, help='PID to track.')
  parser.add_argument(
    '-i', '--interval', type=float, default=5.0, help='Sample interval in seconds.'
  )
  parser.add_argument(
    '-n', '--samples', type=int, default=0, help='Number of samples; 0 means forever.'
  )
  parser.add_argument(
    '--children',
    action='store_true',
    help='Include descendants of the PID in totals.',
  )
  parser.add_argument(
    '--db',
    type=Path,
    help='Optional SQLite DB path; reports total size of DB, WAL, and SHM files.',
  )
  args = parser.parse_args()

  prev_time = monotonic()
  prev = sample_tree(args.pid, args.children)
  print_header(args.children, args.db is not None)

  count = 0
  while args.samples <= 0 or count < args.samples:
    sleep(args.interval)
    now = monotonic()
    cur = sample_tree(args.pid, args.children)
    if not cur:
      print(f'{strftime("%H:%M:%S")} pid={args.pid} exited')
      return

    elapsed = now - prev_time
    cpu = cpu_cores(prev, cur, elapsed)
    rss = sum(p.rss for p in cur.values())
    vms = sum(p.vms for p in cur.values())
    threads = sum(p.threads for p in cur.values())
    fds = sum(p.fds for p in cur.values())
    db = db_size(args.db) if args.db is not None else None
    line = (
      f'{strftime("%H:%M:%S")} '
      f'cpu={cpu:5.2f} '
      f'rss={fmt_bytes(rss):>9} '
      f'vms={fmt_bytes(vms):>9} '
      f'threads={threads:4d} '
      f'fds={fds:4d} '
      f'procs={len(cur):3d}'
    )
    if db is not None:
      line += f' db={fmt_bytes(db):>9}'
    print(line)

    prev = cur
    prev_time = now
    count += 1


def print_header(children: bool, db: bool) -> None:
  scope = 'process tree' if children else 'process'
  print(f'# tracking {scope}; cpu is cores used over each interval')
  header = '# time     cpu       rss       vms threads  fds procs'
  if db:
    header += '        db'
  print(header)


def cpu_cores(
  prev: dict[int, ProcSample], cur: dict[int, ProcSample], elapsed: float
) -> float:
  ticks = 0
  for pid, sample in cur.items():
    old = prev.get(pid)
    if old is not None:
      ticks += sample.cpu_ticks - old.cpu_ticks
  return (ticks / CLK_TCK) / elapsed


def db_size(path: Path) -> int:
  return sum(
    file_size(p)
    for p in (
      path,
      path.with_name(path.name + '-wal'),
      path.with_name(path.name + '-shm'),
    )
  )


def file_size(path: Path) -> int:
  try:
    return path.stat().st_size
  except FileNotFoundError:
    return 0


def sample_tree(pid: int, children: bool) -> dict[int, ProcSample]:
  pids = {pid}
  if children:
    pids |= descendants(pid)
  samples = {}
  for p in pids:
    sample = sample_proc(p)
    if sample is not None:
      samples[p] = sample
  return samples


def descendants(pid: int) -> set[int]:
  children_by_parent: dict[int, list[int]] = {}
  for stat in Path('/proc').glob('[0-9]*/stat'):
    try:
      child = int(stat.parent.name)
      parent = stat_ppid(stat.read_text())
    except (FileNotFoundError, ProcessLookupError, ValueError):
      continue
    children_by_parent.setdefault(parent, []).append(child)

  seen: set[int] = set()
  stack = list(children_by_parent.get(pid, []))
  while stack:
    child = stack.pop()
    if child in seen:
      continue
    seen.add(child)
    stack.extend(children_by_parent.get(child, []))
  return seen


def sample_proc(pid: int) -> ProcSample | None:
  root = Path('/proc') / str(pid)
  try:
    stat = (root / 'stat').read_text()
    status = parse_status((root / 'status').read_text())
    fds = len(list((root / 'fd').iterdir()))
  except (FileNotFoundError, ProcessLookupError, PermissionError):
    return None

  parts = stat_fields(stat)
  return ProcSample(
    pid=pid,
    utime=int(parts[12]),
    stime=int(parts[13]),
    rss=int(parts[22]) * PAGE_SIZE,
    vms=int(parts[21]),
    threads=int(status.get('Threads', '0')),
    fds=fds,
  )


def stat_ppid(stat: str) -> int:
  return int(stat_fields(stat)[2])


def stat_fields(stat: str) -> list[str]:
  # Field 2, comm, is wrapped in parentheses and may contain spaces.
  end = stat.rfind(')')
  return [stat[: end + 1], *stat[end + 2 :].split()]


def parse_status(text: str) -> dict[str, str]:
  data = {}
  for line in text.splitlines():
    key, _, value = line.partition(':')
    data[key] = value.strip().split()[0] if value.strip() else ''
  return data


def fmt_bytes(value: int) -> str:
  units = ('B', 'KiB', 'MiB', 'GiB', 'TiB')
  n = float(value)
  for unit in units:
    if abs(n) < 1024.0 or unit == units[-1]:
      return f'{n:.1f}{unit}'
    n /= 1024.0
  raise AssertionError


if __name__ == '__main__':
  main()
