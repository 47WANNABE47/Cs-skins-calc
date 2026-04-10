from __future__ import annotations

from pathlib import Path

from cs_tradeup.app import ScanOptions, TradeUpApp
from cs_tradeup.parsers.skin_parser import load_skins


def test_complete_metadata_dataset_is_larger_than_sample():
    repo_root = Path(__file__).resolve().parents[1]
    sample = load_skins(repo_root / "sample_data" / "skins.csv")
    complete = load_skins(repo_root / "sample_data" / "skins_complete.csv")
    canonical = load_skins(repo_root / "data" / "skins_metadata.csv")
    assert len(sample) == 12
    assert len(complete) > 1000
    assert len(canonical) == len(complete)
    assert {skin.rarity.value for skin in complete} >= {
        "Consumer Grade",
        "Industrial Grade",
        "Mil-Spec",
        "Restricted",
        "Classified",
        "Covert",
    }
    assert all(skin.market_name for skin in canonical)
    assert all(skin.output_group_key for skin in canonical)
    assert all(skin.collection_type for skin in canonical)


def test_app_strict_quality_filters_remove_noisy_sample_tradeups(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.import_skins(repo_root / "sample_data" / "skins.csv")
    app.import_prices(repo_root / "sample_data" / "prices.csv", format_hint="canonical-csv")
    scan_run = app.scan_tradeups(ScanOptions(max_combinations_per_rarity=20))
    assert scan_run.results == []
    assert scan_run.quality_summary.filtered_trades > 0
