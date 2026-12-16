"""Diagram templates for metric explanations: engine-owned SVG templates, fed bindings.

Each constructor names a template and labels its parts, e.g.
`diagram.distance(a='our quote', b='hedge price')`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

TEMPLATES: dict[str, tuple[str, ...]] = {
  'distance': ('a', 'b'),
  'ratio': ('part', 'whole', 'window'),
  'latency': ('start', 'end'),
  'histogram': (),
  'rate': ('event', 'window'),
  'level': (),
}
"""Each template's bindings, exactly."""

MAX_BINDING = 40
"""Longest binding label, in characters."""


@dataclass(frozen=True)
class Diagram:
  """A template and its labelled parts."""

  template: str
  bindings: Mapping[str, str] = field(default_factory=dict)

  def check(self) -> str | None:
    """What is wrong with it, or None."""
    expected = TEMPLATES.get(self.template)
    if expected is None:
      return f'unknown diagram template {self.template!r}'
    if set(self.bindings) != set(expected):
      return (
        f'diagram {self.template!r} takes bindings {list(expected)}, '
        f'got {sorted(self.bindings)}'
      )
    for key, label in self.bindings.items():
      if not isinstance(label, str) or not 0 < len(label) <= MAX_BINDING:
        return f'diagram binding {key!r} must be 1-{MAX_BINDING} characters'
    return None

  def data(self) -> dict[str, object]:
    return {'template': self.template, 'bindings': dict(self.bindings)}


def distance(*, a: str, b: str) -> Diagram:
  """Number line from `a` to `b`, with an arrow and shaded band zones."""
  return Diagram('distance', {'a': a, 'b': b})


def ratio(*, part: str, whole: str, window: str) -> Diagram:
  """A filled bar, `part` of `whole`, under a `window` bracket."""
  return Diagram('ratio', {'part': part, 'whole': whole, 'window': window})


def latency(*, start: str, end: str) -> Diagram:
  """Two events and the span between them at p50, with a p99 ghost."""
  return Diagram('latency', {'start': start, 'end': end})


def histogram() -> Diagram:
  """The real buckets with quantile pins."""
  return Diagram('histogram')


def rate(*, event: str, window: str) -> Diagram:
  """Event ticks over a `window`, with a tally."""
  return Diagram('rate', {'event': event, 'window': window})


def level() -> Diagram:
  """A band bar with a needle at the value."""
  return Diagram('level')


def default_for(kind: str, banded: bool) -> Diagram | None:
  """The template an undeclared diagram falls back to, by kind."""
  if kind == 'histogram':
    return histogram()
  if kind == 'counter':
    return rate(event='event', window='10 s')
  if banded:
    return level()
  return None
