from __future__ import annotations

from datetime import datetime, timedelta

from cs_tradeup.models.enums import Wear
from cs_tradeup.models.tradeup import ContractItem, TradeUpContract, TradeUpOutcome, TradeUpResult
from cs_tradeup.validation import assess_tradeup_quality


def _base_result(sample_skins) -> TradeUpResult:
    now = datetime.now()
    contract = TradeUpContract(
        items=tuple(
            ContractItem(
                skin=sample_skins[0],
                price=1.0,
                float_value=0.2,
                wear=Wear.FIELD_TESTED,
                source="test",
                timestamp=now,
                observation_count=2,
                quantity=5,
            )
            for _ in range(10)
        )
    )
    outcomes = (
        TradeUpOutcome(
            skin=sample_skins[4],
            probability=0.5,
            output_float=0.2,
            output_wear=Wear.FIELD_TESTED,
            price=12.0,
            raw_price=12.0,
            net_price_after_fee=10.2,
            price_source="test",
            latest_price_timestamp=now,
            price_observation_count=2,
            quantity=5,
        ),
        TradeUpOutcome(
            skin=sample_skins[5],
            probability=0.5,
            output_float=0.2,
            output_wear=Wear.FIELD_TESTED,
            price=12.0,
            raw_price=12.0,
            net_price_after_fee=10.2,
            price_source="test",
            latest_price_timestamp=now,
            price_observation_count=2,
            quantity=5,
        ),
    )
    return TradeUpResult(
        contract=contract,
        outcomes=outcomes,
        raw_expected_value=12.0,
        expected_value=10.2,
        raw_expected_profit=2.0,
        expected_profit=0.2,
        roi_percent=2.0,
        chance_to_profit=1.0,
        worst_case_value=10.2,
        best_case_value=10.2,
        worst_case_loss=0.0,
    )


def test_assess_tradeup_quality_marks_clean_tradeup_high_confidence(sample_skins):
    result = assess_tradeup_quality(
        _base_result(sample_skins),
        missing_wear_skins=set(),
        stale_after_hours=24,
        thin_quantity_threshold=2,
    )
    assert result.is_usable is True
    assert result.confidence_level == "high"
    assert result.confidence_score == 100


def test_assess_tradeup_quality_filters_stale_or_single_observation_tradeups(sample_skins):
    stale_result = _base_result(sample_skins)
    stale_item = stale_result.contract.items[0]
    stale_contract = TradeUpContract(
        items=(stale_item.__class__(
            skin=stale_item.skin,
            price=stale_item.price,
            float_value=stale_item.float_value,
            wear=stale_item.wear,
            source=stale_item.source,
            timestamp=datetime.now() - timedelta(hours=48),
            observation_count=1,
            quantity=5,
        ),) + stale_result.contract.items[1:]
    )
    stale_result = TradeUpResult(
        contract=stale_contract,
        outcomes=stale_result.outcomes,
        raw_expected_value=stale_result.raw_expected_value,
        expected_value=stale_result.expected_value,
        raw_expected_profit=stale_result.raw_expected_profit,
        expected_profit=stale_result.expected_profit,
        roi_percent=stale_result.roi_percent,
        chance_to_profit=stale_result.chance_to_profit,
        worst_case_value=stale_result.worst_case_value,
        best_case_value=stale_result.best_case_value,
        worst_case_loss=stale_result.worst_case_loss,
    )
    assessed = assess_tradeup_quality(
        stale_result,
        missing_wear_skins={"AWP | Overcast"},
        stale_after_hours=24,
        thin_quantity_threshold=2,
    )
    assert assessed.is_usable is False
    assert assessed.confidence_level == "low"
    assert any("stale" in flag.lower() for flag in assessed.quality_flags)
    assert any("single observation" in flag.lower() for flag in assessed.quality_flags)
    assert any("missing wear-specific prices" in flag.lower() for flag in assessed.quality_flags)
