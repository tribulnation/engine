"""The graph JSON read from process classes, and their colocation groups (docs: reference/cli.md#the-graph-json)."""

from typing_extensions import (
  Annotated,
  Any,
  Iterable,
  Literal,
  Union,
  get_args,
  get_origin,
)
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from types import UnionType
import ast

from pydantic.fields import FieldInfo

from tribulnation.engine.process import (
  RPC,
  BaseRequirement,
  Derived,
  Process,
  RequirementAll,
  Stream,
  TaskOf,
  params_model,
)
from tribulnation.engine.process.checks import wake_sources
from tribulnation.engine.process.declare import Handler, Loop
from tribulnation.engine.process.stream import DEFAULT_OVERFLOW, DEFAULT_QUEUE_SIZE

from .metrics import metric_node
from .source import (
  class_source,
  doc_of,
  expression_text,
  first_arg_text,
  function_line,
  function_node,
  keyword_text,
  relative_file,
  returned_text,
  subscript_text,
)
from .wire import (
  ArgDecl,
  HandlerDecl,
  LoopDecl,
  MemberDecl,
  ParamDecl,
  ProcessDecl,
  ProcessGraph,
  RequireDecl,
  RpcDecl,
  SourceDecl,
  StateDecl,
)


def closure(classes: Iterable[type[Process[Any]]], /) -> list[type[Process[Any]]]:
  """The classes and every process they require, transitively, in discovery order."""
  found: list[type[Process[Any]]] = []
  pending = list(classes)
  while pending:
    cls = pending.pop(0)
    if not any(cls is c for c in found):
      found.append(cls)
      pending += [r.target for r in cls.members.requirements.values()]
  return found


def colocation_groups(classes: Iterable[type[Process[Any]]], /) -> list[list[str]]:
  """Process names joined by `colocate=True` requirements (transitively), each group in discovery order."""
  every = closure(classes)
  parent = {c.name: c.name for c in every}

  def root(name: str) -> str:
    while parent[name] != name:
      name = parent[name]
    return name

  for cls in every:
    for r in cls.members.requirements.values():
      if r.colocate:
        parent[root(r.target.name)] = root(cls.name)
  groups: dict[str, list[str]] = {}
  for cls in every:
    groups.setdefault(root(cls.name), []).append(cls.name)
  return list(groups.values())


def process_graph(classes: Iterable[type[Process[Any]]], root: Path) -> ProcessGraph:
  """The graph JSON of the classes and everything they require."""
  every = closure(classes)
  groups = colocation_groups(every)
  return ProcessGraph(
    version=3, processes=[process_node(c, root, groups=groups) for c in every]
  )


def process_node(
  cls: type[Process[Any]], root: Path, /, *, groups: list[list[str]] | None = None
) -> ProcessDecl:
  """The graph node of one process class.

  Args:
    cls: The class.
    root: The config's directory, which `file` is relative to.
    groups: Colocation groups to place it in; by default those of its own closure.
  """
  members = cls.members
  source = class_source(cls)
  group = next(
    (g for g in groups or colocation_groups([cls]) if cls.name in g), [cls.name]
  )
  return ProcessDecl(
    name=cls.name,
    type=cls.__name__,
    file=relative_file(source.file, root),
    line=source.line,
    doc=source.doc if source.node is not None else doc_of(cls),
    target=f'{cls.__module__}:{cls.__qualname__}',
    id=None if cls.task_id is Process.task_id else returned_text(cls.task_id),
    restart=asdict(cls.restart),
    setup=None if cls.setup is Process.setup else doc_of(cls.setup),
    shutdown=None if cls.shutdown is Process.shutdown else doc_of(cls.shutdown),
    colocation=sorted(n for n in group if n != cls.name),
    params=param_nodes(cls),
    requires=[require_node(r) for r in members.requirements.values()],
    states=state_nodes(cls),
    streams=[stream_node(s) for s in members.streams.values()],
    rpcs=[rpc_node(r) for r in members.rpcs.values()],
    loops=[loop_node(cls, loop) for loop in members.loops.values()],
    handlers=[handler_node(h) for h in members.handlers.values()],
    metrics=[metric_node(m) for m in members.metrics.values()],
  )


