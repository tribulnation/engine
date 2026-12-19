"""Engine configuration: load from ``engine.toml`` or supply programmatically."""

from collections.abc import Mapping
from pathlib import Path
from typing_extensions import TYPE_CHECKING, Literal, get_args
import os
import tomllib
import pydantic

from tribulnation.sdk import Account

from tribulnation.engine.event_loop import EventLoop

if TYPE_CHECKING:
  from tribulnation.sdk.gateway.config import BrowserConfig


class ConfigModel(pydantic.BaseModel):
  """Base of the ``engine.toml`` models: attribute docstrings become field descriptions
  in the JSON schema (``tn engine schema``). Unknown keys are still ignored at load."""

  model_config = pydantic.ConfigDict(use_attribute_docstrings=True)


class TaskConfig(ConfigModel):
  """A task to start automatically on engine startup (from ``[[tasks]]``)."""

  process: str
  """Registered process name to start."""
  id: str
  """Task id used with the process name to identify the running task."""
  args: dict[str, object] = {}
  """Keyword arguments passed to ``Process.run`` when the task starts."""


class EngineSection(ConfigModel):
  """Top-level ``[engine]`` configuration."""

  processes: list[str] = []
  """Process targets pre-loaded at startup (``"<module>:<ClassName>"`` strings)."""
  stacks: list[str] = []
  """Stack class targets (``Stack`` subclasses, the stack kinds) the manager loads
  at startup (``"<module>:<ClassName>"`` strings); workers don't."""


class DaemonConfig(ConfigModel):
  """Network configuration for the daemon process."""

  class LogsConfig(ConfigModel):
    """Task log storage, retention, and API defaults."""

    class RetentionConfig(ConfigModel):
      """Maximum stored log rows per task and level. ``None`` disables pruning."""

      debug: int | None = 10_000
      """Maximum DEBUG rows retained per task."""
      info: int | None = 20_000
      """Maximum INFO rows retained per task."""
      warning: int | None = 50_000
      """Maximum WARNING rows retained per task."""
      error: int | None = 100_000
      """Maximum ERROR rows retained per task."""
      critical: int | None = 100_000
      """Maximum CRITICAL rows retained per task."""

      def for_level(self, level: str) -> int | None:
        return getattr(self, level.lower(), None)

    default_limit: int = 500
    """Default number of stored log rows returned by the task logs API."""
    max_limit: int = 5_000
    """Maximum accepted task logs API page size."""
    queue_size: int = 50_000
    """Maximum queued log records waiting to be written to SQLite."""
    batch_size: int = 1_000
    """Maximum log records written to SQLite in one batch."""
    batch_interval: float = 5.0
    """Seconds a log record waits to be stored, with those queued since, in one commit.
    The live feed is not delayed; a crash loses up to this much of the stored logs."""
    retention_interval: float = 60.0
    """Seconds between background log retention pruning passes."""
    retention: RetentionConfig = RetentionConfig()
    """Per-level retention caps for stored task logs."""

  class DiagnosticsConfig(ConfigModel):
    """Periodic event-loop, CPU and GC summaries logged by the manager and the gateway."""

    interval: float = 60.0
    """Seconds between summary lines. ``0`` disables the instrumentation."""
    lag_interval: float = 0.1
    """Seconds between event-loop lag probes."""

  class GcConfig(ConfigModel):
    """Garbage-collector tuning applied by the manager and the gateway once started."""

    freeze_after_startup: bool = True
    """Collect, then ``gc.freeze()``, ``freeze_delay`` seconds after startup (the
    manager: configured tasks started; the gateway: serving), so gen-2 collections
    stop traversing the long-lived objects of startup and of the running tasks."""
    freeze_delay: float = 60.0
    """Seconds after startup before the freeze, for the started tasks to build
    their steady-state objects (connections, markets, books). Workers ignore it
    and freeze before they start any task."""
    thresholds: tuple[int, int, int] | None = (700, 10, 100)
    """``gc.set_threshold`` values, applied at startup; ``None`` keeps CPython's
    ``(700, 10, 10)``. A threshold2 of 100 makes gen-2 collections ~10x rarer."""

  class StacksConfig(ConfigModel):
    """Stacks: planning, applying and reconciling named groups of tasks (``[daemon.stacks]``)."""

    ready_timeout: float = pydantic.Field(default=60.0, gt=0)
    """Seconds each start layer of an apply may take to reach ``running``."""
    reconcile_interval: float = pydantic.Field(default=5.0, gt=0)
    """Seconds between reconcile passes; status changes also trigger one."""
    reapply_on_start: bool = False
    """Re-apply every ``applied`` or ``drifted`` stack when the manager starts, as
    actor ``engine``, through the same planner; one whose plan has errors is
    ``failed``. Off: stacks keep their desired state but their tasks don't start,
    and show as ``drifted``."""

  class MetricsConfig(ConfigModel):
    """Metrics storage (``[daemon.metrics]``): ``<db stem>.metrics.db`` next to the db."""

    class TierConfig(ConfigModel):
      """One downsampling tier: windows of ``step`` seconds kept for ``keep`` seconds."""

      step: int = pydantic.Field(gt=0)
      """Seconds per window; a larger multiple of the previous tier's step."""
      keep: int = pydantic.Field(gt=0)
      """Seconds the tier's windows are kept."""

    enabled: bool = True
    """Off: emit handles are no-ops and nothing is stored or served."""
    tiers: list[TierConfig] = pydantic.Field(
      default=[
        TierConfig(step=10, keep=3600),
        TierConfig(step=60, keep=86_400),
        TierConfig(step=3600, keep=30 * 86_400),
      ],
      min_length=1,
    )
    """Finest first; each step a multiple of the previous one: 10 s x 1 h, 1 m x 24 h, 1 h x 30 d."""
    max_series: int = pydantic.Field(default=5000, gt=0)
    """Series stored at most, and open per process; new ones past it go to ``metrics.dropped``.

    At the cap, the store first deletes every series without a row for 24 h.

    At the default tiers a series keeps 2,520 points: 5,000 series is about
    1 GB on disk and 140 MB of manager memory."""

    @pydantic.model_validator(mode='after')
    def nested_steps(self):
      steps = [t.step for t in self.tiers]
      for fine, coarse in zip(steps, steps[1:]):
        if coarse <= fine or coarse % fine:
          raise ValueError(
            'each metrics tier step must be a larger multiple of the previous one'
          )
      return self

  host: str = 'localhost'
  """Host interface for the manager HTTP API."""
  port: int = 3121
  """TCP port for the manager HTTP API."""
  socket: str = '/tmp/engine-gateway.sock'
  """Unix socket path for the standalone gateway process."""
  workers: int = pydantic.Field(default=0, ge=0)
  """Worker processes that run the tasks, each with its own event loop and CPU
  (docs: concepts/workers.md#workers); the manager then coordinates them. ``0`` runs every task in the
  manager process."""
  loop: EventLoop = 'asyncio'
  """Event loop of every engine process (launcher, gateway, manager, workers):
  the stdlib's ``asyncio``, or ``uvloop``, which needs the ``uvloop`` extra
  (``tribulnation-engine[uvloop]``)."""
  db: str = 'engine.db'
  """SQLite database path used by the manager store."""
  logs: LogsConfig = LogsConfig()
  """Task log storage, retention, and API defaults (``[daemon.logs]``)."""
  diagnostics: DiagnosticsConfig = DiagnosticsConfig()
  """Periodic loop-lag, CPU and GC summaries (``[daemon.diagnostics]``)."""
  gc: GcConfig = GcConfig()
  """Garbage-collector tuning (``[daemon.gc]``)."""
  stacks: StacksConfig = StacksConfig()
  """Stack applies and reconciling (``[daemon.stacks]``)."""
  metrics: MetricsConfig = MetricsConfig()
  """Metrics storage and retention (``[daemon.metrics]``)."""


