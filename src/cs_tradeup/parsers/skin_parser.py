"""Skin catalog parsers."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from cs_tradeup.models.catalog import Skin
from cs_tradeup.models.enums import Rarity


def load_skins(path: str | Path) -> list[Skin]:
    source = Path(path)
    if source.suffix.lower() == ".csv":
        return _load_skins_csv(source)
    if source.suffix.lower() == ".json":
        return _load_skins_json(source)
    raise ValueError(f"Unsupported skin file format: {source.suffix}")


def _load_skins_csv(path: Path) -> list[Skin]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return [_skin_from_dict(row) for row in reader]


def _load_skins_json(path: Path) -> list[Skin]:
    with path.open("r", encoding="utf-8") as handle:
        rows = json.load(handle)
    return [_skin_from_dict(row) for row in rows]


def _skin_from_dict(row: dict[str, object]) -> Skin:
    return Skin(
        weapon_name=str(row["weapon_name"]),
        skin_name=str(row["skin_name"]),
        rarity=_parse_rarity(str(row["rarity"])),
        collection=str(row.get("collection_name") or row["collection"]),
        float_min=float(row["float_min"]),
        float_max=float(row["float_max"]),
        stattrak_compatible=_to_bool(row.get("stattrak_compatible", True)),
        souvenir_compatible=_to_bool(row.get("souvenir_compatible", False)),
        tradeup_eligible=_to_bool(row.get("tradeup_eligible", True)),
        market_name=str(row.get("market_name") or f"{row['weapon_name']} | {row['skin_name']}"),
        collection_type=str(row.get("collection_type") or "other"),
        next_rarity=_parse_optional_rarity(row.get("next_rarity")),
        normal_compatible=_to_bool(row.get("normal_compatible", True)),
        output_group_key=str(row.get("output_group_key") or row.get("collection_name") or row["collection"]),
    )


def _to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def _parse_rarity(value: str) -> Rarity:
    aliases = {
        "Consumer": Rarity.CONSUMER_GRADE,
        "Consumer Grade": Rarity.CONSUMER_GRADE,
        "Industrial": Rarity.INDUSTRIAL_GRADE,
        "Industrial Grade": Rarity.INDUSTRIAL_GRADE,
        "Mil-spec": Rarity.MIL_SPEC,
        "Mil-Spec": Rarity.MIL_SPEC,
        "Restricted": Rarity.RESTRICTED,
        "Classified": Rarity.CLASSIFIED,
        "Covert": Rarity.COVERT,
        "Contraband": Rarity.CONTRABAND,
    }
    try:
        return aliases[value]
    except KeyError as exc:
        raise ValueError(f"Unsupported rarity '{value}'.") from exc


def _parse_optional_rarity(value: object) -> Rarity | None:
    if value is None or str(value).strip() == "":
        return None
    return _parse_rarity(str(value))
