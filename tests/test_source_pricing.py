from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from cs_tradeup.app import ScanOptions, TradeUpApp
from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import PriceAggregation, Rarity, Wear
from cs_tradeup.pricing.enrichment import PriceCleaningConfig, validate_and_clean_prices
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.validation import validate_price_data


def test_in_memory_price_provider_supports_source_specific_aggregation():
    ts = datetime(2026, 4, 2, 12, 0, tzinfo=timezone.utc)
    entries = [
        PriceEntry("AK-47 | Slate", "AK-47", "Slate", Wear.FIELD_TESTED, 1.10, ts, "steam", quantity=20, currency="EUR"),
        PriceEntry("AK-47 | Slate", "AK-47", "Slate", Wear.FIELD_TESTED, 1.35, ts, "skinport", quantity=8, currency="EUR"),
        PriceEntry("AK-47 | Slate", "AK-47", "Slate", Wear.FIELD_TESTED, 1.25, ts, "manual", quantity=1, currency="EUR"),
    ]
    provider = InMemoryPriceProvider(entries)

    steam_only = provider.get_price(
        weapon_name="AK-47",
        skin_name="Slate",
        wear=Wear.FIELD_TESTED,
        stattrak=False,
        souvenir=False,
        strategy=type("Strategy", (), {"aggregation": PriceAggregation.STEAM_ONLY, "source_priority": ()})(),
    )
    skinport_only = provider.get_price(
        weapon_name="AK-47",
        skin_name="Slate",
        wear=Wear.FIELD_TESTED,
        stattrak=False,
        souvenir=False,
        strategy=type("Strategy", (), {"aggregation": PriceAggregation.SKINPORT_ONLY, "source_priority": ()})(),
    )
    priority = provider.get_price(
        weapon_name="AK-47",
        skin_name="Slate",
        wear=Wear.FIELD_TESTED,
        stattrak=False,
        souvenir=False,
        strategy=type("Strategy", (), {"aggregation": PriceAggregation.SOURCE_PRIORITY, "source_priority": ("steam", "skinport")})(),
    )

    assert steam_only is not None and steam_only.price == 1.10 and steam_only.source == "steam"
    assert skinport_only is not None and skinport_only.price == 1.35 and skinport_only.source == "skinport"
    assert priority is not None and priority.source == "steam"


def test_app_scan_tradeups_reports_performance_metrics(tmp_path: Path):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.import_prices(repo_root / "sample_data" / "prices.csv", format_hint="canonical-csv")

    run = app.scan_tradeups(ScanOptions(aggregation=PriceAggregation.LOWEST, relaxed_quality_filters=True))

    assert run.performance["total_duration_seconds"] >= 0
    assert run.performance["scan_duration_seconds"] >= 0
    assert run.performance["candidate_tradeups_generated"] >= 0
    assert run.performance["verified_results"] >= 0
    assert run.performance["flagged_results"] >= 0
    assert "performance" in run.report.options


def test_app_refresh_prices_supports_multiple_sources(tmp_path: Path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")

    class _FakeProvider:
        def __init__(self, entry: PriceEntry):
            self.entry = entry

        def fetch_prices_for_market_hash_names(self, market_hash_names):
            return [self.entry] if market_hash_names else []

    def fake_builder(**kwargs):
        source = kwargs["source"]
        timestamp = datetime(2026, 4, 2, 12, 0, tzinfo=timezone.utc)
        if source == "steam":
            return _FakeProvider(
                PriceEntry(
                    market_name="AK-47 | Foundation",
                    weapon_name="AK-47",
                    skin_name="Foundation",
                    wear=Wear.FIELD_TESTED,
                    price=1.15,
                    timestamp=timestamp,
                    source="steam",
                    quantity=21,
                    currency="EUR",
                    market_hash_name="AK-47 | Foundation (Field-Tested)",
                )
            )
        return _FakeProvider(
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=1.25,
                timestamp=timestamp,
                source="skinport",
                quantity=9,
                currency="EUR",
                market_hash_name="AK-47 | Foundation (Field-Tested)",
            )
        )

    monkeypatch.setattr("cs_tradeup.app._build_external_price_provider", fake_builder)

    report = app.refresh_prices(sources=("steam", "skinport"), limit_market_hash_names=1, incremental_after_hours=None)

    stored_sources = {entry.source for entry in app.store.load_prices()}
    assert {"steam", "skinport"} <= stored_sources
    assert len(report.summaries) == 2
    assert app.store.load_refresh_stats()["sources"]["steam"]["fetched_rows"] == 1