def param_nodes(cls: type[Process[Any]], /) -> list[ParamDecl]:
  """The params of a process, with each field's JSON schema."""
  model = params_model(cls)
  try:
    schema = model.model_json_schema()
  except Exception:
    schema = {}
  defs: dict[str, Any] = schema.get('$defs', {})
  properties: dict[str, Any] = schema.get('properties', {})
  nodes: list[ParamDecl] = []
  for name, info in model.model_fields.items():
    field_schema = inline(properties.get(info.alias or name, {}), defs)
    task = task_of(info)
    node = ParamDecl(
      name=name,
      type=task.process.__name__ if task is not None else type_text(info.annotation),
      schema=field_schema,
      required=info.is_required(),
      doc=info.description,
    )
    if 'default' in field_schema:
      node['default'] = field_schema['default']
    if task is not None or (task := nested_task(info.annotation)) is not None:
      node['process'] = task.process.name
    nodes.append(node)
  return nodes


def task_of(info: FieldInfo, /) -> TaskOf | None:
  """The field's own `TaskOf` marker."""
  return next((m for m in info.metadata if isinstance(m, TaskOf)), None)


def nested_task(annotation: Any, /) -> TaskOf | None:
  """A `TaskOf` marker anywhere inside an annotation (`list[Annotated[str, TaskOf(P)]]`)."""
  if get_origin(annotation) is Annotated:
    found = [m for m in get_args(annotation)[1:] if isinstance(m, TaskOf)]
    if found:
      return found[0]
  return next(
    (t for a in get_args(annotation) if (t := nested_task(a)) is not None), None
  )


def type_text(annotation: Any, /) -> str:
  """An annotation as written: `list[MarketSpec]`, `str | None`; a `TaskOf` str as its process type."""
  origin, args = get_origin(annotation), get_args(annotation)
  if annotation is type(None):
    return 'None'
  elif origin is Annotated:
    task = next((m for m in args[1:] if isinstance(m, TaskOf)), None)
    return task.process.__name__ if task is not None else type_text(args[0])
  elif origin in (Union, UnionType):
    return ' | '.join(type_text(a) for a in args)
  elif origin is Literal:
    return f'Literal[{", ".join(repr(a) for a in args)}]'
  elif origin is not None:
    name = getattr(origin, '__name__', str(origin))
    return f'{name}[{", ".join(type_text(a) for a in args)}]' if args else name
  elif isinstance(annotation, type):
    return annotation.__name__
  else:
    return str(annotation).replace('typing_extensions.', '').replace('typing.', '')


def require_node(r: BaseRequirement[Any, Any], /) -> RequireDecl:
  """A requirement node."""
  if r.when_state is not None:
    when, kind = r.when_state.name, 'state'
  elif r.when is not None:
    when, kind = keyword_text(r.key, 'when') or 'predicate', 'predicate'
  else:
    when, kind = None, None
  return RequireDecl(
    name=r.name,
    line=function_line(r.key),
    process=r.target.name,
    type=r.target.__name__,
    all=isinstance(r, RequirementAll),
    optional=r.optional,
    colocate=r.colocate,
    when=when,
    when_kind=kind,
    key=returned_text(r.key),
    calls=None if r.calls is None else [c.name for c in r.calls],
    reads=None if r.reads is None else [m.name for m in r.reads],
    doc=doc_of(r.key),
  )


def state_nodes(cls: type[Process[Any]], /) -> list[StateDecl]:
  """States, then Derived values."""
  states: list[StateDecl] = []
  derived: list[StateDecl] = []
  for name, state in cls.members.states.items():
    if isinstance(state, Derived):
      node = function_node(state.compute)
      returns = None if node is None or node.returns is None else node.returns
      derived.append(
        StateDecl(
          name=name,
          line=function_line(state.compute),
          type='?' if returns is None else ast.unparse(returns),
          doc=doc_of(state.compute),
          default=None,
          ui=state.ui,
          derived=True,
        )
      )
    else:
      attribute = class_source(state.owner).attributes.get(name)
      value = None if attribute is None else attribute.value
      states.append(
        StateDecl(
          name=name,
          line=0 if attribute is None else attribute.line,
          type=subscript_text(value) or type(state.default).__name__,
          doc=None if attribute is None else attribute.doc,
          default=json_value(state.default, first_arg_text(value)),
          ui=state.ui,
        )
      )
  return states + derived


def stream_node(stream: Stream[Any, Any], /) -> MemberDecl:
  """A Stream node."""
  attribute = class_source(stream.owner).attributes.get(stream.name)
  value = None if attribute is None else attribute.value
  return MemberDecl(
    name=stream.name,
    line=0 if attribute is None else attribute.line,
    type=subscript_text(value) or '?',
    doc=None if attribute is None else attribute.doc,
  )


