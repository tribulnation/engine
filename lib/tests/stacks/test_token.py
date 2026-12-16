"""Confirmation tokens: keyed per process, so a plan's content alone can't make one."""

import hashlib
import json

import pytest

from tribulnation.engine.stacks import planning
from tribulnation.engine.stacks.planning import same_token, token_of

CONTENT = {'stack': 'btc', 'steps': [['start', 'maker/btc', 0]]}


def test_a_token_is_stable_within_a_process():
  assert token_of(CONTENT) == token_of(json.loads(json.dumps(CONTENT)))
  assert token_of(CONTENT) != token_of({**CONTENT, 'stack': 'eth'})


def test_the_content_hash_is_not_the_token():
  """The token used to be this hash, which anyone who saw a plan could compute."""
  text = json.dumps(CONTENT, sort_keys=True, default=str, separators=(',', ':'))
  assert token_of(CONTENT) != hashlib.sha256(text.encode()).hexdigest()[:32]


def test_another_key_makes_another_token(monkeypatch: pytest.MonkeyPatch):
  """A restart makes a new key: an old token no longer matches."""
  before = token_of(CONTENT)
  monkeypatch.setattr(planning, 'TOKEN_KEY', b'\x00' * 32)
  assert token_of(CONTENT) != before


def test_same_token():
  token = token_of(CONTENT)
  assert same_token(token, token)
  assert not same_token(token, token[:-1] + ('0' if token[-1] != '0' else '1'))
