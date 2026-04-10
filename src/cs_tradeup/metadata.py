"""Metadata loading, validation, and summary helpers."""

from __future__ import annotations

import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from cs_tradeup.models.catalog import Skin
from cs_tradeup.models.enums import Rarity
from cs_tradeup.parsers.skin_parser import load_skins


@dataclass(slots=True, frozen=True)
class MetadataValidationReport:
    total_skins: int
    tradeup_eligible_skins: int
    collections_loaded: int
    rarity_transitions_loaded: int
    validation_errors: tuple[str, ...]
    missing_mappings: tuple[str, ...]


def load_metadata(path: str | Path) -> list[Skin]:
    return load_skins(path)


def validate_metadata(skins: list[Skin]) -> MetadataValidationReport:
    errors: list[str] = []
    missing_mappings: list[str] = []
    seen_names: set[tuple[str, str, str]] = set()
    by_group_rarity: dict[tuple[str, Rarity], list[Skin]] = defaultdict(list)

    for skin in skins:
        key = (skin.full_name, skin.collection, skin.rarity.value)
        if key in seen_names:
            errors.append(f"Duplicate ambiguous skin identifier: {skin.full_name} [{skin.collection}] {skin.rarity.value}")
        seen_names.add(key)
        if not skin.collection:
            errors.append(f"Missing collection for {skin.full_name}")
        if skin.float_min > skin.float_max:
            errors.append(f"Invalid float range for {skin.full_name}")
        if skin.next_rarity and skin.next_rarity != skin.rarity.next_tradeup_rarity():
            errors.append(f"Impossible rarity transition for {skin.full_name}: {skin.rarity.value} -> {skin.next_rarity.value}")
        by_group_rarity[(skin.output_group_key or skin.collection, skin.rarity)].append(skin)

    for skin in skins:
        next_rarity = skin.next_rarity or skin.rarity.next_tradeup_rarity()
        if skin.tradeup_eligible and next_rarity is None:
            errors.append(f"Trade-up eligible skin has no next rarity: {skin.full_name}")
        if skin.tradeup_eligible and next_rarity is not None:
            outputs = by_group_rarity.get((skin.output_group_key or skin.collection, next_rarity), [])
            if not outputs:
                missing_mappings.append(
                    f"Missing output mapping for {skin.full_name} [{skin.collection}] {skin.rarity.value} -> {next_rarity.value}"
                )

    return MetadataValidationReport(
        total_skins=len(skins),
        tradeup_eligible_skins=sum(1 for skin in skins if skin.tradeup_eligible),
        collections_loaded=len({skin.collection for skin in skins}),
        rarity_transitions_loaded=sum(1 for skin in skins if skin.next_rarity or skin.rarity.next_tradeup_rarity()),
        validation_errors=tuple(sorted(set(errors))),
        missing_mappings=tuple(sorted(set(missing_mappings))),
    )


def summarize_metadata(skins: list[Skin]) -> dict[str, object]:
    report = validate_metadata(skins)
    return {
        "total_skins": report.total_skins,
        "tradeup_eligible_skins": report.tradeup_eligible_skins,
        "collections_loaded": report.collections_loaded,
        "rarity_transitions_loaded": report.rarity_transitions_loaded,
        "validation_error_count": len(report.validation_errors),
        "missing_mapping_count": len(report.missing_mappings),
        "collection_types": dict(Counter(skin.collection_type for skin in skins)),
    }


def install_metadata(source_path: str | Path, target_path: str | Path) -> Path:
    source = Path(source_path)
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    return target
