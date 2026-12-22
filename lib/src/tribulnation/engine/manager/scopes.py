"""Scopes: which routes a caller that came through a node's front door may reach.

A front door authenticates its caller and passes the scopes it was granted in
`X-TN-Scopes` (comma-separated: `read`, `trade`, ...), after dropping any copy
the caller sent. A request with that header reaches only the routes its scopes
cover: `read` the reads; `trade` the reads, the stack writes (a stack of raw
`tasks` and a delete with `release` included) and direct task starts, restarts
and stops, each recorded in the task audit. Nothing reaches a `never` route
(loading code, clearing a task's logs, the sim panel, debug). A request without
the header is a local one and reaches every route, as before.

Every route has one scope, in `SCOPES`, so REST and anything calling the routes
in-process (the MCP tools) are checked in this one place.
"""

import re

from typing_extensions import Literal

from fastapi import HTTPException, WebSocketException, status
from starlette.requests import HTTPConnection
from starlette.routing import compile_path

Scope = Literal['read', 'trade', 'never']

HEADER = 'x-tn-scopes'
"""The header a front door sets to the scopes it verified."""

SCOPES: dict[tuple[str, str], Scope] = {
  ('GET', '/api/health'): 'read',
  ('GET', '/api/debug/memory'): 'never',
  ('WS', '/api/ws'): 'read',
  ('GET', '/api/streams'): 'read',
  ('GET', '/api/audit'): 'read',
  ('GET', '/api/processes'): 'read',
  ('POST', '/api/processes'): 'never',
  ('GET', '/api/markets'): 'read',
  ('GET', '/api/markets/{account}'): 'read',
  ('GET', '/api/assets'): 'read',
  ('GET', '/api/assets/{asset}'): 'read',
  ('GET', '/api/tasks'): 'read',
  ('GET', '/api/tasks/history'): 'read',
  ('GET', '/api/task/{process}/{id}'): 'read',
  ('GET', '/api/task/{process}/{id}/logs'): 'read',
  ('GET', '/api/task/{process}/{id}/attempts'): 'read',
  ('GET', '/api/task/{process}/{id}/audit'): 'read',
  ('POST', '/api/task/{process}/{id}'): 'trade',
  ('POST', '/api/task/{process}/{id}/restart'): 'trade',
  ('DELETE', '/api/task/{process}/{id}/logs'): 'never',
  ('DELETE', '/api/task/{process}/{id}'): 'trade',
  ('GET', '/api/stacks'): 'read',
  ('POST', '/api/stacks/pause-all'): 'trade',
  ('POST', '/api/stacks/resume-all'): 'trade',
  ('GET', '/api/stacks/{name}'): 'read',
  ('GET', '/api/stacks/{name}/audit'): 'read',
  ('PUT', '/api/stacks/{name}'): 'trade',
  ('POST', '/api/stacks/{name}/pause'): 'trade',
  ('POST', '/api/stacks/{name}/resume'): 'trade',
  ('DELETE', '/api/stacks/{name}'): 'trade',
  ('GET', '/api/stack-kinds'): 'read',
  ('GET', '/api/metrics'): 'read',
  ('GET', '/api/metrics/badge'): 'read',
  ('GET', '/api/metrics/history'): 'read',
  ('WS', '/api/metrics/ws'): 'read',
}
"""Each route's scope, by method (`WS` for a websocket) and path template."""

NEVER_PREFIXES = ('/api/sim',)
"""Routes under these prefixes are `never`: the sim panel reloads config and modules."""

GRANTS: dict[str, frozenset[Scope]] = {
  'read': frozenset({'read'}),
  'trade': frozenset({'read', 'trade'}),
}
"""What each granted scope reaches; scopes not listed here reach nothing in the engine."""


PATTERNS: list[tuple[str, re.Pattern[str], Scope]] = [
  (method, compile_path(path)[0], scope) for (method, path), scope in SCOPES.items()
]
"""`SCOPES` as (method, path regex, scope): matched against the request's path, which
works whatever route object the framework hands the dependency."""


def route_scope(method: str, path: str, /) -> Scope:
  """The scope of a request's `method` (`WS` for a websocket) and `path`; `never`
  if no route in `SCOPES` matches."""
  if path.startswith(NEVER_PREFIXES):
    return 'never'
  method = 'GET' if method == 'HEAD' else method
  for m, pattern, scope in PATTERNS:
    if m == method and pattern.match(path):
      return scope
  return 'never'


def check_scope(connection: HTTPConnection) -> None:
  """FastAPI dependency: refuse a request whose `X-TN-Scopes` doesn't reach its route.

  Raises:
    HTTPException: 403, naming the scope the route needs.
    WebSocketException: 1008 (policy violation) for a websocket, with the same reason.
  """
  header = connection.headers.get(HEADER)
  if header is None:
    return
  granted = {g.strip() for g in header.split(',') if g.strip()}
  reach = frozenset[Scope]().union(*(GRANTS.get(g, frozenset()) for g in granted))
  socket = connection.scope['type'] == 'websocket'
  method = 'WS' if socket else connection.scope['method']
  needed = route_scope(method, connection.url.path)
  if needed == 'never':
    reason = 'This route is not reachable through a front door.'
  elif needed not in reach:
    reason = f'This route needs the {needed!r} scope.'
  else:
    return
  if socket:
    raise WebSocketException(code=status.WS_1008_POLICY_VIOLATION, reason=reason)
  raise HTTPException(status_code=403, detail=reason)