def test_coverage_report_shows_stale_dropoff_and_priority_targets(tmp_path: Path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("A1", "Alpha One", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
            Skin("AR", "Alpha Pink", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, False),
        ]
    )
    stale_ts = datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc)
    app.store.save_prices(
        [
            PriceEntry(
                market_name="A1 | Alpha One",
                weapon_name="A1",
                skin_name="Alpha One",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=stale_ts,
                source="steam",
                currency="EUR",
                market_hash_name="A1 | Alpha One (Field-Tested)",
            ),
            PriceEntry(
                market_name="AR | Alpha Pink",
                weapon_name="AR",
                skin_name="Alpha Pink",
                wear=Wear.FIELD_TESTED,
                price=7.0,
                timestamp=datetime(2026, 4, 4, 12, 0, tzinfo=timezone.utc),
                source="steam",
                currency="EUR",
                market_hash_name="AR | Alpha Pink (Field-Tested)",
            ),
        ]
    )

    report = app.coverage_report()

    assert report["global"]["total_tradeup_eligible_skins"] == 1
    assert report["global"]["usable_priced_skins"] == 0
    assert report["pipeline"]["rejected_reason_counts"]["stale price"] >= 1
    assert report["priority_targets"]
    assert "Alpha" in report["priority_targets"][0]["reasons"][0]


def test_repair_coverage_preview_only_targets_scan_blockers(tmp_path: Path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("A1", "Alpha One", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
            Skin("A2", "Alpha Two", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
            Skin("AR", "Alpha Pink", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, False),
        ]
    )

    report = app.repair_coverage(preview_only=True, limit_market_hash_names=5)

    assert report["preview_only"] is True
    assert report["requested_market_hash_names"] > 0
    assert any("Alpha" in target for target in report["market_hash_names"])


def test_source_aware_freshness_keeps_skinport_fallback_longer(tmp_path: Path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("A1", "Alpha One", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
            Skin("AR", "Alpha Pink", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, False),
        ]
    )
    now = datetime.now(timezone.utc)
    app.store.save_prices(
        [
            PriceEntry(
                market_name="A1 | Alpha One",
                weapon_name="A1",
                skin_name="Alpha One",
                wear=Wear.FIELD_TESTED,
                price=1.1,
                timestamp=now.replace(hour=now.hour),
                source="steam",
                currency="EUR",
                market_hash_name="A1 | Alpha One (Field-Tested)",
            ),
            PriceEntry(
                market_name="A1 | Alpha One",
                weapon_name="A1",
                skin_name="Alpha One",
                wear=Wear.MINIMAL_WEAR,
                price=1.2,
                timestamp=now - timedelta(hours=48),
                source="skinport",
                currency="EUR",
                market_hash_name="A1 | Alpha One (Minimal Wear)",
            ),
            PriceEntry(
                market_name="A1 | Alpha One",
                weapon_name="A1",
                skin_name="Alpha One",
                wear=Wear.BATTLE_SCARRED,
                price=1.0,
                timestamp=now - timedelta(hours=48),
                source="steam",
                currency="EUR",
                market_hash_name="A1 | Alpha One (Battle-Scarred)",
            ),
        ]
    )

    dataset = validate_and_clean_prices(
        app.load_active_skins(),
        app.store.load_prices(),
        config=PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False),
    )

    kept_sources = {(entry.source, entry.wear.value) for entry in dataset.cleaned_entries}
    assert ("skinport", "Minimal Wear") in kept_sources
    assert ("steam", "Battle-Scarred") not in kept_sources
    assert dataset.summary.rejected_reason_counts["stale price"] == 1


def test_validate_price_data_reports_source_specific_staleness():
    now = datetime.now(timezone.utc)
    skins = [
        Skin("A1", "Alpha One", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
    ]
    prices = [
        PriceEntry(
            market_name="A1 | Alpha One",
            weapon_name="A1",
            skin_name="Alpha One",
            wear=Wear.FIELD_TESTED,
            price=1.1,
            timestamp=now - timedelta(hours=48),
            source="steam",
            currency="EUR",
        ),
        PriceEntry(
            market_name="A1 | Alpha One",
            weapon_name="A1",
            skin_name="Alpha One",
            wear=Wear.MINIMAL_WEAR,
            price=1.2,
            timestamp=now - timedelta(hours=48),
            source="skinport",
            currency="EUR",
        ),
    ]

    report = validate_price_data(skins, prices, stale_after_hours=24, thin_quantity_threshold=1)

    warning_text = "\n".join(report.warnings)
    assert "Stale prices for A1 | Alpha One [Field-Tested]" in warning_text
    assert "source=steam" in warning_text
    assert "Stale prices for A1 | Alpha One [Minimal Wear]" not in warning_text


def test_repair_stale_coverage_preview_only_targets_stale_blockers(tmp_path: Path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("A1", "Alpha One", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
            Skin("AR", "Alpha Pink", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, False),
        ]
    )
    app.store.save_prices(
        [
            PriceEntry(
                market_name="A1 | Alpha One",
                weapon_name="A1",
                skin_name="Alpha One",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc),
                source="skinport",
                currency="EUR",
                market_hash_name="A1 | Alpha One (Field-Tested)",
            )
        ]
    )

    report = app.repair_stale_coverage(preview_only=True, limit_market_hash_names=5)

    assert report["mode"] == "stale"
    assert report["preview_only"] is True
    assert report["requested_market_hash_names"] > 0
