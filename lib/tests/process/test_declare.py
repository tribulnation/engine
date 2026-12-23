"""Class-definition checks of declarations: every `TypeError`, with its exact message (docs: concepts/processes.md)."""

from typing_extensions import Annotated, Any, Callable
from decimal import Decimal
import re

import pydantic
import pytest

from tribulnation.engine import MarketId
from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  RequirementAll,
  State,
  Stream,
  TaskOf,
  Unit,
)
from tribulnation.engine.process.declare import BoundLoop, Loop


class OrderManager(Process[BaseParams], name='order-manager'):
  """A target with an RPC, States and a Stream."""

  ready = State[bool](False)
  room = State[int](0)
  fills = Stream[int]()

  @Process.rpc(timeout=10)
  async def quote(self, n: int) -> int:
    """Rest quotes."""
    return n

  @Process.rpc
  async def take(self) -> None:
    """Take liquidity."""

  async def run(self): ...


class Router(Process[BaseParams], name='router'):
  """Another target."""

  ready = State[bool](False)
  liquidity = State[int](0)
  capacity = State[int](0)

  @Process.rpc
  async def route(self) -> None:
    """Route a size."""

  async def run(self): ...


class MakerParams(BaseParams):
  """Params of the test makers."""

  market: str = 'btc'
  router: str = 'r'
  tick: float = pydantic.Field(default=0.25, gt=0)
  pause: float = 1.0


def raises(message: str, define: Callable[[], Any]):
  """Defining the class raises a `TypeError` with exactly `message`."""
  with pytest.raises(TypeError, match=f'^{re.escape(message)}$'):
    define()


def test_calls_must_be_rpcs_of_the_target():
  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(OrderManager, calls=[Router.route])  # pyright: ignore[reportArgumentType]
      def om(self) -> str:
        return self.params.market

      async def run(self): ...

  raises(
    'Maker.om: calls=[Router.route]: Router.route is not an RPC of OrderManager', define
  )


def test_reads_must_be_members():
  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(Router, reads=[Router.route])  # pyright: ignore[reportArgumentType]
      def router(self) -> str:
        return self.params.router

      async def run(self): ...

  raises(
    'Maker.router: reads=[Router.route]: Router.route is not a State, Derived value or Stream',
    define,
  )


def test_reads_must_be_members_of_the_target():
  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(Router, reads=[OrderManager.room])  # pyright: ignore[reportArgumentType]
      def router(self) -> str:
        return self.params.router

      async def run(self): ...

  raises(
    'Maker.router: reads=[OrderManager.room]: OrderManager.room is not a State, Derived '
    'value or Stream of Router',
    define,
  )


def test_when_must_be_a_state_of_the_target():
  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(Router, when=OrderManager.ready)  # pyright: ignore[reportArgumentType]
      def router(self) -> str:
        return self.params.router

      async def run(self): ...

  raises('Maker.router: when=OrderManager.ready is not a State of Router', define)


def maker(**loop: Any) -> Callable[[], Any]:
  """A maker whose `quote` loop has these options."""

  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(Router, reads=[Router.liquidity])
      def router(self) -> str:
        return self.params.router

      @Process.loop(**loop)
      async def quote(self): ...

  return define


def test_wake_on_must_be_in_reads():
  raises(
    'Maker.quote: wake_on Router.capacity is not in reads of Maker.router; add it to reads=[...]',
    maker(wake_on=[Router.capacity]),
  )


def test_wake_on_must_name_a_required_process():
  raises(
    'Maker.quote: wake_on OrderManager.room: Maker requires no OrderManager',
    maker(wake_on=[OrderManager.room]),
  )


def test_wake_on_must_name_the_requirement_of_a_process_required_twice():
  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(Router, reads=[Router.liquidity])
      def router(self) -> str:
        return self.params.router

      @Handle.require(Router, reads=[Router.liquidity])
      def backup(self) -> str:
        return 'backup'

      @Process.loop(wake_on=[Router.liquidity])
      async def quote(self): ...

  raises(
    'Maker.quote: wake_on Router.liquidity: Maker requires Router twice (router, backup); '
    'write (router, Router.liquidity)',
    define,
  )


def test_wake_on_a_named_requirement_is_accepted():
  class Maker(Process[MakerParams]):
    @Handle.require(Router, reads=[Router.liquidity])
    def router(self) -> str:
      return self.params.router

    @Handle.require(Router, reads=[Router.liquidity])
    def backup(self) -> str:
      return 'backup'

    @Process.loop(wake_on=[(backup, Router.liquidity)])
    async def quote(self): ...

  assert Maker.members.loops['quote'].wake_on == ((Maker.backup, Router.liquidity),)


