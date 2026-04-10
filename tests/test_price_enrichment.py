from __future__ import annotations

from datetime import datetime, timedelta

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import PriceAggregation, Wear
from cs_tradeup.pricing.enrichment import PriceCleaningConfig, validate_and_clean_prices
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.models.tradeup import PriceSelectionStrategy


def test_validate_and_clean_prices_removes_stale_rows(sample_skins):
    prices = [
        PriceEntry(
            "AK-47 | Foundation (Field-Tested)",
            "AK-47",
            "Foundation",
            Wear.FIELD_TESTED,
            1.2,
            datetime.now() - timedelta(hours=48),
            "manual",
            quantity=5,
        ),
        PriceEntry(
            "AK-47 | Foundation (Field-Tested)",
            "AK-47",
            "Foundation",
            Wear.FIELD_TESTED,
            1.3,
            datetime.now(),
            "manual",
            quantity=5,
        ),
    ]
    dataset = validate_and_clean_prices(
        sample_skins,
        prices,
        config=PriceCleaningConfig(max_price_age_hours=24),
    )
    assert len(dataset.cleaned_entries) == 1
    assert dataset.summary.rejected_rows == 1


def test_validate_and_clean_prices_removes_low_outliers(sample_skins):
    now = datetime.now()
    prices = [
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.2, now, "manual", quantity=5),
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.25, now, "manual", quantity=5),
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 0.2, now, "manual", quantity=5),
    ]
    dataset = validate_and_clean_prices(
        sample_skins,
        prices,
        config=PriceCleaningConfig(outlier_threshold=0.4),
    )
    assert len(dataset.cleaned_entries) == 2
    assert any(row.reason == "low-price outlier" for row in dataset.rejected_rows)
    assert any(row.detail for row in dataset.rejected_rows if row.reason == "low-price outlier")


def test_validate_and_clean_prices_flags_missing_wear_completeness(sample_skins, sample_prices):
    dataset = validate_and_clean_prices(
        sample_skins,
        sample_prices,
        config=PriceCleaningConfig(require_full_wear=True, max_price_age_hours=None),
    )
    assert any("missing wear-specific prices" in warning for warning in dataset.summary.warnings)
    assert dataset.summary.valid_rows < len(sample_prices)


def test_source_priority_and_aggregation_choose_more_reliable_source(sample_skins):
    now = datetime.now()
    prices = [
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.2, now, "scraped", quantity=5),
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.4, now, "manual", quantity=5),
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.5, now, "manual", quantity=5),
    ]
    dataset = validate_and_clean_prices(
        sample_skins,
        prices,
        config=PriceCleaningConfig(
            aggregation=PriceAggregation.MEDIAN,
            source_weights={"manual": 1.0, "scraped": 0.5},
            max_price_age_hours=None,
        ),
    )
    provider = InMemoryPriceProvider(dataset.cleaned_entries)
    summary = provider.get_price(
        weapon_name="AK-47",
        skin_name="Foundation",
        wear=Wear.FIELD_TESTED,
        stattrak=False,
        souvenir=False,
        strategy=PriceSelectionStrategy(aggregation=PriceAggregation.MEDIAN),
    )
    assert summary is not None
    assert summary.price == 1.4
