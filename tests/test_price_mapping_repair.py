from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from cs_tradeup.app import TradeUpApp
from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear
from cs_tradeup.pricing.enrichment import PriceCleaningConfig


def test_app_price_debug_report_includes_mapping_and_duplicate_sections(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    timestamp = datetime(2026, 4, 3, 12, 0, tzinfo=timezone.utc)
    entry = PriceEntry(
        market_name="AK-47 | Foundation",
        weapon_name="AK-47",
        skin_name="Foundation",
        wear=Wear.FIELD_TESTED,
        price=1.25,
        timestamp=timestamp,
        source="manual",
        quantity=3,
        currency="EUR",
    )
    app.store.save_prices([entry, entry])

    report = app.price_debug_report(PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False))

    assert report["duplicate_rows"] >= 1
    assert report["mapping_preview"]
    assert report["reprocessed_summary"]["mapping_examples"]


def test_app_price_debug_report_handles_empty_price_store(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")

    report = app.price_debug_report(PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False))

    assert report["raw_rows"] == 0
    assert report["mapping_preview"] == []
    assert report["reprocessed_summary"] is None


def test_app_repair_price_mappings_rebuilds_market_hash_names(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.store.save_prices(
        [
            PriceEntry(
                market_name="StatTrak™ AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=3.5,
                timestamp=datetime(2026, 4, 3, 12, 0, tzinfo=timezone.utc),
                source="manual",
                quantity=5,
                stattrak=True,
                souvenir=False,
                currency="EUR",
            )
        ]
    )

    report = app.repair_price_mappings(preview_only=False)
    repaired = app.store.load_prices()

    assert report["after_rows"] == 1
    assert repaired[0].market_hash_name == "StatTrak™ AK-47 | Foundation (Field-Tested)"
    assert repaired[0].stattrak is True


def test_optimize_workspace_storage_compacts_json_and_removes_temp_artifacts(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.store.save_refresh_stats({"updated_at": "2026-04-03T12:00:00", "sources": {"skinport": {"rows": 10}}})
    cache_dir = tmp_path / ".cs_tradeup_cache"
    cache_dir.mkdir(exist_ok=True)
    cache_file = cache_dir / "steam_prices.json"
    cache_file.write_text('{\n  "a": 1,\n  "b": 2\n}\n', encoding="utf-8")
    temp_dir = tmp_path / ".tmp_test_runs"
    temp_dir.mkdir()
    (temp_dir / "junk.txt").write_text("temporary", encoding="utf-8")

    report = app.optimize_workspace_storage()

    assert report["bytes_saved_by_compaction"] > 0
    assert report["bytes_freed_by_cleanup"] > 0
    assert any(path.endswith("steam_prices.json") for path in report["compacted_files"])
    assert any(item["path"] == ".tmp_test_runs" for item in report["removed_paths"])
    assert cache_file.read_text(encoding="utf-8") == '{"a":1,"b":2}'
    assert not temp_dir.exists()
