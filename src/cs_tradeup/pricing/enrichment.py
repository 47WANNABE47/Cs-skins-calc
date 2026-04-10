"""Price cleaning, enrichment, and validation helpers."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import PriceAggregation, Wear
from cs_tradeup.time_utils import ensure_utc, utc_now

DEFAULT_SOURCE_WEIGHTS: dict[str, float] = {
    "manual": 1.0,
    "canonical-csv": 0.9,
    "csv": 0.85,
    "steam": 0.88,
    "skinport": 0.85,
    "skinport-out-of-stock": 0.82,
    "scraped": 0.7,
    "site-provider": 0.7,
    "pasted-table": 0.6,
}

DEFAULT_SOURCE_MAX_PRICE_AGE_HOURS: dict[str, int | None] = {
    "steam": 24,
    "skinport": 72,
    "skinport-out-of-stock": 120,
    "manual": 168,
    "canonical-csv": 168,
    "csv": 168,
    "scraped": 72,
    "site-provider": 72,
    "pasted-table": 72,
}


@dataclass(slots=True, frozen=True)
class PriceCleaningConfig:
    aggregation: PriceAggregation = PriceAggregation.LOWEST
    require_full_wear: bool = False
    max_price_age_hours: int | None = 24
    thin_quantity_threshold: int = 2
    outlier_threshold: float = 0.4
    source_weights: dict[str, float] | None = field(default_factory=lambda: DEFAULT_SOURCE_WEIGHTS.copy())
    source_max_price_age_hours: dict[str, int | None] | None = field(
        default_factory=lambda: DEFAULT_SOURCE_MAX_PRICE_AGE_HOURS.copy()
    )
    strict_global_age: bool = False


@dataclass(slots=True, frozen=True)
class RejectedPriceRow:
    entry: PriceEntry
    reason: str
    detail: str | None = None


@dataclass(slots=True, frozen=True)
class PriceValidationSummary:
    total_rows: int
    valid_rows: int
    rejected_rows: int
    warnings: tuple[str, ...]
    missing_data_summary: tuple[str, ...]
    low_liquidity_count: int
    thin_data_count: int
    source_counts: dict[str, int]
    rejected_reason_counts: dict[str, int]
    outlier_examples: tuple[str, ...]


@dataclass(slots=True, frozen=True)
class ValidatedPriceDataset:
    cleaned_entries: list[PriceEntry]
    rejected_rows: list[RejectedPriceRow]
    summary: PriceValidationSummary


def validate_and_clean_prices(
    skins: list[Skin],
    prices: list[PriceEntry],
    *,
    config: PriceCleaningConfig,
) -> ValidatedPriceDataset:
    known_skins = {skin.full_name: skin for skin in skins}
    rejected: list[RejectedPriceRow] = []
    accepted: list[PriceEntry] = []
    warnings: list[str] = []
    now = utc_now()

    for entry in prices:
        if entry.full_name not in known_skins:
            rejected.append(RejectedPriceRow(entry, "unknown skin"))
            continue
        if entry.timestamp is None:
            rejected.append(RejectedPriceRow(entry, "missing timestamp"))
            continue
        if is_price_entry_stale(entry, config=config, reference_time=now):
            rejected.append(
                RejectedPriceRow(
                    entry,
                    "stale price",
                    detail=_stale_price_detail(entry, config=config, reference_time=now),
                )
            )
            continue
        accepted.append(entry)

    grouped: dict[tuple[str, Wear, bool, bool, str, str], list[PriceEntry]] = defaultdict(list)
    for entry in accepted:
        grouped[(entry.full_name, entry.wear, entry.stattrak, entry.souvenir, entry.source, entry.currency)].append(entry)

    cleaned: list[PriceEntry] = []
    low_liquidity_count = 0
    thin_data_count = 0

    for group_entries in grouped.values():
        without_outliers = _remove_low_outliers(group_entries, config.outlier_threshold, rejected)
        if not without_outliers:
            continue
        total_quantity = sum(entry.quantity or 0 for entry in without_outliers)
        if total_quantity < config.thin_quantity_threshold:
            low_liquidity_count += 1
        if len(without_outliers) <= 1:
            thin_data_count += 1
        cleaned.extend(without_outliers)

    missing_wear_summary = _missing_wear_summary(skins, cleaned)
    if missing_wear_summary:
        warnings.extend(missing_wear_summary)

    if config.require_full_wear and missing_wear_summary:
        blocked = {warning.split(" missing wear-specific prices: ", 1)[0] for warning in missing_wear_summary}
        cleaned = [entry for entry in cleaned if entry.full_name not in blocked]
        warnings.append("Full-wear requirement removed skins with incomplete wear coverage.")

    summary = PriceValidationSummary(
        total_rows=len(prices),
        valid_rows=len(cleaned),
        rejected_rows=len(rejected),
        warnings=tuple(warnings),
        missing_data_summary=tuple(missing_wear_summary),
        low_liquidity_count=low_liquidity_count,
        thin_data_count=thin_data_count,
        source_counts=dict(Counter(entry.source for entry in cleaned)),
        rejected_reason_counts=dict(Counter(row.reason for row in rejected)),
        outlier_examples=tuple(
            f"{row.entry.market_name} [{row.entry.wear.value}] {row.detail}"
            for row in rejected
            if row.reason == "low-price outlier" and row.detail
        )[:10],
    )
    return ValidatedPriceDataset(cleaned_entries=cleaned, rejected_rows=rejected, summary=summary)


def _remove_low_outliers(
    entries: list[PriceEntry],
    outlier_threshold: float,
    rejected: list[RejectedPriceRow],
) -> list[PriceEntry]:
    if len(entries) < 3:
        return entries
    ordered_prices = sorted(entry.price for entry in entries)
    midpoint = ordered_prices[len(ordered_prices) // 2]
    second_lowest = ordered_prices[1]
    floor = midpoint * (1.0 - outlier_threshold)
    neighbor_floor = second_lowest * (1.0 - (outlier_threshold / 2.0))
    kept: list[PriceEntry] = []
    for entry in entries:
        if entry.price < floor and entry.price < neighbor_floor:
            rejected.append(
                RejectedPriceRow(
                    entry,
                    "low-price outlier",
                    detail=(
                        f"(price={entry.price:.2f}, floor={floor:.2f}, "
                        f"next_price_floor={neighbor_floor:.2f})"
                    ),
                )
            )
            continue
        kept.append(entry)
    return kept


def effective_max_price_age_hours_for_source(source: str, config: PriceCleaningConfig) -> int | None:
    source_specific = config.source_max_price_age_hours or {}
    if config.strict_global_age:
        return config.max_price_age_hours
    if source in source_specific:
        return source_specific[source]
    family = _source_family_name(source)
    if family in source_specific:
        return source_specific[family]
    return config.max_price_age_hours


def is_price_entry_stale(
    entry: PriceEntry,
    *,
    config: PriceCleaningConfig,
    reference_time=None,
) -> bool:
    if entry.timestamp is None:
        return True
    max_age_hours = effective_max_price_age_hours_for_source(entry.source, config)
    if max_age_hours is None:
        return False
    now = ensure_utc(reference_time) if reference_time is not None else utc_now()
    stale_cutoff = now - timedelta(hours=max_age_hours)
    return ensure_utc(entry.timestamp) < stale_cutoff


def _stale_price_detail(
    entry: PriceEntry,
    *,
    config: PriceCleaningConfig,
    reference_time,
) -> str:
    now = ensure_utc(reference_time)
    timestamp = ensure_utc(entry.timestamp)
    age_hours = max((now - timestamp).total_seconds() / 3600.0, 0.0)
    max_age_hours = effective_max_price_age_hours_for_source(entry.source, config)
    if max_age_hours is None:
        return f"(source={entry.source}, age={age_hours:.1f}h, max_age=disabled)"
    return f"(source={entry.source}, age={age_hours:.1f}h, max_age={max_age_hours}h)"


def _missing_wear_summary(skins: list[Skin], prices: list[PriceEntry]) -> list[str]:
    by_skin_wear: dict[str, set[Wear]] = defaultdict(set)
    for entry in prices:
        by_skin_wear[entry.full_name].add(entry.wear)
    warnings: list[str] = []
    for skin in skins:
        available_wears = by_skin_wear.get(skin.full_name)
        if not available_wears:
            continue
        missing = [wear.value for wear in _valid_wears_for_skin(skin) if wear not in available_wears]
        if missing:
            warnings.append(f"{skin.full_name} missing wear-specific prices: {', '.join(missing)}")
    return warnings


def _valid_wears_for_skin(skin: Skin) -> tuple[Wear, ...]:
    wear_ranges = {
        Wear.FACTORY_NEW: (0.00, 0.07),
        Wear.MINIMAL_WEAR: (0.07, 0.15),
        Wear.FIELD_TESTED: (0.15, 0.38),
        Wear.WELL_WORN: (0.38, 0.45),
        Wear.BATTLE_SCARRED: (0.45, 1.00),
    }
    valid: list[Wear] = []
    for wear, (wear_min, wear_max) in wear_ranges.items():
        if skin.float_max >= wear_min and skin.float_min <= wear_max:
            valid.append(wear)
    return tuple(valid)


def _source_family_name(source: str) -> str:
    lowered = source.lower()
    if lowered.startswith("steam"):
        return "steam"
    if lowered.startswith("skinport"):
        return "skinport"
    return lowered
