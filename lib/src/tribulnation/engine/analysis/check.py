"""`tn engine check` of a configuration: import its processes and stack classes (C000), scan their sources (C013, C014), find unchecked requirement sides (W011), check plug-in metrics (C016, W012), check its tasks (docs: reference/cli.md#checking-a-configuration) double std feeders (W013) and unknown keys (W014)."""

from typing_extensions import Any
from dataclasses import dataclass
from pathlib import Path
import sys
import tomllib
import traceback

from tribulnation.engine.config import EngineSection, TaskConfig
from tribulnation.engine.manager.loader import load_kinds, load_process
from tribulnation.engine.process import Process
from tribulnation.engine.stacks.kinds import Kinds

from .schema import unknown_keys
from .config import ConfigCheck
from .graph import closure, colocation_groups
from .metrics import double_feeders, metric_findings
from .source import function_line, own_requirements, relative_file
from .uses import scan
from .wire import Diagnostic


@dataclass
class Report:
  """What `tn engine check` found in one configuration."""

  diagnostics: list[Diagnostic]
  processes: list[type[Process[Any]]]
  """The imported processes and every process they require."""
  tasks: int
  groups: list[list[str]]
  """Colocation groups, process names."""

  @property
  def ok(self) -> bool:
    """No errors (warnings allowed)."""
    return not any(d.severity == 'error' for d in self.diagnostics)


def unchecked(classes: list[type[Process[Any]]], root: Path, /) -> list[Diagnostic]:
  """`W011`: each side, `calls` or `reads`, a requirement leaves unchecked (None).

  Covers the requirements each class runs with, inherited ones included (an
  overridden one is not), once each, placed where its owner declares it; an
  inherited one only when the owner's source is the user's (`local_bases`).
  """
  found: list[Diagnostic] = []
  seen: set[int] = set()
  for cls in classes:
    for r in own_requirements(cls):
      if id(r) in seen:
        continue
      seen.add(id(r))
      owner = r.owner
      sides = [
        side
        for side, declared in (('calls', r.calls), ('reads', r.reads))
        if declared is None
      ]
      if sides:
        line = function_line(r.key)
        file = Path(r.key.__code__.co_filename).resolve()
        shown = relative_file(file, root) or str(file)
        found += [
          Diagnostic(
            f'{shown}:{line}',
            'warning',
            'W011',
            f'{owner.__name__}.{r.name} gives no {side}=[...], so its {side} are not '
            f'checked; declare what {owner.__name__} {side} of {r.target.__name__}, '
            f'or {side}=[] for none',
            file=file,
            line=line,
          )
          for side in sides
        ]
  return found


def import_error(target: str, error: BaseException, root: Path, /) -> Diagnostic:
  """`C000`: the processes don't import; placed at the last frame under the root (or a SyntaxError's line)."""
  file: Path | None = None
  line: int | None = None
  if isinstance(error, SyntaxError) and error.filename:
    file, line = Path(error.filename).resolve(), error.lineno
  for frame in reversed(traceback.extract_tb(error.__traceback__)):
    path = Path(frame.filename).resolve()
    if file is None and path.is_relative_to(root):
      file, line = path, frame.lineno
  shown = f'{relative_file(file, root) or file}:{line}' if file is not None else target
  return Diagnostic(
    shown,
    'error',
    'C000',
    f'{target}: {type(error).__name__}: {error}',
    file=file,
    line=line,
  )


def on_path(root: Path, /):
  """Put the config's directory on `sys.path`, so its targets import."""
  if str(root) not in sys.path:
    sys.path.insert(0, str(root))


class TargetError(Exception):
  """An `[engine] stacks` target that doesn't import or register; `error` says why."""

  def __init__(self, target: str, error: Exception):
    super().__init__(f'{target!r}: {error}')
    self.target = target
    self.error = error


def config_kinds(path: Path, /) -> Kinds:
  """A configuration's stack kinds, from its `[engine] stacks` (`tn engine stack check`), with its directory on `sys.path`.

  Raises:
    OSError: The config can't be read.
    tomllib.TOMLDecodeError: It isn't TOML.
    pydantic.ValidationError: Its `[engine]` doesn't validate.
    TargetError: A target doesn't import or register.
  """
  path = path.resolve()
  with open(path, 'rb') as f:
    data = tomllib.load(f)
  engine = EngineSection.model_validate(data.get('engine', {}))
  on_path(path.parent)
  kinds: Kinds = {}
  for target in engine.stacks:
    try:
      load_kinds(target, kinds)
    except Exception as e:
      raise TargetError(target, e) from e
  return kinds


@dataclass
class Configured:
  """A configuration's tasks and its processes with every process they require, or the import error that stopped it (C000), of a process or a stack class."""

  path: Path
  """The config, absolute."""
  tasks: list[TaskConfig]
  processes: list[type[Process[Any]]]
  error: Diagnostic | None = None


def configured(path: Path, /) -> Configured:
  """Read a configuration and import its processes and stack classes, with its directory on `sys.path`.

  Raises:
    OSError: The config can't be read.
    tomllib.TOMLDecodeError: It isn't TOML.
    pydantic.ValidationError: Its `[engine]` or `[[tasks]]` don't validate.
  """
  path = path.resolve()
  root = path.parent
  with open(path, 'rb') as f:
    data = tomllib.load(f)
  engine = EngineSection.model_validate(data.get('engine', {}))
  tasks = [TaskConfig.model_validate(t) for t in data.get('tasks', [])]
  on_path(root)
  loaded: list[type[Process[Any]]] = []
  kinds: Kinds = {}
  target = ''
  try:
    for target in engine.processes:
      loaded += load_process(target)
    for target in engine.stacks:
      load_kinds(target, kinds)
  except Exception as e:
    return Configured(path, tasks, [], import_error(target, e, root))
  return Configured(path, tasks, closure(loaded))


def check_config(path: Path, /) -> Report:
  """Import a configuration's processes, scan their sources and check its tasks (`tn engine check`).

  Raises:
    OSError: The config can't be read.
    tomllib.TOMLDecodeError: It isn't TOML.
    pydantic.ValidationError: Its `[engine]` or `[[tasks]]` don't validate.
  """
  config = configured(path)
  path, root, tasks = config.path, config.path.parent, config.tasks
  keys = unknown_keys(path)
  if config.error is not None:
    return Report([*keys, config.error], [], len(tasks), [])
  every = config.processes
  found = (
    keys + scan(every, root) + unchecked(every, root) + metric_findings(every, root)
  )
  tasks_check = ConfigCheck(path, tasks, {c.name: c for c in every})
  found += tasks_check.run()
  found += double_feeders(tasks_check.active, path)
  return Report(found, every, len(tasks), colocation_groups(every))