def rpc_node(rpc: RPC[Any, ..., Any], /) -> RpcDecl:
  """An RPC node, its arguments from the method's source."""
  node = function_node(rpc.method)
  return RpcDecl(
    name=rpc.name,
    line=function_line(rpc.method),
    args=[] if node is None else arg_nodes(node.args),
    returns=None if node is None or node.returns is None else ast.unparse(node.returns),
    timeout=float(rpc.timeout),
    doc=doc_of(rpc.method),
  )


def arg_nodes(args: ast.arguments, /) -> list[ArgDecl]:
  """An RPC's arguments after `self`."""
  positional = [*args.posonlyargs, *args.args]
  defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
  pairs = [
    *((a, d, False) for a, d in zip(positional, [*defaults, *args.defaults])),
    *((a, d, True) for a, d in zip(args.kwonlyargs, args.kw_defaults)),
  ]
  nodes: list[ArgDecl] = []
  for arg, default, keyword in pairs[1:] if positional else pairs:
    node = ArgDecl(
      name=arg.arg,
      type='Any' if arg.annotation is None else ast.unparse(arg.annotation),
      keyword=keyword,
    )
    if default is not None:
      node['default'] = literal(default)
    nodes.append(node)
  return nodes


def literal(node: ast.expr, /) -> Any:
  """A default's JSON value, or its source when it isn't a literal."""
  try:
    return json_value(ast.literal_eval(node), ast.unparse(node))
  except ValueError:
    return ast.unparse(node)


def loop_node(cls: type[Process[Any]], loop: Loop[Any], /) -> LoopDecl:
  """A loop node."""
  return LoopDecl(
    name=loop.name,
    line=function_line(loop.body),
    every=every_value(loop),
    wake=[
      SourceDecl(require=r.name, member=s.name) for r, s in wake_sources(cls, loop)
    ],
    doc=doc_of(loop.body),
  )


def every_value(loop: Loop[Any], /) -> float | str | None:
  """A loop's timer: seconds, or the expression its `every` function computes (`self.params.tick`)."""
  if callable(loop.every):
    return expression_text(loop.every, loop.body, 'every')
  elif loop.every is not None:
    return float(loop.every)


def handler_node(handler: Handler[Any, ..., Any], /) -> HandlerDecl:
  """A handler node; queue and overflow for Streams."""
  node = HandlerDecl(
    name=handler.name,
    source=SourceDecl(require=handler.requirement.name, member=handler.member.name),
    line=function_line(handler.function),
    all=isinstance(handler.requirement, RequirementAll),
    kind=handler.kind,
    doc=doc_of(handler.function),
  )
  if handler.kind == 'stream':
    node['queue'] = (
      DEFAULT_QUEUE_SIZE if handler.queue_size is None else handler.queue_size
    )
    node['overflow'] = (
      DEFAULT_OVERFLOW if handler.overflow is None else handler.overflow
    )
  return node


def json_value(value: Any, text: str | None, /) -> Any:
  """A default as JSON: numbers (Decimals too), strings, lists and dicts of them; anything else as its source text."""
  if value is None or isinstance(value, (bool, int, float, str)):
    return value
  elif isinstance(value, Decimal):
    return int(value) if value == value.to_integral_value() else float(value)
  elif isinstance(value, (list, tuple)):
    return [json_value(v, None) for v in value]  # pyright: ignore[reportUnknownVariableType]
  elif isinstance(value, dict):
    return {str(k): json_value(v, None) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
  else:
    return text if text is not None else repr(value)


def inline(schema: Any, defs: dict[str, Any], /) -> Any:
  """A JSON schema with its `$ref`s to `$defs` replaced by the definitions."""
  if isinstance(schema, dict):
    node: dict[str, Any] = dict(schema)  # pyright: ignore[reportUnknownArgumentType]
    ref = node.pop('$ref', None)
    resolved = {k: inline(v, defs) for k, v in node.items()}
    if isinstance(ref, str) and ref.startswith('#/$defs/'):
      return {**inline(defs.get(ref.removeprefix('#/$defs/'), {}), defs), **resolved}
    return resolved
  elif isinstance(schema, list):
    return [inline(v, defs) for v in schema]  # pyright: ignore[reportUnknownVariableType]
  else:
    return schema
