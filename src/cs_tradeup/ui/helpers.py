"""Helper functions for the local Streamlit UI."""

from __future__ import annotations

import json
import re
from datetime import date
from dataclasses import asdict
from pathlib import Path

from cs_tradeup.app import ScanOptions, ScanRun, TradeUpApp
from cs_tradeup.cli.formatting import result_to_dict, results_to_csv_text
from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Rarity
from cs_tradeup.pricing.enrichment import PriceCleaningConfig, ValidatedPriceDataset, validate_and_clean_prices
from cs_tradeup.time_utils import ensure_utc


def build_home_summary(app: TradeUpApp) -> dict[str, object]:
    metadata = app.metadata_health()
    skins = app.load_active_skins()
    prices = app.store.load_prices()
    last_import = max((ensure_utc(price.timestamp) for price in prices), default=None)
    dataset = app.validate_prices(PriceCleaningConfig(max_price_age_hours=24)) if skins and prices else None
    warnings = list(dataset.summary.warnings[:10]) if dataset else []
    return {
        "skin_count": len(skins),
        "metadata_loaded": metadata.get("loaded", False),
        "metadata_path": metadata.get("path"),
        "tradeup_eligible_skins": metadata.get("tradeup_eligible_skins", 0),
        "collections_loaded": metadata.get("collections_loaded", 0),
        "missing_mapping_count": metadata.get("missing_mapping_count", 0),
        "validation_error_count": metadata.get("validation_error_count", 0),
        "price_count": len(prices),
        "last_import_timestamp": None if last_import is None else last_import.isoformat(),
        "warnings": warnings,
    }


def preview_price_import(app: TradeUpApp, entries: list[PriceEntry]) -> ValidatedPriceDataset:
    skins = app.load_active_skins()
    return validate_and_clean_prices(
        skins,
        entries,
        config=PriceCleaningConfig(max_price_age_hours=24),
    )


def build_results_payload(scan_run: ScanRun) -> dict[str, str | list[dict[str, object]]]:
    serialized = [result_to_dict(result, idx + 1) for idx, result in enumerate(scan_run.results)]
    return {
        "results": serialized,
        "csv": results_to_csv_text(scan_run.results),
        "json": json.dumps(asdict(scan_run.report), indent=2),
    }


def build_results_table(results: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        {
            "id": item["id"],
            "tradeup_name": item["tradeup_name"],
            "collections": ", ".join(item.get("collections", [])),
            "recipe": ", ".join(f"{entry['count']}x {entry['skin']}" for entry in item.get("recipe_summary", [])[:3]),
            "top_outputs": ", ".join(
                f"{entry['skin']} ({round(entry['probability'] * 100, 1)}%)"
                for entry in item.get("top_outputs_summary", [])[:3]
            ),
            "cost": item["total_cost"],
            "ev": item["expected_value"],
            "roi": item["roi_percent"],
            "chance_to_profit": item["chance_to_profit"],
            "confidence": item["confidence_level"],
            "worst_case": item["worst_case_value"],
            "best_case": item["best_case_value"],
        }
        for item in results
    ]


def build_transition_health(app: TradeUpApp) -> list[dict[str, object]]:
    skins = app.load_active_skins()
    if hasattr(app, "validate_prices"):
        prices = app.validate_prices(PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False)).cleaned_entries
    else:
        prices = app.store.load_prices()
    priced_names = {entry.full_name for entry in prices}
    rows: list[dict[str, object]] = []
    for input_rarity in (Rarity.MIL_SPEC, Rarity.RESTRICTED, Rarity.CLASSIFIED):
        output_rarity = input_rarity.next_tradeup_rarity()
        if output_rarity is None:
            continue
        input_skins = [skin for skin in skins if skin.rarity == input_rarity and skin.tradeup_eligible]
        output_skins = [skin for skin in skins if skin.rarity == output_rarity]
        input_priced = sum(1 for skin in input_skins if skin.full_name in priced_names)
        output_priced = sum(1 for skin in output_skins if skin.full_name in priced_names)
        input_collections = {skin.output_group_key or skin.collection for skin in input_skins if skin.full_name in priced_names}
        output_collections = {skin.output_group_key or skin.collection for skin in output_skins if skin.full_name in priced_names}
        rows.append(
            {
                "transition": f"{input_rarity.value} -> {output_rarity.value}",
                "input_skins": len(input_skins),
                "priced_inputs": input_priced,
                "output_skins": len(output_skins),
                "priced_outputs": output_priced,
                "collections_ready": len(input_collections & output_collections),
            }
        )
    return rows


def build_transition_health_display(app: TradeUpApp) -> list[dict[str, object]]:
    rows = build_transition_health(app)
    display_rows: list[dict[str, object]] = []
    for row in rows:
        collections_ready = int(row["collections_ready"])
        status = "Ready" if collections_ready > 0 else "Needs more prices"
        if row["priced_inputs"] == 0:
            blocked_by = "No priced inputs"
        elif row["priced_outputs"] == 0:
            blocked_by = "No priced outputs"
        elif collections_ready == 0:
            blocked_by = "No ready collections"
        else:
            blocked_by = "Ready to scan"
        display_rows.append(
            {
                "Tier": row["transition"],
                "Status": status,
                "Blocked by": blocked_by,
                "Priced inputs": row["priced_inputs"],
                "Total inputs": row["input_skins"],
                "Priced outputs": row["priced_outputs"],
                "Total outputs": row["output_skins"],
                "Ready collections": collections_ready,
            }
        )
    return display_rows


def load_whats_new(path: str | Path) -> list[dict[str, str]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    updates = [
        {
            "id": _update_id(row),
            "title": str(row["title"]).strip(),
            "date": str(row["date"]).strip(),
            "description": str(row["description"]).strip(),
        }
        for row in payload
        if row.get("title") and row.get("date") and row.get("description")
    ]
    return sorted(updates, key=lambda row: _parse_update_date(row["date"]), reverse=True)


def _parse_update_date(raw: str) -> date:
    return date.fromisoformat(raw)


def _update_id(row: dict[str, object]) -> str:
    raw_id = str(row.get("id") or "").strip()
    if raw_id:
        return raw_id
    title = str(row.get("title") or "").strip().lower()
    date_value = str(row.get("date") or "").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", title).strip("-")
    if slug:
        return f"{date_value}-{slug}"
    return date_value or "update"
