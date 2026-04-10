"""Formatting and export helpers for CLI/UI."""

from __future__ import annotations

import csv
import json
from io import StringIO
from pathlib import Path

from cs_tradeup.diagnostics import ScanDiagnostics
from cs_tradeup.models.tradeup import TradeUpResult


def result_to_dict(result: TradeUpResult, identifier: int) -> dict[str, object]:
    recipe_counts: dict[str, int] = {}
    collections: set[str] = set()
    for item in result.contract.items:
        recipe_counts[item.skin.full_name] = recipe_counts.get(item.skin.full_name, 0) + 1
        collections.add(item.skin.collection)
    top_outputs = sorted(result.outcomes, key=lambda outcome: outcome.probability, reverse=True)
    return {
        "id": identifier,
        "mode": result.contract.mode,
        "input_rarity": result.contract.input_rarity.value,
        "tradeup_name": _tradeup_name(result, identifier),
        "collections": sorted(collections),
        "total_cost": round(result.contract.total_cost, 2),
        "avg_input_float": round(result.contract.average_input_float, 6),
        "raw_expected_value": round(result.raw_expected_value, 2),
        "expected_value": round(result.expected_value, 2),
        "raw_expected_profit": round(result.raw_expected_profit, 2),
        "expected_profit": round(result.expected_profit, 2),
        "roi_percent": round(result.roi_percent, 2),
        "chance_to_profit": round(result.chance_to_profit, 4),
        "worst_case_value": None if result.worst_case_value is None else round(result.worst_case_value, 2),
        "best_case_value": None if result.best_case_value is None else round(result.best_case_value, 2),
        "worst_case_loss": None if result.worst_case_loss is None else round(result.worst_case_loss, 2),
        "confidence_score": result.confidence_score,
        "confidence_level": result.confidence_level,
        "quality_flags": list(result.quality_flags),
        "warning_flags": list(result.warning_flags),
        "recipe_summary": [
            {
                "skin": skin_name,
                "count": count,
                "rarity": result.contract.input_rarity.value,
            }
            for skin_name, count in sorted(recipe_counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        "top_outputs_summary": [
            {
                "skin": outcome.skin.full_name,
                "wear": outcome.output_wear.value,
                "rarity": outcome.skin.rarity.value,
                "probability": round(outcome.probability, 4),
            }
            for outcome in top_outputs[:5]
        ],
        "recipe": [
            {
                "skin": item.skin.full_name,
                "rarity": item.skin.rarity.value,
                "wear": item.wear.value,
                "price": round(item.price, 2),
                "float_value": round(item.float_value, 6),
                "collection": item.skin.collection,
            }
            for item in result.contract.items
        ],
        "outcomes": [
            {
                "skin": outcome.skin.full_name,
                "rarity": outcome.skin.rarity.value,
                "wear": outcome.output_wear.value,
                "probability": round(outcome.probability, 4),
                "output_float": round(outcome.output_float, 6),
                "gross_price": None if outcome.price is None else round(outcome.price, 2),
                "net_price_after_fee": None
                if outcome.net_price_after_fee is None
                else round(outcome.net_price_after_fee, 2),
                "notes": list(outcome.notes),
            }
            for outcome in result.outcomes
        ],
        "notes": list(result.notes),
    }


def _tradeup_name(result: TradeUpResult, identifier: int) -> str:
    collections = sorted({item.skin.collection for item in result.contract.items})
    collections_label = collections[0] if len(collections) == 1 else f"{len(collections)} collections"
    return f"{result.contract.input_rarity.value} -> {result.outcomes[0].skin.rarity.value} #{identifier} ({collections_label})"


def export_results(path: str | Path, results: list[TradeUpResult]) -> None:
    target = Path(path)
    if target.suffix.lower() == ".csv":
        _export_results_csv(target, results)
        return
    payload = [result_to_dict(result, index + 1) for index, result in enumerate(results)]
    target.write_text(_json_dumps_compact(payload), encoding="utf-8")


def render_result_summary(result: TradeUpResult, identifier: int) -> str:
    recipe = ", ".join(f"{item.skin.full_name} [{item.wear.value}]" for item in result.contract.items)
    return (
        f"[{identifier}] cost={result.contract.total_cost:.2f} "
        f"raw_ev={result.raw_expected_value:.2f} ev={result.expected_value:.2f} profit={result.expected_profit:.2f} "
        f"roi={result.roi_percent:.2f}% confidence={result.confidence_level}:{result.confidence_score} "
        f"chance={result.chance_to_profit:.2%} "
        f"worst={_fmt_money(result.worst_case_value)} best={_fmt_money(result.best_case_value)} "
        f"recipe={recipe}"
    )


def _fmt_money(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _export_results_csv(path: Path, results: list[TradeUpResult]) -> None:
    path.write_text(results_to_csv_text(results), encoding="utf-8", newline="")


def results_to_csv_text(results: list[TradeUpResult]) -> str:
    fieldnames = [
        "id",
        "mode",
        "input_rarity",
        "total_cost",
        "avg_input_float",
        "raw_expected_value",
        "expected_value",
        "raw_expected_profit",
        "expected_profit",
        "roi_percent",
        "chance_to_profit",
        "worst_case_value",
        "best_case_value",
        "worst_case_loss",
        "confidence_score",
        "confidence_level",
        "quality_flags",
        "warning_flags",
        "recipe",
        "outputs",
        "notes",
    ]
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for index, result in enumerate(results, start=1):
        writer.writerow(
            {
                "id": index,
                "mode": result.contract.mode,
                "input_rarity": result.contract.input_rarity.value,
                "total_cost": f"{result.contract.total_cost:.2f}",
                "avg_input_float": f"{result.contract.average_input_float:.6f}",
                "raw_expected_value": f"{result.raw_expected_value:.2f}",
                "expected_value": f"{result.expected_value:.2f}",
                "raw_expected_profit": f"{result.raw_expected_profit:.2f}",
                "expected_profit": f"{result.expected_profit:.2f}",
                "roi_percent": f"{result.roi_percent:.2f}",
                "chance_to_profit": f"{result.chance_to_profit:.4f}",
                "worst_case_value": _maybe_money(result.worst_case_value),
                "best_case_value": _maybe_money(result.best_case_value),
                "worst_case_loss": _maybe_money(result.worst_case_loss),
                "confidence_score": str(result.confidence_score),
                "confidence_level": result.confidence_level,
                "quality_flags": "; ".join(result.quality_flags),
                "warning_flags": "; ".join(result.warning_flags),
                "recipe": " | ".join(
                    f"{item.skin.full_name} [{item.wear.value}] @{item.price:.2f}"
                    for item in result.contract.items
                ),
                "outputs": " | ".join(
                    (
                        f"{outcome.skin.full_name} [{outcome.output_wear.value}] "
                        f"p={outcome.probability:.4f} "
                        f"net={_maybe_money(outcome.net_price_after_fee)}"
                    )
                    for outcome in result.outcomes
                ),
                "notes": "; ".join(result.notes),
            }
        )
    return buffer.getvalue()


def _json_dumps_compact(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _maybe_money(value: float | None) -> str:
    return "" if value is None else f"{value:.2f}"


def render_summary_table(results: list[TradeUpResult], *, limit: int = 10) -> str:
    headers = ("ID", "Cost", "EV", "ROI %", "Confidence", "Profit %", "Warnings")
    rows = [headers]
    for index, result in enumerate(results[:limit], start=1):
        rows.append(
            (
                str(index),
                f"{result.contract.total_cost:.2f}",
                f"{result.expected_value:.2f}",
                f"{result.roi_percent:.2f}",
                f"{result.confidence_level}:{result.confidence_score}",
                f"{result.chance_to_profit * 100:.1f}",
                str(len(result.warning_flags) + len(result.notes)),
            )
        )
    widths = [max(len(row[idx]) for row in rows) for idx in range(len(headers))]
    return "\n".join(
        "  ".join(cell.ljust(widths[idx]) for idx, cell in enumerate(row))
        for row in rows
    )


def render_scan_diagnostics(diagnostics: ScanDiagnostics) -> str:
    lines = [
        "Scan diagnostics:",
        f"  metadata_loaded={diagnostics.metadata_loaded}",
        f"  price_rows_loaded={diagnostics.price_rows_loaded}",
        f"  matched_price_rows={diagnostics.matched_price_rows}",
        f"  unmatched_price_rows={diagnostics.unmatched_price_rows}",
        f"  collections_with_valid_rarity_transitions={diagnostics.collections_with_valid_rarity_transitions}",
        f"  scannable_collections={diagnostics.scannable_collections}",
        f"  raw_candidate_contracts={diagnostics.raw_candidate_contracts}",
        f"  raw_possible_tradeups={diagnostics.raw_possible_tradeups}",
        f"  validated_tradeups={diagnostics.validated_tradeups}",
        f"  pre_display_tradeups={diagnostics.pre_display_tradeups}",
        f"  filtered_tradeups={diagnostics.filtered_tradeups}",
        f"  duplicate_tradeups_removed={diagnostics.duplicate_tradeups_removed}",
        f"  near_duplicate_tradeups_removed={diagnostics.near_duplicate_tradeups_removed}",
        f"  removed_by_quality_filters={diagnostics.removed_by_quality_filters}",
        f"  removed_by_user_filters={diagnostics.removed_by_user_filters}",
        "Blockers:",
    ]
    for key, value in diagnostics.blocker_counts.items():
        lines.append(f"  {key}={value}")
    lines.append("Filter reasons:")
    for key, value in diagnostics.filter_reason_counts.items():
        lines.append(f"  {key}={value}")
    if diagnostics.examples.unmatched_skin_names:
        lines.append("Examples unmatched skins: " + ", ".join(diagnostics.examples.unmatched_skin_names))
    if diagnostics.examples.collections_missing_outputs:
        lines.append("Examples collections missing outputs: " + ", ".join(diagnostics.examples.collections_missing_outputs))
    if diagnostics.examples.missing_output_price_skins:
        lines.append("Examples missing output prices: " + ", ".join(diagnostics.examples.missing_output_price_skins))
    if diagnostics.examples.missing_wear_price_skins:
        lines.append("Examples missing wear prices: " + ", ".join(diagnostics.examples.missing_wear_price_skins))
    if diagnostics.collection_diagnostics:
        lines.append("Collection coverage:")
        for row in diagnostics.collection_diagnostics:
            lines.append(
                "  "
                f"{row.collection}: {row.status} | reason={row.reason} | "
                f"priced_inputs={row.priced_inputs}/{row.total_inputs} | "
                f"priced_outputs={row.priced_outputs}/{row.total_outputs} | "
                f"candidate_tradeups={row.candidate_tradeups}"
            )
    if diagnostics.most_repeated_input_skins:
        lines.append("Most repeated input skins: " + ", ".join(diagnostics.most_repeated_input_skins))
    if diagnostics.most_repeated_collections:
        lines.append("Most repeated collections: " + ", ".join(diagnostics.most_repeated_collections))
    if diagnostics.kept_reasons:
        lines.append("Selection notes:")
        lines.extend(f"  - {reason}" for reason in diagnostics.kept_reasons)
    if diagnostics.suggestions:
        lines.append("Suggestions:")
        lines.extend(f"  - {suggestion}" for suggestion in diagnostics.suggestions)
    return "\n".join(lines)


def render_price_debug_report(report: dict[str, object]) -> str:
    lines = [
        "Price debug report:",
        f"  raw_rows={report.get('raw_rows', 0)}",
    ]
    refresh_stats = report.get("refresh_stats") or {}
    if refresh_stats:
        lines.append("Refresh stats:")
        for source, summary in sorted((refresh_stats.get("sources") or {}).items()):
            lines.append(
                "  "
                f"{source}: fetched_rows={summary.get('fetched_rows', 0)} "
                f"matched_rows={summary.get('matched_rows', 0)} "
                f"unmatched_rows={summary.get('unmatched_rows', 0)} "
                f"duration_seconds={summary.get('duration_seconds', 0)}"
            )
    raw_by_rarity = report.get("raw_rows_by_rarity", {})
    if raw_by_rarity:
        lines.append(
            "  raw_rows_by_rarity="
            + ", ".join(f"{name}:{count}" for name, count in sorted(raw_by_rarity.items()))
        )
    raw_by_source = report.get("raw_rows_by_source", {})
    if raw_by_source:
        lines.append(
            "  raw_rows_by_source="
            + ", ".join(f"{name}:{count}" for name, count in sorted(raw_by_source.items()))
        )
    reprocessed = report.get("reprocessed_summary") or {}
    if reprocessed:
        lines.extend(
            [
                "Reprocessed import:",
                f"  produced_rows={reprocessed.get('produced_rows', 0)}",
                f"  matched_rows={reprocessed.get('matched_rows', 0)}",
                f"  unmatched_rows={reprocessed.get('unmatched_rows', 0)}",
                f"  corrected_rows={reprocessed.get('corrected_rows', 0)}",
                f"  split_rows={reprocessed.get('split_rows', 0)}",
                f"  skipped_rows={reprocessed.get('skipped_rows', 0)}",
                f"  ambiguous_rows={reprocessed.get('ambiguous_rows', 0)}",
                f"  duplicate_rows={reprocessed.get('duplicate_rows', 0)}",
            ]
        )
        skipped_reason_counts = reprocessed.get("skipped_reason_counts", {})
        if skipped_reason_counts:
            lines.append("Skipped rows by reason:")
            lines.extend(f"  {key}={value}" for key, value in skipped_reason_counts.items())
        if reprocessed.get("skipped_examples"):
            lines.append("Skipped examples:")
            lines.extend(f"  - {item}" for item in reprocessed["skipped_examples"][:10])
        if reprocessed.get("unmatched_examples"):
            lines.append("Unmatched examples:")
            lines.extend(f"  - {item}" for item in reprocessed["unmatched_examples"][:10])
        if reprocessed.get("mapping_examples"):
            lines.append("Mapping preview:")
            lines.extend(f"  - {item}" for item in reprocessed["mapping_examples"][:10])
    cleaning = report.get("cleaning_summary") or {}
    if cleaning:
        lines.extend(
            [
                "Cleaning summary:",
                f"  valid_rows={cleaning.get('valid_rows', 0)}",
                f"  rejected_rows={cleaning.get('rejected_rows', 0)}",
            ]
        )
        rejected_reason_counts = cleaning.get("rejected_reason_counts", {})
        if rejected_reason_counts:
            lines.append("Rejected rows by reason:")
            lines.extend(f"  {key}={value}" for key, value in rejected_reason_counts.items())
        if cleaning.get("outlier_examples"):
            lines.append("Outlier examples:")
            lines.extend(f"  - {item}" for item in cleaning["outlier_examples"][:10])
        if cleaning.get("missing_wear_prices"):
            lines.append("Missing wear prices:")
            lines.extend(f"  - {item}" for item in cleaning["missing_wear_prices"][:10])
    if report.get("duplicate_rows"):
        lines.append(f"Stored duplicate rows={report.get('duplicate_rows', 0)}")
    if report.get("duplicate_examples"):
        lines.append("Stored duplicate examples:")
        lines.extend(f"  - {item}" for item in report["duplicate_examples"][:10])
    if report.get("suspicious_price_examples"):
        lines.append("Suspicious price examples:")
        lines.extend(f"  - {item}" for item in report["suspicious_price_examples"][:10])
    if report.get("mapping_preview"):
        lines.append("Stored row preview:")
        lines.extend(f"  - {item}" for item in report["mapping_preview"][:10])
    source_comparison = report.get("source_comparison") or {}
    if source_comparison.get("only_skinport"):
        lines.append("Only on Skinport:")
        lines.extend(f"  - {item}" for item in source_comparison["only_skinport"][:10])
    if source_comparison.get("only_steam"):
        lines.append("Only on Steam:")
        lines.extend(f"  - {item}" for item in source_comparison["only_steam"][:10])
    if source_comparison.get("both_sources"):
        lines.append("Both sources with biggest price differences:")
        for row in source_comparison["both_sources"][:10]:
            lines.append(
                "  "
                f"{row['market_hash_name']}: steam={row['steam_price']:.2f} "
                f"skinport={row['skinport_price']:.2f} diff={row['absolute_difference']:.2f}"
            )
    return "\n".join(lines)


def render_price_repair_report(report: dict[str, object]) -> str:
    lines = [
        "Price repair report:",
        f"  preview_only={report.get('preview_only', False)}",
        f"  before_rows={report.get('before_rows', 0)}",
        f"  after_rows={report.get('after_rows', 0)}",
        f"  removed_rows={report.get('removed_rows', 0)}",
    ]
    summary = report.get("summary") or {}
    if summary:
        lines.extend(
            [
                "Repair summary:",
                f"  matched_rows={summary.get('matched_rows', 0)}",
                f"  unmatched_rows={summary.get('unmatched_rows', 0)}",
                f"  corrected_rows={summary.get('corrected_rows', 0)}",
                f"  split_rows={summary.get('split_rows', 0)}",
                f"  skipped_rows={summary.get('skipped_rows', 0)}",
            ]
        )
        if summary.get("skipped_reason_counts"):
            lines.append("Skipped rows by reason:")
            lines.extend(f"  {key}={value}" for key, value in summary["skipped_reason_counts"].items())
    if report.get("changed_examples"):
        lines.append("Changed examples:")
        lines.extend(f"  - {item}" for item in report["changed_examples"][:10])
    if report.get("mapping_examples"):
        lines.append("Mapping examples:")
        lines.extend(f"  - {item}" for item in report["mapping_examples"][:10])
    validation = report.get("validation_summary") or {}
    if validation:
        lines.extend(
            [
                "Validation summary:",
                f"  valid_rows={validation.get('valid_rows', 0)}",
                f"  rejected_rows={validation.get('rejected_rows', 0)}",
            ]
        )
        if validation.get("rejected_reason_counts"):
            lines.append("Rejected rows by reason:")
            lines.extend(f"  {key}={value}" for key, value in validation["rejected_reason_counts"].items())
    return "\n".join(lines)


def render_coverage_report(report: dict[str, object]) -> str:
    global_row = report.get("global", {})
    pipeline = report.get("pipeline", {})
    freshness = report.get("freshness", {})
    lines = [
        "Coverage report:",
        f"  total_tradeup_eligible_skins={global_row.get('total_tradeup_eligible_skins', 0)}",
        f"  raw_matched_skins={global_row.get('raw_matched_skins', 0)}",
        f"  usable_priced_skins={global_row.get('usable_priced_skins', 0)}",
        f"  usable_coverage_percent={global_row.get('usable_coverage_percent', 0)}",
        f"  ready_collection_groups={global_row.get('ready_collection_groups', 0)}",
        f"  almost_ready_collection_groups={global_row.get('almost_ready_collection_groups', 0)}",
        f"  blocked_collection_groups={global_row.get('blocked_collection_groups', 0)}",
        "Pipeline:",
        f"  stored_rows={pipeline.get('stored_rows', 0)}",
        f"  fresh_rows={pipeline.get('fresh_rows', 0)}",
        f"  stale_rows={pipeline.get('stale_rows', 0)}",
        f"  parsed_rows={pipeline.get('parsed_rows', 0)}",
        f"  matched_rows={pipeline.get('matched_rows', 0)}",
        f"  unmatched_rows={pipeline.get('unmatched_rows', 0)}",
        f"  skipped_rows={pipeline.get('skipped_rows', 0)}",
        f"  usable_rows={pipeline.get('usable_rows', 0)}",
        f"  rejected_rows={pipeline.get('rejected_rows', 0)}",
    ]
    if pipeline.get("fetched_rows_by_source"):
        lines.append(
            "Fetched/stored by source: "
            + ", ".join(f"{name}={count}" for name, count in sorted(pipeline["fetched_rows_by_source"].items()))
        )
    if pipeline.get("rejected_reason_counts"):
        lines.append("Rejected by reason:")
        lines.extend(f"  {key}={value}" for key, value in pipeline["rejected_reason_counts"].items())
    if pipeline.get("skipped_reason_counts"):
        lines.append("Skipped import rows by reason:")
        lines.extend(f"  {key}={value}" for key, value in pipeline["skipped_reason_counts"].items())
    tier_rows = report.get("tier_coverage") or []
    if tier_rows:
        lines.append("Tier coverage:")
        for row in tier_rows:
            lines.append(
                "  "
                f"{row['input_rarity']} -> {row['output_rarity']}: "
                f"inputs={row['priced_inputs']}/{row['total_inputs']} "
                f"outputs={row['priced_outputs']}/{row['total_outputs']} "
                f"fresh_inputs={row.get('fresh_inputs', 0)} "
                f"stale_inputs={row.get('stale_inputs', 0)} "
                f"fresh_outputs={row.get('fresh_outputs', 0)} "
                f"stale_outputs={row.get('stale_outputs', 0)} "
                f"ready={row['ready_collection_groups']} "
                f"almost_ready={row['almost_ready_collection_groups']} "
                f"blocked={row['blocked_collection_groups']}"
            )
    if report.get("source_coverage"):
        source_row = report["source_coverage"]
        lines.append(
            "Source coverage: "
            f"steam_only={source_row.get('steam_only_count', 0)} "
            f"skinport_only={source_row.get('skinport_only_count', 0)} "
            f"combined={source_row.get('combined_count', 0)} "
            f"fallback_to_skinport={source_row.get('fallback_to_skinport_count', 0)}"
        )
    if freshness:
        lines.append(
            "Freshness: "
            f"fresh_rows={freshness.get('fresh_rows', 0)} "
            f"stale_rows={freshness.get('stale_rows', 0)} "
            f"usable_rows={freshness.get('usable_rows', 0)}"
        )
        by_source = freshness.get("by_source") or {}
        if by_source:
            lines.append("Freshness by source:")
            for source, row in by_source.items():
                lines.append(
                    "  "
                    f"{source}: fresh={row.get('fresh_rows', 0)} "
                    f"stale={row.get('stale_rows', 0)} "
                    f"usable={row.get('usable_rows', 0)} "
                    f"max_age={row.get('max_age_hours', 'n/a')}"
                )
    if report.get("wear_coverage"):
        lines.append(
            "Missing wear coverage: "
            + ", ".join(f"{wear}={count}" for wear, count in report["wear_coverage"].items())
        )
    collection_rows = report.get("collection_coverage") or []
    if collection_rows:
        lines.append("Collection blockers:")
        for row in collection_rows[:15]:
            lines.append(
                "  "
                f"{row['collection']} {row['input_rarity']} -> {row['output_rarity']}: "
                f"{row['status']} | {row['reason']} | "
                f"inputs={row['priced_inputs']}/{row['total_inputs']} "
                f"outputs={row['priced_outputs']}/{row['total_outputs']} "
                f"fresh_inputs={row.get('fresh_inputs', 0)} "
                f"stale_inputs={row.get('stale_inputs', 0)} "
                f"fresh_outputs={row.get('fresh_outputs', 0)} "
                f"stale_outputs={row.get('stale_outputs', 0)} "
                f"missing_wear={row['missing_wear_prices']}"
            )
    priority_targets = report.get("priority_targets") or []
    if priority_targets:
        lines.append("Top repair targets:")
        for row in priority_targets[:15]:
            lines.append(
                "  "
                f"{row['market_hash_name']} score={row['score']} | "
                + "; ".join(row.get("reasons", [])[:2])
                + (" | stale blocker" if row.get("stale_blocker") else "")
            )
    return "\n".join(lines)


def render_coverage_repair_report(report: dict[str, object]) -> str:
    before = report.get("before", {})
    after = report.get("after", {})
    lines = [
        "Coverage repair report:",
        f"  mode={report.get('mode', 'coverage')}",
        f"  preview_only={report.get('preview_only', False)}",
        f"  requested_market_hash_names={report.get('requested_market_hash_names', 0)}",
        f"  usable_skin_gain={report.get('usable_skin_gain', 0)}",
        f"  ready_collection_gain={report.get('ready_collection_gain', 0)}",
    ]
    if report.get("market_hash_names"):
        lines.append("Requested targets:")
        lines.extend(f"  - {item}" for item in report["market_hash_names"][:20])
    if before:
        lines.append(
            "Before: "
            f"usable_skins={before.get('global', {}).get('usable_priced_skins', 0)} "
            f"ready_collection_groups={before.get('global', {}).get('ready_collection_groups', 0)} "
            f"fresh_rows={before.get('freshness', {}).get('fresh_rows', 0)} "
            f"stale_rows={before.get('freshness', {}).get('stale_rows', 0)}"
        )
    if after:
        lines.append(
            "After: "
            f"usable_skins={after.get('global', {}).get('usable_priced_skins', 0)} "
            f"ready_collection_groups={after.get('global', {}).get('ready_collection_groups', 0)} "
            f"fresh_rows={after.get('freshness', {}).get('fresh_rows', 0)} "
            f"stale_rows={after.get('freshness', {}).get('stale_rows', 0)}"
        )
    refresh_report = report.get("refresh_report") or {}
    if refresh_report.get("summaries"):
        lines.append(f"Refresh duration={refresh_report.get('duration_seconds', 0):.2f}s")
        for row in refresh_report["summaries"]:
            lines.append(
                "  "
                f"{row.get('source')}: fetched={row.get('fetched_rows', 0)} "
                f"matched={row.get('matched_rows', 0)} "
                f"unmatched={row.get('unmatched_rows', 0)} "
                f"error={row.get('error') or 'none'}"
            )
    return "\n".join(lines)
