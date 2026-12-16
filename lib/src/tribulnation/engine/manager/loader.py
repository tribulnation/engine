"""Load Process and Stack classes from module targets."""

import importlib
import importlib.util
import os
import sys
from pathlib import Path
from types import ModuleType

from typing_extensions import Any, TypeVar

from tribulnation.engine.process import Process
from tribulnation.engine.stacks.kinds import Kinds, Stack, register

T = TypeVar('T')


def load_process(target: str) -> list[type[Process[Any]]]:
  """Import the Process classes named by `<module>:<Class>[,...]` or `path.py:<Class>`.

  Raises:
    ValueError: if the target is malformed.
    TypeError: if a name isn't a Process subclass.
  """
  return _load_classes(target, Process)


def load_stack(target: str) -> list[type[Stack[Any]]]:
  """Import the Stack classes (stack kinds) named by `<module>:<Class>[,...]` or `path.py:<Class>`.

  Raises:
    ValueError: if the target is malformed.
    TypeError: if a name isn't a Stack subclass.
  """
  return _load_classes(target, Stack)


def load_kinds(target: str, kinds: Kinds, /):
  """Import the stack classes of a target and register them into `kinds`.

  Raises:
    ValueError: if the target is malformed, or a kind is taken by another class.
    TypeError: if a name isn't a Stack subclass, or names no kind.
  """
  for cls in load_stack(target):
    register(kinds, cls)


def _load_classes(target: str, base: type[T]) -> list[type[T]]:
  """Import the subclasses of `base` named by a target."""
  if ':' not in target:
    raise ValueError(
      f'Invalid target {target!r}. Expected "<module>:<ClassName>[,...]".'
    )

  module_ref, names_str = target.rsplit(':', 1)
  names = [name.strip() for name in names_str.split(',') if name.strip()]
  if not names:
    raise ValueError(f'No class name given in target {target!r}.')

  module = _load_module(module_ref)
  classes: list[type[T]] = []
  for name in names:
    obj = getattr(module, name, None)
    if not (isinstance(obj, type) and issubclass(obj, base)):
      raise TypeError(f'{name!r} in {module_ref!r} must be a {base.__name__} subclass.')
    classes.append(obj)
  return classes


def _load_module(module_ref: str) -> ModuleType:
  """Import a module by dotted name or file path."""
  looks_like_path = (
    module_ref.endswith('.py') or os.sep in module_ref or '/' in module_ref
  )
  if looks_like_path:
    return _load_module_from_path(module_ref)
  return _load_module_from_import(module_ref)


def _load_module_from_path(module_path: str) -> ModuleType:
  """Execute a module file, with its directory on `sys.path`."""
  path = Path(module_path).resolve()
  if not path.exists():
    raise FileNotFoundError(f'Module file not found: {path}')

  spec = importlib.util.spec_from_file_location(path.stem, path)
  if spec is None or spec.loader is None:
    raise ImportError(f'Could not load module from {path}.')

  module = importlib.util.module_from_spec(spec)
  parent = str(path.parent)
  if parent not in sys.path:
    sys.path.insert(0, parent)
  sys.modules[spec.name] = module
  spec.loader.exec_module(module)
  return module


def _load_module_from_import(dotted: str) -> ModuleType:
  """Import a dotted module, with the working directory on `sys.path`."""
  cwd = os.getcwd()
  if cwd not in sys.path:
    sys.path.insert(0, cwd)
  return importlib.import_module(dotted)
