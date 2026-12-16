"""CLI command: `engine init`, scaffold a new engine project."""

from pathlib import Path
from typing_extensions import Annotated
import importlib
import importlib.util

import typer

# ── templates ───────────────────────────────────────────────────────────────

EXAMPLE_PROCESS = 'processes.depth_listener:DepthListener'
STRATEGIES = 'tribulnation.strategies'
"""The `tribulnation-strategies` package (`tribulnation-engine[strategies]`), listed by `init` when installed."""

_TOML = """\
[engine]
processes = ["processes.depth_listener:DepthListener"]

[daemon]
host = "localhost"
port = 3121

# Public (read-only) accounts for every supported venue. To trade, set
# `public = false`, uncomment the credentials and fill them in .env.

[accounts.hl]
venue         = "hyperliquid"
public        = true
# address     = "$HL_ADDRESS"
# private_key = "$HL_PRIVATE_KEY"

[accounts.dydx]
venue      = "dydx"
public     = true
# address  = "$DYDX_ADDRESS"
# mnemonic = "$DYDX_MNEMONIC"

[accounts.aster]
venue    = "aster"
public   = true
# user   = "$ASTER_USER"
# signer = "$ASTER_SIGNER_PRIVATE_KEY"

[accounts.lighter]
venue             = "lighter"
public            = true
# account_index   = "$LIGHTER_ACCOUNT_INDEX"
# api_key_index   = "$LIGHTER_API_KEY_INDEX"
# api_private_key = "$LIGHTER_API_PRIVATE_KEY"

[accounts.binance]
venue        = "binance"
public       = true
# api_key    = "$BINANCE_API_KEY"
# secret_key = "$BINANCE_SECRET_KEY"

[accounts.bybit]
venue        = "bybit"
public       = true
# api_key    = "$BYBIT_API_KEY"
# api_secret = "$BYBIT_API_SECRET"

[accounts.bitget]
venue        = "bitget"
public       = true
# access_key = "$BITGET_ACCESS_KEY"
# secret_key = "$BITGET_SECRET_KEY"
# passphrase = "$BITGET_PASSPHRASE"

[accounts.coinbase]
venue         = "coinbase"
public        = true
# key_name    = "$COINBASE_API_KEY_NAME"
# private_key = "$COINBASE_PRIVATE_KEY"

[accounts.kraken]
venue         = "kraken"
public        = true
# api_key     = "$KRAKEN_API_KEY"
# private_key = "$KRAKEN_PRIVATE_KEY"

[accounts.kucoin]
venue            = "kucoin"
public           = true
# api_key        = "$KUCOIN_API_KEY"
# api_secret     = "$KUCOIN_API_SECRET"
# api_passphrase = "$KUCOIN_API_PASSPHRASE"

[accounts.mexc]
venue        = "mexc"
public       = true
# api_key    = "$MEXC_API_KEY"
# api_secret = "$MEXC_API_SECRET"

[accounts.bit2me]
venue        = "bit2me"
public       = true
# api_key    = "$BIT2ME_API_KEY"
# api_secret = "$BIT2ME_SECRET_KEY"

[accounts.deribit]
venue           = "deribit"
public          = true
# client_id     = "$DERIBIT_CLIENT_ID"
# client_secret = "$DERIBIT_CLIENT_SECRET"

# [[tasks]]
# process = "depth-listener"
# id      = "btc"
# args    = { market = "hl::BTC" }
"""

_ENV = """\
# HL_ADDRESS=
# HL_PRIVATE_KEY=
# DYDX_ADDRESS=
# DYDX_MNEMONIC=
# ASTER_USER=
# ASTER_SIGNER_PRIVATE_KEY=
# LIGHTER_ACCOUNT_INDEX=
# LIGHTER_API_KEY_INDEX=
# LIGHTER_API_PRIVATE_KEY=
# BINANCE_API_KEY=
# BINANCE_SECRET_KEY=
# BYBIT_API_KEY=
# BYBIT_API_SECRET=
# BITGET_ACCESS_KEY=
# BITGET_SECRET_KEY=
# BITGET_PASSPHRASE=
# COINBASE_API_KEY_NAME=
# COINBASE_PRIVATE_KEY=
# KRAKEN_API_KEY=
# KRAKEN_PRIVATE_KEY=
# KUCOIN_API_KEY=
# KUCOIN_API_SECRET=
# KUCOIN_API_PASSPHRASE=
# MEXC_API_KEY=
# MEXC_API_SECRET=
# BIT2ME_API_KEY=
# BIT2ME_SECRET_KEY=
# DERIBIT_CLIENT_ID=
# DERIBIT_CLIENT_SECRET=
"""

