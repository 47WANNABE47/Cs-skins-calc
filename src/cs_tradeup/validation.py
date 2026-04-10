"""Validation and confidence checks for pricing and scan results."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta
from math import isclose

from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Wear
from cs_tradeup.models.tradeup import FeeConfig, TradeUpMode, TradeUpResult
from cs_tradeup.pricing.enrichment import (
    DEFAULT_SOURCE_MAX_PRICE_AGE_HOURS,
    PriceCleaningConfig,
    effective_max_price_age_hours_for_source,
    is_price_entry_stale,
)
from cs_tradeup.time_utils import ensure_utc, utc_now
from cs_tradeup.tradeups.float_math import output_float_from_inputs, wear_from_float


@dataclass(slots=True, frozen=True)
class PriceDataValidationReport:
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class ScanValidationReport:
    warnings: tuple[str, ...] = ()
    verified_results: int = 0
    flagged_results: int = 0
    flagged_indexes: tuple[int, ...] = ()
    issues: tuple["ScanMathVerificationIssue", ...] = ()


@dataclass(slots=True, frozen=True)
class ScanMathVerificationIssue:
    tradeup_index: int
    tradeup_name: str
    metric: str
    expected: str
    actual: str
    detail: str


@dataclass(slots=True, frozen=True)
class ScanQualitySummary:
    total_trades_found: int
    high_confidence_trades: int
    filtered_trades: int


def validate_price_data(
    skins: list[Skin],
    prices: list[PriceEntry],
    *,
    stale_after_hours: int = 24,
    thin_quantity_threshold: int = 2,
    source_max_price_age_hours: dict[str, int | None] | None = None,
    strict_global_age: bool = False,
) -> PriceDataValidationReport:
    errors: list[str] = []
    warnings: list[str] = []
    known_names = {skin.full_name: skin for skin in skins}
    by_skin_wear: dict[tuple[str, Wear], list[PriceEntry]] = defaultdict(list)
    by_skin: dict[str, list[PriceEntry]] = defaultdict(list)
    now = utc_now()
    freshness = PriceCleaningConfig(
        max_price_age_hours=stale_after_hours,
        source_max_price_age_hours=(source_max_price_age_hours or DEFAULT_SOURCE_MAX_PRICE_AGE_HOURS.copy()),
        strict_global_age=strict_global_age,
    )

    for entry in prices:
        if entry.full_name not in known_names:
            errors.append(f"Unknown skin in prices: {entry.market_name}")
            continue
        by_skin_wear[(entry.full_name, entry.wear)].append(entry)
        by_skin[entry.full_name].append(entry)

    for (full_name, wear), entries in by_skin_wear.items():
        latest = max(ensure_utc(entry.timestamp) for entry in entries)
        total_quantity = sum(entry.quantity or 0 for entry in entries)
        freshest = max(entries, key=lambda entry: ensure_utc(entry.timestamp))
        if is_price_entry_stale(freshest, config=freshness, reference_time=now):
            max_age = effective_max_price_age_hours_for_source(freshest.source, freshness)
            warnings.append(
                f"Stale prices for {full_name} [{wear.value}] "
                f"(latest {latest.isoformat()}, source={freshest.source}, max_age={max_age}h)."
            )
        if len(entries) <= 1 or total_quantity < thin_quantity_threshold:
            warnings.append(
                f"Thin data for {full_name} [{wear.value}] (observations={len(entries)}, quantity={total_quantity})."
            )

    for full_name, skin in known_names.items():
        if full_name not in by_skin:
            continue
        missing_wears = [
            wear.value
            for wear in _valid_wears_for_skin(skin)
            if (full_name, wear) not in by_skin_wear
        ]
        if missing_wears:
            warnings.append(
                f"Missing wear-specific prices for {full_name}: {', '.join(missing_wears)}."
            )

    return PriceDataValidationReport(errors=tuple(errors), warnings=tuple(sorted(set(warnings))))


def apply_tradeup_quality_filters(
    results: list[TradeUpResult],
    skins: list[Skin],
    prices: list[PriceEntry],
    *,
    stale_after_hours: int = 24,
    thin_quantity_threshold: int = 2,
    source_max_price_age_hours: dict[str, int | None] | None = None,
    strict_global_age: bool = False,
) -> tuple[list[TradeUpResult], ScanQualitySummary]:
    assessed = assess_tradeup_quality_batch(
        results,
        skins,
        prices,
        stale_after_hours=stale_after_hours,
        thin_quantity_threshold=thin_quantity_threshold,
        source_max_price_age_hours=source_max_price_age_hours,
        strict_global_age=strict_global_age,
    )
    usable = [result for result in assessed if result.is_usable]
    summary = ScanQualitySummary(
        total_trades_found=len(results),
        high_confidence_trades=sum(1 for result in usable if result.confidence_level == "high"),
        filtered_trades=len(results) - len(usable),
    )
    return usable, summary


def assess_tradeup_quality_batch(
    results: list[TradeUpResult],
    skins: list[Skin],
    prices: list[PriceEntry],
    *,
    stale_after_hours: int = 24,
    thin_quantity_threshold: int = 2,
    source_max_price_age_hours: dict[str, int | None] | None = None,
    strict_global_age: bool = False,
) -> list[TradeUpResult]:
    known_names = {skin.full_name: skin for skin in skins}
    available_wears = _available_wears_by_skin(prices, known_names)
    freshness = PriceCleaningConfig(
        max_price_age_hours=stale_after_hours,
        source_max_price_age_hours=(source_max_price_age_hours or DEFAULT_SOURCE_MAX_PRICE_AGE_HOURS.copy()),
        strict_global_age=strict_global_age,
    )
    return [
        assess_tradeup_quality(
            result,
            available_wears_by_skin=available_wears,
            freshness_config=freshness,
            thin_quantity_threshold=thin_quantity_threshold,
        )
        for result in results
    ]


def assess_tradeup_quality(
    result: TradeUpResult,
    *,
    available_wears_by_skin: dict[str, set[Wear]] | None = None,
    missing_wear_skins: set[str] | None = None,
    freshness_config: PriceCleaningConfig | None = None,
    thin_quantity_threshold: int = 2,
) -> TradeUpResult:
    quality_flags: list[str] = []
    now = utc_now()
    freshness = freshness_config or PriceCleaningConfig()

    input_skin_names = {item.skin.full_name for item in result.contract.items}
    output_skin_names = {outcome.skin.full_name for outcome in result.outcomes}

    if any(
        item.timestamp
        and is_price_entry_stale(
            PriceEntry(
                market_name=item.skin.full_name,
                weapon_name=item.skin.weapon_name,
                skin_name=item.skin.skin_name,
                wear=item.wear,
                price=item.price,
                timestamp=item.timestamp,
                source=item.source,
                quantity=item.quantity,
            ),
            config=freshness,
            reference_time=now,
        )
        for item in result.contract.items
    ):
        quality_flags.append("Input prices are stale.")
    if any(
        outcome.latest_price_timestamp
        and outcome.price_source
        and is_price_entry_stale(
            PriceEntry(
                market_name=outcome.skin.full_name,
                weapon_name=outcome.skin.weapon_name,
                skin_name=outcome.skin.skin_name,
                wear=outcome.output_wear,
                price=outcome.price or 0.0,
                timestamp=outcome.latest_price_timestamp,
                source=outcome.price_source,
                quantity=outcome.quantity,
            ),
            config=freshness,
            reference_time=now,
        )
        for outcome in result.outcomes
    ):
        quality_flags.append("Output prices are stale.")
    if any(item.observation_count <= 1 for item in result.contract.items):
        quality_flags.append("Input prices are based on a single observation.")
    if any(outcome.price_observation_count <= 1 for outcome in result.outcomes if outcome.price is not None):
        quality_flags.append("Output prices are based on a single observation.")
    if any(outcome.price is None for outcome in result.outcomes):
        quality_flags.append("One or more outputs are missing wear-specific prices.")
    if available_wears_by_skin is None:
        available_wears_by_skin = {}
    if _has_missing_relevant_wear_prices(result, available_wears_by_skin) or any(
        name in (missing_wear_skins or set()) for name in input_skin_names | output_skin_names
    ):
        quality_flags.append("One or more involved skins are missing wear-specific prices.")

    is_usable = not quality_flags
    score = 100
    if any((item.quantity or 0) < thin_quantity_threshold for item in result.contract.items):
        score -= 20
    if any(
        outcome.price is not None and (outcome.quantity or 0) < thin_quantity_threshold
        for outcome in result.outcomes
    ):
        score -= 20
    if "Fees turn raw-positive EV into after-fee loss." in result.warning_flags:
        score -= 10
    if quality_flags:
        score = min(score, 40)
    score = max(score, 0)
    if is_usable and score >= 90:
        level = "high"
    elif is_usable and score >= 70:
        level = "medium"
    else:
        level = "low"

    return replace(
        result,
        confidence_score=score,
        confidence_level=level,
        is_usable=is_usable,
        quality_flags=tuple(quality_flags),
    )


def validate_scan_results(
    results: list[TradeUpResult],
    *,
    skins: list[Skin],
    fee_config: FeeConfig,
    stale_after_hours: int = 24,
    thin_quantity_threshold: int = 2,
) -> ScanValidationReport:
    warnings: list[str] = []
    issues: list[ScanMathVerificationIssue] = []
    flagged_indexes: set[int] = set()
    output_lookup = _build_output_lookup(skins)

    for index, result in enumerate(results, start=1):
        warnings.extend(f"Trade-up {index}: {flag}" for flag in result.quality_flags)
        if result.confidence_level != "high":
            warnings.append(
                f"Trade-up {index}: confidence={result.confidence_level} score={result.confidence_score}."
            )
        warnings.extend(f"Trade-up {index}: {flag}" for flag in result.warning_flags)
        result_issues = _verify_tradeup_result_math(
            tradeup_index=index,
            result=result,
            output_lookup=output_lookup,
            fee_config=fee_config,
        )
        if result_issues:
            flagged_indexes.add(index - 1)
            issues.extend(result_issues)
            warnings.append(
                f"Trade-up {index}: math verification flagged {len(result_issues)} issue(s)."
            )

    return ScanValidationReport(
        warnings=tuple(warnings),
        verified_results=max(len(results) - len(flagged_indexes), 0),
        flagged_results=len(flagged_indexes),
        flagged_indexes=tuple(sorted(flagged_indexes)),
        issues=tuple(issues),
    )


def _verify_tradeup_result_math(
    *,
    tradeup_index: int,
    result: TradeUpResult,
    output_lookup: dict[tuple[str, object, str], tuple[Skin, ...]],
    fee_config: FeeConfig,
) -> list[ScanMathVerificationIssue]:
    issues: list[ScanMathVerificationIssue] = []
    tradeup_name = _verification_tradeup_name(result)
    total_cost = sum(item.price for item in result.contract.items)
    input_rarity = result.contract.input_rarity
    output_rarity = input_rarity.next_tradeup_rarity()
    if output_rarity is None:
        return [
            _verification_issue(
                tradeup_index=tradeup_index,
                tradeup_name=tradeup_name,
                metric="output rarity",
                expected="valid next rarity",
                actual="none",
                detail="This contract rarity does not map to a valid trade-up output rarity.",
            )
        ]

    expected_outcomes = _expected_outcome_rows(
        result=result,
        output_lookup=output_lookup,
        output_rarity=output_rarity,
    )
    actual_outcomes = {
        _outcome_identity(outcome): outcome
        for outcome in result.outcomes
    }
    expected_by_identity = {
        _expected_outcome_identity(row): row
        for row in expected_outcomes
    }
    missing_identities = sorted(set(expected_by_identity) - set(actual_outcomes))
    unexpected_identities = sorted(set(actual_outcomes) - set(expected_by_identity))
    if missing_identities:
        issues.append(
            _verification_issue(
                tradeup_index=tradeup_index,
                tradeup_name=tradeup_name,
                metric="output pool",
                expected=str(len(expected_by_identity)),
                actual=str(len(actual_outcomes)),
                detail="Missing outcomes: " + ", ".join(name for name, _ in missing_identities[:4]),
            )
        )
    if unexpected_identities:
        issues.append(
            _verification_issue(
                tradeup_index=tradeup_index,
                tradeup_name=tradeup_name,
                metric="output pool",
                expected=str(len(expected_by_identity)),
                actual=str(len(actual_outcomes)),
                detail="Unexpected outcomes: " + ", ".join(name for name, _ in unexpected_identities[:4]),
            )
        )

    for identity, expected in expected_by_identity.items():
        actual = actual_outcomes.get(identity)
        if actual is None:
            continue
        if not _approx_equal(actual.probability, float(expected["probability"]), tolerance=1e-9):
            issues.append(
                _verification_issue(
                    tradeup_index=tradeup_index,
                    tradeup_name=tradeup_name,
                    metric="probability",
                    expected=_format_number(expected["probability"], digits=6),
                    actual=_format_number(actual.probability, digits=6),
                    detail=f"{actual.skin.full_name} probability does not match the collection weighting.",
                )
            )
        if not _approx_equal(actual.output_float, float(expected["output_float"]), tolerance=1e-6):
            issues.append(
                _verification_issue(
                    tradeup_index=tradeup_index,
                    tradeup_name=tradeup_name,
                    metric="output float",
                    expected=_format_number(expected["output_float"], digits=6),
                    actual=_format_number(actual.output_float, digits=6),
                    detail=f"{actual.skin.full_name} output float does not match the contract float math.",
                )
            )
        expected_wear = expected["output_wear"]
        if actual.output_wear != expected_wear:
            issues.append(
                _verification_issue(
                    tradeup_index=tradeup_index,
                    tradeup_name=tradeup_name,
                    metric="output wear",
                    expected=expected_wear.value,
                    actual=actual.output_wear.value,
                    detail=f"{actual.skin.full_name} wear does not match the recalculated float bucket.",
                )
            )
        gross_price = actual.raw_price if actual.raw_price is not None else actual.price
        if gross_price is not None:
            expected_net = fee_config.apply(gross_price)
            if actual.net_price_after_fee is None or not _approx_equal(actual.net_price_after_fee, expected_net):
                issues.append(
                    _verification_issue(
                        tradeup_index=tradeup_index,
                        tradeup_name=tradeup_name,
                        metric="after-fee price",
                        expected=_format_number(expected_net),
                        actual=_format_number(actual.net_price_after_fee),
                        detail=f"{actual.skin.full_name} after-fee price does not match the active fee rule.",
                    )
                )

    probability_total = sum(outcome.probability for outcome in result.outcomes)
    if not _approx_equal(probability_total, 1.0, tolerance=1e-9):
        issues.append(
            _verification_issue(
                tradeup_index=tradeup_index,
                tradeup_name=tradeup_name,
                metric="probability total",
                expected="1.000000",
                actual=_format_number(probability_total, digits=6),
                detail="Output probabilities should add up to exactly 1.0.",
            )
        )

    recomputed_raw_ev = sum(((outcome.raw_price if outcome.raw_price is not None else outcome.price) or 0.0) * outcome.probability for outcome in result.outcomes)
    recomputed_net_ev = sum((outcome.net_price_after_fee or 0.0) * outcome.probability for outcome in result.outcomes)
    recomputed_raw_profit = recomputed_raw_ev - total_cost
    recomputed_profit = recomputed_net_ev - total_cost
    recomputed_roi = (recomputed_profit / total_cost * 100.0) if total_cost else 0.0
    recomputed_chance = sum(
        outcome.probability
        for outcome in result.outcomes
        if outcome.net_price_after_fee is not None and outcome.net_price_after_fee > total_cost
    )
    valued_outcomes = [outcome.net_price_after_fee for outcome in result.outcomes if outcome.net_price_after_fee is not None]
    recomputed_worst = min(valued_outcomes) if valued_outcomes else None
    recomputed_best = max(valued_outcomes) if valued_outcomes else None
    recomputed_worst_loss = (total_cost - recomputed_worst) if recomputed_worst is not None else None

    comparisons = (
        ("input cost", total_cost, result.contract.total_cost, "Stored contract cost does not match the 10 input prices."),
        ("raw EV", recomputed_raw_ev, result.raw_expected_value, "Raw expected value does not match the outcome prices and odds."),
        ("after-fee EV", recomputed_net_ev, result.expected_value, "After-fee expected value does not match the outcome prices and odds."),
        ("raw profit", recomputed_raw_profit, result.raw_expected_profit, "Raw profit does not equal raw EV minus input cost."),
        ("expected profit", recomputed_profit, result.expected_profit, "Expected profit does not equal after-fee EV minus input cost."),
        ("ROI", recomputed_roi, result.roi_percent, "ROI does not match the recalculated profit and total cost."),
        ("profit chance", recomputed_chance, result.chance_to_profit, "Chance to profit does not match the profitable outputs."),
        ("worst case", recomputed_worst, result.worst_case_value, "Worst case value does not match the lowest priced output."),
        ("best case", recomputed_best, result.best_case_value, "Best case value does not match the highest priced output."),
        ("worst case loss", recomputed_worst_loss, result.worst_case_loss, "Worst case loss does not match input cost minus worst case value."),
    )
    for metric, expected, actual, detail in comparisons:
        if not _approx_equal(expected, actual):
            issues.append(
                _verification_issue(
                    tradeup_index=tradeup_index,
                    tradeup_name=tradeup_name,
                    metric=metric,
                    expected=_format_number(expected),
                    actual=_format_number(actual),
                    detail=detail,
                )
            )
    return issues


def _verification_tradeup_name(result: TradeUpResult) -> str:
    output_rarity = result.contract.input_rarity.next_tradeup_rarity()
    collections = sorted({item.skin.output_group_key or item.skin.collection for item in result.contract.items})
    collection_label = ", ".join(collections[:2])
    if len(collections) > 2:
        collection_label += " + more"
    rarity_label = (
        f"{result.contract.input_rarity.value} -> {output_rarity.value}"
        if output_rarity is not None
        else result.contract.input_rarity.value
    )
    return f"{rarity_label} | {collection_label or 'Mixed collections'}"


def _verification_issue(
    *,
    tradeup_index: int,
    tradeup_name: str,
    metric: str,
    expected: str,
    actual: str,
    detail: str,
) -> ScanMathVerificationIssue:
    return ScanMathVerificationIssue(
        tradeup_index=tradeup_index,
        tradeup_name=tradeup_name,
        metric=metric,
        expected=expected,
        actual=actual,
        detail=detail,
    )


def _expected_outcome_rows(
    *,
    result: TradeUpResult,
    output_lookup: dict[tuple[str, object, str], tuple[Skin, ...]],
    output_rarity,
) -> list[dict[str, object]]:
    collection_counts = Counter(item.skin.output_group_key or item.skin.collection for item in result.contract.items)
    input_pairs = [(item.skin, item.float_value) for item in result.contract.items]
    expected_rows: list[dict[str, object]] = []
    for collection, count in collection_counts.items():
        candidate_skins = output_lookup.get((collection, output_rarity, result.contract.mode), ())
        if not candidate_skins:
            continue
        probability = (count / 10.0) / len(candidate_skins)
        for skin in candidate_skins:
            output_float = output_float_from_inputs(input_pairs, skin)
            expected_rows.append(
                {
                    "skin": skin,
                    "probability": probability,
                    "output_float": output_float,
                    "output_wear": wear_from_float(output_float),
                }
            )
    return expected_rows


def _build_output_lookup(skins: list[Skin]) -> dict[tuple[str, object, str], tuple[Skin, ...]]:
    outputs: dict[tuple[str, object, str], list[Skin]] = defaultdict(list)
    for skin in skins:
        group_key = skin.output_group_key or skin.collection
        if _can_be_tradeup_output(skin, mode=TradeUpMode.NORMAL):
            outputs[(group_key, skin.rarity, TradeUpMode.NORMAL)].append(skin)
        if _can_be_tradeup_output(skin, mode=TradeUpMode.STATTRAK):
            outputs[(group_key, skin.rarity, TradeUpMode.STATTRAK)].append(skin)
    return {
        key: tuple(value)
        for key, value in outputs.items()
    }


def _can_be_tradeup_output(skin: Skin, *, mode: str) -> bool:
    if skin.souvenir_compatible:
        return False
    if mode == TradeUpMode.STATTRAK and not skin.stattrak_compatible:
        return False
    if mode == TradeUpMode.NORMAL and not skin.normal_compatible:
        return False
    return True


def _outcome_identity(outcome) -> tuple[str, str]:
    return outcome.skin.full_name, outcome.skin.collection


def _expected_outcome_identity(row: dict[str, object]) -> tuple[str, str]:
    skin = row["skin"]
    return skin.full_name, skin.collection


def _approx_equal(expected: float | None, actual: float | None, *, tolerance: float = 0.005) -> bool:
    if expected is None or actual is None:
        return expected is actual
    return isclose(float(expected), float(actual), abs_tol=tolerance, rel_tol=0.0)


def _format_number(value: float | None, *, digits: int = 4) -> str:
    if value is None:
        return "None"
    return f"{float(value):.{digits}f}"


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


def _available_wears_by_skin(prices: list[PriceEntry], known_names: dict[str, Skin]) -> dict[str, set[Wear]]:
    by_skin_wear: dict[str, set[Wear]] = defaultdict(set)
    for entry in prices:
        if entry.full_name in known_names:
            by_skin_wear[entry.full_name].add(entry.wear)
    return dict(by_skin_wear)


def _has_missing_relevant_wear_prices(
    result: TradeUpResult,
    available_wears_by_skin: dict[str, set[Wear]],
) -> bool:
    for item in result.contract.items:
        available_wears = available_wears_by_skin.get(item.skin.full_name, set())
        if available_wears and item.wear not in available_wears:
            return True
    for outcome in result.outcomes:
        available_wears = available_wears_by_skin.get(outcome.skin.full_name, set())
        if available_wears and outcome.output_wear not in available_wears:
            return True
    return False
