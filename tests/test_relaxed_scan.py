from __future__ import annotations

from pathlib import Path

from cs_tradeup.app import ScanOptions, TradeUpApp


def test_relaxed_scan_surfaces_candidates_that_strict_scan_filters_out(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.import_prices(repo_root / "sample_data" / "prices.csv", format_hint="canonical-csv")

    strict = app.scan_tradeups(ScanOptions(max_combinations_per_rarity=20))
    relaxed = app.scan_tradeups(
        ScanOptions(
            max_combinations_per_rarity=20,
            relaxed_quality_filters=True,
            require_full_wear=False,
            max_price_age_hours=None,
        )
    )

    assert strict.results == []
    assert relaxed.results
    assert relaxed.quality_summary.total_trades_found >= len(relaxed.results)
