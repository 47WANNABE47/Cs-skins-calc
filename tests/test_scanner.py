from __future__ import annotations

import csv
from datetime import datetime

from cs_tradeup.ev.ranking import rank_tradeups
from cs_tradeup.cli.formatting import export_results
from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Rarity, Wear
from cs_tradeup.models.tradeup import FeeConfig, PriceSelectionStrategy
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.tradeups.engine import OpportunityScanner, ScannerFilters, TradeUpEngine


def test_scanner_respects_budget_and_returns_ranked_results(sample_skins, sample_prices):
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider(sample_prices))
    scanner = OpportunityScanner(engine)
    results = scanner.scan(
        strategy=PriceSelectionStrategy(),
        fee_config=FeeConfig(),
        filters=ScannerFilters(budget_cap=10.0),
        max_combinations_per_rarity=40,
    )
    assert results
    assert all(result.contract.total_cost <= 10.0 for result in results)
    ranked = rank_tradeups(results, "roi")
    assert ranked[0].roi_percent >= ranked[-1].roi_percent


def test_export_results_writes_csv(tmp_path, sample_skins, sample_prices):
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider(sample_prices))
    scanner = OpportunityScanner(engine)
    results = scanner.scan(
        strategy=PriceSelectionStrategy(),
        fee_config=FeeConfig(),
        filters=ScannerFilters(budget_cap=10.0),
        max_combinations_per_rarity=10,
    )
    target = tmp_path / "results.csv"
    export_results(target, results)
    with target.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    assert {"expected_value", "roi_percent", "chance_to_profit", "recipe", "outputs"} <= set(rows[0])


def test_scanner_can_filter_for_covert_output_tradeups():
    skins = [
        Skin("USP-S", "Briefing", Rarity.CLASSIFIED, "Gamma", 0.0, 0.7, True, False, True),
        Skin("M4A4", "Poly Mag", Rarity.CLASSIFIED, "Gamma", 0.0, 0.7, True, False, True),
        Skin("AK-47", "Dragonfire", Rarity.COVERT, "Gamma", 0.0, 0.7, True, False, False),
    ]
    ts = datetime.fromisoformat("2026-03-28T10:00:00")
    prices = [
        PriceEntry("USP-S | Briefing", "USP-S", "Briefing", Wear.FIELD_TESTED, 8.0, ts, "seed", quantity=5),
        PriceEntry("M4A4 | Poly Mag", "M4A4", "Poly Mag", Wear.FIELD_TESTED, 8.5, ts, "seed", quantity=5),
        PriceEntry("AK-47 | Dragonfire", "AK-47", "Dragonfire", Wear.FIELD_TESTED, 120.0, ts, "seed", quantity=5),
    ]
    engine = TradeUpEngine(skins, InMemoryPriceProvider(prices))
    scanner = OpportunityScanner(engine)
    results = scanner.scan(
        strategy=PriceSelectionStrategy(),
        fee_config=FeeConfig(),
        filters=ScannerFilters(rarity=Rarity.CLASSIFIED, target_rarity=Rarity.COVERT, budget_cap=90.0),
        max_combinations_per_rarity=10,
    )
    assert results
    assert all(result.contract.input_rarity == Rarity.CLASSIFIED for result in results)
    assert all(result.outcomes[0].skin.rarity == Rarity.COVERT for result in results)


