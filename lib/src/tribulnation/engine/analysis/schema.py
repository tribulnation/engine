"""`tn engine schema`, the JSON Schema of `engine.toml` for editors, and W014 of
`tn engine check`: keys no model reads."""

from typing_extensions import Any, get_args
from dataclasses import fields, is_dataclass
from difflib import get_close_matches
from pathlib import Path
import tomllib

import pydantic
from pydantic.json_schema import GenerateJsonSchema
from tribulnation.sdk import Account

from tribulnation.engine.config import ConfigModel, EngineConfig
from tribulnation.engine.sim.config import SimConfig

from .wire import Diagnostic

ACCOUNT_EXTRAS = {'default_leverage': {'type': 'number', 'exclusiveMinimum': 0}}
"""`[accounts.<id>]` keys the SDK ignores and strategies may read from the raw table."""


class ConfigFile(EngineConfig):
  """`engine.toml`, or a `*.sim.toml` with its `[sim]` table."""

  model_config = pydantic.ConfigDict(title='engine.toml')
  sim: SimConfig | None = None


class Closed(GenerateJsonSchema):
  """Unknown keys are errors in editors (the loader ignores them; check warns)."""

  def model_schema(self, schema):
    json = super().model_schema(schema)
    if issubclass(schema['cls'], ConfigModel):
      json['additionalProperties'] = False
    return json

  def dataclass_schema(self, schema):
    json = super().dataclass_schema(schema)
    if schema['cls'] in get_args(get_args(Account)[0]):
      json.setdefault('properties', {}).update(ACCOUNT_EXTRAS)
      json['additionalProperties'] = False
    return json


def engine_schema() -> dict[str, Any]:
  """The JSON Schema of an engine config file, with the installed SDK's accounts."""
  return ConfigFile.model_json_schema(schema_generator=Closed)


def unknown_keys(path: Path, /) -> list[Diagnostic]:
  """W014: each key of the config no model reads. Not checked: `[sim]` (strict), task
  `args` (C001) and accounts that don't load."""
  data = tomllib.loads(path.read_text())
  found: list[Diagnostic] = []

  def warn(where: str, key: str, known: list[str]):
    hint = get_close_matches(key, known, n=1)
    message = f'unknown key {key!r} is ignored'
    if hint:
      message += f' (did you mean {hint[0]!r}?)'
    place = f'{path.name}: {where}' if where else path.name
    found.append(Diagnostic(place, 'warning', 'W014', message, file=path))

  def walk(table: dict[str, Any], model: type[pydantic.BaseModel], where: str):
    for key, value in table.items():
      field = model.model_fields.get(key)
      if field is None:
        warn(where, key, list(model.model_fields))
      elif models := [
        t for t in nested(field.annotation) if issubclass(t, ConfigModel)
      ]:
        sub = models[0]
        for i, item in enumerate(value if isinstance(value, list) else [value]):
          if isinstance(item, dict):
            index = f'[{i}]' if isinstance(value, list) else ''
            walk(item, sub, f'{where}.{key}'.lstrip('.') + index)

  walk(
    {k: v for k, v in data.items() if k not in ('accounts', 'sim')}, EngineConfig, ''
  )
  for id, table in data.get('accounts', {}).items():
    try:
      account = pydantic.TypeAdapter(Account).validate_python(table)
    except pydantic.ValidationError:
      continue
    if is_dataclass(account):
      known = [f.name for f in fields(account)] + list(ACCOUNT_EXTRAS)
      for key in table:
        if key not in known:
          warn(f'accounts.{id}', key, known)
  return found


def nested(annotation: Any) -> list[type]:
  """The classes inside an annotation (`X`, `X | None`, `list[X]`, `dict[str, X]`)."""
  if isinstance(annotation, type):
    return [annotation]
  return [t for arg in get_args(annotation) for t in nested(arg)]
