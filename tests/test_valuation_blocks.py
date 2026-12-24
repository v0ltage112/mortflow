"""Regression tests for valuation blocks (explicit revaluations).

Valuation blocks let users override the default growth curve with dated
revaluations.  They are central to keeping the model aligned with surveyor
reports.  The tests below confirm that a block updates both the base value and
the subsequent growth slope.
"""

from dataclasses import replace
from datetime import date, timedelta

from src.engine import ValuationBlock, property_value_on
from src.engine.valuation import effective_value_blocks


def test_revaluation_changes_base_and_growth(inputs):
    """Inject a revaluation and assert the new base and slope are respected.

    Why we care
    -----------
    Analysts frequently add valuation blocks when a property is reappraised.
    If the engine fails to anchor to the new base value or to apply the
    configured growth rate thereafter, the loan-to-value projections become
    unreliable.  The numbers we assert against come directly from the fixture
    configuration (600k base with 1% annual growth).
    """

    vb = ValuationBlock(start=date(2028, 4, 1), base_value=600000.0, growth_pa=0.01)
    inputs_with_block = replace(inputs, valuation_blocks=[vb])

    # On the block start date, property_value_on should yield the new base.
    pv_start = property_value_on(inputs_with_block, date(2028, 4, 1))
    assert abs(pv_start - 600000.0) <= 1.0

    # One year later the value should have compounded by ~1% (≈ €606k).
    pv_1y = property_value_on(inputs_with_block, date(2029, 4, 1))
    assert abs(pv_1y - 606000.0) <= 10.0


def test_effective_value_blocks_is_ordered_and_starts_at_drawdown(inputs):
    """The value curve starts with the implicit drawdown block, then blocks in date order.

    Why we care
    -----------
    The implicit block captures the purchase price at drawdown and any
    revaluation the analyst pinned later. If the order were wrong the value on a
    given date would pick the wrong base or growth rate, so the ordering and the
    growth normalisation are pinned here.
    """

    later = ValuationBlock(start=date(2029, 4, 1), base_value=620000.0, growth_pa=0.02)
    earlier = ValuationBlock(start=date(2027, 4, 1), base_value=600000.0, growth_pa=0.01)
    blocks = effective_value_blocks(replace(inputs, valuation_blocks=[later, earlier]))

    assert blocks[0].start == inputs.drawdown_date
    assert blocks[0].base_value == float(inputs.property_price)
    # Blocks are sorted by start date regardless of the order they were given.
    assert [b.start for b in blocks[1:]] == [date(2027, 4, 1), date(2029, 4, 1)]


def test_effective_value_blocks_normalises_whole_percent_growth(inputs):
    """A growth entered as a whole percent (3) reads as a decimal (0.03) in the blocks."""
    blocks = effective_value_blocks(replace(inputs, property_growth_pa=3))
    assert blocks[0].growth_pa == 0.03


def test_property_value_on_accepts_precomputed_blocks(inputs):
    """Passing the precomputed blocks gives the same value as letting the helper build them."""
    vb = ValuationBlock(start=date(2028, 4, 1), base_value=600000.0, growth_pa=0.01)
    with_block = replace(inputs, valuation_blocks=[vb])
    blocks = effective_value_blocks(with_block)

    for dt in (with_block.drawdown_date, date(2028, 4, 1), date(2030, 10, 1)):
        assert property_value_on(with_block, dt, blocks) == property_value_on(with_block, dt)


def test_property_value_on_zero_price_is_zero(inputs):
    """A missing purchase price yields a zero value, never a division-by-zero downstream."""
    assert property_value_on(replace(inputs, property_price=0.0), inputs.drawdown_date) == 0.0


def test_property_value_on_before_drawdown_returns_the_purchase_price(inputs):
    """A date before the first block has begun reads as the base purchase price."""
    before = inputs.drawdown_date - timedelta(days=30)
    assert property_value_on(inputs, before) == float(inputs.property_price)
