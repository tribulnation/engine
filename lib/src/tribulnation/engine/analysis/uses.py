"""The source scan of process modules: undeclared uses (C013) and bypassed checked handles (C014) (docs: reference/cli.md#checking-a-configuration)."""

from typing_extensions import Any, Iterable, Iterator, Literal
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from types import ModuleType
import ast
import inspect
import sys

from tribulnation.engine.process import RPC, BaseRequirement, Process, RequirementAll

from .source import local_bases, own_requirements
from .wire import Diagnostic

USES = ('call', 'get', 'watch', 'subscribe')
"""Handle methods whose first argument is a member of the target."""
HANDLE = frozenset({'id', 'status', 'available', 'optional', *USES})
"""What a checked handle offers; any other attribute of one bypasses it (C014)."""
MAPPING = frozenset({'items', 'keys', 'values', 'get'})
"""What a `require_all`'s mapping of checked handles offers."""


@dataclass
class ModuleScan:
  """The scan of one module: its process classes' requirements, and what its source uses."""

  module: ModuleType
  requirements: list[BaseRequirement[Any, Any]]
  """The requirements the uses are checked against."""
  root: Path
  file: Path
  body: type | None = None
  """The class whose body is scanned, for one class's code: a use on
  `self.<requirement>` then counts only that requirement, and a use on any
  other handle (an alias, a parameter) every requirement on its target. None
  for the rest of a module (helpers)."""
  unscanned: frozenset[str] = frozenset()
  """Requirements the class runs with that `requirements` leaves out (the
  engine's or an installed package's): a use on `self.<one of them>` isn't checked."""
  found: list[Diagnostic] = field(default_factory=list)

  def place(self, line: int) -> str:
    """`processes/maker.py:52`."""
    file = self.file
    shown = (
      file.relative_to(self.root).as_posix()
      if file.is_relative_to(self.root)
      else str(file)
    )
    return f'{shown}:{line}'

  def report(
    self,
    node: ast.AST | int,
    code: str,
    message: str,
    *,
    severity: Literal['error', 'warning'] = 'error',
  ):
    """Record a finding at a node or a line of the module."""
    line = node if isinstance(node, int) else getattr(node, 'lineno', 0)
    col = None if isinstance(node, int) else getattr(node, 'col_offset', -1) + 1
    self.found.append(
      Diagnostic(
        self.place(line),
        severity,
        code,
        message,
        file=self.file,
        line=line,
        col=col,
      )
    )

  def resolve(self, node: ast.expr, /) -> object:
    """The object a name or dotted name refers to in the module's globals; None if it isn't one."""
    if isinstance(node, ast.Name):
      return vars(self.module).get(node.id)
    elif (
      isinstance(node, ast.Attribute)
      and (owner := self.resolve(node.value)) is not None
    ):
      return getattr(owner, node.attr, None)

  def run(
    self, nodes: Iterable[ast.AST], /, *, skip: Iterable[ast.AST] = ()
  ) -> list[Diagnostic]:
    """Every C013 and C014 under the nodes, leaving out the `skip` subtrees."""
    requirements = self.requirements
    checked = [r for r in requirements if r.checked]
    single = {r.name for r in checked if not isinstance(r, RequirementAll)}
    every = {r.name for r in checked if isinstance(r, RequirementAll)}
    for node in walk(nodes, skip):
      if isinstance(node, ast.Call):
        self.use(node, requirements)
        self.getattr_bypass(node, single | every)
      elif isinstance(node, ast.Attribute):
        self.bypass(node, single=single, every=every, checked=bool(checked))
    return self.found

  def use(self, node: ast.Call, requirements: list[BaseRequirement[Any, Any]], /):
    """C013 for `X.call(P.m)`, `X.get(P.m)`, ... when the requirements on `P` check that side and none declares `P.m`.

    In one class's code (`body` set), a use on `self.<requirement>` (or one
    entry of a `require_all`) counts only that requirement, as at run time,
    and a use on any other handle (an alias, a parameter) counts every
    requirement on `P` the class runs with. Elsewhere
    (helpers) every requirement on `P` does.
    """
    func = node.func
    if not (isinstance(func, ast.Attribute) and func.attr in USES and node.args):
      return
    argument = node.args[0]
    if (
      isinstance(argument, ast.Call)
      and isinstance(argument.func, ast.Attribute)
      and argument.func.attr == 'with_timeout'
    ):
      argument = argument.func.value
    if not isinstance(argument, ast.Attribute):
      return
    target = self.resolve(argument.value)
    calling = func.attr == 'call'
    on = [r for r in requirements if r.target is target]
    if self.body is not None:
      handle = handle_name(func.value)
      if handle in self.unscanned:
        return
      on = [r for r in on if r.name == handle] or on
    declared = [r.calls if calling else r.reads for r in on]
    if not on or any(d is None for d in declared):
      return
    assert isinstance(target, type)
    member = getattr(target, argument.attr, None)
    if not any(declares(r, member, calling=calling) for r in on):
      kind = 'calls' if calling else 'reads'
      what = f'{target.__name__}.{argument.attr}'
      where = ', '.join(f'{r.owner.__name__}.{r.name}' for r in on)
      self.report(
        node,
        'C013',
        f'{what} is {"called" if calling else "read"} here, but no requirement on '
        f'{target.__name__} declares it; add {what} to {kind}=[...] of {where}',
      )

  def bypass(
    self, node: ast.Attribute, /, *, single: set[str], every: set[str], checked: bool
  ):
    """C014 for `self.binding`, a descriptor's `__get__`, or an attribute of a checked handle it doesn't offer."""
    value = node.value
    if checked and node.attr == 'binding' and is_self(value):
      self.report(
        node,
        'C014',
        "self.binding reaches the runtime handles past the checked ones; use the requirement's handle",
      )
    elif checked and node.attr == '__get__':
      self.report(
        node,
        'C014',
        '__get__ reaches a raw handle past the checked one; use self.<requirement>',
      )
    elif not dunder(node.attr) and (
      (is_requirement(value, single) and node.attr not in HANDLE)
      or (is_requirement(value, every) and node.attr not in MAPPING)
      or (is_entry(value, every) and node.attr not in HANDLE)
    ):
      self.report(
        node,
        'C014',
        f"'{node.attr}' is not part of a checked handle (only {', '.join(sorted(HANDLE))}); "
        'declare the use in calls=[...] or reads=[...] instead',
      )

  def getattr_bypass(self, node: ast.Call, names: set[str], /):
    """C014 for `getattr(self.<requirement>, '_private')`."""
    args = node.args
    if (
      isinstance(node.func, ast.Name)
      and node.func.id == 'getattr'
      and len(args) >= 2
      and (is_requirement(args[0], names) or is_entry(args[0], names))
      and isinstance(args[1], ast.Constant)
      and isinstance(args[1].value, str)
      and private(args[1].value)
    ):
      self.report(
        node,
        'C014',
        'getattr of a private attribute of a checked handle bypasses its declared uses',
      )


