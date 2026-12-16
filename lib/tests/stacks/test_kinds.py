"""Stack classes: declaring a kind, building it from params, and expanding a class stack."""

from typing_extensions import Any, TypeVar

import pydantic
import pytest

from tribulnation.engine import DesiredTask, Finding, Stack
from tribulnation.engine.stacks.checks import Findings
from tribulnation.engine.stacks.kinds import expand
from tribulnation.engine.stacks.model import StackSpec
from tribulnation.engine.stacks.planning import Draft, plan_token


class LegParams(pydantic.BaseModel):
  venue: str
  size: int = 1


class PairParams(pydantic.BaseModel):
  market: str
  legs: list[LegParams] = []
  fail: bool = False


class Pair(Stack[PairParams], kind='pair'):
  """A hedger, and a maker per leg."""

  def check(self) -> list[Finding]:
    found: list[Finding] = []
    if self.stack_name != self.params.market:
      found.append(Finding.error('name', 'name the stack after its market'))
    if any(leg.size > 5 for leg in self.params.legs):
      found.append(Finding.warning('big-leg', 'a leg is over 5', limit=5))
    return found

  def tasks(self) -> list[DesiredTask]:
    if self.params.fail:
      raise RuntimeError('boom')
    market = self.params.market
    return [DesiredTask(process='hedger', id=market)] + [
      DesiredTask(process='maker', id=f'{market}-{leg.venue}')
      for leg in self.params.legs
    ]


class Sloppy(Stack[PairParams], kind='sloppy'):
  def tasks(self) -> list[DesiredTask]:
    return [{'process': 'hedger', 'id': 'btc'}]  # pyright: ignore[reportReturnType]


def run(name: str = 'btc', kind: str = 'pair', **params: Any):
  """`expand` of a class stack: its tasks and findings."""
  findings = Findings()
  spec = StackSpec(name=name, kind=kind, params={'market': 'btc', **params})
  return expand(spec, findings, kinds={'pair': Pair, 'sloppy': Sloppy}), findings


def test_a_kind_has_its_params_model_and_a_schema_closed_as_build_validates():
  assert (Pair.kind, Pair.kind_params_model()) == ('pair', PairParams)
  schema = Pair.kind_schema()
  assert schema['additionalProperties'] is False
  assert schema['$defs']['LegParams']['additionalProperties'] is False
  stack = Pair.build('btc', {'market': 'btc', 'legs': [{'venue': 'hl'}]})
  assert stack.params.legs[0].size == 1
  with pytest.raises(pydantic.ValidationError, match='extra_forbidden'):
    Pair.build('btc', {'market': 'btc', 'legs': [{'venue': 'hl', 'sise': 2}]})


def test_a_concrete_kind_needs_a_valid_kind_and_a_params_model():
  with pytest.raises(TypeError, match='must name its kind'):

    class Unnamed(Stack[PairParams]): ...

  with pytest.raises(ValueError, match='invalid kind'):

    class Shouting(Stack[PairParams], kind='Hedge_Group'): ...

  with pytest.raises(TypeError, match='must parameterize its base'):

    class Bare(Stack, kind='bare'): ...  # pyright: ignore[reportMissingTypeArgument]


def test_a_generic_base_needs_no_kind_and_subclasses_inherit_its_model():
  P = TypeVar('P', bound=pydantic.BaseModel)

  class Base(Stack[P]): ...

  class Concrete(Base[PairParams], kind='concrete'): ...

  class Child(Concrete, kind='child'): ...

  assert Child.kind_params_model() is PairParams


def test_engine_warnings_have_the_warning_level():
  findings = Findings()
  findings.warn('x', 'm')
  assert findings.warnings[0].level == 'warning'


def test_expand_gives_the_tasks_and_the_checks_warnings_named_after_the_kind():
  tasks, findings = run(legs=[{'venue': 'hl', 'size': 9}])
  assert [t.key for t in tasks or ()] == ['hedger/btc', 'maker/btc-hl']
  assert findings.errors == []
  assert [(f.id, f.data) for f in findings.warnings] == [('pair.big-leg', {'limit': 5})]


def test_a_check_error_blocks_without_calling_tasks():
  tasks, findings = run(name='eth', fail=True)
  assert tasks is None
  assert [f.id for f in findings.errors] == ['pair.name']


def test_invalid_params_give_each_errors_path():
  tasks, findings = run(legs=[{'venue': 'hl', 'size': 'x'}], extra=1)
  [error] = findings.errors
  assert (tasks, error.id) == (None, 'engine.invalid-stack-params')
  assert [(e['loc'], e['type']) for e in error.data['errors']] == [
    (['legs', 0, 'size'], 'int_parsing'),
    (['extra'], 'extra_forbidden'),
  ]


def test_an_unknown_kind_or_a_raising_class_is_an_error():
  assert [f.id for f in run(kind='nope')[1].errors] == ['engine.unknown-kind']
  [error] = run(fail=True)[1].errors
  assert (error.id, error.message) == (
    'engine.stack-failed',
    'pair: RuntimeError: boom',
  )


def test_tasks_that_are_not_desired_tasks_are_an_error():
  [error] = run(kind='sloppy')[1].errors
  assert error.message == 'sloppy: TypeError: tasks() returned dict, not a DesiredTask'


def test_the_token_hashes_kind_and_params():
  draft = Draft(steps=(), findings=Findings(), desired=())
  specs = [
    StackSpec(name='btc'),
    StackSpec(name='btc', kind='pair', params={'market': 'btc'}),
    StackSpec(name='btc', kind='pair', params={'market': 'eth'}),
  ]
  assert len({plan_token(draft, s, delete=False, pause=False) for s in specs}) == 3