LogLevel = Literal['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']

LOG_LEVELS_ENV = 'ENGINE_LOG_LEVELS'
"""Environment variable overriding ``[logging] levels``: ``"name=LEVEL,name=LEVEL"``."""


class LoggingConfig(ConfigModel):
  """Per-logger levels (``[logging]``), applied by every engine process at startup."""

  levels: dict[str, LogLevel] = {}
  """Levels by logger name, e.g. ``{"tribulnation.sdk" = "INFO"}``. Loggers not
  listed keep their levels."""

  def resolved(self, env: Mapping[str, str] = os.environ) -> dict[str, LogLevel]:
    """``levels``, overridden per logger by ``ENGINE_LOG_LEVELS``.

    Raises:
      ValueError: if an ``ENGINE_LOG_LEVELS`` entry is not ``name=LEVEL`` with a
        known level.
    """
    levels = dict(self.levels)
    for entry in env.get(LOG_LEVELS_ENV, '').split(','):
      if not entry.strip():
        continue
      name, sep, level = entry.partition('=')
      name, level = name.strip(), level.strip().upper()
      if not sep or not name or level not in _LEVELS:
        raise ValueError(
          f'{LOG_LEVELS_ENV}: expected name=LEVEL with LEVEL one of '
          f'{", ".join(_LEVELS)}, got {entry!r}'
        )
      levels[name] = _LEVELS[level]
    return levels


_LEVELS: dict[str, LogLevel] = {level: level for level in get_args(LogLevel)}


def workers_socket(gateway: str, /) -> str:
  """The coordinator's Unix socket, next to the gateway's: ``/tmp/engine-gateway-workers.sock``.

  Each worker listens on it plus ``.w<index>``.
  """
  path = Path(gateway)
  return str(path.with_name(f'{path.stem}-workers{path.suffix}'))


