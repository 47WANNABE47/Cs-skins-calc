from __future__ import annotations

from datetime import datetime
from pathlib import Path

from cs_tradeup.app import ScanOptions, TradeUpApp
from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Rarity, Wear


def test_diagnose_scan_reports_missing_metadata(tmp_path):
    app = TradeUpApp(tmp_path)
    diagnostics = app.diagnose_scan(ScanOptions())
    assert diagnostics.blocker_counts["metadata_not_loaded"] == 1
    assert diagnostics.metadata_loaded is False


def test_diagnose_scan_reports_unmatched_names(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.store.append_prices(
        [
            PriceEntry(
                market_name="AK-47 | Does Not Exist",
                weapon_name="AK-47",
                skin_name="Does Not Exist",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            )
        ]
    )
    diagnostics = app.diagnose_scan(ScanOptions())
    assert diagnostics.unmatched_price_rows == 1
    assert diagnostics.blocker_counts["price_rows_not_matching_metadata"] == 1
    assert diagnostics.examples.unmatched_skin_names == ("AK-47 | Does Not Exist",)


def test_diagnose_scan_reports_stale_prices_excluded(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.store.append_prices(
        [
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=datetime.fromisoformat("2026-03-20T10:00:00"),
                source="manual",
                quantity=5,
            ),
            PriceEntry(
                market_name="M4A4 | Mainframe",
                weapon_name="M4A4",
                skin_name="Mainframe",
                wear=Wear.FIELD_TESTED,
                price=1.1,
                timestamp=datetime.fromisoformat("2026-03-28T10:00:00"),
                source="manual",
                quantity=5,
            ),
        ]
    )
    diagnostics = app.diagnose_scan(ScanOptions(max_price_age_hours=24))
    assert diagnostics.stale_prices_excluded == 1
    assert diagnostics.blocker_counts["stale_prices_excluded"] == 1


def test_diagnose_scan_reports_missing_output_prices(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.store.append_prices(
        [
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            ),
            PriceEntry(
                market_name="M4A4 | Mainframe",
                weapon_name="M4A4",
                skin_name="Mainframe",
                wear=Wear.FIELD_TESTED,
                price=1.1,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            ),
        ]
    )
    diagnostics = app.diagnose_scan(ScanOptions())
    assert diagnostics.missing_output_prices > 0
    assert diagnostics.examples.missing_output_price_skins


def test_diagnose_scan_reports_default_backend_filter_fallout(tmp_path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.import_prices(repo_root / "sample_data" / "prices.csv", format_hint="canonical-csv")
    diagnostics = app.diagnose_scan(ScanOptions(max_combinations_per_rarity=20))
    assert diagnostics.raw_possible_tradeups > 0
    assert diagnostics.filtered_tradeups == 0
    assert diagnostics.removed_by_quality_filters > 0
    assert diagnostics.all_candidates_filtered_by_default_rules is True


def test_diagnose_scan_scopes_missing_output_examples_to_selected_transition(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("USP-S", "Briefing", Rarity.CLASSIFIED, "Gamma", 0.0, 0.7, True, False, True),
            Skin("M4A4", "Poly Mag", Rarity.CLASSIFIED, "Gamma", 0.0, 0.7, True, False, True),
            Skin("AK-47", "Dragonfire", Rarity.COVERT, "Gamma", 0.0, 0.7, True, False, False),
            Skin("Glock-18", "Fadeout", Rarity.CLASSIFIED, "Delta", 0.0, 0.7, True, False, True),
            Skin("AWP", "Nightfall", Rarity.COVERT, "Delta", 0.0, 0.7, True, False, False),
        ]
    )
    app.store.append_prices(
        [
            PriceEntry(
                market_name="USP-S | Briefing",
                weapon_name="USP-S",
                skin_name="Briefing",
                wear=Wear.FIELD_TESTED,
                price=8.0,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            ),
            PriceEntry(
                market_name="M4A4 | Poly Mag",
                weapon_name="M4A4",
                skin_name="Poly Mag",
                wear=Wear.FIELD_TESTED,
                price=8.2,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            ),
            PriceEntry(
                market_name="Glock-18 | Fadeout",
                weapon_name="Glock-18",
                skin_name="Fadeout",
                wear=Wear.FIELD_TESTED,
                price=7.0,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            ),
        ]
    )

    diagnostics = app.diagnose_scan(ScanOptions(rarity=Rarity.CLASSIFIED, target_rarity=Rarity.COVERT, collection="Gamma"))

    assert diagnostics.collections_with_valid_rarity_transitions == 1
    assert diagnostics.examples.collections_missing_outputs == ("Gamma",)
    assert diagnostics.examples.missing_output_price_skins == ("AK-47 | Dragonfire",)


def test_diagnose_scan_reports_collection_level_inclusion_reasons(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("A1", "Blue One", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
            Skin("B1", "Blue Two", Rarity.MIL_SPEC, "Bravo", 0.0, 0.7, True, False, True),
            Skin("AR", "Alpha Pink", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, False),
            Skin("BR", "Bravo Pink", Rarity.RESTRICTED, "Bravo", 0.0, 0.7, True, False, False),
        ]
    )
    app.store.append_prices(
        [
            PriceEntry(
                market_name="A1 | Blue One",
                weapon_name="A1",
                skin_name="Blue One",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            ),
            PriceEntry(
                market_name="AR | Alpha Pink",
                weapon_name="AR",
                skin_name="Alpha Pink",
                wear=Wear.FIELD_TESTED,
                price=9.0,
                timestamp=datetime.fromisoformat("2026-03-28T12:00:00"),
                source="manual",
                quantity=5,
            ),
        ]
    )

    diagnostics = app.diagnose_scan(ScanOptions(rarity=Rarity.MIL_SPEC, max_combinations_per_rarity=8))
    rows = {row.collection: row for row in diagnostics.collection_diagnostics}

    assert rows["Alpha"].status == "Included"
    assert rows["Alpha"].candidate_tradeups > 0
    assert rows["Bravo"].status == "Excluded"
    assert rows["Bravo"].reason == "No priced inputs"


def test_scan_tradeups_reports_duplicate_collapse_and_selection_reasons(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("A1", "Alpha One", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
            Skin("A2", "Alpha Two", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
            Skin("A3", "Alpha Three", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
            Skin("B1", "Bravo One", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
            Skin("B2", "Bravo Two", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
            Skin("B3", "Bravo Three", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
            Skin("AR", "Alpha Red", Rarity.COVERT, "Alpha", 0.0, 0.7, True, False, False),
            Skin("BR", "Bravo Red", Rarity.COVERT, "Bravo", 0.0, 0.7, True, False, False),
        ]
    )
    ts = datetime.fromisoformat("2026-03-28T12:00:00")
    app.store.append_prices(
        [
            PriceEntry("A1 | Alpha One", "A1", "Alpha One", Wear.FIELD_TESTED, 1.0, ts, "manual", quantity=5),
            PriceEntry("A2 | Alpha Two", "A2", "Alpha Two", Wear.FIELD_TESTED, 1.02, ts, "manual", quantity=5),
            PriceEntry("A3 | Alpha Three", "A3", "Alpha Three", Wear.FIELD_TESTED, 1.04, ts, "manual", quantity=5),
            PriceEntry("B1 | Bravo One", "B1", "Bravo One", Wear.FIELD_TESTED, 1.06, ts, "manual", quantity=5),
            PriceEntry("B2 | Bravo Two", "B2", "Bravo Two", Wear.FIELD_TESTED, 1.08, ts, "manual", quantity=5),
            PriceEntry("B3 | Bravo Three", "B3", "Bravo Three", Wear.FIELD_TESTED, 1.1, ts, "manual", quantity=5),
            PriceEntry("AR | Alpha Red", "AR", "Alpha Red", Wear.FIELD_TESTED, 24.0, ts, "manual", quantity=5),
            PriceEntry("BR | Bravo Red", "BR", "Bravo Red", Wear.FIELD_TESTED, 24.0, ts, "manual", quantity=5),
        ]
    )

    scan_run = app.scan_tradeups(
        ScanOptions(
            rarity=Rarity.CLASSIFIED,
            target_rarity=Rarity.COVERT,
            max_combinations_per_rarity=60,
            relaxed_quality_filters=True,
        )
    )

    assert scan_run.performance["candidate_contracts_generated"] >= len(scan_run.results)
    assert scan_run.diagnostics.pre_display_tradeups >= len(scan_run.results)
    assert scan_run.diagnostics.duplicate_tradeups_removed + scan_run.diagnostics.near_duplicate_tradeups_removed > 0
    assert scan_run.diagnostics.most_repeated_input_skins
    assert any("Validated before display." in reason for reason in scan_run.diagnostics.kept_reasons)
