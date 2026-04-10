from __future__ import annotations

from datetime import datetime

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import PriceAggregation, Wear
from cs_tradeup.models.tradeup import PriceSelectionStrategy
from cs_tradeup.pricing.provider import InMemoryPriceProvider


def test_price_provider_supports_lowest_median_latest():
    entries = [
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.2, datetime.fromisoformat("2026-03-26T09:00:00"), "a"),
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.4, datetime.fromisoformat("2026-03-26T10:00:00"), "b"),
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.3, datetime.fromisoformat("2026-03-26T11:00:00"), "c"),
    ]
    provider = InMemoryPriceProvider(entries)
    assert provider.get_price(
        weapon_name="AK-47",
        skin_name="Foundation",
        wear=Wear.FIELD_TESTED,
        stattrak=False,
        souvenir=False,
        strategy=PriceSelectionStrategy(PriceAggregation.LOWEST),
    ).price == 1.2
    assert provider.get_price(
        weapon_name="AK-47",
        skin_name="Foundation",
        wear=Wear.FIELD_TESTED,
        stattrak=False,
        souvenir=False,
        strategy=PriceSelectionStrategy(PriceAggregation.MEDIAN),
    ).price == 1.3
    assert provider.get_price(
        weapon_name="AK-47",
        skin_name="Foundation",
        wear=Wear.FIELD_TESTED,
        stattrak=False,
        souvenir=False,
        strategy=PriceSelectionStrategy(PriceAggregation.LATEST),
    ).price == 1.3
