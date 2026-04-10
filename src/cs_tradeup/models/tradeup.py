"""Trade-up computation models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .catalog import Skin
from .enums import PriceAggregation, Wear


@dataclass(slots=True, frozen=True)
class ContractItem:
    skin: Skin
    price: float
    float_value: float
    wear: Wear
    source: str
    timestamp: datetime | None = None
    observation_count: int = 1
    quantity: int | None = None


class TradeUpMode(str):
    NORMAL = "normal"
    STATTRAK = "stattrak"


@dataclass(slots=True, frozen=True)
class PricingSummary:
    market_name: str
    price: float
    source: str
    wear: Wear
    quantity: int | None
    observation_count: int = 1
    latest_timestamp: datetime | None = None
    oldest_timestamp: datetime | None = None


@dataclass(slots=True, frozen=True)
class PriceSelectionStrategy:
    aggregation: PriceAggregation = PriceAggregation.LOWEST
    source_priority: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class FeeConfig:
    rate: float = 0.0

    @classmethod
    def steam_like(cls) -> "FeeConfig":
        return cls(rate=0.15)

    def apply(self, gross_value: float) -> float:
        return gross_value * (1.0 - self.rate)


@dataclass(slots=True, frozen=True)
class TradeUpContract:
    items: tuple[ContractItem, ...]
    mode: str = TradeUpMode.NORMAL

    def __post_init__(self) -> None:
        if len(self.items) != 10:
            raise ValueError("Trade-up contracts require exactly 10 items.")

    @property
    def total_cost(self) -> float:
        return sum(item.price for item in self.items)

    @property
    def average_input_float(self) -> float:
        return sum(item.float_value for item in self.items) / len(self.items)

    @property
    def input_rarity(self):
        return self.items[0].skin.rarity

    @property
    def collections(self) -> tuple[str, ...]:
        return tuple(item.skin.collection for item in self.items)


@dataclass(slots=True, frozen=True)
class TradeUpOutcome:
    skin: Skin
    probability: float
    output_float: float
    output_wear: Wear
    price: float | None
    raw_price: float | None
    net_price_after_fee: float | None
    price_source: str | None
    latest_price_timestamp: datetime | None = None
    price_observation_count: int = 0
    quantity: int | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def market_name(self) -> str:
        return f"{self.skin.full_name} ({self.output_wear.value})"

    @property
    def profitable(self) -> bool | None:
        if self.net_price_after_fee is None:
            return None
        return self.net_price_after_fee > 0


@dataclass(slots=True, frozen=True)
class TradeUpResult:
    contract: TradeUpContract
    outcomes: tuple[TradeUpOutcome, ...]
    raw_expected_value: float
    expected_value: float
    raw_expected_profit: float
    expected_profit: float
    roi_percent: float
    chance_to_profit: float
    worst_case_value: float | None
    best_case_value: float | None
    worst_case_loss: float | None
    confidence_score: int = 0
    confidence_level: str = "low"
    is_usable: bool = False
    quality_flags: tuple[str, ...] = field(default_factory=tuple)
    warning_flags: tuple[str, ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = field(default_factory=tuple)
