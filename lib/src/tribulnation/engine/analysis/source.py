"""Places and text from a process class's source: lines, docstrings, key, `task_id()` and `every` expressions, declaration arguments (docs: reference/cli.md#the-graph-json)."""

from typing_extensions import TYPE_CHECKING, Any, Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from contextlib import suppress
import ast
import inspect
import sysconfig
import textwrap

if TYPE_CHECKING:
  from tribulnation.engine.process import BaseRequirement, Process

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Attribute:
  """A class-body assignment: its line, value and the docstring below it."""

  line: int
  value: ast.expr | None
  doc: str | None


@dataclass(frozen=True)
class ClassSource:
  """The parsed source of one class; empty when it's unavailable."""

  file: Path | None = None
  line: int = 0
  """File line of the `class` statement; 0 when unavailable."""
  node: ast.ClassDef | None = None
  offset: int = 0
  """Added to a node's line to get its file line."""
  attributes: dict[str, Attribute] = field(default_factory=dict)
  functions: dict[str, FunctionNode] = field(default_factory=dict)

  @property
  def doc(self) -> str | None:
    """The class docstring, cleaned."""
    return None if self.node is None else ast.get_docstring(self.node)

  def function_line(self, name: str, /) -> int:
    """File line of a method's `def`; 0 when unknown."""
    node = self.functions.get(name)
    return 0 if node is None else node.lineno + self.offset

  def attribute_line(self, name: str, /) -> int:
    """File line of a class attribute's assignment; 0 when unknown."""
    found = self.attributes.get(name)
    return 0 if found is None else found.line


@lru_cache(maxsize=512)
def class_source(cls: type, /) -> ClassSource:
  """The source of a class, parsed once per class object."""
  try:
    lines, start = inspect.getsourcelines(cls)
    file = Path(inspect.getsourcefile(cls) or '')
    tree = ast.parse(textwrap.dedent(''.join(lines)))
  except (OSError, TypeError, SyntaxError):
    return ClassSource()
  node = next((n for n in tree.body if isinstance(n, ast.ClassDef)), None)
  if node is None:
    return ClassSource()
  offset = start - 1
  attributes: dict[str, Attribute] = {}
  functions: dict[str, FunctionNode] = {}
  body = node.body
  for i, stmt in enumerate(body):
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
      functions[stmt.name] = stmt
    elif (target := assigned(stmt)) is not None:
      following = body[i + 1] if i + 1 < len(body) else None
      value = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign)) else None
      attributes[target] = Attribute(stmt.lineno + offset, value, string_of(following))
  return ClassSource(
    file.resolve() if file.name else None,
    node.lineno + offset,
    node,
    offset,
    attributes,
    functions,
  )


def assigned(stmt: ast.stmt, /) -> str | None:
  """The name a class-body `name = ...` or `name: T = ...` assigns."""
  if (
    isinstance(stmt, ast.Assign)
    and len(stmt.targets) == 1
    and isinstance(stmt.targets[0], ast.Name)
  ):
    return stmt.targets[0].id
  elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
    return stmt.target.id


def string_of(stmt: ast.stmt | None, /) -> str | None:
  """The cleaned text of a bare string statement (an attribute docstring)."""
  if (
    isinstance(stmt, ast.Expr)
    and isinstance(stmt.value, ast.Constant)
    and isinstance(stmt.value.value, str)
  ):
    return inspect.cleandoc(stmt.value.value)


def doc_of(function: Callable[..., Any] | None, /) -> str | None:
  """A function's own docstring, cleaned (never an inherited one)."""
  doc = getattr(function, '__doc__', None)
  return inspect.cleandoc(doc) if isinstance(doc, str) else None


@lru_cache(maxsize=1024)
def function_node(function: Callable[..., Any], /) -> FunctionNode | None:
  """The parsed `def` of a function, decorators included."""
  with suppress(OSError, TypeError, SyntaxError):
    tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    node = tree.body[0] if tree.body else None
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
      return node


def function_line(function: Callable[..., Any], /) -> int:
  """File line of a function's `def`; 0 when unknown."""
  node = function_node(function)
  code = getattr(function, '__code__', None)
  if node is None or code is None:
    return 0
  else:
    return code.co_firstlineno + node.lineno - first_line(node)


def first_line(node: FunctionNode, /) -> int:
  """The line a function's source starts at: its first decorator's, else its `def`."""
  return min([node.lineno, *(d.lineno for d in node.decorator_list)])


def returned_text(function: Callable[..., Any], /) -> str:
  """A key method's or `task_id()`'s returned expression (`self.params.market.market`), its whole body otherwise; its name when the source is unavailable."""
  node = function_node(function)
  if node is None:
    return getattr(function, '__name__', '?')
  elif (returned := single_return(node)) is not None:
    return ast.unparse(returned)
  else:
    body = node.body[1:] if string_of(node.body[0]) is not None else node.body
    return '\n'.join(ast.unparse(s) for s in body)


