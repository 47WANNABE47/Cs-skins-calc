"""Shared pricing-provider helpers."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
import re

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear


VARIANT_PREFIXES = (
    ("StatTrak™ ", "stattrak"),
    ("StatTrakâ„¢ ", "stattrak"),
    ("Souvenir ", "souvenir"),
)


@dataclass(slots=True, frozen=True)
class ParsedMarketItem:
    full_name: str
    weapon_name: str
    skin_name: str
    wear: Wear | None
    stattrak: bool
    souvenir: bool


def display_market_name_from_parts(full_name: str, *, stattrak: bool = False, souvenir: bool = False) -> str:
    prefix = ""
    if souvenir:
        prefix += "Souvenir "
    if stattrak:
        prefix += "StatTrak™ "
    return f"{prefix}{full_name}"


def market_hash_name_from_parts(
    full_name: str,
    wear: Wear | str,
    *,
    stattrak: bool = False,
    souvenir: bool = False,
) -> str:
    wear_value = wear.value if isinstance(wear, Wear) else str(wear)
    return f"{display_market_name_from_parts(full_name, stattrak=stattrak, souvenir=souvenir)} ({wear_value})"


@lru_cache(maxsize=8192)
def parse_market_hash_name(market_hash_name: str) -> ParsedMarketItem | None:
    normalized = _normalize_market_name(str(market_hash_name))
    if " (" not in normalized or not normalized.endswith(")"):
        return None
    full_name, wear_text = normalized.rsplit(" (", 1)
    parsed = parse_market_name(full_name)
    if parsed is None:
        return None
    try:
        wear = Wear(wear_text[:-1])
    except ValueError:
        return None
    return ParsedMarketItem(
        full_name=parsed.full_name,
        weapon_name=parsed.weapon_name,
        skin_name=parsed.skin_name,
        wear=wear,
        stattrak=parsed.stattrak,
        souvenir=parsed.souvenir,
    )


@lru_cache(maxsize=8192)
def parse_market_name(value: str) -> ParsedMarketItem | None:
    normalized = _normalize_market_name(str(value))
    if not normalized:
        return None
    stripped_name, stattrak, souvenir = split_variant_prefixes(normalized)
    if " | " not in stripped_name:
        return None
    weapon_name, skin_name = stripped_name.split(" | ", 1)
    weapon_name = weapon_name.strip()
    skin_name = skin_name.strip()
    if not weapon_name or not skin_name:
        return None
    return ParsedMarketItem(
        full_name=f"{weapon_name} | {skin_name}",
        weapon_name=weapon_name,
        skin_name=skin_name,
        wear=None,
        stattrak=stattrak,
        souvenir=souvenir,
    )


@lru_cache(maxsize=8192)
def split_variant_prefixes(value: str) -> tuple[str, bool, bool]:
    stripped = _normalize_market_name(str(value))
    stattrak = False
    souvenir = False
    changed = True
    while changed:
        changed = False
        for prefix, variant in VARIANT_PREFIXES:
            if stripped.startswith(prefix):
                stripped = stripped[len(prefix) :].strip()
                if variant == "stattrak":
                    stattrak = True
                elif variant == "souvenir":
                    souvenir = True
                changed = True
    return stripped, stattrak, souvenir


def price_entry_to_cache(entry: PriceEntry) -> dict[str, object]:
    row = asdict(entry)
    row["wear"] = entry.wear.value
    row["timestamp"] = entry.timestamp.isoformat()
    return row


def price_entry_from_cache(row: dict[str, object]) -> PriceEntry:
    return PriceEntry(
        market_name=str(row["market_name"]),
        weapon_name=str(row["weapon_name"]),
        skin_name=str(row["skin_name"]),
        wear=Wear(str(row["wear"])),
        price=float(row["price"]),
        timestamp=datetime.fromisoformat(str(row["timestamp"])),
        source=str(row["source"]),
        quantity=int(row["quantity"]) if row.get("quantity") not in (None, "") else None,
        stattrak=bool(row.get("stattrak", False)),
        souvenir=bool(row.get("souvenir", False)),
        currency=str(row.get("currency") or "USD"),
        market_hash_name=str(row["market_hash_name"]) if row.get("market_hash_name") else None,
        liquidity=int(row["liquidity"]) if row.get("liquidity") not in (None, "") else None,
        source_metadata=row.get("source_metadata"),
    )


class JsonTTLCache:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def get(self, key: str, *, ttl_seconds: int) -> list[dict[str, object]] | dict[str, object] | None:
        payload = self._load()
        row = payload.get(key)
        if row is None:
            return None
        cached_at = datetime.fromisoformat(row["cached_at"])
        if datetime.now(timezone.utc) - cached_at > timedelta(seconds=ttl_seconds):
            return None
        return row["entries"]

    def set(self, key: str, entries: list[dict[str, object]] | dict[str, object]) -> None:
        payload = self._load()
        payload[key] = {
            "cached_at": datetime.now(timezone.utc).isoformat(),
            "entries": entries,
        }
        temp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        temp_path.write_text(_json_dumps_compact(payload), encoding="utf-8")
        temp_path.replace(self.path)

    def _load(self) -> dict[str, dict[str, object]]:
        if not self.path.exists():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
        return payload if isinstance(payload, dict) else {}


def _normalize_market_name(value: str) -> str:
    collapsed = " ".join(str(value).replace("\t", " ").split())
    return re.sub(r"\s*\|\s*", " | ", collapsed).strip()


def _json_dumps_compact(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
