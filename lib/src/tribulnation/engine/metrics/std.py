"""`std` metrics: engine-owned definitions of generic data only strategies see.

Each declares its one feeder process class and, for polled gauges, `every`.
Feeders bind through the task: `std.fill_lag.of(self).observe(lag, account=a, market=m)`.
std series carry the task and leave `venue` ''.
"""

from typing_extensions import TYPE_CHECKING, Any, Callable

from . import diagram
from .decl import (
  WIDE_LABEL_SETS,
  Bands,
  Counter,
  Explain,
  Gauge,
  Histogram,
  Metric,
  param,
)
from .emit import GaugeHandle, task_of
from .resolve import Resolved

if TYPE_CHECKING:
  from tribulnation.engine.process import Process

MARKET = ('account', 'market')

MARGIN_RATIO_CAP = 10.0
"""`collateral.margin_ratio` when equity is gone (the SDK's maintenance_ratio is +inf)."""


def margin_ratio(mm: float, equity: float, /) -> float:
  """mm / equity, clamped: 0 when mm = 0, else `MARGIN_RATIO_CAP` when equity <= 0."""
  if mm == 0:
    return 0.0
  if equity <= 0:
    return MARGIN_RATIO_CAP
  return min(mm / equity, MARGIN_RATIO_CAP)


fills = Counter(
  'count',
  name='fills',
  labels=MARKET,
  cap=WIDE_LABEL_SETS,
  feeder='OrderManager',
  explain=Explain(
    text="Fills of the account, from its OrderManager's fill events, deduped on "
    'trade id across sources and restarts, so fills no maker sees (manual trades, '
    'other bots) count too, once. A dYdX reversal counts -1.',
    formula='fills / s',
    example=0.2,
    diagram=diagram.rate(event='fill', window='1 min'),
  ),
)
fill_notional = Counter(
  'quote',
  name='fill.notional',
  labels=MARKET,
  cap=WIDE_LABEL_SETS,
  feeder='OrderManager',
  explain=Explain(
    text='Traded value of those fills, price × qty, in the quote currency of each '
    'market (the series says which). Never summed across quotes: no USDT + USD total.',
    formula='Σ price × |qty| / s',
    example=120,
    diagram=diagram.rate(event='filled quote', window='1 min'),
  ),
)
fill_lag = Histogram(
  's',
  name='fill.lag',
  labels=MARKET,
  cap=WIDE_LABEL_SETS,
  feeder='OrderManager',
  explain=Explain(
    text='How long after the venue stamped a fill the OrderManager received it. '
    'Skipped for fills without a venue time and for claimed or backfilled fills. '
    'A slow fill feed means late hedges.',
    formula='received - fill.time',
    example=0.03,
    diagram=diagram.latency(start='venue fill time', end='fill received'),
  ),
  bands=Bands(on='p90', warn=0.5, bad=2),
)
fill_lag_skewed = Counter(
  'count',
  name='fill.lag_skewed',
  labels=MARKET,
  cap=WIDE_LABEL_SETS,
  feeder='OrderManager',
  explain=Explain(
    text='Fills received before their venue time (a negative lag): our clock and '
    "the venue's disagree. They are left out of fill.lag.",
    formula='fills with received < fill.time / s',
    example=0,
    diagram=diagram.rate(event='skewed fill', window='1 h'),
  ),
)
fill_feed_down = Gauge(
  's',
  name='fill_feed.down_s',
  labels=MARKET,
  cap=WIDE_LABEL_SETS,
  feeder='OrderManager',
  every=5,
  explain=Explain(
    text="Seconds the OrderManager's fill feed has been down, 0 while it is up. "
    'Fills made meanwhile arrive late through backfill.',
    formula="now - fills_since while fills == 'down', else 0",
    example=0,
    diagram=diagram.latency(start='feed down', end='now'),
  ),
  bands=Bands(on='max', warn=10, bad=60),
)
collateral_age = Gauge(
  's',
  name='collateral.age',
  labels=MARKET,
  cap=WIDE_LABEL_SETS,
  feeder='AccountCollateral',
  every=1,
  explain=Explain(
    text='Seconds since the collateral bucket (market = collateral id) was last '
    'refreshed, from the 1 s supervision loop, so a hung read shows a rising age.',
    formula='now - bucket.refreshed',
    example=0.6,
    diagram=diagram.latency(start='last refresh', end='now'),
  ),
  bands=Bands(on='max', warn=10, bad=60),
)
BOOK_AGE_BANDS: dict[str, tuple[float, float]] = {
  'hyperliquid': (120, 600),
  'aster': (120, 600),
  'lighter': (120, 600),
}
"""`book.age` (warn, bad) per venue implementation: push-on-change books age on quiet markets while healthy."""
BOOK_AGE_DEFAULT = (10.0, 60.0)


