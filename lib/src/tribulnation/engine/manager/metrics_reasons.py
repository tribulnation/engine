"""Why a metric has no data: the reason per metric, and std metrics' feeder coverage per account or market."""

from typing_extensions import Any

from tribulnation.engine.metrics.std import FEEDER_KEYS, covered_account


def no_data_reason(
  definition: dict[str, Any],
  *,
  state: str,
  workers: bool,
  running: 'set[str] | frozenset[str]' = frozenset(),
  stored: bool = False,
) -> str:
  """Why a metric has no series to show, as far as the engine knows; never claims a zero.

  Args:
    running: Class names of the processes with an active task: a std metric's
      reason names its declared feeder.
    stored: The metrics file has series of it: it was emitted, just not lately.
  """
  name, group = definition['name'], definition.get('group')
  if state == 'disabled':
    return 'metrics are disabled ([daemon.metrics] enabled = false)'
  if state != 'ok':
    return 'the metrics store is unavailable'
  if stored:
    if definition.get('unloaded'):
      return 'its process is no longer loaded; history only'
    feeder = definition.get('feeder')
    if group == 'std' and feeder and feeder not in running:
      return std_reason(name, feeder, running)
    return 'nothing in the last 15 min'
  if name.startswith('worker.') and not workers:
    return 'single process: no workers (daemon.workers = 0, or sim)'
  if name.startswith('proc.'):
    return 'process instrumentation is off ([daemon.diagnostics] interval = 0)'
  if name == 'metrics.dropped':
    return 'no drop recorded since start'
  if name in ('venue.errors', 'venue.rate_limited', 'venue.rejected'):
    return 'none recorded since start'
  if name in ('venue.placed', 'venue.replaced', 'venue.cancelled'):
    verb = {
      'venue.placed': 'place',
      'venue.replaced': 'replace',
      'venue.cancelled': 'cancel',
    }
    return f'no task has sent a {verb[name]}_order(s) call yet'
  if name.startswith('venue.'):
    return (
      'no venue call seen from task code (calls under a replaced SDK Context, '
      'e.g. Context().retried(...), are not seen)'
    )
  if name in ('task.loop_time',):
    return 'no running task declares an @loop'
  if name in ('task.handler_time',):
    return 'no running task declares an @on handler'
  if name.startswith('task.inbox'):
    return 'no task subscribes to a stream'
  if name in ('task.restarts', 'task.errors', 'task.log_warnings', 'task.log_errors'):
    return 'none recorded since start'
  if group == 'std':
    return std_reason(name, definition.get('feeder'), running)
  if definition.get('unloaded'):
    return 'its process is no longer loaded; history only'
  if group == 'plugin':
    return f'no task of {definition.get("owner")} has emitted it yet'
  return 'no data yet'


def std_reason(
  name: str, feeder: str | None, running: 'set[str] | frozenset[str]'
) -> str:
  """A std metric's "no data" reason, from its declared feeder."""
  if feeder is None:
    return 'no feeder declared'
  if feeder not in running:
    return f'no {feeder} task running: it feeds {name}'
  if name == 'fill.lag':
    return f'no fill with a venue time from {feeder} yet'
  if name == 'fill.lag_skewed':
    return 'none recorded since start'
  return f'not fed by {feeder} yet (its strategy code may predate std metrics)'


def coverage(tasks: 'list[tuple[str, str, Any]]', /) -> dict[str, set[str]]:
  """The keys (account, pool or market) each std feeder class covers, from running tasks' `(class name, id, params)`."""
  covered: dict[str, set[str]] = {}
  for cls, id, params in tasks:
    if (read := FEEDER_KEYS.get(cls)) is None:
      continue
    try:
      key = read(id, params)
    except Exception:
      continue
    if key:
      covered.setdefault(cls, set()).add(key)
  return covered


def uncovered(
  definition: dict[str, Any],
  covered: dict[str, set[str]],
  accounts: set[str],
  markets: set[str],
) -> dict[str, Any]:
  """Per-account (`no_data_by_account`) or, for `book.age`, per-market (`no_data_by_market`) reasons of a std metric."""
  feeder = definition.get('feeder')
  if definition.get('group') != 'std' or feeder not in FEEDER_KEYS:
    return {}
  keys = covered.get(feeder, set())
  if 'account' in definition.get('labels', ()):
    mine = {covered_account(k) for k in keys}
    gaps = {a: f'not covered by {feeder}' for a in sorted(accounts - mine)}
    return {'no_data_by_account': gaps or None}
  gaps = {m: f'no {feeder} for this market' for m in sorted(markets - keys)}
  return {'no_data_by_market': gaps or None}