def keyword_node(function: Callable[..., Any], keyword: str, /) -> ast.expr | None:
  """A keyword argument of a function's decorator, parsed."""
  node = function_node(function)
  for decorator in [] if node is None else node.decorator_list:
    if isinstance(decorator, ast.Call):
      for kw in decorator.keywords:
        if kw.arg == keyword:
          return kw.value


def keyword_text(function: Callable[..., Any], keyword: str, /) -> str | None:
  """The source of a keyword argument of a function's decorator (a `when=` predicate)."""
  if (value := keyword_node(function, keyword)) is not None:
    return ast.unparse(value)


def expression_text(
  function: Callable[..., Any], decorated: Callable[..., Any], keyword: str, /
) -> str:
  """What a function given as `keyword=` to `decorated`'s decorator computes: `self.params.tick`.

  A lambda's body, read from the decorator; a function's single returned
  expression; otherwise (another callable, or the source unavailable) its name.
  """
  name: str = getattr(function, '__name__', type(function).__name__)
  if not inspect.isfunction(function):
    return name
  elif name == '<lambda>':
    value = keyword_node(decorated, keyword)
    return ast.unparse(value.body) if isinstance(value, ast.Lambda) else name
  elif (node := function_node(function)) is not None and (
    returned := single_return(node)
  ) is not None:
    return ast.unparse(returned)
  else:
    return name


def single_return(node: FunctionNode, /) -> ast.expr | None:
  """The expression of a body that is one `return` (after its docstring)."""
  body = node.body[1:] if string_of(node.body[0]) is not None else node.body
  if len(body) == 1 and isinstance(body[0], ast.Return):
    return body[0].value


def subscript_text(value: ast.expr | None, /) -> str | None:
  """`Decimal` from `State[Decimal](...)` or `Stream[OwnedFill]()`."""
  if isinstance(value, ast.Call) and isinstance(value.func, ast.Subscript):
    return ast.unparse(value.func.slice)


def first_arg_text(value: ast.expr | None, /) -> str | None:
  """The source of a constructor call's first argument: `Sizes()` from `State[Sizes](Sizes())`."""
  if isinstance(value, ast.Call) and value.args:
    return ast.unparse(value.args[0])


def relative_file(file: Path | None, root: Path, /) -> str | None:
  """A source file relative to the root, as POSIX; None outside it."""
  if file is not None and file.is_relative_to(root.resolve()):
    return file.relative_to(root.resolve()).as_posix()


def local_bases(cls: type, /) -> list[type]:
  """The base classes of a process whose source the user owns, nearest first.

  Leaves out `object`, the engine's own classes and the standard library.
  An installed package's base (site-packages) is left out too, unless it is
  in the same package as the process: a project deployed as a wheel still
  owns its base classes.
  """
  root = package_root(class_source(cls).file)
  return [
    k
    for k in cls.__mro__[1:]
    if (file := class_source(k).file) is not None
    and own_class(k, file)
    and (not installed(file) or (root is not None and file.is_relative_to(root)))
  ]


def own_requirements(cls: 'type[Process[Any]]', /) -> 'list[BaseRequirement[Any, Any]]':
  """The requirements a process runs with that it, or a base class the user
  owns (`local_bases`), declares; each once, overrides included.

  An inherited one from the engine or an installed package is left out of
  both the use check and W011: checked, it would hide every finding on its
  target, with no W011 to say so.
  """
  owners = {cls, *local_bases(cls)}
  requirements = cls.members.requirements.values()
  return list({id(r): r for r in requirements if r.owner in owners}.values())


def own_class(cls: type, file: Path, /) -> bool:
  """Not the engine's class nor the standard library's. An installed package
  is never the standard library, though a Python installed without a venv
  keeps site-packages inside the standard library's folder."""
  module = cls.__module__
  if module == 'tribulnation.engine' or module.startswith('tribulnation.engine.'):
    return False
  return installed(file) or not file.is_relative_to(stdlib())


@lru_cache(maxsize=None)
def stdlib() -> Path:
  """The standard library's folder."""
  return Path(sysconfig.get_paths()['stdlib']).resolve()


def installed(file: Path, /) -> bool:
  """Whether the file is in an installed package (site-packages)."""
  return bool({'site-packages', 'dist-packages'} & set(file.parts))


@lru_cache(maxsize=None)
def package_root(file: Path | None, /) -> Path | None:
  """The outermost regular package (with an `__init__.py`) holding the file; None outside one.

  A namespace package (`tribulnation/`, shared with the engine), implicit or
  pkgutil-style (`extend_path`, `declare_namespace`), is not one.
  """
  root: Path | None = None
  if file is not None:
    folder = file.parent
    while regular_package(folder):
      root, folder = folder, folder.parent
  return root


@lru_cache(maxsize=None)
def regular_package(folder: Path, /) -> bool:
  """Whether the folder has an `__init__.py` that doesn't make it a namespace package."""
  init = folder / '__init__.py'
  try:
    text = init.read_text(errors='replace')
  except OSError:
    return False
  return 'extend_path' not in text and 'declare_namespace' not in text