def book_age_bands(venue: str | None, /) -> tuple[float, float]:
  """`book.age` (warn, bad) for a venue implementation (`hyperliquid`, testnets stripped)."""
  return BOOK_AGE_BANDS.get(venue or '', BOOK_AGE_DEFAULT)


book_age = Gauge(
  's',
  name='book.age',
  labels=('market',),
  cap=WIDE_LABEL_SETS,
  feeder='BookListener',
  every=5,
  explain=Explain(
    text="Age of the market's book snapshot, every 5 s. Push-on-change books "
    '(Hyperliquid and Aster bbo, Lighter) age on quiet markets while healthy, so '
    'their bands are looser (warn 2 min, bad 10 min; others 10 s and 60 s).',
    formula='now - book.time',
    example=0.4,
    diagram=diagram.latency(start='book time', end='now'),
  ),
  bands=Bands(
    on='max',
    warn=lambda _: BOOK_AGE_DEFAULT[0],
    bad=lambda _: BOOK_AGE_DEFAULT[1],
  ),
)
"""Per-venue bands: feed it through `book_age_of(self, venue)`."""


def book_age_of(process: 'Process[Any]', venue: str | None, /) -> GaugeHandle:
  """The `book.age` handle of a BookListener, banded for its venue implementation."""
  warn, bad = book_age_bands(venue)
  return book_age.handle(
    task_of(process), Resolved(meta={'every': 5.0, 'warn': warn, 'bad': bad})
  )


collateral_margin_ratio = Gauge(
  'ratio',
  name='collateral.margin_ratio',
  labels=MARKET,
  cap=WIDE_LABEL_SETS,
  feeder='LiquidationWatch',
  every=param('interval', 30),
  explain=Explain(
    text='Maintenance margin over equity per margin pool (market = acct:perp) or '
    'isolated market, from LiquidationWatch. At 100 % the venue liquidates; 0 without '
    "margin used, 1000 % once equity is gone. Bands are the watch's warn and critical ratios.",
    formula='min(mm / equity, 10); 0 when mm = 0',
    example=0.31,
    diagram=diagram.ratio(part='maintenance margin', whole='equity', window='now'),
  ),
  bands=Bands(
    on='last', warn=param('warn_ratio', 0.5), bad=param('critical_ratio', 0.75)
  ),
)


def _param(name: str, /) -> 'Callable[[str, Any], str | None]':
  def read(id: str, params: Any) -> str | None:
    value = (
      params.get(name) if isinstance(params, dict) else getattr(params, name, None)
    )
    return None if value is None else str(value)

  return read


FEEDER_KEYS: 'dict[str, Callable[[str, Any], str | None]]' = {
  'OrderManager': lambda id, _: id,
  'AccountCollateral': _param('account'),
  'LiquidationWatch': _param('exchange'),
  'BookListener': _param('market'),
}
"""What one feeder task covers, from its (task id, params): an account, a margin pool
`acct:perp` or a market id; the account is the part before the first ':'.
Feeds "not covered by" reasons and the double-feeder check."""


def covered_account(key: str, /) -> str:
  """The account of a feeder key: `sim_a:perp` -> `sim_a`."""
  return key.split(':', 1)[0]


STD: tuple[Metric, ...] = tuple(
  v for v in dict(globals()).values() if isinstance(v, Metric)
)
"""Every std metric."""
