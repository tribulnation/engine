# pyright: strict
"""Type-level checks for Derived values; run `pyright tests/typing`, not pytest."""

from decimal import Decimal

from typing_extensions import assert_type

from tribulnation.engine.process import (
  BaseParams,
  Derived,
  Handle,
  Process,
  ReadCell,
  State,
)


class Collateral(Process[BaseParams]):
  """Free collateral, derived from what's available and reserved."""

  available = State[Decimal](Decimal(0))
  reserved = State[Decimal](Decimal(0))
  label = State[str]('')

  @Process.derived
  def free(self) -> Decimal:
    return self.available() - self.reserved()

  @Process.derived
  def funded(self) -> bool:
    return self.free() > 0

  @Process.derived(ui=False)
  def summary(self) -> str:
    return f'{self.label()}: {self.free()}'

  async def run(self):
    assert_type(self.free, ReadCell[Decimal])
    assert_type(self.free(), Decimal)
    assert_type(self.summary(), str)


class Borrower(Process[BaseParams]):
  """Reads Collateral's Derived values through its handle."""

  @Handle.require(Collateral, when=Collateral.funded)
  def collateral(self) -> str:
    return 'main'

  async def run(self):
    assert_type(Collateral.free, Derived[Decimal, Collateral])
    assert_type(self.collateral.get(Collateral.free, max_age=1), Decimal)
    assert_type(self.collateral.get(Collateral.funded), bool)
    async with self.collateral.watch(Collateral.free) as free:
      async for value in free:
        assert_type(value, Decimal)
