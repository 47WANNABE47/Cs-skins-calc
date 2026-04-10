from __future__ import annotations

import pytest

from cs_tradeup.models.enums import Wear
from cs_tradeup.models.tradeup import ContractItem, FeeConfig, PriceSelectionStrategy, TradeUpContract
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.tradeups.engine import TradeUpEngine


def _build_contract(sample_skins) -> TradeUpContract:
    items = tuple(
        ContractItem(sample_skins[0], 1.2, 0.2, Wear.FIELD_TESTED, "seed")
        for _ in range(5)
    ) + tuple(
        ContractItem(sample_skins[2], 0.95, 0.2, Wear.FIELD_TESTED, "seed")
        for _ in range(5)
    )
    return TradeUpContract(items=items)


def test_mixed_collection_probabilities_sum_correctly(sample_skins, sample_prices):
    provider = InMemoryPriceProvider(sample_prices)
    engine = TradeUpEngine(sample_skins, provider)
    result = engine.evaluate_contract(
        _build_contract(sample_skins),
        fee_config=FeeConfig(),
        strategy=PriceSelectionStrategy(),
    )
    probabilities = {outcome.skin.full_name: outcome.probability for outcome in result.outcomes}
    assert probabilities["AWP | Overcast"] == pytest.approx(0.25)
    assert probabilities["USP-S | Signal"] == pytest.approx(0.25)
    assert probabilities["P250 | Undertow"] == pytest.approx(0.25)
    assert probabilities["FAMAS | Voltage"] == pytest.approx(0.25)


def test_invalid_mixed_rarity_contract_raises(sample_skins):
    items = (
        ContractItem(sample_skins[0], 1.2, 0.2, Wear.FIELD_TESTED, "seed"),
        ContractItem(sample_skins[4], 9.8, 0.2, Wear.FIELD_TESTED, "seed"),
    ) * 5
    contract = TradeUpContract(items=items)
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider([]))
    with pytest.raises(ValueError, match="same rarity"):
        engine.validate_contract(contract)


def test_contract_with_wrong_item_count_raises(sample_skins):
    with pytest.raises(ValueError, match="exactly 10"):
        TradeUpContract(
            items=tuple(ContractItem(sample_skins[0], 1.2, 0.2, Wear.FIELD_TESTED, "seed") for _ in range(9))
        )
