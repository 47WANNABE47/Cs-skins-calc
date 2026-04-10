from __future__ import annotations

from datetime import datetime

import pytest

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear
from cs_tradeup.models.tradeup import ContractItem, FeeConfig, PriceSelectionStrategy, TradeUpContract
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.tradeups.engine import TradeUpEngine


def _contract(sample_skins) -> TradeUpContract:
    items = tuple(ContractItem(sample_skins[0], 1.0, 0.21, Wear.FIELD_TESTED, "seed") for _ in range(10))
    return TradeUpContract(items=items)


def test_ev_calculation_and_fee_handling(sample_skins, sample_prices):
    provider = InMemoryPriceProvider(sample_prices)
    engine = TradeUpEngine(sample_skins, provider)
    no_fee = engine.evaluate_contract(_contract(sample_skins), fee_config=FeeConfig(), strategy=PriceSelectionStrategy())
    steam_fee = engine.evaluate_contract(
        _contract(sample_skins),
        fee_config=FeeConfig.steam_like(),
        strategy=PriceSelectionStrategy(),
    )
    assert no_fee.expected_value > steam_fee.expected_value
    assert no_fee.raw_expected_value >= no_fee.expected_value
    assert steam_fee.expected_profit == pytest.approx(steam_fee.expected_value - 10.0)


def test_missing_output_price_is_reported(sample_skins, sample_prices):
    provider = InMemoryPriceProvider(sample_prices[:-1])
    engine = TradeUpEngine(sample_skins, provider)
    result = engine.evaluate_contract(_contract(sample_skins), fee_config=FeeConfig(), strategy=PriceSelectionStrategy())
    assert any("Missing wear-specific output price." in note for note in result.notes)


def test_chance_to_profit_uses_post_fee_values(sample_skins, sample_prices):
    provider = InMemoryPriceProvider(sample_prices)
    engine = TradeUpEngine(sample_skins, provider)
    result = engine.evaluate_contract(
        _contract(sample_skins),
        fee_config=FeeConfig(rate=0.5),
        strategy=PriceSelectionStrategy(),
    )
    assert result.chance_to_profit == pytest.approx(0.0)


def test_fee_warning_when_raw_ev_turns_negative_after_fees(sample_skins, sample_prices):
    boosted_prices = sample_prices + [
        PriceEntry(
            "USP-S | Signal (Minimal Wear)",
            "USP-S",
            "Signal",
            Wear.MINIMAL_WEAR,
            30.0,
            datetime.fromisoformat("2026-03-27T09:00:00"),
            "boosted",
            quantity=5,
        ),
        PriceEntry(
            "AWP | Overcast (Minimal Wear)",
            "AWP",
            "Overcast",
            Wear.MINIMAL_WEAR,
            30.0,
            datetime.fromisoformat("2026-03-27T09:00:00"),
            "boosted",
            quantity=5,
        ),
    ]
    provider = InMemoryPriceProvider(boosted_prices)
    engine = TradeUpEngine(sample_skins, provider)
    result = engine.evaluate_contract(
        _contract(sample_skins),
        fee_config=FeeConfig(rate=0.95),
        strategy=PriceSelectionStrategy(),
    )
    assert "Fees turn raw-positive EV into after-fee loss." in result.warning_flags
