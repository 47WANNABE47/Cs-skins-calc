from __future__ import annotations

from datetime import datetime

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.tradeups.engine import OpportunityScanner, ScannerFilters, TradeUpEngine
from cs_tradeup.models.tradeup import FeeConfig, PriceSelectionStrategy
from cs_tradeup.validation import assess_tradeup_quality_batch


def test_quality_filter_does_not_fail_for_missing_unrelated_wears(sample_skins):
    ts = datetime.fromisoformat("2026-03-28T10:00:00")
    prices = [
        PriceEntry("AK-47 | Foundation", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.0, ts, "seed", quantity=5),
        PriceEntry("M4A4 | Mainframe", "M4A4", "Mainframe", Wear.FIELD_TESTED, 1.1, ts, "seed", quantity=5),
        PriceEntry("AWP | Overcast", "AWP", "Overcast", Wear.FIELD_TESTED, 8.0, ts, "seed", quantity=5),
        PriceEntry("USP-S | Signal", "USP-S", "Signal", Wear.FIELD_TESTED, 7.0, ts, "seed", quantity=5),
    ]
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider(prices))
    scanner = OpportunityScanner(engine)
    raw_results = scanner.scan(
        strategy=PriceSelectionStrategy(),
        fee_config=FeeConfig(rate=0.0),
        filters=ScannerFilters(budget_cap=12.0),
        max_combinations_per_rarity=10,
    )
    assessed = assess_tradeup_quality_batch(
        raw_results,
        sample_skins,
        prices,
        stale_after_hours=24,
        thin_quantity_threshold=2,
    )
    assert assessed
    assert any("One or more involved skins are missing wear-specific prices." not in result.quality_flags for result in assessed)
