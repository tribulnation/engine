"""The UI's stack fixture against the stack models: a renamed or added field fails here.

`ui/src/lib/fixtures/stacks.json` was captured from a local engine and drives the UI's
stack tests. If a model changes its wire shape, recapture the fixture and fix the UI.
"""

import dataclasses
import json
import types
from pathlib import Path
from typing_extensions import Any, Union, get_args, get_origin, get_type_hints

from tribulnation.engine.stacks.model import AuditEntry, Plan, StackState

FIXTURE = Path(__file__).parents[3] / 'ui' / 'src' / 'lib' / 'fixtures' / 'stacks.json'


def check(value: Any, hint: Any, path: str) -> list[str]:
  """Where `value` doesn't have the fields of `hint`, recursively, as `path: problem` lines."""
  origin = get_origin(hint)
  if value is None:
    return []
  if dataclasses.is_dataclass(hint):
    hints = get_type_hints(hint)
    fields = {f.name for f in dataclasses.fields(hint)}
    problems = [f'{path}: missing {k}' for k in sorted(fields - value.keys())]
    problems += [f'{path}: unknown {k}' for k in sorted(value.keys() - fields)]
    for k in fields & value.keys():
      problems += check(value[k], hints[k], f'{path}.{k}')
    return problems
  elif origin in (Union, types.UnionType):
    args = [a for a in get_args(hint) if a is not type(None)]
    return check(value, args[0], path) if len(args) == 1 else []
  elif origin is tuple and isinstance(value, list):
    return [
      p
      for i, v in enumerate(value)
      for p in check(v, get_args(hint)[0], f'{path}[{i}]')
    ]
  elif origin is dict and isinstance(value, dict):
    return [
      p for k, v in value.items() for p in check(v, get_args(hint)[1], f'{path}.{k}')
    ]
  else:
    return []


def test_fixture_matches_models():
  """Every captured stack, plan and audit entry has exactly its model's fields."""
  fixture = json.loads(FIXTURE.read_text())
  problems = [
    p
    for i, s in enumerate(fixture['stacks'])
    for p in check(s, StackState, f'stacks[{i}]')
  ]
  for name in ('blocked', 'resume', 'remove', 'pause'):
    problems += check(fixture[name], Plan, name)
  problems += check(fixture['changed']['detail']['plan'], Plan, 'changed.plan')
  problems += [
    p
    for name in ('audit', 'paused_audit')
    for i, a in enumerate(fixture[name])
    for p in check(a, AuditEntry, f'{name}[{i}]')
  ]
  assert problems == []


def test_check_finds_a_renamed_field():
  """The check itself: a renamed field shows as missing and unknown."""
  fixture = json.loads(FIXTURE.read_text())
  plan = dict(fixture['blocked'])
  plan['stepz'] = plan.pop('steps')
  assert check(plan, Plan, 'p') == ['p: missing steps', 'p: unknown stepz']
