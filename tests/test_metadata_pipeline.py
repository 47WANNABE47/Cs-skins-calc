from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from cs_tradeup.app import ScanOptions, TradeUpApp
from cs_tradeup.metadata import load_metadata, validate_metadata
from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Rarity, Wear
from cs_tradeup.models.tradeup import ContractItem, FeeConfig, PriceSelectionStrategy, TradeUpContract, TradeUpMode
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.tradeups.engine import TradeUpEngine


def test_canonical_metadata_parser_loads_extended_fields():
    repo_root = Path(__file__).resolve().parents[1]
    skins = load_metadata(repo_root / "data" / "skins_metadata.csv")
    first = skins[0]
    assert first.market_name
    assert first.collection_type in {"case", "collection", "limited", "other"}
    assert first.output_group_key
    assert first.normal_compatible is True
    assert all(skin.collection for skin in skins)


def test_validate_metadata_flags_missing_output_mapping(tmp_path):
    metadata_path = tmp_path / "broken_metadata.csv"
    metadata_path.write_text(
        "\n".join(
            [
                "market_name,weapon_name,skin_name,rarity,collection_name,collection_type,float_min,float_max,tradeup_eligible,next_rarity,normal_compatible,stattrak_compatible,souvenir_compatible,output_group_key",
                "AK-47 | Foundation,AK-47,Foundation,Mil-Spec,Alpha,case,0.00,0.70,true,Restricted,true,true,false,Alpha",
            ]
        ),
        encoding="utf-8",
    )
    report = validate_metadata(load_metadata(metadata_path))
    assert report.total_skins == 1
    assert report.tradeup_eligible_skins == 1
    assert report.missing_mappings


def test_output_mapping_generation_uses_output_group_key():
    ts = datetime.fromisoformat("2026-03-28T12:00:00")
    skins = [
        Skin("AK-47", "Foundation", Rarity.MIL_SPEC, "Alpha-A", 0.0, 0.7, True, False, True, output_group_key="Alpha"),
        Skin("M4A4", "Mainframe", Rarity.MIL_SPEC, "Alpha-B", 0.05, 0.8, True, False, True, output_group_key="Alpha"),
        Skin("AWP", "Overcast", Rarity.RESTRICTED, "Alpha-A", 0.0, 0.5, True, False, True, output_group_key="Alpha"),
        Skin("USP-S", "Signal", Rarity.RESTRICTED, "Alpha-B", 0.06, 0.8, True, False, True, output_group_key="Alpha"),
    ]
    prices = [
        PriceEntry("AK-47 | Foundation", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.0, ts, "seed", quantity=3),
        PriceEntry("M4A4 | Mainframe", "M4A4", "Mainframe", Wear.FIELD_TESTED, 1.1, ts, "seed", quantity=3),
        PriceEntry("AWP | Overcast", "AWP", "Overcast", Wear.MINIMAL_WEAR, 8.0, ts, "seed", quantity=3),
        PriceEntry("USP-S | Signal", "USP-S", "Signal", Wear.FIELD_TESTED, 6.0, ts, "seed", quantity=3),
    ]
    engine = TradeUpEngine(skins, InMemoryPriceProvider(prices))
    contract = TradeUpContract(
        items=tuple(
            [ContractItem(skins[0], 1.0, 0.20, Wear.FIELD_TESTED, "seed", ts, 3, 3)] * 5
            + [ContractItem(skins[1], 1.1, 0.20, Wear.FIELD_TESTED, "seed", ts, 3, 3)] * 5
        ),
        mode=TradeUpMode.NORMAL,
    )
    outcomes = engine.get_possible_outcomes(
        contract,
        fee_config=FeeConfig(rate=0.0),
        strategy=PriceSelectionStrategy(),
    )
    assert len(outcomes) == 2
    assert {outcome.skin.skin_name for outcome in outcomes} == {"Overcast", "Signal"}
    assert sum(outcome.probability for outcome in outcomes) == pytest.approx(1.0)


def test_scan_tradeups_raises_clear_error_when_metadata_missing(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.import_prices(repo_root / "sample_data" / "prices.csv", format_hint="canonical-csv")
    with pytest.raises(RuntimeError, match="No metadata loaded"):
        app.scan_tradeups(ScanOptions(max_combinations_per_rarity=20))
