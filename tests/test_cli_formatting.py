from __future__ import annotations

from datetime import datetime

from cs_tradeup.cli.formatting import results_to_csv_text
from cs_tradeup.models.enums import Wear
from cs_tradeup.models.tradeup import ContractItem, TradeUpContract, TradeUpOutcome, TradeUpResult


def test_results_to_csv_text_returns_csv_without_closed_buffer(sample_skins):
    timestamp = datetime.fromisoformat("2026-04-03T20:00:00")
    contract = TradeUpContract(
        items=tuple(
            ContractItem(
                skin=sample_skins[0],
                price=1.25,
                float_value=0.22,
                wear=Wear.FIELD_TESTED,
                source="steam",
                timestamp=timestamp,
            )
            for _ in range(10)
        )
    )
    outcome = TradeUpOutcome(
        skin=sample_skins[4],
        probability=1.0,
        output_float=0.18,
        output_wear=Wear.FIELD_TESTED,
        price=8.5,
        raw_price=8.5,
        net_price_after_fee=7.22,
        price_source="steam",
        latest_price_timestamp=timestamp,
        price_observation_count=3,
        quantity=7,
    )
    result = TradeUpResult(
        contract=contract,
        outcomes=(outcome,),
        raw_expected_value=8.5,
        expected_value=7.22,
        raw_expected_profit=-4.0,
        expected_profit=-5.28,
        roi_percent=-42.24,
        chance_to_profit=0.0,
        worst_case_value=7.22,
        best_case_value=7.22,
        worst_case_loss=5.28,
        confidence_score=82,
        confidence_level="high",
        is_usable=True,
    )

    csv_text = results_to_csv_text([result])

    assert csv_text.startswith("id,mode,input_rarity")
    assert "AK-47 | Foundation [Field-Tested] @1.25" in csv_text
    assert "AWP | Overcast [Field-Tested] p=1.0000 net=7.22" in csv_text
