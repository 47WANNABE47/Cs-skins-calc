"""Scan diagnostics for explaining zero-results scans and filter fallout."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.tradeup import TradeUpResult
from cs_tradeup.pricing.enrichment import ValidatedPriceDataset

if TYPE_CHECKING:
    from cs_tradeup.app import ScanOptions


@dataclass(slots=True, frozen=True)
class DiagnosticExamples:
    unmatched_skin_names: tuple[str, ...] = ()
    missing_input_price_skins: tuple[str, ...] = ()
    missing_output_price_skins: tuple[str, ...] = ()
    collections_missing_outputs: tuple[str, ...] = ()
    missing_wear_price_skins: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class CollectionDiagnostic:
    collection: str
    input_rarity: str
    output_rarity: str
    total_inputs: int
    priced_inputs: int
    total_outputs: int
    priced_outputs: int
    candidate_tradeups: int
    status: str
    reason: str


@dataclass(slots=True, frozen=True)
class ScanDiagnostics:
    metadata_loaded: bool
    price_rows_loaded: int
    matched_price_rows: int
    unmatched_price_rows: int
    unmatched_skins_count: int
    collections_with_valid_rarity_transitions: int
    scannable_collections: int
    missing_input_prices: int
    missing_output_prices: int
    missing_wear_specific_prices: int
    stale_prices_excluded: int
    low_confidence_excluded: int
    single_observation_excluded: int
    raw_candidate_contracts: int
    raw_possible_tradeups: int
    validated_tradeups: int
    pre_display_tradeups: int
    filtered_tradeups: int
    duplicate_tradeups_removed: int
    near_duplicate_tradeups_removed: int
    negative_ev_tradeups: int
    removed_by_quality_filters: int
    removed_by_user_filters: int
    all_candidate_tradeups_negative_ev: bool
    all_candidates_filtered_by_default_rules: bool
    blocker_counts: dict[str, int] = field(default_factory=dict)
    filter_reason_counts: dict[str, int] = field(default_factory=dict)
    examples: DiagnosticExamples = field(default_factory=DiagnosticExamples)
    suggestions: tuple[str, ...] = ()
    collection_diagnostics: tuple[CollectionDiagnostic, ...] = ()
    most_repeated_input_skins: tuple[str, ...] = ()
    most_repeated_collections: tuple[str, ...] = ()
    kept_reasons: tuple[str, ...] = ()


def build_scan_diagnostics(
    *,
    skins: list[Skin],
    raw_prices: list[PriceEntry],
    cleaned_dataset: ValidatedPriceDataset | None,
    raw_candidate_contracts: int,
    raw_results: list[TradeUpResult],
    assessed_results: list[TradeUpResult],
    pre_display_results: list[TradeUpResult],
    final_results: list[TradeUpResult],
    selection_summary: object | None,
    options: ScanOptions,
) -> ScanDiagnostics:
    known_skins = {skin.full_name: skin for skin in skins}
    unmatched_entries = [entry for entry in raw_prices if entry.full_name not in known_skins]
    matched_entries = [entry for entry in raw_prices if entry.full_name in known_skins]
    unmatched_names = sorted({entry.full_name for entry in unmatched_entries})

    valid_transitions = _filter_transition_groups(_valid_transition_groups(skins), options)
    grouped_cleaned = _group_prices_by_name(cleaned_dataset.cleaned_entries if cleaned_dataset else [])
    scannable_groups = {
        group_key
        for group_key, skin in valid_transitions.items()
        if any(
            any(entry for entry in grouped_cleaned.get(input_skin.full_name, []) if not entry.souvenir)
            for input_skin in _input_skins_for_group(skins, skin)
        )
    }

    missing_input_price_skins = sorted(
        input_skin.full_name
        for skin in valid_transitions.values()
        for input_skin in _input_skins_for_group(skins, skin)
        if not grouped_cleaned.get(input_skin.full_name)
    )

    output_price_groups = _output_price_groups(
        _expected_outputs_for_groups(skins, valid_transitions),
        cleaned_dataset.cleaned_entries if cleaned_dataset else [],
    )
    collections_missing_outputs = sorted(group for group, _ in valid_transitions if group not in output_price_groups)
    missing_output_price_skins = sorted(
        output_skin.full_name
        for output_skin in _expected_outputs_for_groups(skins, valid_transitions)
        if not grouped_cleaned.get(output_skin.full_name)
    )

    rejected_reasons = Counter(row.reason for row in (cleaned_dataset.rejected_rows if cleaned_dataset else []))
    quality_reason_counts = Counter()
    for result in assessed_results:
        if result.is_usable:
            continue
        for flag in result.quality_flags:
            quality_reason_counts[flag] += 1

    missing_wear_examples = _relevant_missing_wear_examples(assessed_results)

    user_filter_counts = _user_filter_counts(assessed_results, pre_display_results, options)
    filter_reason_counts = {
        "input_stale": quality_reason_counts["Input prices are stale."],
        "output_stale": quality_reason_counts["Output prices are stale."],
        "input_single_observation": quality_reason_counts["Input prices are based on a single observation."],
        "output_single_observation": quality_reason_counts["Output prices are based on a single observation."],
        "missing_output_wear_prices": quality_reason_counts["One or more outputs are missing wear-specific prices."],
        "missing_wear_prices": quality_reason_counts["One or more involved skins are missing wear-specific prices."],
        **user_filter_counts,
    }

    removed_by_quality = len(raw_results) - sum(1 for result in assessed_results if result.is_usable)
    quality_visible_pool = len(assessed_results) if options.relaxed_quality_filters else sum(
        1 for result in assessed_results if result.is_usable
    )
    removed_by_user = max(quality_visible_pool - len(pre_display_results), 0)
    negative_ev_count = sum(1 for result in raw_results if result.expected_profit <= 0)
    repeated_skin_rows = tuple(
        f"{name} x{count}"
        for name, count in getattr(selection_summary, "most_repeated_input_skins", ())[:5]
    )
    repeated_collection_rows = tuple(
        f"{name} x{count}"
        for name, count in getattr(selection_summary, "most_repeated_collections", ())[:5]
    )

    blocker_counts = {
        "metadata_not_loaded": 0 if skins else 1,
        "no_price_data_loaded": 0 if raw_prices else 1,
        "price_rows_not_matching_metadata": len(unmatched_entries),
        "unmatched_skins_count": len(unmatched_names),
        "no_collections_with_valid_rarity_transitions": 0 if valid_transitions else 1,
        "no_scannable_collections": 0 if scannable_groups else 1,
        "missing_input_prices": len(missing_input_price_skins),
        "missing_output_prices": len(missing_output_price_skins),
        "missing_wear_specific_prices": quality_reason_counts["One or more involved skins are missing wear-specific prices."],
        "stale_prices_excluded": rejected_reasons["stale price"],
        "low_confidence_prices_excluded": removed_by_quality,
        "single_observation_prices_excluded": (
            filter_reason_counts["input_single_observation"] + filter_reason_counts["output_single_observation"]
        ),
        "all_candidate_tradeups_negative_ev": 1 if raw_results and negative_ev_count == len(raw_results) else 0,
        "all_candidate_tradeups_filtered_by_default_backend_rules": 1 if raw_results and not any(result.is_usable for result in assessed_results) else 0,
    }

    suggestions = tuple(_build_suggestions(blocker_counts, unmatched_names, collections_missing_outputs))
    collection_diagnostics = tuple(
        _build_collection_diagnostics(
            skins=skins,
            valid_transitions=valid_transitions,
            grouped_cleaned=grouped_cleaned,
            raw_results=raw_results,
        )
    )
    return ScanDiagnostics(
        metadata_loaded=bool(skins),
        price_rows_loaded=len(raw_prices),
        matched_price_rows=len(matched_entries),
        unmatched_price_rows=len(unmatched_entries),
        unmatched_skins_count=len(unmatched_names),
        collections_with_valid_rarity_transitions=len(valid_transitions),
        scannable_collections=len(scannable_groups),
        missing_input_prices=len(missing_input_price_skins),
        missing_output_prices=len(missing_output_price_skins),
        missing_wear_specific_prices=len(missing_wear_examples),
        stale_prices_excluded=rejected_reasons["stale price"],
        low_confidence_excluded=removed_by_quality,
        single_observation_excluded=(
            filter_reason_counts["input_single_observation"] + filter_reason_counts["output_single_observation"]
        ),
        raw_candidate_contracts=raw_candidate_contracts,
        raw_possible_tradeups=len(raw_results),
        validated_tradeups=sum(1 for result in assessed_results if result.is_usable),
        pre_display_tradeups=len(pre_display_results),
        filtered_tradeups=len(final_results),
        duplicate_tradeups_removed=int(getattr(selection_summary, "exact_duplicates_removed", 0) or 0),
        near_duplicate_tradeups_removed=int(getattr(selection_summary, "near_duplicates_removed", 0) or 0),
        negative_ev_tradeups=negative_ev_count,
        removed_by_quality_filters=removed_by_quality,
        removed_by_user_filters=removed_by_user,
        all_candidate_tradeups_negative_ev=bool(raw_results) and negative_ev_count == len(raw_results),
        all_candidates_filtered_by_default_rules=bool(raw_results) and not any(result.is_usable for result in assessed_results),
        blocker_counts=blocker_counts,
        filter_reason_counts=filter_reason_counts,
        examples=DiagnosticExamples(
            unmatched_skin_names=tuple(unmatched_names[:8]),
            missing_input_price_skins=tuple(missing_input_price_skins[:8]),
            missing_output_price_skins=tuple(missing_output_price_skins[:8]),
            collections_missing_outputs=tuple(collections_missing_outputs[:8]),
            missing_wear_price_skins=tuple(missing_wear_examples[:8]),
        ),
        suggestions=suggestions,
        collection_diagnostics=collection_diagnostics,
        most_repeated_input_skins=repeated_skin_rows,
        most_repeated_collections=repeated_collection_rows,
        kept_reasons=tuple(getattr(selection_summary, "kept_reasons", ()) or ()),
    )


def _valid_transition_groups(skins: list[Skin]) -> dict[tuple[str, object], Skin]:
    by_group_rarity: dict[tuple[str, object], list[Skin]] = defaultdict(list)
    for skin in skins:
        by_group_rarity[(skin.output_group_key or skin.collection, skin.rarity)].append(skin)

    valid: dict[tuple[str, object], Skin] = {}
    for skin in skins:
        next_rarity = skin.next_rarity or skin.rarity.next_tradeup_rarity()
        group = skin.output_group_key or skin.collection
        if not skin.tradeup_eligible or next_rarity is None:
            continue
        if by_group_rarity.get((group, next_rarity)):
            valid[(group, skin.rarity)] = skin
    return valid


def _expected_outputs_for_groups(skins: list[Skin], valid_transitions: dict[tuple[str, object], Skin]) -> list[Skin]:
    by_group_rarity: dict[tuple[str, object], list[Skin]] = defaultdict(list)
    for skin in skins:
        by_group_rarity[(skin.output_group_key or skin.collection, skin.rarity)].append(skin)

    outputs: list[Skin] = []
    for group_key, skin in valid_transitions.items():
        group, _ = group_key
        next_rarity = skin.next_rarity or skin.rarity.next_tradeup_rarity()
        outputs.extend(by_group_rarity.get((group, next_rarity), []))
    return outputs


def _input_skins_for_group(skins: list[Skin], representative_skin: Skin) -> list[Skin]:
    group = representative_skin.output_group_key or representative_skin.collection
    return [
        skin
        for skin in skins
        if (skin.output_group_key or skin.collection) == group and skin.rarity == representative_skin.rarity
    ]


def _filter_transition_groups(
    valid_transitions: dict[tuple[str, object], Skin],
    options: ScanOptions,
) -> dict[tuple[str, object], Skin]:
    filtered: dict[tuple[str, object], Skin] = {}
    for group_key, skin in valid_transitions.items():
        group, _ = group_key
        next_rarity = skin.next_rarity or skin.rarity.next_tradeup_rarity()
        if options.rarity and skin.rarity != options.rarity:
            continue
        if options.target_rarity and next_rarity != options.target_rarity:
            continue
        if options.collection and skin.collection != options.collection and group != options.collection:
            continue
        filtered[group_key] = skin
    return filtered


def _output_price_groups(output_skins: list[Skin], cleaned_entries: list[PriceEntry]) -> set[str]:
    by_name = _group_prices_by_name(cleaned_entries)
    groups: set[str] = set()
    for skin in output_skins:
        if by_name.get(skin.full_name):
            groups.add(skin.output_group_key or skin.collection)
    return groups


def _group_prices_by_name(entries: list[PriceEntry]) -> dict[str, list[PriceEntry]]:
    grouped: dict[str, list[PriceEntry]] = defaultdict(list)
    for entry in entries:
        grouped[entry.full_name].append(entry)
    return grouped


def _relevant_missing_wear_examples(assessed_results: list[TradeUpResult]) -> list[str]:
    examples: set[str] = set()
    for result in assessed_results:
        if "One or more involved skins are missing wear-specific prices." not in result.quality_flags:
            continue
        for item in result.contract.items:
            examples.add(item.skin.full_name)
        for outcome in result.outcomes:
            if outcome.price is None:
                examples.add(outcome.skin.full_name)
    return sorted(examples)


def _user_filter_counts(
    assessed_results: list[TradeUpResult],
    final_results: list[TradeUpResult],
    options: ScanOptions,
) -> dict[str, int]:
    usable = [result for result in assessed_results if result.is_usable]
    counts = {
        "below_confidence_threshold": 0,
        "below_min_ev": 0,
        "below_min_profit_chance": 0,
        "above_max_worst_case_loss": 0,
        "wear_target_miss": 0,
    }
    final_ids = {id(result) for result in final_results}
    for result in usable:
        if id(result) in final_ids:
            continue
        if options.only_high_confidence and result.confidence_level != "high":
            counts["below_confidence_threshold"] += 1
            continue
        if options.min_confidence_score is not None and result.confidence_score < options.min_confidence_score:
            counts["below_confidence_threshold"] += 1
            continue
        if options.min_ev is not None and result.expected_value < options.min_ev:
            counts["below_min_ev"] += 1
            continue
        if options.min_chance_to_profit is not None and result.chance_to_profit < options.min_chance_to_profit:
            counts["below_min_profit_chance"] += 1
            continue
        if options.max_worst_case_loss is not None and result.worst_case_loss is not None and result.worst_case_loss > options.max_worst_case_loss:
            counts["above_max_worst_case_loss"] += 1
            continue
        if options.wear_targets and not any(outcome.output_wear in options.wear_targets for outcome in result.outcomes):
            counts["wear_target_miss"] += 1
            continue
    return counts


def _build_suggestions(
    blocker_counts: dict[str, int],
    unmatched_names: list[str],
    collections_missing_outputs: list[str],
) -> list[str]:
    suggestions: list[str] = []
    if blocker_counts["metadata_not_loaded"]:
        suggestions.append("Load or refresh the canonical metadata file before scanning.")
    if blocker_counts["no_price_data_loaded"]:
        suggestions.append("Import price data first, then rerun the scan.")
    if unmatched_names:
        suggestions.append("Check market-name normalization so imported prices match metadata names exactly.")
    if blocker_counts["stale_prices_excluded"]:
        suggestions.append("Refresh stale prices or raise the maximum price age for diagnostics.")
    if blocker_counts["missing_wear_specific_prices"]:
        suggestions.append("Import fuller wear coverage for the skins involved in your target collections.")
    if collections_missing_outputs:
        suggestions.append("Add price coverage for likely output skins so contracts can be valued.")
    if blocker_counts["all_candidate_tradeups_negative_ev"]:
        suggestions.append("Try a lower cost tier or different collections because the current candidates are all negative EV.")
    if blocker_counts["all_candidate_tradeups_filtered_by_default_backend_rules"]:
        suggestions.append("Run diagnose-scan --debug to compare raw candidates against quality-filtered results.")
    return suggestions


def _build_collection_diagnostics(
    *,
    skins: list[Skin],
    valid_transitions: dict[tuple[str, object], Skin],
    grouped_cleaned: dict[str, list[PriceEntry]],
    raw_results: list[TradeUpResult],
) -> list[CollectionDiagnostic]:
    by_group_rarity: dict[tuple[str, object], list[Skin]] = defaultdict(list)
    for skin in skins:
        by_group_rarity[(skin.output_group_key or skin.collection, skin.rarity)].append(skin)

    candidate_counts: Counter[str] = Counter()
    for result in raw_results:
        collections: set[str] = set(result.contract.collections)
        collections.update(item.skin.output_group_key or item.skin.collection for item in result.contract.items)
        for collection in collections:
            candidate_counts[collection] += 1

    rows: list[CollectionDiagnostic] = []
    for group_key, representative_skin in sorted(valid_transitions.items()):
        group, _ = group_key
        next_rarity = representative_skin.next_rarity or representative_skin.rarity.next_tradeup_rarity()
        if next_rarity is None:
            continue
        input_skins = _input_skins_for_group(skins, representative_skin)
        output_skins = by_group_rarity.get((group, next_rarity), [])
        priced_inputs = sum(1 for skin in input_skins if grouped_cleaned.get(skin.full_name))
        priced_outputs = sum(1 for skin in output_skins if grouped_cleaned.get(skin.full_name))
        candidate_tradeups = candidate_counts[group]
        if priced_inputs == 0:
            status = "Excluded"
            reason = "No priced inputs"
        elif priced_outputs == 0:
            status = "Excluded"
            reason = "No priced outputs"
        elif candidate_tradeups == 0:
            status = "Excluded"
            reason = "No candidate trade-ups generated"
        else:
            status = "Included"
            reason = "Candidate trade-ups generated"
        rows.append(
            CollectionDiagnostic(
                collection=group,
                input_rarity=representative_skin.rarity.value,
                output_rarity=next_rarity.value,
                total_inputs=len(input_skins),
                priced_inputs=priced_inputs,
                total_outputs=len(output_skins),
                priced_outputs=priced_outputs,
                candidate_tradeups=candidate_tradeups,
                status=status,
                reason=reason,
            )
        )
    return rows