def declares(
  requirement: BaseRequirement[Any, Any], member: object, /, *, calling: bool
) -> bool:
  """Whether a requirement declares `member` as a call (by RPC method) or a read (by identity)."""
  if calling:
    return isinstance(member, RPC) and any(
      member.method is c.method for c in requirement.calls or ()
    )
  else:
    return any(member is r for r in requirement.reads or ())


def handle_name(node: ast.expr, /) -> str | None:
  """`name` of `self.name` or `self.name[...]`; None for any other expression."""
  if isinstance(node, ast.Subscript):
    node = node.value
  if isinstance(node, ast.Attribute) and is_self(node.value):
    return node.attr
  return None


def is_self(node: ast.expr, /) -> bool:
  """Whether the node is the name `self`."""
  return isinstance(node, ast.Name) and node.id == 'self'


def private(name: str, /) -> bool:
  """A `_name`, but not a dunder."""
  return name.startswith('_') and not dunder(name)


def dunder(name: str, /) -> bool:
  """A `__name__`."""
  return name.startswith('__') and name.endswith('__')


def is_requirement(node: ast.expr, names: set[str], /) -> bool:
  """`self.<requirement>` of one of the named requirements."""
  return isinstance(node, ast.Attribute) and is_self(node.value) and node.attr in names


