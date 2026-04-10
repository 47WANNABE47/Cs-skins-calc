"""Argparse CLI entrypoint."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys

from cs_tradeup.app import ScanOptions, TradeUpApp
from cs_tradeup.cli.formatting import (
    render_coverage_repair_report,
    render_coverage_report,
    render_price_debug_report,
    render_price_repair_report,
    render_result_summary,
    render_scan_diagnostics,
    render_summary_table,
)
from cs_tradeup.models.enums import PriceAggregation, Rarity, Wear
from cs_tradeup.models.tradeup import TradeUpMode
from cs_tradeup.parsers.price_parser import PriceImportError
from cs_tradeup.pricing.enrichment import PriceCleaningConfig
from cs_tradeup.runtime import resolve_workspace_root


def _add_price_quality_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--aggregation", choices=[member.value for member in PriceAggregation], default="source-priority")
    parser.add_argument("--require-full-wear", action="store_true")
    parser.add_argument("--max-price-age", type=int, default=24)
    parser.add_argument("--steam-max-age", type=int, default=24)
    parser.add_argument("--skinport-max-age", type=int, default=72)
    parser.add_argument("--skinport-fallback-max-age", type=int, default=120)
    parser.add_argument("--strict-global-age", action="store_true")
    parser.add_argument("--thin-quantity-threshold", type=int, default=2)
    parser.add_argument("--outlier-threshold", type=float, default=0.4)
    parser.add_argument("--source-priority", default="")


def _price_cleaning_config_from_args(args) -> PriceCleaningConfig:
    return PriceCleaningConfig(
        aggregation=PriceAggregation(args.aggregation),
        require_full_wear=args.require_full_wear,
        max_price_age_hours=args.max_price_age,
        thin_quantity_threshold=args.thin_quantity_threshold,
        outlier_threshold=args.outlier_threshold,
        source_weights=_parse_source_priority(args.source_priority),
        source_max_price_age_hours={
            "steam": args.steam_max_age,
            "skinport": args.skinport_max_age,
            "skinport-out-of-stock": args.skinport_fallback_max_age,
        },
        strict_global_age=args.strict_global_age,
    )


def _parse_source_priority(raw: str) -> dict[str, float] | None:
    if not raw.strip():
        return None
    weights: dict[str, float] = {}
    for part in raw.split(","):
        name, value = part.split("=", 1)
        weights[name.strip()] = float(value.strip())
    return weights


def _print_price_dataset_summary(dataset) -> None:
    summary = dataset.summary
    print(
        "Price summary: "
        f"total_rows={summary.total_rows} "
        f"valid_rows={summary.valid_rows} "
        f"rejected_rows={summary.rejected_rows} "
        f"low_liquidity={summary.low_liquidity_count} "
        f"thin_data={summary.thin_data_count}"
    )
    if summary.source_counts:
        print("Sources: " + ", ".join(f"{name}={count}" for name, count in sorted(summary.source_counts.items())))
    if summary.rejected_reason_counts:
        print("Rejected by reason: " + ", ".join(f"{name}={count}" for name, count in sorted(summary.rejected_reason_counts.items())))
    if summary.warnings:
        print("Warnings:")
        print("\n".join(summary.warnings[:20]))
    if summary.outlier_examples:
        print("Outlier examples:")
        print("\n".join(summary.outlier_examples[:10]))
    if dataset.rejected_rows:
        print("Rejected:")
        print(
            "\n".join(
                f"{row.entry.market_name}: {row.reason}" + (f" {row.detail}" if row.detail else "")
                for row in dataset.rejected_rows[:20]
            )
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cs-tradeup", description="Local CS2 trade-up analysis tool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    import_skins = subparsers.add_parser("import-skins", help="Import skin metadata from CSV/JSON")
    import_skins.add_argument("path")

    load_metadata = subparsers.add_parser("load-metadata", help="Install canonical metadata from a local CSV/JSON file")
    load_metadata.add_argument("path")

    validate_metadata = subparsers.add_parser("validate-metadata", help="Validate the canonical metadata file")

    summarize_metadata = subparsers.add_parser("summarize-metadata", help="Summarize the canonical metadata file")

    import_prices = subparsers.add_parser("import-prices", help="Import price data from canonical CSV or pasted table")
    import_prices.add_argument("path")
    import_prices.add_argument("--format", choices=["auto", "canonical-csv", "pasted-table"], default="auto")

    fetch_site = subparsers.add_parser("fetch-site-prices", help="Fetch prices for a small explicit list of market names")
    fetch_site.add_argument("--market-name", action="append", required=True)
    fetch_site.add_argument("--wear", choices=[wear.value for wear in Wear])
    fetch_site.add_argument("--base-url", required=True)
    fetch_site.add_argument("--timeout", type=float, default=10.0)
    fetch_site.add_argument("--retry-count", type=int, default=2)
    fetch_site.add_argument("--cache-ttl", type=int, default=3600)
    fetch_site.add_argument("--user-agent", default="cs-tradeup-analyzer/0.1")
    fetch_site.add_argument("--throttle-seconds", type=float, default=1.0)

    refresh_skinport = subparsers.add_parser("refresh-skinport-prices", help="Refresh prices from Skinport sales history")
    refresh_skinport.add_argument("--currency", default="EUR")
    refresh_skinport.add_argument("--timeout", type=float, default=30.0)
    refresh_skinport.add_argument("--retry-count", type=int, default=2)
    refresh_skinport.add_argument("--cache-ttl", type=int, default=300)
    refresh_skinport.add_argument("--user-agent", default="cs-tradeup-analyzer/0.1")
    refresh_skinport.add_argument("--throttle-seconds", type=float, default=40.0)
    refresh_skinport.add_argument("--batch-size", type=int, default=100)
    refresh_skinport.add_argument("--price-metric", default="last_7_days.median")
    refresh_skinport.add_argument("--rarity", action="append", choices=[rarity.value for rarity in Rarity], default=[])
    refresh_skinport.add_argument("--collection", action="append", default=[])
    refresh_skinport.add_argument("--limit-market-hash-names", type=int)
    refresh_skinport.add_argument("--full-sweep", action="store_true")
    refresh_skinport.add_argument("--replace-existing", action="store_true")

    refresh_steam = subparsers.add_parser("refresh-steam-prices", help="Refresh prices from Steam Community Market")
    refresh_steam.add_argument("--currency", default="EUR")
    refresh_steam.add_argument("--steam-currency-code", type=int, default=3)
    refresh_steam.add_argument("--steam-country", default="SE")
    refresh_steam.add_argument("--timeout", type=float, default=15.0)
    refresh_steam.add_argument("--retry-count", type=int, default=2)
    refresh_steam.add_argument("--cache-ttl", type=int, default=600)
    refresh_steam.add_argument("--user-agent", default="cs-tradeup-analyzer/0.1")
    refresh_steam.add_argument("--throttle-seconds", type=float, default=1.5)
    refresh_steam.add_argument("--steam-max-workers", type=int, default=12)
    refresh_steam.add_argument("--rarity", action="append", choices=[rarity.value for rarity in Rarity], default=[])
    refresh_steam.add_argument("--collection", action="append", default=[])
    refresh_steam.add_argument("--limit-market-hash-names", type=int)
    refresh_steam.add_argument("--full-sweep", action="store_true")
    refresh_steam.add_argument("--replace-existing", action="store_true")
    refresh_steam.add_argument("--incremental-after-hours", type=float, default=6)

    refresh_prices = subparsers.add_parser("refresh-prices", help="Refresh prices from one or more sources")
    refresh_prices.add_argument("--source", action="append", choices=["skinport", "steam"], required=True)
    refresh_prices.add_argument("--currency", default="EUR")
    refresh_prices.add_argument("--steam-currency-code", type=int, default=3)
    refresh_prices.add_argument("--steam-country", default="SE")
    refresh_prices.add_argument("--timeout", type=float, default=30.0)
    refresh_prices.add_argument("--retry-count", type=int, default=2)
    refresh_prices.add_argument("--cache-ttl", type=int, default=300)
    refresh_prices.add_argument("--user-agent", default="cs-tradeup-analyzer/0.1")
    refresh_prices.add_argument("--throttle-seconds", type=float, default=5.0)
    refresh_prices.add_argument("--skinport-throttle-seconds", type=float)
    refresh_prices.add_argument("--steam-throttle-seconds", type=float)
    refresh_prices.add_argument("--steam-max-workers", type=int, default=12)
    refresh_prices.add_argument("--batch-size", type=int, default=100)
    refresh_prices.add_argument("--price-metric", default="last_7_days.median")
    refresh_prices.add_argument("--rarity", action="append", choices=[rarity.value for rarity in Rarity], default=[])
    refresh_prices.add_argument("--collection", action="append", default=[])
    refresh_prices.add_argument("--limit-market-hash-names", type=int)
    refresh_prices.add_argument("--full-sweep", action="store_true")
    refresh_prices.add_argument("--replace-existing", action="store_true")
    refresh_prices.add_argument("--incremental-after-hours", type=float, default=6)

    run_refresh_job = subparsers.add_parser("run-refresh-job", help="Internal background refresh worker")
    run_refresh_job.add_argument("--job-id", required=True)

    show_refresh_status = subparsers.add_parser("show-refresh-status", help="Show the latest background refresh status")
    show_refresh_status.add_argument("--job-id")

    subparsers.add_parser("run-auto-refresh-scheduler", help="Internal automatic refresh scheduler")
    subparsers.add_parser("show-auto-refresh-status", help="Show the automatic refresh scheduler status")

    validate = subparsers.add_parser("validate-data", help="Validate imported data consistency")
    validate.add_argument("--stale-after-hours", type=int, default=24)
    validate.add_argument("--thin-quantity-threshold", type=int, default=2)

    validate_prices = subparsers.add_parser("validate-prices", help="Validate and enrich stored prices")
    _add_price_quality_args(validate_prices)

    summarize_prices = subparsers.add_parser("summarize-prices", help="Summarize stored prices after validation")
    _add_price_quality_args(summarize_prices)

    clean_prices = subparsers.add_parser("clean-prices", help="Export a cleaned price CSV from stored prices")
    _add_price_quality_args(clean_prices)
    clean_prices.add_argument("--output", default="cleaned_prices.csv")

    reprocess_prices = subparsers.add_parser("reprocess-prices", help="Re-run name normalization on stored price rows")

    repair_prices = subparsers.add_parser("repair-prices", help="Rebuild stored prices with strict matching and preview the corrected mappings")
    repair_prices.add_argument("--preview-only", action="store_true")
    repair_prices.add_argument("--clear-existing", action="store_true")

    debug_prices = subparsers.add_parser("debug-prices", help="Show why price rows are matched, skipped, or rejected")
    _add_price_quality_args(debug_prices)

    debug_sources = subparsers.add_parser("debug-price-sources", help="Compare Steam and Skinport coverage")
    _add_price_quality_args(debug_sources)

    debug_coverage = subparsers.add_parser("debug-coverage", help="Show price coverage drop-off and scan-blocking gaps")
    _add_price_quality_args(debug_coverage)

    repair_coverage = subparsers.add_parser("repair-coverage", help="Target missing scan-blocking prices first")
    _add_price_quality_args(repair_coverage)
    repair_coverage.add_argument("--preview-only", action="store_true")
    repair_coverage.add_argument("--source", action="append", choices=["skinport", "steam"], default=["steam", "skinport"])
    repair_coverage.add_argument("--currency", default="EUR")
    repair_coverage.add_argument("--steam-currency-code", type=int, default=3)
    repair_coverage.add_argument("--steam-country", default="SE")
    repair_coverage.add_argument("--timeout", type=float, default=30.0)
    repair_coverage.add_argument("--retry-count", type=int, default=2)
    repair_coverage.add_argument("--cache-ttl", type=int, default=300)
    repair_coverage.add_argument("--user-agent", default="cs-tradeup-analyzer/0.1")
    repair_coverage.add_argument("--throttle-seconds", type=float, default=5.0)
    repair_coverage.add_argument("--skinport-throttle-seconds", type=float)
    repair_coverage.add_argument("--steam-throttle-seconds", type=float)
    repair_coverage.add_argument("--steam-max-workers", type=int, default=12)
    repair_coverage.add_argument("--batch-size", type=int, default=100)
    repair_coverage.add_argument("--price-metric", default="last_7_days.median")
    repair_coverage.add_argument("--limit-market-hash-names", type=int, default=120)
    repair_coverage.add_argument("--incremental-after-hours", type=float, default=0)

    repair_stale_coverage = subparsers.add_parser(
        "repair-stale-coverage",
        help="Target stale scan-blocking prices first",
    )
    _add_price_quality_args(repair_stale_coverage)
    repair_stale_coverage.add_argument("--preview-only", action="store_true")
    repair_stale_coverage.add_argument("--source", action="append", choices=["skinport", "steam"], default=["steam", "skinport"])
    repair_stale_coverage.add_argument("--currency", default="EUR")
    repair_stale_coverage.add_argument("--steam-currency-code", type=int, default=3)
    repair_stale_coverage.add_argument("--steam-country", default="SE")
    repair_stale_coverage.add_argument("--timeout", type=float, default=30.0)
    repair_stale_coverage.add_argument("--retry-count", type=int, default=2)
    repair_stale_coverage.add_argument("--cache-ttl", type=int, default=300)
    repair_stale_coverage.add_argument("--user-agent", default="cs-tradeup-analyzer/0.1")
    repair_stale_coverage.add_argument("--throttle-seconds", type=float, default=5.0)
    repair_stale_coverage.add_argument("--skinport-throttle-seconds", type=float)
    repair_stale_coverage.add_argument("--steam-throttle-seconds", type=float)
    repair_stale_coverage.add_argument("--steam-max-workers", type=int, default=12)
    repair_stale_coverage.add_argument("--batch-size", type=int, default=100)
    repair_stale_coverage.add_argument("--price-metric", default="last_7_days.median")
    repair_stale_coverage.add_argument("--limit-market-hash-names", type=int, default=120)
    repair_stale_coverage.add_argument("--incremental-after-hours", type=float, default=0)

    scan = subparsers.add_parser("scan-tradeups", help="Scan for trade-up opportunities")
    scan.add_argument("--aggregation", choices=[member.value for member in PriceAggregation], default="source-priority")
    scan.add_argument("--fee-rate", type=float, default=0.0)
    scan.add_argument("--steam-fee", action="store_true")
    scan.add_argument("--budget-cap", type=float)
    scan.add_argument("--rarity", choices=[rarity.value for rarity in Rarity if rarity.next_tradeup_rarity() is not None])
    scan.add_argument("--target-rarity", choices=[rarity.value for rarity in Rarity if rarity in (Rarity.RESTRICTED, Rarity.CLASSIFIED, Rarity.COVERT)])
    scan.add_argument("--collection")
    scan.add_argument("--wear-target", action="append", choices=[wear.value for wear in Wear], default=[])
    scan.add_argument("--min-chance-to-profit", type=float)
    scan.add_argument("--min-ev", type=float)
    scan.add_argument("--max-worst-case-loss", type=float)
    scan.add_argument("--rank-by", choices=["ev", "roi", "profit_chance", "downside"], default="ev")
    scan.add_argument("--mode", choices=[TradeUpMode.NORMAL, TradeUpMode.STATTRAK])
    scan.add_argument("--max-combinations-per-rarity", type=int, default=250)
    scan.add_argument("--stale-after-hours", type=int, default=24)
    scan.add_argument("--max-price-age", type=int, default=24)
    scan.add_argument("--steam-max-age", type=int, default=24)
    scan.add_argument("--skinport-max-age", type=int, default=72)
    scan.add_argument("--skinport-fallback-max-age", type=int, default=120)
    scan.add_argument("--strict-global-age", action="store_true")
    scan.add_argument("--thin-quantity-threshold", type=int, default=2)
    scan.add_argument("--require-full-wear", action="store_true")
    scan.add_argument("--outlier-threshold", type=float, default=0.4)
    scan.add_argument("--source-priority", default="")
    scan.add_argument("--only-high-confidence", action="store_true")
    scan.add_argument("--min-confidence-score", type=int)
    scan.add_argument("--export-csv", help="Write ranked results to CSV")
    scan.add_argument("--export-json", help="Write detailed scan report to JSON")

    diagnose = subparsers.add_parser("diagnose-scan", help="Explain why a scan returns few or zero trade-ups")
    diagnose.add_argument("--aggregation", choices=[member.value for member in PriceAggregation], default="source-priority")
    diagnose.add_argument("--fee-rate", type=float, default=0.0)
    diagnose.add_argument("--steam-fee", action="store_true")
    diagnose.add_argument("--budget-cap", type=float)
    diagnose.add_argument("--rarity", choices=[rarity.value for rarity in Rarity if rarity.next_tradeup_rarity() is not None])
    diagnose.add_argument("--target-rarity", choices=[rarity.value for rarity in Rarity if rarity in (Rarity.RESTRICTED, Rarity.CLASSIFIED, Rarity.COVERT)])
    diagnose.add_argument("--collection")
    diagnose.add_argument("--wear-target", action="append", choices=[wear.value for wear in Wear], default=[])
    diagnose.add_argument("--min-chance-to-profit", type=float)
    diagnose.add_argument("--min-ev", type=float)
    diagnose.add_argument("--max-worst-case-loss", type=float)
    diagnose.add_argument("--rank-by", choices=["ev", "roi", "profit_chance", "downside"], default="ev")
    diagnose.add_argument("--mode", choices=[TradeUpMode.NORMAL, TradeUpMode.STATTRAK])
    diagnose.add_argument("--max-combinations-per-rarity", type=int, default=250)
    diagnose.add_argument("--stale-after-hours", type=int, default=24)
    diagnose.add_argument("--max-price-age", type=int, default=24)
    diagnose.add_argument("--steam-max-age", type=int, default=24)
    diagnose.add_argument("--skinport-max-age", type=int, default=72)
    diagnose.add_argument("--skinport-fallback-max-age", type=int, default=120)
    diagnose.add_argument("--strict-global-age", action="store_true")
    diagnose.add_argument("--thin-quantity-threshold", type=int, default=2)
    diagnose.add_argument("--require-full-wear", action="store_true")
    diagnose.add_argument("--outlier-threshold", type=float, default=0.4)
    diagnose.add_argument("--source-priority", default="")
    diagnose.add_argument("--only-high-confidence", action="store_true")
    diagnose.add_argument("--min-confidence-score", type=int)
    diagnose.add_argument("--debug", action="store_true")

    show = subparsers.add_parser("show-tradeup", help="Show a single trade-up from an exported results file")
    show.add_argument("results_file")
    show.add_argument("tradeup_id", type=int)

    export = subparsers.add_parser("export-results", help="Copy an exported JSON results file")
    export.add_argument("source_file")
    export.add_argument("target_file")

    subparsers.add_parser("optimize-workspace", help="Compact JSON storage files and remove safe temp artifacts")

    return parser


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args()
    app = TradeUpApp(resolve_workspace_root(Path.cwd()))

    if args.command == "import-skins":
        skins = app.import_skins(args.path)
        print(f"Imported {len(skins)} skins.")
        return 0

    if args.command == "load-metadata":
        skins = app.load_metadata_file(args.path)
        summary = app.summarize_metadata()
        print(
            f"Loaded {len(skins)} metadata rows into {app.metadata_path}. "
            f"Collections={summary['collections_loaded']} "
            f"Trade-up eligible={summary['tradeup_eligible_skins']}"
        )
        return 0

    if args.command == "validate-metadata":
        report = app.validate_metadata()
        print(
            "Metadata summary: "
            f"skins={report.total_skins} "
            f"tradeup_eligible={report.tradeup_eligible_skins} "
            f"collections={report.collections_loaded} "
            f"rarity_transitions={report.rarity_transitions_loaded}"
        )
        if report.validation_errors:
            print("Validation errors:")
            print("\n".join(report.validation_errors[:25]))
        if report.missing_mappings:
            print("Missing mappings:")
            print("\n".join(report.missing_mappings[:25]))
        return 1 if report.validation_errors or report.missing_mappings else 0

    if args.command == "summarize-metadata":
        summary = app.summarize_metadata()
        print(
            "Metadata summary: "
            f"skins={summary['total_skins']} "
            f"tradeup_eligible={summary['tradeup_eligible_skins']} "
            f"collections={summary['collections_loaded']} "
            f"rarity_transitions={summary['rarity_transitions_loaded']} "
            f"validation_errors={summary['validation_error_count']} "
            f"missing_mappings={summary['missing_mapping_count']}"
        )
        if summary["collection_types"]:
            print(
                "Collection types: "
                + ", ".join(f"{name}={count}" for name, count in sorted(summary["collection_types"].items()))
            )
        return 0

    if args.command == "import-prices":
        try:
            import_result = app.import_prices(args.path, format_hint=args.format)
        except PriceImportError as exc:
            print(str(exc))
            return 1
        print(f"Imported {len(import_result.entries)} price rows using {import_result.format_name}.")
        if import_result.summary is not None:
            print(
                "Import summary: "
                f"matched={import_result.summary.matched_rows} "
                f"unmatched={import_result.summary.unmatched_rows} "
                f"corrected={import_result.summary.corrected_rows} "
                f"split={import_result.summary.split_rows}"
            )
            if import_result.summary.examples_of_fixes:
                print("Examples of fixes:")
                print("\n".join(import_result.summary.examples_of_fixes[:10]))
            if import_result.summary.unmatched_examples:
                print("Examples still unmatched:")
                print("\n".join(import_result.summary.unmatched_examples[:10]))
        if import_result.warnings:
            print("\n".join(import_result.warnings))
        if app.load_active_skins():
            dataset = app.validate_prices(PriceCleaningConfig())
            _print_price_dataset_summary(dataset)
        return 0

    if args.command == "fetch-site-prices":
        prices = app.fetch_site_prices(
            market_names=args.market_name,
            base_url=args.base_url,
            timeout=args.timeout,
            retry_count=args.retry_count,
            cache_ttl_seconds=args.cache_ttl,
            user_agent=args.user_agent,
            throttle_seconds=args.throttle_seconds,
            wear=Wear(args.wear) if args.wear else None,
        )
        print(f"Fetched {len(prices)} price rows from site provider.")
        return 0

    if args.command == "refresh-skinport-prices":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        limit_market_hash_names = None if getattr(args, "full_sweep", False) else args.limit_market_hash_names
        prices = app.refresh_skinport_prices(
            currency=args.currency,
            timeout=args.timeout,
            retry_count=args.retry_count,
            cache_ttl_seconds=args.cache_ttl,
            user_agent=args.user_agent,
            throttle_seconds=args.throttle_seconds,
            batch_size=args.batch_size,
            price_metric=args.price_metric,
            rarities=tuple(Rarity(value) for value in args.rarity),
            collections=tuple(args.collection),
            limit_market_hash_names=limit_market_hash_names,
            replace_existing=args.replace_existing,
        )
        print(
            f"Fetched and upserted {len(prices)} Skinport price rows "
            f"(currency={args.currency}, source=skinport)."
        )
        return 0

    if args.command == "refresh-steam-prices":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        limit_market_hash_names = None if getattr(args, "full_sweep", False) else args.limit_market_hash_names
        prices = app.refresh_steam_prices(
            currency=args.currency,
            timeout=args.timeout,
            retry_count=args.retry_count,
            cache_ttl_seconds=args.cache_ttl,
            user_agent=args.user_agent,
            throttle_seconds=args.throttle_seconds,
            steam_max_workers=args.steam_max_workers,
            rarities=tuple(Rarity(value) for value in args.rarity),
            collections=tuple(args.collection),
            limit_market_hash_names=limit_market_hash_names,
            replace_existing=args.replace_existing,
            incremental_after_hours=args.incremental_after_hours,
            steam_currency_code=args.steam_currency_code,
            steam_country=args.steam_country,
        )
        print(
            f"Fetched and upserted {len(prices)} Steam price rows "
            f"(currency={args.currency}, source=steam)."
        )
        return 0

    if args.command == "refresh-prices":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        limit_market_hash_names = None if getattr(args, "full_sweep", False) else args.limit_market_hash_names
        report = app.refresh_prices(
            sources=tuple(args.source),
            currency=args.currency,
            timeout=args.timeout,
            retry_count=args.retry_count,
            cache_ttl_seconds=args.cache_ttl,
            user_agent=args.user_agent,
            throttle_seconds=args.throttle_seconds,
            skinport_throttle_seconds=args.skinport_throttle_seconds,
            steam_throttle_seconds=args.steam_throttle_seconds,
            steam_max_workers=args.steam_max_workers,
            batch_size=args.batch_size,
            price_metric=args.price_metric,
            rarities=tuple(Rarity(value) for value in args.rarity),
            collections=tuple(args.collection),
            limit_market_hash_names=limit_market_hash_names,
            replace_existing=args.replace_existing,
            incremental_after_hours=args.incremental_after_hours,
            steam_currency_code=args.steam_currency_code,
            steam_country=args.steam_country,
        )
        print(f"Refreshed {len(report.entries)} total price rows in {report.duration_seconds:.2f}s.")
        for summary in report.summaries:
            status = "ok" if summary.error is None else f"error={summary.error}"
            print(
                f"{summary.source}: requested={summary.requested_market_hash_names} "
                f"skipped_recent={summary.skipped_recent_market_hash_names} "
                f"fetched={summary.fetched_rows} matched={summary.matched_rows} "
                f"unmatched={summary.unmatched_rows} duration={summary.duration_seconds:.2f}s {status}"
            )
        return 0

    if args.command == "run-refresh-job":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        app.run_refresh_prices_job(args.job_id)
        return 0

    if args.command == "show-refresh-status":
        status = app.refresh_job_status(args.job_id)
        if status is None:
            print("No refresh job status found.")
            return 1
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0

    if args.command == "run-auto-refresh-scheduler":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        app.run_auto_refresh_scheduler()
        return 0

    if args.command == "show-auto-refresh-status":
        status = app.auto_refresh_status()
        if status is None:
            print("No automatic refresh status found.")
            return 1
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0

    if args.command == "validate-data":
        issues = app.validate_data()
        report = app.validate_price_report(
            stale_after_hours=args.stale_after_hours,
            thin_quantity_threshold=args.thin_quantity_threshold,
        )
        if issues:
            print("\n".join(issues))
            return 1
        if report.warnings:
            print("Warnings:")
            print("\n".join(report.warnings))
        print("Data is valid.")
        return 0

    if args.command == "validate-prices":
        dataset = app.validate_prices(_price_cleaning_config_from_args(args))
        _print_price_dataset_summary(dataset)
        return 0

    if args.command == "summarize-prices":
        dataset = app.summarize_prices(_price_cleaning_config_from_args(args))
        _print_price_dataset_summary(dataset)
        return 0

    if args.command == "clean-prices":
        dataset = app.clean_prices(_price_cleaning_config_from_args(args), output_path=args.output)
        _print_price_dataset_summary(dataset)
        print(f"Exported cleaned prices to {args.output}.")
        return 0

    if args.command == "reprocess-prices":
        result = app.reprocess_stored_prices()
        print(f"Reprocessed {len(result.entries)} stored price rows.")
        if result.summary is not None:
            print(
                "Reprocess summary: "
                f"matched={result.summary.matched_rows} "
                f"unmatched={result.summary.unmatched_rows} "
                f"corrected={result.summary.corrected_rows} "
                f"split={result.summary.split_rows} "
                f"skipped={result.summary.skipped_rows}"
            )
            if result.summary.skipped_reason_counts:
                print("Skipped rows by reason:")
                print("\n".join(f"{key}={value}" for key, value in result.summary.skipped_reason_counts.items()))
        return 0

    if args.command == "repair-prices":
        report = app.repair_price_mappings(preview_only=args.preview_only, clear_existing=args.clear_existing)
        print(render_price_repair_report(report))
        return 0

    if args.command == "debug-prices":
        report = app.price_debug_report(_price_cleaning_config_from_args(args))
        print(render_price_debug_report(report))
        return 0

    if args.command == "debug-price-sources":
        report = app.price_source_debug_report(_price_cleaning_config_from_args(args))
        print("Only on Skinport:")
        print("\n".join(report["only_skinport"]) or "None")
        print("\nOnly on Steam:")
        print("\n".join(report["only_steam"]) or "None")
        print("\nBoth sources with biggest price differences:")
        for row in report["both_sources"]:
            print(
                f"{row['market_hash_name']}: steam={row['steam_price']:.2f} "
                f"skinport={row['skinport_price']:.2f} diff={row['absolute_difference']:.2f}"
            )
        return 0

    if args.command == "debug-coverage":
        report = app.coverage_report(_price_cleaning_config_from_args(args))
        print(render_coverage_report(report))
        return 0

    if args.command == "repair-coverage":
        report = app.repair_coverage(
            preview_only=args.preview_only,
            sources=tuple(dict.fromkeys(args.source)),
            limit_market_hash_names=args.limit_market_hash_names,
            currency=args.currency,
            incremental_after_hours=args.incremental_after_hours,
            timeout=args.timeout,
            retry_count=args.retry_count,
            cache_ttl_seconds=args.cache_ttl,
            user_agent=args.user_agent,
            throttle_seconds=args.throttle_seconds,
            skinport_throttle_seconds=args.skinport_throttle_seconds,
            steam_throttle_seconds=args.steam_throttle_seconds,
            steam_max_workers=args.steam_max_workers,
            batch_size=args.batch_size,
            price_metric=args.price_metric,
            steam_currency_code=args.steam_currency_code,
            steam_country=args.steam_country,
            config=_price_cleaning_config_from_args(args),
        )
        print(render_coverage_repair_report(report))
        return 0

    if args.command == "repair-stale-coverage":
        report = app.repair_stale_coverage(
            preview_only=args.preview_only,
            sources=tuple(dict.fromkeys(args.source)),
            limit_market_hash_names=args.limit_market_hash_names,
            currency=args.currency,
            incremental_after_hours=args.incremental_after_hours,
            timeout=args.timeout,
            retry_count=args.retry_count,
            cache_ttl_seconds=args.cache_ttl,
            user_agent=args.user_agent,
            throttle_seconds=args.throttle_seconds,
            skinport_throttle_seconds=args.skinport_throttle_seconds,
            steam_throttle_seconds=args.steam_throttle_seconds,
            steam_max_workers=args.steam_max_workers,
            batch_size=args.batch_size,
            price_metric=args.price_metric,
            steam_currency_code=args.steam_currency_code,
            steam_country=args.steam_country,
            config=_price_cleaning_config_from_args(args),
        )
        print(render_coverage_repair_report(report))
        return 0

    if args.command == "scan-tradeups":
        options = ScanOptions(
            aggregation=PriceAggregation(args.aggregation),
            fee_rate=args.fee_rate,
            steam_fee=args.steam_fee,
            budget_cap=args.budget_cap,
            rarity=Rarity(args.rarity) if args.rarity else None,
            target_rarity=Rarity(args.target_rarity) if args.target_rarity else None,
            collection=args.collection,
            wear_targets=tuple(Wear(value) for value in args.wear_target),
            min_chance_to_profit=args.min_chance_to_profit,
            min_ev=args.min_ev,
            max_worst_case_loss=args.max_worst_case_loss,
            rank_by=args.rank_by,
            mode=args.mode,
            max_combinations_per_rarity=args.max_combinations_per_rarity,
            max_price_age_hours=args.max_price_age,
            only_high_confidence=args.only_high_confidence,
            min_confidence_score=args.min_confidence_score,
            require_full_wear=args.require_full_wear,
            outlier_threshold=args.outlier_threshold,
            source_weights=_parse_source_priority(args.source_priority),
            source_max_price_age_hours={
                "steam": args.steam_max_age,
                "skinport": args.skinport_max_age,
                "skinport-out-of-stock": args.skinport_fallback_max_age,
            },
            strict_global_age=args.strict_global_age,
        )
        options.stale_after_hours = args.stale_after_hours
        options.thin_quantity_threshold = args.thin_quantity_threshold
        scan_run = app.scan_tradeups(options)
        if args.export_csv:
            app.export_results(args.export_csv, scan_run.results)
            print(f"Exported {len(scan_run.results)} ranked results to {args.export_csv}.")
        if args.export_json:
            app.export_report(args.export_json, scan_run.report)
            print(f"Exported detailed scan report to {args.export_json}.")
        print(
            "Summary: "
            f"total={scan_run.quality_summary.total_trades_found} "
            f"high_confidence={scan_run.quality_summary.high_confidence_trades} "
            f"filtered={scan_run.quality_summary.filtered_trades}"
        )
        print(render_summary_table(scan_run.results, limit=10))
        for index, result in enumerate(scan_run.results[:25], start=1):
            print(render_result_summary(result, index))
        if scan_run.price_validation.warnings:
            print("\nPrice validation warnings:")
            print("\n".join(scan_run.price_validation.warnings[:10]))
        if scan_run.scan_validation.warnings:
            print("\nScan warnings:")
            print("\n".join(scan_run.scan_validation.warnings[:10]))
        print(f"Found {len(scan_run.results)} trade-ups.")
        return 0

    if args.command == "diagnose-scan":
        options = ScanOptions(
            aggregation=PriceAggregation(args.aggregation),
            fee_rate=args.fee_rate,
            steam_fee=args.steam_fee,
            budget_cap=args.budget_cap,
            rarity=Rarity(args.rarity) if args.rarity else None,
            target_rarity=Rarity(args.target_rarity) if args.target_rarity else None,
            collection=args.collection,
            wear_targets=tuple(Wear(value) for value in args.wear_target),
            min_chance_to_profit=None if args.debug else args.min_chance_to_profit,
            min_ev=None if args.debug else args.min_ev,
            max_worst_case_loss=None if args.debug else args.max_worst_case_loss,
            rank_by=args.rank_by,
            mode=args.mode,
            max_combinations_per_rarity=args.max_combinations_per_rarity,
            max_price_age_hours=args.max_price_age,
            only_high_confidence=False if args.debug else args.only_high_confidence,
            min_confidence_score=None if args.debug else args.min_confidence_score,
            require_full_wear=args.require_full_wear,
            outlier_threshold=args.outlier_threshold,
            source_weights=_parse_source_priority(args.source_priority),
            source_max_price_age_hours={
                "steam": args.steam_max_age,
                "skinport": args.skinport_max_age,
                "skinport-out-of-stock": args.skinport_fallback_max_age,
            },
            strict_global_age=args.strict_global_age,
        )
        options.stale_after_hours = args.stale_after_hours
        options.thin_quantity_threshold = args.thin_quantity_threshold
        metadata = app.metadata_health()
        print(
            "Metadata summary: "
            f"loaded={metadata.get('loaded', False)} "
            f"skins={metadata.get('total_skins', 0)} "
            f"collections={metadata.get('collections_loaded', 0)} "
            f"missing_mappings={metadata.get('missing_mapping_count', 0)}"
        )
        dataset = app.validate_prices(_price_cleaning_config_from_args(args))
        _print_price_dataset_summary(dataset)
        diagnostics = app.diagnose_scan(options)
        print(render_scan_diagnostics(diagnostics))
        if args.debug:
            print("Debug mode compared structural candidates before user filters.")
        print(f"Trade-ups after filtering: {diagnostics.filtered_tradeups}")
        return 0

    if args.command == "show-tradeup":
        payload = json.loads(Path(args.results_file).read_text(encoding="utf-8"))
        match = next((item for item in payload if item["id"] == args.tradeup_id), None)
        if match is None:
            raise SystemExit(f"Trade-up id {args.tradeup_id} not found in {args.results_file}")
        print(json.dumps(match, indent=2))
        return 0

    if args.command == "export-results":
        payload = json.loads(Path(args.source_file).read_text(encoding="utf-8"))
        Path(args.target_file).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"Exported {len(payload)} results to {args.target_file}.")
        return 0

    if args.command == "optimize-workspace":
        report = app.optimize_workspace_storage()
        print(
            "Workspace optimized: "
            f"compaction_saved={report['bytes_saved_by_compaction']} bytes "
            f"cleanup_freed={report['bytes_freed_by_cleanup']} bytes"
        )
        if report["compacted_files"]:
            print("Compacted files:")
            print(
                "\n".join(
                    f"{path}: {details['before_bytes']} -> {details['after_bytes']} "
                    f"(saved {details['saved_bytes']})"
                    for path, details in sorted(report["compacted_files"].items())
                )
            )
        if report["removed_paths"]:
            print("Removed temp artifacts:")
            print(
                "\n".join(
                    f"{item['path']}: freed {item['freed_bytes']} bytes"
                    for item in report["removed_paths"]
                )
            )
        if report.get("skipped_paths"):
            print("Skipped locked paths:")
            print(
                "\n".join(
                    f"{item['path']}: {item['reason']}"
                    for item in report["skipped_paths"]
                )
            )
        return 0

    parser.error("Unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
