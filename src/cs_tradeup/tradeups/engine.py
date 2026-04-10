"""Trade-up validation, outcome generation, and scanning."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations_with_replacement

from cs_tradeup.models.catalog import Skin
from cs_tradeup.models.enums import Rarity, Wear
from cs_tradeup.models.tradeup import (
    ContractItem,
    FeeConfig,
    PriceSelectionStrategy,
    TradeUpContract,
    TradeUpMode,
    TradeUpOutcome,
    TradeUpResult,
)
from cs_tradeup.pricing.provider import PriceProvider
from cs_tradeup.tradeups.float_math import output_float_from_inputs, wear_from_float


@dataclass(slots=True, frozen=True)
class ScannerFilters:
    budget_cap: float | None = None
    rarity: Rarity | None = None
    target_rarity: Rarity | None = None
    collection: str | None = None
    wear_targets: tuple[Wear, ...] = ()
    min_chance_to_profit: float | None = None
    min_ev: float | None = None
    max_worst_case_loss: float | None = None
    mode: str | None = None


class TradeUpEngine:
    def __init__(self, skins: list[Skin], price_provider: PriceProvider):
        self._skins = list(skins)
        self._provider = price_provider
        self._skins_by_collection_rarity: dict[tuple[str, Rarity], list[Skin]] = defaultdict(list)
        self._skins_by_identity: dict[tuple[str, str], Skin] = {}
        self._representative_floats: dict[tuple[str, Wear], float] = {}
        self._outputs_by_group_rarity_mode: dict[tuple[str, Rarity, str], tuple[Skin, ...]] = {}
        for skin in self._skins:
            group_key = skin.output_group_key or skin.collection
            self._skins_by_collection_rarity[(group_key, skin.rarity)].append(skin)
            self._skins_by_identity[(skin.weapon_name, skin.skin_name)] = skin
            for wear in Wear:
                self._representative_floats[(skin.full_name, wear)] = _representative_float(skin, wear)
        for (group_key, rarity), grouped_skins in self._skins_by_collection_rarity.items():
            for mode in (TradeUpMode.NORMAL, TradeUpMode.STATTRAK):
                self._outputs_by_group_rarity_mode[(group_key, rarity, mode)] = tuple(
                    skin for skin in grouped_skins if _can_be_tradeup_output(skin, mode=mode)
                )

    def validate_contract(self, contract: TradeUpContract) -> None:
        if len(contract.items) != 10:
            raise ValueError("A contract must contain exactly 10 items.")
        rarities = {item.skin.rarity for item in contract.items}
        if len(rarities) != 1:
            raise ValueError("All inputs must have the same rarity.")
        rarity = next(iter(rarities))
        if rarity.next_tradeup_rarity() is None:
            raise ValueError("This rarity cannot be traded up.")
        if any(not item.skin.tradeup_eligible for item in contract.items):
            raise ValueError("All items must be trade-up eligible.")
        if any(item.skin.souvenir_compatible and "Souvenir" in item.skin.full_name for item in contract.items):
            raise ValueError("Souvenir items are not supported in contracts.")
        if contract.mode == TradeUpMode.STATTRAK:
            if any(not item.skin.stattrak_compatible for item in contract.items):
                raise ValueError("All StatTrak contract items must support StatTrak.")

    def get_possible_outcomes(
        self,
        contract: TradeUpContract,
        *,
        fee_config: FeeConfig,
        strategy: PriceSelectionStrategy,
    ) -> tuple[TradeUpOutcome, ...]:
        self.validate_contract(contract)
        input_rarity = contract.input_rarity
        output_rarity = input_rarity.next_tradeup_rarity()
        if output_rarity is None:
            raise ValueError("Inputs do not map to a valid output rarity.")

        collection_counts = Counter(item.skin.output_group_key or item.skin.collection for item in contract.items)
        input_pairs = [(item.skin, item.float_value) for item in contract.items]
        outcomes: list[TradeUpOutcome] = []

        for collection, count in collection_counts.items():
            candidate_skins = self._outputs_by_group_rarity_mode.get((collection, output_rarity, contract.mode), ())
            if not candidate_skins:
                continue
            collection_weight = count / 10.0
            per_skin_probability = collection_weight / len(candidate_skins)
            for skin in candidate_skins:
                out_float = output_float_from_inputs(input_pairs, skin)
                out_wear = wear_from_float(out_float)
                pricing = self._provider.get_price(
                    weapon_name=skin.weapon_name,
                    skin_name=skin.skin_name,
                    wear=out_wear,
                    stattrak=contract.mode == TradeUpMode.STATTRAK,
                    souvenir=False,
                    strategy=strategy,
                )
                notes: list[str] = []
                if pricing is None:
                    notes.append("Missing wear-specific output price.")
                outcomes.append(
                    TradeUpOutcome(
                        skin=skin,
                        probability=per_skin_probability,
                        output_float=out_float,
                        output_wear=out_wear,
                        price=pricing.price if pricing else None,
                        raw_price=pricing.price if pricing else None,
                        net_price_after_fee=fee_config.apply(pricing.price) if pricing else None,
                        price_source=pricing.source if pricing else None,
                        latest_price_timestamp=pricing.latest_timestamp if pricing else None,
                        price_observation_count=pricing.observation_count if pricing else 0,
                        quantity=pricing.quantity if pricing else None,
                        notes=tuple(notes),
                    )
                )
        if not outcomes:
            raise ValueError("No valid outcomes found for this contract.")
        return tuple(outcomes)

    def evaluate_contract(
        self,
        contract: TradeUpContract,
        *,
        fee_config: FeeConfig,
        strategy: PriceSelectionStrategy,
    ) -> TradeUpResult:
        outcomes = self.get_possible_outcomes(contract, fee_config=fee_config, strategy=strategy)
        raw_expected_value = sum((outcome.raw_price or 0.0) * outcome.probability for outcome in outcomes)
        expected_value = sum((outcome.net_price_after_fee or 0.0) * outcome.probability for outcome in outcomes)
        raw_expected_profit = raw_expected_value - contract.total_cost
        expected_profit = expected_value - contract.total_cost
        roi = (expected_profit / contract.total_cost * 100.0) if contract.total_cost else 0.0
        chance_to_profit = sum(
            outcome.probability
            for outcome in outcomes
            if outcome.net_price_after_fee is not None and outcome.net_price_after_fee > contract.total_cost
        )
        valued_outcomes = [outcome.net_price_after_fee for outcome in outcomes if outcome.net_price_after_fee is not None]
        worst_case = min(valued_outcomes) if valued_outcomes else None
        best_case = max(valued_outcomes) if valued_outcomes else None
        notes = sorted({note for outcome in outcomes for note in outcome.notes})
        warning_flags: list[str] = []
        if raw_expected_profit > 0 and expected_profit < 0:
            warning_flags.append("Fees turn raw-positive EV into after-fee loss.")
        if any(outcome.price is None for outcome in outcomes):
            warning_flags.append("One or more outcomes are missing wear-specific output prices.")
        if any(outcome.price_observation_count <= 1 for outcome in outcomes if outcome.price is not None):
            warning_flags.append("One or more outcome prices are based on a single observation.")
        worst_case_loss = (contract.total_cost - worst_case) if worst_case is not None else None
        return TradeUpResult(
            contract=contract,
            outcomes=outcomes,
            raw_expected_value=raw_expected_value,
            expected_value=expected_value,
            raw_expected_profit=raw_expected_profit,
            expected_profit=expected_profit,
            roi_percent=roi,
            chance_to_profit=chance_to_profit,
            worst_case_value=worst_case,
            best_case_value=best_case,
            worst_case_loss=worst_case_loss,
            warning_flags=tuple(warning_flags),
            notes=tuple(notes),
        )


class OpportunityScanner:
    def __init__(self, engine: TradeUpEngine):
        self._engine = engine

    def generate_candidates(
        self,
        *,
        strategy: PriceSelectionStrategy,
        filters: ScannerFilters | None = None,
        max_combinations_per_rarity: int = 250,
    ) -> list[TradeUpContract]:
        filters = filters or ScannerFilters()
        price_entries = self._engine._provider.list_input_prices(strategy=strategy)
        grouped_items: dict[tuple[Rarity, str], list[ContractItem]] = defaultdict(list)

        for entry in price_entries:
            matching_skin = self._engine._skins_by_identity.get((entry.weapon_name, entry.skin_name))
            if matching_skin is None or not matching_skin.tradeup_eligible:
                continue
            if entry.souvenir:
                continue
            mode = TradeUpMode.STATTRAK if entry.stattrak else TradeUpMode.NORMAL
            if filters.mode and filters.mode != mode:
                continue
            representative_float = self._engine._representative_floats[(matching_skin.full_name, entry.wear)]
            price_summary = self._engine._provider.get_price(
                weapon_name=matching_skin.weapon_name,
                skin_name=matching_skin.skin_name,
                wear=entry.wear,
                stattrak=entry.stattrak,
                souvenir=entry.souvenir,
                strategy=strategy,
            )
            if price_summary is None:
                continue
            grouped_items[(matching_skin.rarity, mode)].append(
                ContractItem(
                    skin=matching_skin,
                    price=entry.price,
                    float_value=representative_float,
                    wear=entry.wear,
                    source=entry.source,
                    timestamp=price_summary.latest_timestamp,
                    observation_count=price_summary.observation_count,
                    quantity=price_summary.quantity,
                )
            )

        contracts: list[TradeUpContract] = []
        for (rarity, mode), items in grouped_items.items():
            if filters.rarity and rarity != filters.rarity:
                continue
            output_rarity = rarity.next_tradeup_rarity()
            if output_rarity is None:
                continue
            if filters.target_rarity and output_rarity != filters.target_rarity:
                continue
            selected_items = _select_diverse_scan_items(items)
            for combo in _iter_balanced_candidate_combos(selected_items, max_candidates=max_combinations_per_rarity):
                contract = TradeUpContract(items=tuple(combo), mode=mode)
                if filters.collection and filters.collection not in contract.collections:
                    continue
                if filters.budget_cap is not None and contract.total_cost > filters.budget_cap:
                    continue
                contracts.append(contract)
        return contracts

    def evaluate_candidates(
        self,
        candidates: list[TradeUpContract],
        *,
        strategy: PriceSelectionStrategy,
        fee_config: FeeConfig,
    ) -> list[TradeUpResult]:
        results: list[TradeUpResult] = []
        for contract in candidates:
            try:
                result = self._engine.evaluate_contract(contract, fee_config=fee_config, strategy=strategy)
            except ValueError:
                continue
            results.append(result)
        return results

    def scan(
        self,
        *,
        strategy: PriceSelectionStrategy,
        fee_config: FeeConfig,
        filters: ScannerFilters | None = None,
        max_combinations_per_rarity: int = 250,
    ) -> list[TradeUpResult]:
        candidates = self.generate_candidates(
            strategy=strategy,
            filters=filters,
            max_combinations_per_rarity=max_combinations_per_rarity,
        )
        return self.evaluate_candidates(candidates, strategy=strategy, fee_config=fee_config)


def _representative_float(skin: Skin, wear: Wear) -> float:
    wear_ranges = {
        Wear.FACTORY_NEW: (0.00, 0.07),
        Wear.MINIMAL_WEAR: (0.07, 0.15),
        Wear.FIELD_TESTED: (0.15, 0.38),
        Wear.WELL_WORN: (0.38, 0.45),
        Wear.BATTLE_SCARRED: (0.45, 1.00),
    }
    wear_min, wear_max = wear_ranges[wear]
    effective_min = max(skin.float_min, wear_min)
    effective_max = min(skin.float_max, wear_max)
    if effective_min > effective_max:
        return skin.float_max
    return (effective_min + effective_max) / 2.0


def _can_be_tradeup_output(skin: Skin, *, mode: str) -> bool:
    if skin.souvenir_compatible:
        return False
    if mode == TradeUpMode.STATTRAK and not skin.stattrak_compatible:
        return False
    if mode == TradeUpMode.NORMAL and not skin.normal_compatible:
        return False
    return True


def _select_diverse_scan_items(
    items: list[ContractItem],
    *,
    overall_limit: int | None = None,
    per_collection_limit: int = 4,
) -> list[ContractItem]:
    by_collection: dict[str, list[ContractItem]] = defaultdict(list)
    for item in sorted(items, key=_scan_item_sort_key):
        key = item.skin.output_group_key or item.skin.collection
        if len(by_collection[key]) < per_collection_limit:
            by_collection[key].append(item)

    if not by_collection:
        return []
    if overall_limit is None:
        overall_limit = min(max(18, len(by_collection) * 4), len(items), 72)

    selected: list[ContractItem] = []
    collections = sorted(
        by_collection,
        key=lambda key: (
            by_collection[key][0].price,
            key,
        ),
    )
    indexes = {key: 0 for key in collections}
    while len(selected) < overall_limit:
        progressed = False
        for key in collections:
            index = indexes[key]
            bucket = by_collection[key]
            if index >= len(bucket):
                continue
            selected.append(bucket[index])
            indexes[key] += 1
            progressed = True
            if len(selected) >= overall_limit:
                break
        if not progressed:
            break
    return selected


def _iter_balanced_candidate_combos(
    items: list[ContractItem],
    *,
    max_candidates: int,
) -> list[tuple[ContractItem, ...]]:
    if not items or max_candidates <= 0:
        return []

    by_collection: dict[str, list[ContractItem]] = defaultdict(list)
    for item in items:
        by_collection[item.skin.output_group_key or item.skin.collection].append(item)

    collections = sorted(
        by_collection,
        key=lambda key: (
            by_collection[key][0].price,
            key,
        ),
    )
    yielded: list[tuple[ContractItem, ...]] = []
    seen: set[tuple[tuple[str, str, float], ...]] = set()

    def emit(combo_items: list[ContractItem]) -> bool:
        key = tuple(
            sorted(
                (item.skin.full_name, item.wear.value, round(item.price, 6))
                for item in combo_items
            )
        )
        if key in seen:
            return False
        seen.add(key)
        yielded.append(tuple(combo_items))
        return len(yielded) >= max_candidates

    preferred_items = {collection: by_collection[collection][: min(3, len(by_collection[collection]))] for collection in collections}
    primary_items = {collection: preferred_items[collection][0] for collection in collections}

    for item_rank in range(3):
        for collection in collections:
            bucket = preferred_items[collection]
            if item_rank >= len(bucket):
                continue
            if emit([bucket[item_rank]] * 10):
                return yielded

    for collection in collections:
        bucket = preferred_items[collection]
        if len(bucket) < 2:
            continue
        for heavy_count in (9, 8, 7):
            if emit([bucket[0]] * heavy_count + [bucket[1]] * (10 - heavy_count)):
                return yielded

    for split_left, split_right in ((5, 5), (6, 4), (7, 3), (8, 2), (9, 1)):
        for index, left in enumerate(collections):
            for right in collections[index + 1 :]:
                for left_item in preferred_items[left][:2]:
                    for right_item in preferred_items[right][:2]:
                        if emit([left_item] * split_left + [right_item] * split_right):
                            return yielded
                        if emit([left_item] * split_right + [right_item] * split_left):
                            return yielded

    if len(collections) >= 3:
        for index, first in enumerate(collections):
            for second_index, second in enumerate(collections[index + 1 :], start=index + 1):
                for third in collections[second_index + 1 :]:
                    if emit([primary_items[first]] * 4 + [primary_items[second]] * 3 + [primary_items[third]] * 3):
                        return yielded
                    if emit([primary_items[first]] * 5 + [primary_items[second]] * 3 + [primary_items[third]] * 2):
                        return yielded

    fallback_items = items[: min(len(items), 18)]
    for combo in combinations_with_replacement(fallback_items, 10):
        if emit(list(combo)):
            return yielded
    return yielded


def _scan_item_sort_key(candidate: ContractItem) -> tuple[float, str, str]:
    return candidate.price, candidate.skin.full_name, candidate.wear.value