class BrowserAuthConfig(ConfigModel):
  """The SDK gateway's optional wallet-login listener, independent of the dashboard.

  Only the field types are checked here; the SDK's `BrowserConfig` holds the rules
  (port range, loopback or HTTPS `public_url`) and runs when the config loads."""

  host: str = '127.0.0.1'
  """Listener bind host; non-loopback binds require an HTTPS public_url."""
  port: int = 3122
  """Browser login port, forwarded over SSH for a VM."""
  public_url: str | None = None
  """Explicit HTTPS browser origin when a reverse proxy fronts the listener."""

  def resolved(self) -> 'BrowserConfig':
    """The SDK's listener config, validated by the SDK's rules.

    Raises:
      ValueError: the SDK rejects the settings.
    """
    from tribulnation.sdk.gateway.config import BrowserConfig

    return BrowserConfig(host=self.host, port=self.port, public_url=self.public_url)


class AuthConfig(ConfigModel):
  """Gateway authentication configuration; listeners start only for opted-in accounts."""

  browser: BrowserAuthConfig = BrowserAuthConfig()
  """Shared [auth.browser] settings passed to the SDK gateway."""


def default_session_file(account_id: str, /) -> Path:
  """Where a browser-login account keeps its session when `session_file` is not set:
  the user's state directory (`$XDG_STATE_HOME`, else `~/.local/state`), outside any
  repository that holds `engine.toml`.

  Raises:
    ValueError: the account id is not usable as a file name.
  """
  if (
    not account_id
    or account_id.startswith('.')
    or not all(c.isascii() and (c.isalnum() or c in '-_.') for c in account_id)
  ):
    raise ValueError(
      f'Account {account_id!r}: set session_file, the id is not a safe file name'
    )
  state = os.environ.get('XDG_STATE_HOME', '')
  root = Path(state) if os.path.isabs(state) else Path.home() / '.local' / 'state'
  return root / 'tribulnation' / 'engine' / f'{account_id}-session.json'


class EngineConfig(ConfigModel):
  """Full engine configuration.

  Loaded from a TOML file (default: ``engine.toml`` in the current directory).
  CLI flags passed to ``engine start`` override the values here.

  Example ``engine.toml``::

      [engine]
      processes = [
        "processes.maker:Maker",
        "processes.hedger:Hedger",
      ]

      [daemon]
      host = "localhost"
      port = 3121

      [logging]
      levels = { "tribulnation.sdk" = "INFO" }

      [accounts.dydx-main]
      venue = "dydx"
      mnemonic = "$DYDX_MNEMONIC"

      [accounts.hyperliquid-main]
      venue = "hyperliquid"
      address = "$HYPERLIQUID_ADDRESS"
      private_key = "$HYPERLIQUID_PRIVATE_KEY"
  """

  engine: EngineSection = EngineSection()
  """Top-level engine process-loading configuration."""
  daemon: DaemonConfig = DaemonConfig()
  """Manager, gateway, database, and log configuration."""
  auth: AuthConfig = AuthConfig()
  """Gateway wallet-login listener configuration."""
  accounts: dict[str, 'Account'] = {}
  """Named accounts keyed by ID (e.g. ``'dydx-main'``), parsed from ``[accounts.*]``."""
  tasks: list[TaskConfig] = []
  """Tasks to start automatically on startup (from ``[[tasks]]``)."""
  logging: LoggingConfig = LoggingConfig()
  """Per-logger levels (``[logging]``)."""

  @property
  def processes(self) -> list[str]:
    return self.engine.processes

  @property
  def browser_login(self) -> bool:
    """Whether an account signs in through the gateway's wallet-login listener."""
    return any(
      getattr(acc, 'login', None) == 'browser' for acc in self.accounts.values()
    )

  @classmethod
  def load(cls, path: Path | str = 'engine.toml') -> 'EngineConfig':
    """Load from a TOML file. Returns defaults silently if the file is absent."""
    p = Path(path)
    if not p.exists():
      raise ValueError(f'Config file not found at "{p}"')
    with open(p, 'rb') as f:
      data = tomllib.load(f)

    accounts = data.get('accounts', {})
    browser_requested = any(acc.get('login') == 'browser' for acc in accounts.values())
    if browser_requested:
      try:
        from tribulnation.sdk.impl.accounts import configured_accounts
      except ImportError:
        raise ValueError(
          'Browser login requires an SDK build with EVEDEX browser-session support'
        ) from None
      for id, acc in accounts.items():
        if acc.get('login') == 'browser' and 'session_file' not in acc:
          acc['session_file'] = str(default_session_file(id))
      cfg = cls.model_validate(data)
      cfg.accounts = configured_accounts(cfg.accounts, p.parent)
      cfg.auth.browser.resolved()
    else:
      cfg = cls.model_validate(data)
      for acc in cfg.accounts.values():
        acc.verify_env_vars()
    return cfg