def test_wake_on_a_stream_is_refused():
  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(OrderManager, reads=[OrderManager.fills])
      def om(self) -> str:
        return self.params.market

      @Process.loop(wake_on=[OrderManager.fills])  # pyright: ignore[reportArgumentType]
      async def quote(self): ...

  raises(
    'Maker.quote: wake_on OrderManager.fills is a Stream; handle Streams with @Process.on',
    define,
  )


def test_every_must_be_positive():
  raises(
    'Maker.quote: every=0 must be a finite number greater than 0, or a function of '
    'self that gives one',
    maker(every=0),
  )


def test_every_must_be_finite():
  raises(
    'Maker.quote: every=inf must be a finite number greater than 0, or a function of '
    'self that gives one',
    maker(every=float('inf')),
  )


def test_every_must_be_a_number_or_a_function():
  raises(
    "Maker.quote: every='tick' must be a finite number greater than 0, or a function "
    'of self that gives one',
    maker(every='tick'),
  )


def test_an_every_function_takes_only_self():
  raises(
    'Maker.quote: every takes only self, like a method; it takes (self, params)',
    maker(every=lambda self, params: 1.0),  # pyright: ignore[reportUnknownLambdaType]
  )


def test_a_loop_body_takes_only_self():
  def define():
    class Maker(Process[MakerParams]):
      @Process.loop()  # pyright: ignore[reportArgumentType]
      async def quote(self, n: int): ...

  raises('Maker.quote: a loop body takes only self; it takes (self, n)', define)


def test_a_loop_body_is_async():
  def define():
    class Maker(Process[MakerParams]):
      @Process.loop()  # pyright: ignore[reportArgumentType]
      def quote(self): ...

  raises('Maker.quote: a loop body must be async def', define)


def om_maker(handler: Callable[[Any], Any], **reads: Any) -> Callable[[], Any]:
  """A maker requiring an OrderManager (reading its fills unless `reads` says otherwise) with one handler."""

  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(OrderManager, reads=reads.get('reads', [OrderManager.fills]))
      def om(self) -> str:
        return self.params.market

      record_fill = handler(om)

    return Maker

  return define


def test_a_handler_is_async():
  def handler(om: Any) -> Any:
    def record_fill(self: Any, fill: int): ...

    return Process.on(om, OrderManager.fills)(record_fill)  # pyright: ignore[reportArgumentType]

  raises('Maker.record_fill: a handler must be async def', om_maker(handler))


def test_a_handler_takes_self_and_value():
  def handler(om: Any) -> Any:
    async def record_fill(self: Any): ...

    return Process.on(om, OrderManager.fills)(record_fill)  # pyright: ignore[reportArgumentType]

  raises(
    'Maker.record_fill: a handler of om takes (self, value); it takes (self)',
    om_maker(handler),
  )


def test_a_require_all_handler_takes_self_id_and_value():
  def define():
    class Router2(Process[BaseParams]):
      @Handle.require_all(OrderManager, reads=[OrderManager.room])
      def books(self) -> set[str]:
        return set()

      @Process.on(books, OrderManager.room)  # pyright: ignore[reportArgumentType]
      async def on_depth(self, value: int): ...

  raises(
    'Router2.on_depth: a handler of books (require_all) takes (self, id, value); it takes (self, value)',
    define,
  )


def test_a_handler_member_belongs_to_the_target():
  def handler(om: Any) -> Any:
    async def record_fill(self: Any, value: int): ...

    return Process.on(om, Router.liquidity)(record_fill)

  raises(
    'Maker.record_fill: @Process.on(om, Router.liquidity): Router.liquidity is not a member of OrderManager',
    om_maker(handler),
  )


def test_a_handler_member_is_in_reads():
  def handler(om: Any) -> Any:
    async def record_fill(self: Any, value: int): ...

    return Process.on(om, OrderManager.fills)(record_fill)

  raises(
    'Maker.record_fill: @Process.on(om, OrderManager.fills): OrderManager.fills is not in '
    'reads of Maker.om; add it to reads=[...]',
    om_maker(handler, reads=[OrderManager.room]),
  )


def test_a_handler_requirement_belongs_to_the_class():
  class Taker(Process[MakerParams]):
    @Handle.require(OrderManager, reads=[OrderManager.fills])
    def om(self) -> str:
      return self.params.market

    async def run(self): ...

  def handler(om: Any) -> Any:
    async def record_fill(self: Any, value: int): ...

    return Process.on(Taker.om, OrderManager.fills)(record_fill)

  raises(
    'Maker.record_fill: @Process.on(Taker.om, ...): Taker.om is a requirement of Taker, not of Maker',
    om_maker(handler),
  )


def test_queue_options_are_for_streams_only():
  def handler(om: Any) -> Any:
    async def record_fill(self: Any, value: int): ...

    return Process.on(om, OrderManager.room, queue_size=10)(record_fill)

  raises(
    'Maker.record_fill: queue_size and overflow apply to Streams only',
    om_maker(handler, reads=[OrderManager.room]),
  )


