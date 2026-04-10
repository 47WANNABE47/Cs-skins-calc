"""Shared enums for the trade-up domain."""

from __future__ import annotations

from enum import Enum


class Rarity(str, Enum):
    CONSUMER_GRADE = "Consumer Grade"
    INDUSTRIAL_GRADE = "Industrial Grade"
    MIL_SPEC = "Mil-Spec"
    RESTRICTED = "Restricted"
    CLASSIFIED = "Classified"
    COVERT = "Covert"
    CONTRABAND = "Contraband"

    def next_tradeup_rarity(self) -> "Rarity | None":
        mapping = {
            Rarity.CONSUMER_GRADE: Rarity.INDUSTRIAL_GRADE,
            Rarity.INDUSTRIAL_GRADE: Rarity.MIL_SPEC,
            Rarity.MIL_SPEC: Rarity.RESTRICTED,
            Rarity.RESTRICTED: Rarity.CLASSIFIED,
            Rarity.CLASSIFIED: Rarity.COVERT,
        }
        return mapping.get(self)


class Wear(str, Enum):
    FACTORY_NEW = "Factory New"
    MINIMAL_WEAR = "Minimal Wear"
    FIELD_TESTED = "Field-Tested"
    WELL_WORN = "Well-Worn"
    BATTLE_SCARRED = "Battle-Scarred"


class PriceAggregation(str, Enum):
    LOWEST = "lowest"
    MEDIAN = "median"
    LATEST = "latest"
    STEAM_ONLY = "steam-only"
    SKINPORT_ONLY = "skinport-only"
    SOURCE_PRIORITY = "source-priority"
