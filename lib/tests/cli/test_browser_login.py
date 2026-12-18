"""Engine delegates wallet setup to the SDK's shared gateway implementation."""

from pathlib import Path
import importlib

from tribulnation.engine.config import EngineConfig


def test_engine_config_and_gateway_forward_browser_settings(
  tmp_path: Path, monkeypatch
):
  """Engine and standalone gateway resolve the same account and listener options."""
  cli = importlib.import_module('tribulnation.engine.cli.gateway')
  server = importlib.import_module('tribulnation.sdk.gateway.server')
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
    seen.append((path, sdk.accounts, browser.port))

  def configured(create, config):
    """Run the gateway coroutine on a single test loop."""
    import asyncio

    asyncio.run(create())

  monkeypatch.setattr(server, 'run_gateway', gateway)
  monkeypatch.setattr(cli, 'run_configured', configured)
  cli.gateway(socket=str(tmp_path / 'gateway.sock'), config=config, verbose=0)
  assert seen[0][2] == 4132
  assert seen[0][1]['example'].login == 'browser'