def test_handler_options_state_their_defaults():
  def handler(om: Any) -> Any:
    async def record_fill(self: Any, value: int): ...

    return Process.on(om, OrderManager.room, queue_size=1000, overflow='fail')(
      record_fill
    )

  Maker = om_maker(handler, reads=[OrderManager.room])()
  found = Maker.members.handlers['record_fill']
  assert (found.queue_size, found.overflow) == (1000, 'fail')


def test_run_may_not_be_overridden_with_loops_or_handlers():
  def define():
    class Maker(Process[MakerParams]):
      @Handle.require(OrderManager, reads=[OrderManager.fills])
      def om(self) -> str:
        return self.params.market

      @Process.loop(every=1)
      async def quote(self): ...

      @Process.loop(every=1)
      async def hedge(self): ...

      @Process.on(om, OrderManager.fills)
      async def record_fill(self, fill: int): ...

      async def run(self): ...

  raises(
    'Maker overrides run() and declares loops (quote, hedge) and handlers (record_fill); put '
    'start-up work in setup() and clean-up in shutdown(), or declare no loops and handlers '
    'and write run() yourself',
    define,
  )


def test_calls_and_reads_are_checked_each_on_its_own():
  class Maker(Process[MakerParams]):
    @Handle.require(OrderManager)
    def om(self) -> str:
      return self.params.market

    @Handle.require(Router, calls=[Router.route])
    def router(self) -> str:
      return self.params.router

    @Handle.require(Router, calls=[], reads=[Router.ready])
    def backup(self) -> str:
      return self.params.router

    async def run(self): ...

  om, router, backup = Maker.om, Maker.router, Maker.backup
  assert (om.checked, om.calls, om.reads) == (False, None, None)
  assert (router.checked, router.calls, router.reads) == (True, (Router.route,), None)
  assert (backup.checked, backup.calls, backup.reads) == (True, (), (Router.ready,))


def test_when_state_is_kept_for_the_graph():
  class Maker(Process[MakerParams]):
    @Handle.require(Router, when=Router.ready, reads=[])
    def router(self) -> str:
      return self.params.router

    @Handle.require_all(OrderManager, when=lambda h: h.available)
    def books(self) -> set[str]:
      return set()

    async def run(self): ...

  assert Maker.router.when_state is Router.ready
  assert isinstance(Maker.books, RequirementAll) and Maker.books.when_state is None


def test_loop_attributes_are_not_callable_and_rpc_timeouts_are_declared():
  class Maker(Process[MakerParams]):
    def quote_every(self) -> float:
      return self.params.tick

    @Process.loop(every=quote_every)
    async def quote(self): ...

  maker = Maker.__new__(Maker)
  bound = maker.quote
  assert isinstance(bound, BoundLoop) and bound is maker.quote
  assert not callable(bound)
  assert isinstance(Maker.quote, Loop) and Maker.quote.every is Maker.quote_every
  assert OrderManager.quote.timeout == 10 and OrderManager.take.timeout == 5


def test_task_of_marks_the_json_schema():
  class Refs(BaseParams):
    router: Annotated[str, TaskOf(Router)]
    """The Router."""
    others: list[Annotated[str, TaskOf(OrderManager)]] = []

  schema = Refs.model_json_schema()
  assert schema['properties']['router'] == {
    'type': 'string',
    'title': 'Router',
    'description': 'The Router.',
    'format': 'task-id',
    'process': 'router',
  }
  assert schema['properties']['others']['items'] == {
    'type': 'string',
    'format': 'task-id',
    'process': 'order-manager',
  }
  assert Refs(router='x').router == 'x'


def test_unit_marks_the_json_schema_and_leaves_the_value():
  class Sizes(BaseParams):
    market: MarketId
    edge: Annotated[Decimal, Unit('bps')]
    """The edge."""
    ratio: Annotated[Decimal | None, Unit('%')] = None
    notional: Annotated[Decimal, Unit(quote='market')]

  schema = Sizes.model_json_schema()['properties']
  plain = pydantic.TypeAdapter(Decimal).json_schema()
  assert schema['edge'] == {
    **plain,
    'title': 'Edge',
    'description': 'The edge.',
    'unit': 'bps',
  }
  assert schema['ratio']['unit'] == '%'
  assert schema['notional']['unit'] == {'quote': 'market'}
  assert 'unit' not in schema['market']
  sizes = Sizes(
    market='hl::BTC', edge=Decimal(10), ratio=Decimal('0.5'), notional=Decimal(5000)
  )
  assert sizes.model_dump(mode='json') == {
    'market': 'hl::BTC',
    'edge': '10',
    'ratio': '0.5',
    'notional': '5000',
  }


def test_unit_takes_a_name_or_a_quote():
  for args in ({}, {'name': 'bps', 'quote': 'market'}):
    with pytest.raises(ValueError, match='a name or a quote'):
      Unit(**args)