def test_scanner_keeps_multiple_collections_in_candidate_pool():
    skins = [
        Skin("A1", "Cheap One", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("A2", "Cheap Two", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("A3", "Cheap Three", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("B1", "Mid One", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
        Skin("B2", "Mid Two", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
        Skin("B3", "Mid Three", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
        Skin("C1", "High One", Rarity.CLASSIFIED, "Charlie", 0.0, 0.7, True, False, True),
        Skin("C2", "High Two", Rarity.CLASSIFIED, "Charlie", 0.0, 0.7, True, False, True),
        Skin("C3", "High Three", Rarity.CLASSIFIED, "Charlie", 0.0, 0.7, True, False, True),
        Skin("AK-47", "Alpha Red", Rarity.COVERT, "Alpha", 0.0, 0.7, True, False, False),
        Skin("M4A4", "Bravo Red", Rarity.COVERT, "Bravo", 0.0, 0.7, True, False, False),
        Skin("AWP", "Charlie Red", Rarity.COVERT, "Charlie", 0.0, 0.7, True, False, False),
    ]
    ts = datetime.fromisoformat("2026-03-28T10:00:00")
    prices = [
        PriceEntry("A1 | Cheap One", "A1", "Cheap One", Wear.FIELD_TESTED, 1.0, ts, "seed", quantity=5),
        PriceEntry("A2 | Cheap Two", "A2", "Cheap Two", Wear.FIELD_TESTED, 1.1, ts, "seed", quantity=5),
        PriceEntry("A3 | Cheap Three", "A3", "Cheap Three", Wear.FIELD_TESTED, 1.2, ts, "seed", quantity=5),
        PriceEntry("B1 | Mid One", "B1", "Mid One", Wear.FIELD_TESTED, 2.0, ts, "seed", quantity=5),
        PriceEntry("B2 | Mid Two", "B2", "Mid Two", Wear.FIELD_TESTED, 2.1, ts, "seed", quantity=5),
        PriceEntry("B3 | Mid Three", "B3", "Mid Three", Wear.FIELD_TESTED, 2.2, ts, "seed", quantity=5),
        PriceEntry("C1 | High One", "C1", "High One", Wear.FIELD_TESTED, 3.0, ts, "seed", quantity=5),
        PriceEntry("C2 | High Two", "C2", "High Two", Wear.FIELD_TESTED, 3.1, ts, "seed", quantity=5),
        PriceEntry("C3 | High Three", "C3", "High Three", Wear.FIELD_TESTED, 3.2, ts, "seed", quantity=5),
        PriceEntry("AK-47 | Alpha Red", "AK-47", "Alpha Red", Wear.FIELD_TESTED, 25.0, ts, "seed", quantity=5),
        PriceEntry("M4A4 | Bravo Red", "M4A4", "Bravo Red", Wear.FIELD_TESTED, 25.0, ts, "seed", quantity=5),
        PriceEntry("AWP | Charlie Red", "AWP", "Charlie Red", Wear.FIELD_TESTED, 25.0, ts, "seed", quantity=5),
    ]
    engine = TradeUpEngine(skins, InMemoryPriceProvider(prices))
    scanner = OpportunityScanner(engine)
    results = scanner.scan(
        strategy=PriceSelectionStrategy(),
        fee_config=FeeConfig(),
        filters=ScannerFilters(rarity=Rarity.CLASSIFIED),
        max_combinations_per_rarity=60,
    )
    collections_seen = {collection for result in results for collection in set(result.contract.collections)}
    assert {"Alpha", "Bravo", "Charlie"} <= collections_seen


def test_scanner_keeps_blue_tier_collections_visible_under_combo_limit():
    skins = [
        Skin("A1", "Blue One", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
        Skin("B1", "Blue Two", Rarity.MIL_SPEC, "Bravo", 0.0, 0.7, True, False, True),
        Skin("C1", "Blue Three", Rarity.MIL_SPEC, "Charlie", 0.0, 0.7, True, False, True),
        Skin("D1", "Blue Four", Rarity.MIL_SPEC, "Delta", 0.0, 0.7, True, False, True),
        Skin("AR", "Alpha Pink", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, False),
        Skin("BR", "Bravo Pink", Rarity.RESTRICTED, "Bravo", 0.0, 0.7, True, False, False),
        Skin("CR", "Charlie Pink", Rarity.RESTRICTED, "Charlie", 0.0, 0.7, True, False, False),
        Skin("DR", "Delta Pink", Rarity.RESTRICTED, "Delta", 0.0, 0.7, True, False, False),
    ]
    ts = datetime.fromisoformat("2026-03-28T10:00:00")
    prices = [
        PriceEntry("A1 | Blue One", "A1", "Blue One", Wear.FIELD_TESTED, 1.0, ts, "seed", quantity=5),
        PriceEntry("B1 | Blue Two", "B1", "Blue Two", Wear.FIELD_TESTED, 1.1, ts, "seed", quantity=5),
        PriceEntry("C1 | Blue Three", "C1", "Blue Three", Wear.FIELD_TESTED, 1.2, ts, "seed", quantity=5),
        PriceEntry("D1 | Blue Four", "D1", "Blue Four", Wear.FIELD_TESTED, 1.3, ts, "seed", quantity=5),
        PriceEntry("AR | Alpha Pink", "AR", "Alpha Pink", Wear.FIELD_TESTED, 12.0, ts, "seed", quantity=5),
        PriceEntry("BR | Bravo Pink", "BR", "Bravo Pink", Wear.FIELD_TESTED, 12.0, ts, "seed", quantity=5),
        PriceEntry("CR | Charlie Pink", "CR", "Charlie Pink", Wear.FIELD_TESTED, 12.0, ts, "seed", quantity=5),
        PriceEntry("DR | Delta Pink", "DR", "Delta Pink", Wear.FIELD_TESTED, 12.0, ts, "seed", quantity=5),
    ]
    engine = TradeUpEngine(skins, InMemoryPriceProvider(prices))
    scanner = OpportunityScanner(engine)
    results = scanner.scan(
        strategy=PriceSelectionStrategy(),
        fee_config=FeeConfig(),
        filters=ScannerFilters(rarity=Rarity.MIL_SPEC),
        max_combinations_per_rarity=8,
    )

    collections_seen = {collection for result in results for collection in set(result.contract.collections)}
    assert {"Alpha", "Bravo", "Charlie", "Delta"} <= collections_seen


def test_generate_candidates_uses_more_than_primary_cheapest_items():
    skins = [
        Skin("A1", "Alpha One", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("A2", "Alpha Two", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("A3", "Alpha Three", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("B1", "Bravo One", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
        Skin("B2", "Bravo Two", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
        Skin("B3", "Bravo Three", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
        Skin("AR", "Alpha Red", Rarity.COVERT, "Alpha", 0.0, 0.7, True, False, False),
        Skin("BR", "Bravo Red", Rarity.COVERT, "Bravo", 0.0, 0.7, True, False, False),
    ]
    ts = datetime.fromisoformat("2026-03-28T10:00:00")
    prices = [
        PriceEntry("A1 | Alpha One", "A1", "Alpha One", Wear.FIELD_TESTED, 1.0, ts, "seed", quantity=5),
        PriceEntry("A2 | Alpha Two", "A2", "Alpha Two", Wear.FIELD_TESTED, 1.1, ts, "seed", quantity=5),
        PriceEntry("A3 | Alpha Three", "A3", "Alpha Three", Wear.FIELD_TESTED, 1.2, ts, "seed", quantity=5),
        PriceEntry("B1 | Bravo One", "B1", "Bravo One", Wear.FIELD_TESTED, 1.3, ts, "seed", quantity=5),
        PriceEntry("B2 | Bravo Two", "B2", "Bravo Two", Wear.FIELD_TESTED, 1.4, ts, "seed", quantity=5),
        PriceEntry("B3 | Bravo Three", "B3", "Bravo Three", Wear.FIELD_TESTED, 1.5, ts, "seed", quantity=5),
        PriceEntry("AR | Alpha Red", "AR", "Alpha Red", Wear.FIELD_TESTED, 22.0, ts, "seed", quantity=5),
        PriceEntry("BR | Bravo Red", "BR", "Bravo Red", Wear.FIELD_TESTED, 23.0, ts, "seed", quantity=5),
    ]
    engine = TradeUpEngine(skins, InMemoryPriceProvider(prices))
    scanner = OpportunityScanner(engine)

    candidates = scanner.generate_candidates(
        strategy=PriceSelectionStrategy(),
        filters=ScannerFilters(rarity=Rarity.CLASSIFIED),
        max_combinations_per_rarity=30,
    )

    recipe_skin_sets = {
        tuple(sorted({item.skin.full_name for item in contract.items}))
        for contract in candidates
    }

    assert any("A2 | Alpha Two" in recipe for recipe in recipe_skin_sets)
    assert any("B2 | Bravo Two" in recipe for recipe in recipe_skin_sets)
    assert len(recipe_skin_sets) >= 8
