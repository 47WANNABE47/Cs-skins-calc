"""Pluggable pricing provider interfaces."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict
from statistics import median

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import PriceAggregation, Wear
from cs_tradeup.models.tradeup import PriceSelectionStrategy, PricingSummary
from cs_tradeup.time_utils import ensure_utc


class PriceProvider(ABC):
    @abstractmethod
    def get_price(
        self,
        *,
        weapon_name: str,
        skin_name: str,
        wear: Wear,
        stattrak: bool,
        souvenir: bool,
        strategy: PriceSelectionStrategy,
    ) -> PricingSummary | None:
        raise NotImplementedError

    @abstractmethod
    def list_input_prices(self, *, strategy: PriceSelectionStrategy) -> list[PriceEntry]:
        raise NotImplementedError


class InMemoryPriceProvider(PriceProvider):
    def __init__(self, entries: list[PriceEntry]):
        self._entries = list(entries)
        self._by_key: dict[tuple[str, str, Wear, bool, bool], list[PriceEntry]] = defaultdict(list)
        for entry in self._entries:
            key = (entry.weapon_name, entry.skin_name, entry.wear, entry.stattrak, entry.souvenir)
            self._by_key[key].append(entry)
        self._summary_cache: dict[tuple[PriceAggregation, tuple[str, ...]], dict[tuple[str, str, Wear, bool, bool], PricingSummary]] = {}
        self._input_cache: dict[tuple[PriceAggregation, tuple[str, ...]], list[PriceEntry]] = {}

    def get_price(
        self,
        *,
        weapon_name: str,
        skin_name: str,
        wear: Wear,
        stattrak: bool,
        souvenir: bool,
        strategy: PriceSelectionStrategy,
    ) -> PricingSummary | None:
        summary_map = self._summary_map(strategy)
        return summary_map.get((weapon_name, skin_name, wear, stattrak, souvenir))

    def list_input_prices(self, *, strategy: PriceSelectionStrategy) -> list[PriceEntry]:
        cache_key = self._cache_key(strategy)
        cached = self._input_cache.get(cache_key)
        if cached is not None:
            return list(cached)
        grouped_entries: list[PriceEntry] = []
        for key, summary in self._summary_map(strategy).items():
            weapon_name, skin_name, wear, stattrak, souvenir = key
            grouped_entries.append(
                PriceEntry(
                    market_name=summary.market_name,
                    weapon_name=weapon_name,
                    skin_name=skin_name,
                    wear=wear,
                    price=summary.price,
                    timestamp=summary.latest_timestamp or summary.oldest_timestamp,
                    source=summary.source,
                    quantity=summary.quantity,
                    stattrak=stattrak,
                    souvenir=souvenir,
                    currency="USD",
                )
            )
        self._input_cache[cache_key] = grouped_entries
        return list(grouped_entries)

    def _summary_map(self, strategy: PriceSelectionStrategy) -> dict[tuple[str, str, Wear, bool, bool], PricingSummary]:
        cache_key = self._cache_key(strategy)
        cached = self._summary_cache.get(cache_key)
        if cached is not None:
            return cached
        summary_map: dict[tuple[str, str, Wear, bool, bool], PricingSummary] = {}
        for key, entries in self._by_key.items():
            chosen_entries = self._entries_for_aggregation(entries, strategy)
            if not chosen_entries:
                continue
            chosen = self._aggregate(chosen_entries, strategy.aggregation)
            summary_map[key] = PricingSummary(
                market_name=chosen.market_name,
                price=chosen.price,
                source=chosen.source,
                wear=chosen.wear,
                quantity=chosen.quantity,
                observation_count=len(chosen_entries),
                latest_timestamp=max(ensure_utc(entry.timestamp) for entry in chosen_entries),
                oldest_timestamp=min(ensure_utc(entry.timestamp) for entry in chosen_entries),
            )
        self._summary_cache[cache_key] = summary_map
        return summary_map

    @staticmethod
    def _cache_key(strategy: PriceSelectionStrategy) -> tuple[PriceAggregation, tuple[str, ...]]:
        return strategy.aggregation, tuple(strategy.source_priority)

    @staticmethod
    def _entries_for_aggregation(entries: list[PriceEntry], strategy: PriceSelectionStrategy) -> list[PriceEntry]:
        if strategy.aggregation is PriceAggregation.STEAM_ONLY:
            return [entry for entry in entries if _source_family(entry.source) == "steam"]
        if strategy.aggregation is PriceAggregation.SKINPORT_ONLY:
            return [entry for entry in entries if _source_family(entry.source) == "skinport"]
        if strategy.aggregation is PriceAggregation.SOURCE_PRIORITY:
            priorities = strategy.source_priority or ("steam", "skinport", "manual", "canonical-csv", "csv", "json", "pasted-table", "site-provider")
            for family in priorities:
                family_entries = [entry for entry in entries if _source_family(entry.source) == family or entry.source == family]
                if family_entries:
                    return family_entries
            return list(entries)
        return list(entries)

    @staticmethod
    def _aggregate(entries: list[PriceEntry], aggregation: PriceAggregation) -> PriceEntry:
        if aggregation is PriceAggregation.LATEST:
            return max(entries, key=lambda item: item.timestamp)
        if aggregation is PriceAggregation.LOWEST:
            return min(entries, key=lambda item: item.price)
        if aggregation is PriceAggregation.MEDIAN:
            ordered = sorted(entries, key=lambda item: item.price)
            midpoint = median(entry.price for entry in ordered)
            return min(ordered, key=lambda item: abs(item.price - midpoint))
        if aggregation is PriceAggregation.STEAM_ONLY:
            return min(entries, key=lambda item: item.price)
        if aggregation is PriceAggregation.SKINPORT_ONLY:
            return min(entries, key=lambda item: item.price)
        if aggregation is PriceAggregation.SOURCE_PRIORITY:
            return max(entries, key=lambda item: item.timestamp)
        raise ValueError(f"Unsupported aggregation: {aggregation}")


def _source_family(source: str) -> str:
    lowered = source.lower()
    if lowered.startswith("steam"):
        return "steam"
    if lowered.startswith("skinport"):
        return "skinport"
    return lowered
