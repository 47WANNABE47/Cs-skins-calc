from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear
from cs_tradeup.models.tradeup import ContractItem, FeeConfig, PriceSelectionStrategy, TradeUpContract
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.reporting import build_scan_report, export_scan_report
from cs_tradeup.tradeups.engine import OpportunityScanner, ScannerFilters, TradeUpEngine
from cs_tradeup.validation import ScanQualitySummary, validate_price_data, validate_scan_results


def test_validate_price_data_reports_missing_wears_and_thin_data(sample_skins, sample_prices):
    report = validate_price_data(sample_skins, sample_prices, stale_after_hours=72, thin_quantity_threshold=2)
    assert any("Missing wear-specific prices for AK-47 | Foundation" in warning for warning in report.warnings)
    assert any("Thin data for AK-47 | Foundation [Field-Tested]" in warning for warning in report.warnings)


def test_scan_report_exports_detailed_json(tmp_path, sample_skins, sample_prices):
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider(sample_prices))
    scanner = OpportunityScanner(engine)
    results = scanner.scan(
        strategy=PriceSelectionStrategy(),
        fee_config=FeeConfig.steam_like(),
        filters=ScannerFilters(budget_cap=12.0),
        max_combinations_per_rarity=10,
    )
    report = build_scan_report(
        generated_at=datetime.fromisoformat("2026-03-27T10:00:00").isoformat(),
        options={"rank_by": "ev"},
        quality_summary=ScanQualitySummary(total_trades_found=len(results), high_confidence_trades=0, filtered_trades=0),
        price_validation=validate_price_data(sample_skins, sample_prices, stale_after_hours=72),
        scan_validation=type("ScanValidation", (), {"warnings": ("Example warning",)})(),
        results=results,
    )
    target = tmp_path / "scan-report.json"
    export_scan_report(target, report)
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["result_count"] == len(results)
    assert payload["scan_validation_warnings"] == ["Example warning"]
    assert payload["scan_validation_summary"]["verified_results"] == 0


def test_raw_ev_and_after_fee_ev_are_both_present(sample_skins, sample_prices):
    price_entries = sample_prices + [
        PriceEntry(
            "AWP | Overcast (Field-Tested)",
            "AWP",
            "Overcast",
            Wear.FIELD_TESTED,
            12.0,
            datetime.fromisoformat("2026-03-27T09:15:00"),
            "real",
            quantity=5,
        )
    ]
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider(price_entries))
    contract = TradeUpContract(
        items=tuple(ContractItem(sample_skins[0], 1.0, 0.21, Wear.FIELD_TESTED, "seed") for _ in range(10))
    )
    result = engine.evaluate_contract(
        contract=contract,
        fee_config=FeeConfig(rate=0.1),
        strategy=PriceSelectionStrategy(),
    )
    assert result.raw_expected_value > result.expected_value
    assert result.raw_expected_profit > result.expected_profit


def test_validate_scan_results_verifies_correct_tradeup_math(sample_skins, sample_prices):
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider(sample_prices))
    contract = TradeUpContract(
        items=tuple(ContractItem(sample_skins[0], 1.0, 0.21, Wear.FIELD_TESTED, "seed") for _ in range(10))
    )
    result = engine.evaluate_contract(
        contract=contract,
        fee_config=FeeConfig(rate=0.1),
        strategy=PriceSelectionStrategy(),
    )

    report = validate_scan_results(
        [result],
        skins=sample_skins,
        fee_config=FeeConfig(rate=0.1),
    )

    assert report.verified_results == 1
    assert report.flagged_results == 0
    assert report.issues == ()


def test_validate_scan_results_flags_results_with_wrong_ev(sample_skins, sample_prices):
    engine = TradeUpEngine(sample_skins, InMemoryPriceProvider(sample_prices))
    contract = TradeUpContract(
        items=tuple(ContractItem(sample_skins[0], 1.0, 0.21, Wear.FIELD_TESTED, "seed") for _ in range(10))
    )
    result = engine.evaluate_contract(
        contract=contract,
        fee_config=FeeConfig(rate=0.1),
        strategy=PriceSelectionStrategy(),
    )
    broken = replace(result, expected_value=result.expected_value + 1.0)

    report = validate_scan_results(
        [broken],
        skins=sample_skins,
        fee_config=FeeConfig(rate=0.1),
    )

    assert report.verified_results == 0
    assert report.flagged_results == 1
    assert report.flagged_indexes == (0,)
    assert any(issue.metric == "after-fee EV" for issue in report.issues)
