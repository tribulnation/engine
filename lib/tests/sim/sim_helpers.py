"""Configs and small helpers shared by the sim tests."""

from typing_extensions import Any
import random

from tribulnation.engine.sim import SimConfig
from tribulnation.engine.sim.matching import Exchange


def config(
  *,
  accounts: dict[str, dict[str, Any]] | None = None,
  market: dict[str, Any] | None = None,
  tick: float = 0.02,
  volatility: str = '0',
  faults: list[dict[str, Any]] | None = None,
) -> SimConfig:
  """Accounts `a` and `b` (or `accounts`), each with a BTC market; a still mid of 60000 by default."""
  base = {'asset': 'BTC', 'basis_noise': '0', 'levels': 5, **(market or {})}
  chosen = accounts if accounts is not None else {'a': {}, 'b': {}}
  return SimConfig.model_validate({
    'seed': 3,
    'tick': tick,
    'assets': {'BTC': {'price': '60000', 'volatility': volatility}},
    'accounts': {
      name: {'markets': {'BTC': base}, **settings} for name, settings in chosen.items()
    },
    'faults': faults or [],
  })


def exchange(**market: Any) -> Exchange:
  """A matching engine over account `a`'s market `a:perp:BTC`, still at 60000."""
  return Exchange(config(accounts={'a': {}}, market=market), rng=random.Random(1))
