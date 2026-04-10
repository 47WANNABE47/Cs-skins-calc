"""External price ingestion provider interfaces."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable

from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Wear

PriceFetchProgressCallback = Callable[[dict[str, object]], None]


class ExternalPriceProvider(ABC):
    @abstractmethod
    def fetch_prices_for_market_hash_names(
        self,
        market_hash_names: list[str],
        *,
        progress_callback: PriceFetchProgressCallback | None = None,
    ) -> list[PriceEntry]:
        raise NotImplementedError


def market_hash_names_for_skins(skins: list[Skin]) -> list[str]:
    market_hash_names: list[str] = []
    for skin in skins:
        for wear in valid_wears_for_skin(skin):
            market_hash_names.append(f"{skin.full_name} ({wear.value})")
    return market_hash_names


def valid_wears_for_skin(skin: Skin) -> tuple[Wear, ...]:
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