_PROCESSES_INIT = ''

_EXAMPLE_STRAT = '''\
from tribulnation.engine import BaseParams, MarketId, Process, RestartPolicy, State


class DepthListenerParams(BaseParams):
  market: MarketId = 'hl::BTC'
  """Market to listen to; the dashboard offers a market picker for it."""


class DepthListener(Process[DepthListenerParams], name='depth-listener'):
  """Example strategy: stream the order book and log the top of book."""

  Params = DepthListenerParams
  restart = RestartPolicy(on='error', delay=5.0)
  connected = State[bool](False)

  async def run(self):
    market = await self.sdk.market(self.params.market)
    async with market.depth_stream(queue_size=1, overflow='latest') as books:
      self.connected.set(True)
      async for book in books:
        self.log.info(
          'bid=%s  ask=%s',
          book.bids[0].price if book.bids else '-',
          book.asks[0].price if book.asks else '-',
        )
'''

# ── command ─────────────────────────────────────────────────────────────────


def strategy_processes() -> tuple[str, ...]:
  """The process targets of `tribulnation-strategies` if it is installed, else none."""
  if importlib.util.find_spec(STRATEGIES) is None:
    return ()
  else:
    return tuple(importlib.import_module(STRATEGIES).PROCESSES)


def engine_toml(strategies: tuple[str, ...] = ()) -> str:
  """The scaffolded `engine.toml`; `strategies` are listed after the example's process, one per line."""
  if not strategies:
    return _TOML
  else:
    lines = ''.join(f'  "{target}",\n' for target in strategies)
    processes = (
      f'processes = [\n  "{EXAMPLE_PROCESS}",\n'
      '  # Built-in strategies (tribulnation-strategies); delete a line to drop one.\n'
      f'{lines}]\n'
    )
    return _TOML.replace(f'processes = ["{EXAMPLE_PROCESS}"]\n', processes, 1)


def init(
  directory: Annotated[
    Path,
    typer.Argument(help='Directory to initialise (default: current directory).'),
  ] = Path('.'),
  force: Annotated[
    bool,
    typer.Option('--force', '-f', help='Overwrite existing files.'),
  ] = False,
):
  """Scaffold engine.toml, .env, and an example strategy.

  With `tribulnation-strategies` installed, engine.toml also lists its strategies.
  """
  root = directory.resolve()
  root.mkdir(parents=True, exist_ok=True)

  files: list[tuple[Path, str]] = [
    (root / 'engine.toml', engine_toml(strategy_processes())),
    (root / '.env', _ENV),
    (root / 'processes' / '__init__.py', _PROCESSES_INIT),
    (root / 'processes' / 'depth_listener.py', _EXAMPLE_STRAT),
  ]

  any_skipped = False
  for path, content in files:
    path.parent.mkdir(parents=True, exist_ok=True)
    rel = path.relative_to(root)
    if path.exists() and not force:
      typer.echo(typer.style(f'  skip  ', fg=typer.colors.YELLOW) + str(rel))
      any_skipped = True
    else:
      path.write_text(content)
      typer.echo(typer.style(f'  create', fg=typer.colors.GREEN) + f'  {rel}')

  typer.echo('')

  if any_skipped:
    typer.echo('Some files already exist — run with --force to overwrite.')
    typer.echo('')

  typer.echo('Next steps:')
  typer.echo(f'  1. Fill in credentials in {_rel(root, root / ".env")}')
  typer.echo(
    f'  2. Edit {_rel(root, root / "processes" / "depth_listener.py")} or add your own strategy'
  )
  typer.echo('  3. tn engine start -v')
  typer.echo('  4. Open UI at http://localhost:3121')


def _rel(root: Path, path: Path) -> str:
  """Display `path` relative to the working directory when possible."""
  try:
    return str(path.relative_to(Path.cwd()))
  except ValueError:
    return str(path)
