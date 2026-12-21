"""Engine passes EVEDEX browser login through to the SDK gateway."""

from pathlib import Path
import asyncio
import importlib

import pydantic
import pytest

from tribulnation.engine.config import EngineConfig
from tribulnation.sdk.gateway import server

# The module, not the `gateway` command the `cli` package re-exports under its name.
cli = importlib.import_module('tribulnation.engine.cli.gateway')


def test_gateway_forwards_browser_settings(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """The gateway gets the account and the [auth.browser] listener from engine.toml."""
  config = tmp_path / 'engine.toml'
  config.write_text("""[accounts.example]
venue = "evedex"
login = "browser"
session_file = ".state/session.json"
delegate_private_key = "fixture-reference"
owner_address = "0x0000000000000000000000000000000000000001"
api_key = "TEST_API_KEY"
[auth.browser]
port = 4132
""")
  cfg = EngineConfig.load(config)
  assert Path(cfg.accounts['example'].session_file) == tmp_path / '.state/session.json'
  seen = []

  async def gateway(path, sdk, *, browser):
    """Record configuration without creating a real listener or venue."""
    seen.append((sdk.accounts, browser.port))

  monkeypatch.setattr(server, 'run_gateway', gateway)
  monkeypatch.setattr(cli, 'run_configured', lambda create, _: asyncio.run(create()))
  cli.gateway(socket=str(tmp_path / 'gateway.sock'), config=config, verbose=0)
  assert seen[0][1] == 4132
  assert seen[0][0]['example'].login == 'browser'


def test_malformed_accounts_fail_validation(tmp_path: Path):
  """A non-table `accounts` is a validation error, as before browser login."""
  config = tmp_path / 'engine.toml'
  config.write_text('accounts = "x"\n')
  with pytest.raises(pydantic.ValidationError):
    EngineConfig.load(config)


ACCOUNT = """[accounts.example]
venue = "evedex"
login = "browser"
session_file = "session.json"
delegate_private_key = "fixture-reference"
owner_address = "0x0000000000000000000000000000000000000001"
api_key = "TEST_API_KEY"
"""


def test_browser_login_requires_session_file(tmp_path: Path):
  """A browser-login account without session_file stops the load: there is no default."""
  config = tmp_path / 'engine.toml'
  config.write_text(ACCOUNT.replace('session_file = "session.json"\n', ''))
  with pytest.raises(ValueError, match='session_file'):
    EngineConfig.load(config)


def test_documented_session_file_expands_home(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """The docs example's `~/.local/state/...` session_file resolves under $HOME."""
  monkeypatch.setenv('HOME', str(tmp_path))
  config = tmp_path / 'repo' / 'engine.toml'
  config.parent.mkdir()
  config.write_text(
    ACCOUNT.replace(
      'session_file = "session.json"\n',
      'session_file = "~/.local/state/tribulnation/engine/evedex-session.json"\n',
    )
  )
  cfg = EngineConfig.load(config)
  path = Path(cfg.accounts['example'].session_file)
  assert path == tmp_path / '.local/state/tribulnation/engine/evedex-session.json'


def test_browser_listener_rules_run_at_load(tmp_path: Path):
  """[auth.browser] is checked by the SDK's rules when the config loads, not later
  in the gateway: a public bind without an HTTPS public_url stops the load."""
  config = tmp_path / 'engine.toml'
  config.write_text(ACCOUNT + '[auth.browser]\nhost = "0.0.0.0"\n')
  with pytest.raises(ValueError, match='public_url'):
    EngineConfig.load(config)
  config.write_text(ACCOUNT + '[auth.browser]\nport = 70000\n')
  with pytest.raises(ValueError, match='port'):
    EngineConfig.load(config)
  config.write_text(
    ACCOUNT + '[auth.browser]\nhost = "0.0.0.0"\npublic_url = "https://login.example"\n'
  )
  cfg = EngineConfig.load(config)
  assert cfg.auth.browser.resolved().origin == 'https://login.example'
