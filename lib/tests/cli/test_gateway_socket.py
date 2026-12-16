import socket
from pathlib import Path

import pytest

from tribulnation.engine.cli.gateway import GatewaySocketInUse, ensure_socket_free


def test_missing_socket_is_free(tmp_path: Path) -> None:
  ensure_socket_free(str(tmp_path / 'gw.sock'))


def test_stale_socket_file_is_free(tmp_path: Path) -> None:
  path = str(tmp_path / 'gw.sock')
  with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
    server.bind(path)
  # Bound but closed: the file remains and nothing is listening.

  ensure_socket_free(path)


def test_listening_socket_is_refused(tmp_path: Path) -> None:
  path = str(tmp_path / 'gw.sock')
  with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
    server.bind(path)
    server.listen()

    with pytest.raises(GatewaySocketInUse, match='tn engine manager --socket'):
      ensure_socket_free(path)