def is_entry(node: ast.expr, names: set[str], /) -> bool:
  """`self.<requirement>[...]`: one handle of a named `require_all`."""
  return isinstance(node, ast.Subscript) and is_requirement(node.value, names)


def scan(classes: Iterable[type[Process[Any]]], root: Path, /) -> list[Diagnostic]:
  """C013 and C014 of the code each class may run, and of the rest of the modules that define them.

  1. Per class: its body and the bodies of the base classes the user owns
     (`local_bases`), against the requirements it runs with, overrides
     included. A base method the class overrides is checked too: whether it
     still runs (`super()`, `Base.m(self)`, a mixin) isn't decided here, so a
     use in a base method that no longer runs can give a C013.
  2. Per module of a class: everything outside those class bodies (helpers),
     against the requirements the module's classes declare.

  Not scanned: helpers outside the class bodies in a base class's module.
  """
  classes = list(classes)
  root = root.resolve()
  parsed = cache(lambda name: parse(sys.modules.get(name)))
  found: list[Diagnostic] = []
  runs: list[tuple[type[Process[Any]], type, ParsedModule, ast.ClassDef]] = []
  for cls in classes:
    for owner in [cls, *local_bases(cls)]:
      if (source := parsed(owner.__module__)) and (
        node := class_node(source[2], owner)
      ):
        runs.append((cls, owner, source, node))
  covered: dict[str, list[ast.ClassDef]] = {}
  for _, owner, _, node in runs:
    covered.setdefault(owner.__module__, []).append(node)
  for cls, owner, (module, file, _), node in runs:
    nested = [n for n in covered[owner.__module__] if n is not node]
    own = own_requirements(cls)
    unscanned = frozenset(r.name for r in cls.members.requirements.values()) - {
      r.name for r in own
    }
    scan = ModuleScan(module, own, root, file, body=owner, unscanned=unscanned)
    found += scan.run([node], skip=nested)
  by_module: dict[str, list[type[Process[Any]]]] = {}
  for cls in classes:
    by_module.setdefault(cls.__module__, []).append(cls)
  for name, defined in by_module.items():
    if (source := parsed(name)) is not None:
      module, file, tree = source
      declared = {
        id(r): r
        for c in defined
        for r in c.members.requirements.values()
        if r.owner in defined
      }
      helpers = ModuleScan(module, list(declared.values()), root, file)
      found += helpers.run([tree], skip=covered.get(name, []))
  unique = list({(d.file, d.line, d.col, d.code, d.message): d for d in found}.values())
  return sorted(unique, key=lambda d: (str(d.file), d.line or 0, d.col or 0, d.message))


def walk(nodes: Iterable[ast.AST], skip: Iterable[ast.AST], /) -> Iterator[ast.AST]:
  """`ast.walk` of the nodes, not descending into the `skip` subtrees."""
  skipped = {id(n) for n in skip}
  pending = [n for n in nodes if id(n) not in skipped]
  while pending:
    node = pending.pop()
    yield node
    pending += [c for c in ast.iter_child_nodes(node) if id(c) not in skipped]


ParsedModule = tuple[ModuleType, Path, ast.Module]
"""A module, its resolved file and its parsed source."""


def parse(module: ModuleType | None, /) -> ParsedModule | None:
  """A module, its resolved file and its parsed source; None when the source is unavailable."""
  if module is None:
    return None
  try:
    file = inspect.getsourcefile(module)
    tree = ast.parse(inspect.getsource(module))
  except (OSError, TypeError, SyntaxError):
    return None
  return (module, Path(file).resolve(), tree) if file else None


def class_node(tree: ast.Module, cls: type, /) -> ast.ClassDef | None:
  """The `class` statement of a class in its module's tree: by qualified name, top-level or nested."""
  path = cls.__qualname__.split('.')
  if '<locals>' in path:
    return None
  body: list[ast.stmt] = tree.body
  node: ast.ClassDef | None = None
  for part in path:
    node = next(
      (n for n in reversed(body) if isinstance(n, ast.ClassDef) and n.name == part),
      None,
    )
    if node is None:
      return None
    body = node.body
  return node
