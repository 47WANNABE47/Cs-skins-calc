"""Catalog and pricing entities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .enums import Rarity, Wear


@dataclass(slots=True, frozen=True)
class Skin:
    weapon_name: str
    skin_name: str
    rarity: Rarity
    collection: str
    float_min: float
    float_max: float
    stattrak_compatible: bool
    souvenir_compatible: bool
    tradeup_eligible: bool = True
    market_name: str | None = None
    collection_type: str = "other"
    next_rarity: Rarity | None = None
    normal_compatible: bool = True
    output_group_key: str | None = None

    @property
    def full_name(self) -> str:
        return self.market_name or f"{self.weapon_name} | {self.skin_name}"

    def can_trade_up(self, *, stattrak: bool, souvenir: bool) -> bool:
        if not self.tradeup_eligible:
            return False
        if souvenir:
            return False
        if stattrak and not self.stattrak_compatible:
            return False
        return True


@dataclass(slots=True, frozen=True)
class PriceEntry:
    market_name: str
    weapon_name: str
    skin_name: str
    wear: Wear
    price: float
    timestamp: datetime
    source: str
    quantity: int | None = None
    stattrak: bool = False
    souvenir: bool = False
    currency: str = "USD"
    market_hash_name: str | None = None
    liquidity: int | None = None
    source_metadata: dict[str, object] | None = None

    @property
    def full_name(self) -> str:
        return f"{self.weapon_name} | {self.skin_name}"
