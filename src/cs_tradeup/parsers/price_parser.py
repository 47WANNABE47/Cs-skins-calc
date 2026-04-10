"""Price import parsers and validation."""

from __future__ import annotations

import csv
import difflib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from collections import Counter

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear
from cs_tradeup.pricing.common import (
    display_market_name_from_parts,
    market_hash_name_from_parts,
    parse_market_hash_name,
    parse_market_name,
)

CANONICAL_PRICE_COLUMNS = (
    "price",
    "timestamp",
    "source",
)

PASTED_TABLE_COLUMNS = (
    "price",
    "timestamp",
)

COMMON_WEAPONS = (
    "AK-47",
    "AUG",
    "AWP",
    "CZ75-Auto",
    "Desert Eagle",
    "Dual Berettas",
    "FAMAS",
    "Five-SeveN",
    "G3SG1",
    "Galil AR",
    "Glock-18",
    "M249",
    "M4A1-S",
    "M4A4",
    "MAC-10",
    "MAG-7",
    "MP5-SD",
    "MP7",
    "MP9",
    "Negev",
    "Nova",
    "P2000",
    "P250",
    "PP-Bizon",
    "R8 Revolver",
    "Sawed-Off",
    "SCAR-20",
    "SG 553",
    "SSG 08",
    "Tec-9",
    "UMP-45",
    "USP-S",
    "XM1014",
)


@dataclass(slots=True, frozen=True)
class PriceImportSummary:
    total_input_rows: int
    produced_rows: int
    matched_rows: int
    unmatched_rows: int
    corrected_rows: int
    split_rows: int
    malformed_rows: int
    skipped_rows: int
    skipped_reason_counts: dict[str, int]
    ambiguous_rows: int = 0
    duplicate_rows: int = 0
    examples_of_fixes: tuple[str, ...] = ()
    unmatched_examples: tuple[str, ...] = ()
    skipped_examples: tuple[str, ...] = ()
    mapping_examples: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class PriceImportResult:
    entries: list[PriceEntry]
    format_name: str
    warnings: tuple[str, ...] = ()
    summary: PriceImportSummary | None = None


@dataclass(slots=True)
class PriceImportError(Exception):
    issues: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return "\n".join(self.issues)


def load_prices(
    path: str | Path,
    *,
    format_hint: str = "auto",
    known_market_names: list[str] | tuple[str, ...] | None = None,
) -> PriceImportResult:
    source = Path(path)
    raw_text = source.read_text(encoding="utf-8-sig")
    if format_hint == "auto":
        format_hint = _detect_format(source, raw_text)
    if format_hint == "canonical-csv":
        return _load_prices_csv(raw_text, known_market_names=known_market_names)
    if format_hint == "json":
        return _load_prices_json(raw_text, known_market_names=known_market_names)
    if format_hint == "pasted-table":
        return _load_prices_pasted_table(raw_text, known_market_names=known_market_names)
    raise ValueError(f"Unsupported price import format: {format_hint}")


def reprocess_price_entries(
    entries: list[PriceEntry],
    *,
    known_market_names: list[str] | tuple[str, ...] | None = None,
    default_source: str = "reprocessed",
) -> PriceImportResult:
    rows = [
        {
            "market_hash_name": entry.market_hash_name
            or market_hash_name_from_parts(
                entry.full_name,
                entry.wear,
                stattrak=entry.stattrak,
                souvenir=entry.souvenir,
            ),
            "market_name": entry.market_name,
            "price": entry.price,
            "timestamp": entry.timestamp.isoformat(),
            "source": entry.source or default_source,
            "quantity": entry.quantity,
            "stattrak": entry.stattrak,
            "souvenir": entry.souvenir,
            "currency": entry.currency,
            "liquidity": entry.liquidity,
            "source_metadata": entry.source_metadata,
        }
        for entry in entries
    ]
    rebuilt_entries, warnings, summary = _rows_to_entries(rows, default_source, known_market_names=known_market_names)
    return PriceImportResult(entries=rebuilt_entries, format_name=default_source, warnings=tuple(warnings), summary=summary)


def _detect_format(path: Path, raw_text: str) -> str:
    if path.suffix.lower() == ".json":
        return "json"
    if path.suffix.lower() == ".csv":
        return "canonical-csv"
    if "\t" in raw_text or "|" in raw_text:
        return "pasted-table"
    return "canonical-csv"


def _load_prices_csv(raw_text: str, *, known_market_names: list[str] | tuple[str, ...] | None = None) -> PriceImportResult:
    reader = csv.DictReader(raw_text.splitlines())
    if reader.fieldnames is None:
        raise PriceImportError(["Price CSV is missing a header row."])
    missing = [column for column in CANONICAL_PRICE_COLUMNS if column not in reader.fieldnames]
    if not any(column in reader.fieldnames for column in ("market_name", "market_hash_name", "item_name")):
        missing.append("market_name or market_hash_name")
    if missing:
        raise PriceImportError(
            [
                "Canonical price CSV is missing required columns: "
                + ", ".join(missing)
            ]
        )
    entries, warnings, summary = _rows_to_entries(reader, "canonical-csv", known_market_names=known_market_names)
    return PriceImportResult(entries=entries, format_name="canonical-csv", warnings=tuple(warnings), summary=summary)


def _load_prices_pasted_table(raw_text: str, *, known_market_names: list[str] | tuple[str, ...] | None = None) -> PriceImportResult:
    lines = [line for line in raw_text.splitlines() if line.strip()]
    if not lines:
        raise PriceImportError(["Pasted table is empty."])
    delimiter = "\t" if "\t" in lines[0] else "|"
    rows = [
        [cell.strip() for cell in line.split(delimiter)]
        for line in lines
    ]
    header = [column.lower().replace(" ", "_") for column in rows[0]]
    missing = [column for column in PASTED_TABLE_COLUMNS if column not in header]
    if not any(column in header for column in ("market_name", "market_hash_name", "item_name")):
        missing.append("market_name or market_hash_name")
    if missing:
        raise PriceImportError(
            [
                "Pasted table is missing required columns: "
                + ", ".join(missing)
            ]
        )
    dict_rows = [dict(zip(header, row)) for row in rows[1:] if len(row) == len(header)]
    entries, warnings, summary = _rows_to_entries(dict_rows, "pasted-table", known_market_names=known_market_names)
    return PriceImportResult(entries=entries, format_name="pasted-table", warnings=tuple(warnings), summary=summary)


def _load_prices_json(raw_text: str, *, known_market_names: list[str] | tuple[str, ...] | None = None) -> PriceImportResult:
    payload = json.loads(raw_text)
    if not isinstance(payload, list):
        raise PriceImportError(["Price JSON must be a list of objects."])
    entries, warnings, summary = _rows_to_entries(payload, "json", known_market_names=known_market_names)
    return PriceImportResult(entries=entries, format_name="json", warnings=tuple(warnings), summary=summary)


@dataclass(slots=True, frozen=True)
class _ParsedName:
    final_name: str
    matched: bool
    corrected: bool
    confidence: float | None = None
    note: str | None = None


def _rows_to_entries(
    rows,
    format_name: str,
    *,
    known_market_names: list[str] | tuple[str, ...] | None = None,
) -> tuple[list[PriceEntry], list[str], PriceImportSummary]:
    entries: list[PriceEntry] = []
    issues: list[str] = []
    warnings: list[str] = []
    matched_rows = 0
    unmatched_rows = 0
    corrected_rows = 0
    split_rows = 0
    malformed_rows = 0
    skipped_rows = 0
    ambiguous_rows = 0
    skipped_reason_counts: Counter[str] = Counter()
    fix_examples: list[str] = []
    unmatched_examples: list[str] = []
    skipped_examples: list[str] = []
    mapping_examples: list[str] = []
    total_input_rows = 0
    for index, row in enumerate(rows, start=2):
        total_input_rows += 1
        try:
            row_entries, parsed_names = _price_rows_from_dict(
                row,
                default_source=format_name,
                known_market_names=known_market_names,
            )
            entries.extend(row_entries)
            if len(parsed_names) > 1:
                split_rows += 1
                fix_examples.append(
                    f"Split row {index} into {len(parsed_names)} skins: "
                    + ", ".join(parsed.final_name for parsed in parsed_names[:4])
                )
            if any(parsed.corrected for parsed in parsed_names):
                corrected_rows += 1
                corrected_bits = [
                    f"{parsed.final_name} ({parsed.confidence:.2f})" if parsed.confidence is not None else parsed.final_name
                    for parsed in parsed_names
                    if parsed.corrected
                ]
                if corrected_bits:
                    fix_examples.append(f"Corrected row {index}: " + ", ".join(corrected_bits[:4]))
            matched_rows += 1
            for entry in row_entries[:3]:
                source_item = entry.market_hash_name or market_hash_name_from_parts(
                    entry.full_name,
                    entry.wear,
                    stattrak=entry.stattrak,
                    souvenir=entry.souvenir,
                )
                mapping_examples.append(
                    f"{source_item} -> {entry.full_name} [{entry.wear.value}] -> "
                    f"{entry.market_name} ({entry.source}, {entry.currency})"
                )
        except ValueError as exc:
            reason = _skip_reason(str(exc))
            skipped_rows += 1
            if reason in {"unmatched market name", "ambiguous market name"}:
                unmatched_rows += 1
                unmatched_examples.append(str(exc))
            if reason == "ambiguous market name":
                ambiguous_rows += 1
            skipped_reason_counts[reason] += 1
            skipped_examples.append(f"Row {index}: {exc}")
            malformed_rows += 1
    deduped_entries: list[PriceEntry] = []
    seen_keys: set[tuple[object, ...]] = set()
    duplicate_rows = 0
    for entry in entries:
        key = (
            entry.full_name,
            entry.wear,
            entry.stattrak,
            entry.souvenir,
            entry.source,
            entry.currency,
            entry.timestamp.isoformat(),
            entry.price,
            entry.quantity,
        )
        if key in seen_keys:
            duplicate_rows += 1
            continue
        seen_keys.add(key)
        deduped_entries.append(entry)
    entries = deduped_entries
    if not entries:
        raise PriceImportError(list(skipped_examples[:20]) or ["No valid price rows were found in the import."])
    if any(entry.quantity in (None, 0, 1) for entry in entries):
        warnings.append("Some imported rows have thin quantity data (<= 1 or missing).")
    if split_rows:
        warnings.append(f"{split_rows} rows were split into multiple skins.")
    if corrected_rows:
        warnings.append(f"{corrected_rows} rows had malformed names and were auto-corrected.")
    if unmatched_rows:
        warnings.append(f"{unmatched_rows} rows remain unmatched after normalization.")
    if skipped_rows:
        warnings.append(f"{skipped_rows} rows were skipped during import.")
    if duplicate_rows:
        warnings.append(f"{duplicate_rows} duplicate price rows were skipped during import.")
    summary = PriceImportSummary(
        total_input_rows=total_input_rows,
        produced_rows=len(entries),
        matched_rows=matched_rows,
        unmatched_rows=unmatched_rows,
        corrected_rows=corrected_rows,
        split_rows=split_rows,
        malformed_rows=malformed_rows,
        skipped_rows=skipped_rows,
        skipped_reason_counts=dict(skipped_reason_counts),
        ambiguous_rows=ambiguous_rows,
        duplicate_rows=duplicate_rows,
        examples_of_fixes=tuple(fix_examples[:10]),
        unmatched_examples=tuple(unmatched_examples[:10]),
        skipped_examples=tuple(skipped_examples[:10]),
        mapping_examples=tuple(mapping_examples[:10]),
    )
    return entries, warnings, summary


def _price_rows_from_dict(
    row: dict[str, object],
    *,
    default_source: str,
    known_market_names: list[str] | tuple[str, ...] | None = None,
) -> tuple[list[PriceEntry], list[_ParsedName]]:
    raw_market_hash_name = _optional_present_str(row, "market_hash_name")
    raw_market_name = _optional_present_str(row, "market_name", "item_name")
    parsed_hash = parse_market_hash_name(raw_market_hash_name) if raw_market_hash_name else None
    if raw_market_hash_name and parsed_hash is None:
        raise ValueError(f"Could not parse market hash name '{raw_market_hash_name}'.")
    parsed_market = None
    if raw_market_name:
        parsed_market = parse_market_hash_name(raw_market_name) or parse_market_name(raw_market_name)
        if parsed_market is None:
            raise ValueError(f"Could not parse market name '{raw_market_name}'.")
    if parsed_hash and parsed_market:
        if parsed_hash.full_name != parsed_market.full_name:
            raise ValueError(f"Market name mismatch between '{raw_market_hash_name}' and '{raw_market_name}'.")
        if parsed_market.wear is not None and parsed_hash.wear != parsed_market.wear:
            raise ValueError(f"Wear mismatch between '{raw_market_hash_name}' and '{raw_market_name}'.")
        if parsed_hash.stattrak != parsed_market.stattrak or parsed_hash.souvenir != parsed_market.souvenir:
            raise ValueError(f"Variant mismatch between '{raw_market_hash_name}' and '{raw_market_name}'.")
    explicit_wear_text = _optional_present_str(row, "wear", "wear_name")
    explicit_wear = _parse_wear(explicit_wear_text) if explicit_wear_text else None
    wear = parsed_hash.wear if parsed_hash and parsed_hash.wear is not None else None
    if wear is None and parsed_market and parsed_market.wear is not None:
        wear = parsed_market.wear
    if wear is None:
        wear = explicit_wear
    if wear is None:
        raise ValueError("Missing required value for wear.")
    if explicit_wear is not None and parsed_hash and parsed_hash.wear is not None and explicit_wear != parsed_hash.wear:
        raise ValueError(f"Wear mismatch between explicit wear '{explicit_wear.value}' and '{raw_market_hash_name}'.")
    if explicit_wear is not None and parsed_market and parsed_market.wear is not None and explicit_wear != parsed_market.wear:
        raise ValueError(f"Wear mismatch between explicit wear '{explicit_wear.value}' and '{raw_market_name}'.")
    explicit_stattrak = _optional_bool(row, "stattrak")
    explicit_souvenir = _optional_bool(row, "souvenir")
    parsed_stattrak = (parsed_hash.stattrak if parsed_hash else False) or (parsed_market.stattrak if parsed_market else False)
    parsed_souvenir = (parsed_hash.souvenir if parsed_hash else False) or (parsed_market.souvenir if parsed_market else False)
    if explicit_stattrak is not None and explicit_stattrak != parsed_stattrak and (parsed_hash or parsed_market):
        raise ValueError("Variant mismatch between explicit StatTrak flag and market name.")
    if explicit_souvenir is not None and explicit_souvenir != parsed_souvenir and (parsed_hash or parsed_market):
        raise ValueError("Variant mismatch between explicit Souvenir flag and market name.")
    stattrak = parsed_stattrak if (parsed_hash or parsed_market) else bool(explicit_stattrak)
    souvenir = parsed_souvenir if (parsed_hash or parsed_market) else bool(explicit_souvenir)
    if stattrak and souvenir:
        raise ValueError("StatTrak and Souvenir cannot both be true for the same row.")
    price = _parse_price(_required_str(row, "price"))
    timestamp = _parse_timestamp(_required_str(row, "timestamp"))
    quantity = _parse_quantity(row.get("quantity"))
    if str(row.get("weapon_name") or "").strip() and str(row.get("skin_name") or "").strip():
        parsed_names = _parse_market_names(
            weapon_name=str(row.get("weapon_name") or ""),
            skin_name=str(row.get("skin_name") or ""),
            market_name=(parsed_hash.full_name if parsed_hash else parsed_market.full_name if parsed_market else str(raw_market_name or raw_market_hash_name or "")),
            known_market_names=known_market_names,
        )
    elif parsed_hash is not None:
        parsed_names = [_match_market_name(parsed_hash.full_name, known_market_names)]
    else:
        parsed_names = _parse_market_names(
            weapon_name="",
            skin_name="",
            market_name=str(raw_market_name or raw_market_hash_name or ""),
            known_market_names=known_market_names,
        )
    unsafe_matches = [parsed for parsed in parsed_names if not parsed.matched]
    if unsafe_matches and known_market_names:
        detail = ", ".join(
            f"{parsed.final_name} ({parsed.note or 'unmatched'})"
            + (f" score={parsed.confidence:.2f}" if parsed.confidence is not None else "")
            for parsed in unsafe_matches
        )
        raise ValueError(f"Could not safely match market name: {detail}")
    entries = []
    for parsed in parsed_names:
        weapon_name, skin_name = _split_canonical_name(parsed.final_name)
        entries.append(
            PriceEntry(
                market_name=display_market_name_from_parts(parsed.final_name, stattrak=stattrak, souvenir=souvenir),
                weapon_name=weapon_name,
                skin_name=skin_name,
                wear=wear,
                price=price,
                timestamp=timestamp,
                source=str(row.get("source") or default_source),
                quantity=quantity,
                stattrak=stattrak,
                souvenir=souvenir,
                currency=str(row.get("currency") or "USD"),
                market_hash_name=market_hash_name_from_parts(parsed.final_name, wear, stattrak=stattrak, souvenir=souvenir),
                liquidity=_parse_quantity(row.get("liquidity")) if row.get("liquidity") not in (None, "") else quantity,
                source_metadata=row.get("source_metadata") if isinstance(row.get("source_metadata"), dict) else None,
            )
        )
    return entries, parsed_names


def _required_str(row: dict[str, object], key: str) -> str:
    value = row.get(key)
    if value is None or str(value).strip() == "":
        raise ValueError(f"Missing required value for '{key}'.")
    return str(value).strip()


def _first_present_str(row: dict[str, object], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    raise ValueError(f"Missing required value for one of: {', '.join(keys)}.")


def _optional_present_str(row: dict[str, object], *keys: str) -> str | None:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _parse_market_names(
    *,
    weapon_name: str,
    skin_name: str,
    market_name: str,
    known_market_names: list[str] | tuple[str, ...] | None = None,
) -> list[_ParsedName]:
    if weapon_name and skin_name:
        candidate = _normalize_separator(f"{weapon_name} | {skin_name}")
        return [_match_market_name(candidate, known_market_names)]
    core_name = _normalize_separator(market_name.split(" (", 1)[0])
    segments = _split_concatenated_market_names(core_name, known_market_names)
    return [_match_market_name(segment, known_market_names) for segment in segments]


def _split_concatenated_market_names(
    core_name: str,
    known_market_names: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    weapon_names = _weapon_names(known_market_names)
    pattern = re.compile(
        rf"(?=(?:^|\s)({'|'.join(re.escape(name) for name in sorted(weapon_names, key=len, reverse=True))})\s*\|)",
        re.IGNORECASE,
    )
    starts = [match.start(1) for match in pattern.finditer(core_name)]
    if len(starts) <= 1:
        return [core_name]
    segments: list[str] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(core_name)
        segment = _normalize_separator(core_name[start:end].strip())
        if segment:
            segments.append(segment)
    return segments or [core_name]


def _match_market_name(
    candidate: str,
    known_market_names: list[str] | tuple[str, ...] | None,
) -> _ParsedName:
    normalized = _strip_quality_prefixes(_normalize_separator(candidate))
    if " | " not in normalized:
        raise ValueError(f"Could not parse market name '{candidate}'.")
    weapon_name, skin_name = _split_canonical_name(normalized)
    normalized = f"{_canonical_weapon_name(weapon_name, known_market_names)} | {' '.join(skin_name.split())}"
    if not known_market_names:
        return _ParsedName(final_name=normalized, matched=True, corrected=normalized != candidate)

    exact = set(known_market_names)
    if normalized in exact:
        return _ParsedName(final_name=normalized, matched=True, corrected=normalized != candidate, note="exact match")

    casefold_map = {_normalize_separator(name).lower(): name for name in known_market_names}
    lower_key = normalized.lower()
    if lower_key in casefold_map:
        canonical = casefold_map[lower_key]
        return _ParsedName(final_name=canonical, matched=True, corrected=True, confidence=1.0, note="case-insensitive match")

    pool = [name for name in known_market_names if name.lower().startswith(f"{weapon_name.lower()} |")] or list(known_market_names)
    ranked = _top_fuzzy_matches(normalized, pool)
    best_name, best_score = ranked[0] if ranked else (None, 0.0)
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    if best_name and best_score >= 0.97 and (best_score - second_score) >= 0.03:
        return _ParsedName(final_name=best_name, matched=True, corrected=True, confidence=best_score, note="conservative fuzzy match")
    if best_name and best_score >= 0.93:
        return _ParsedName(final_name=normalized, matched=False, corrected=False, confidence=best_score, note="ambiguous fuzzy match")
    if best_name:
        return _ParsedName(final_name=normalized, matched=False, corrected=False, confidence=best_score, note="weak fuzzy match")
    return _ParsedName(final_name=normalized, matched=False, corrected=False, note="no close match")


def _best_fuzzy_match(candidate: str, choices: list[str]) -> tuple[str | None, float]:
    best_name: str | None = None
    best_score = 0.0
    lowered = candidate.lower()
    for choice in choices:
        score = difflib.SequenceMatcher(a=lowered, b=choice.lower()).ratio()
        if score > best_score:
            best_name = choice
            best_score = score
    return best_name, best_score


def _top_fuzzy_matches(candidate: str, choices: list[str], *, limit: int = 2) -> list[tuple[str, float]]:
    lowered = candidate.lower()
    ranked = sorted(
        ((choice, difflib.SequenceMatcher(a=lowered, b=choice.lower()).ratio()) for choice in choices),
        key=lambda item: item[1],
        reverse=True,
    )
    return ranked[:limit]


def _split_canonical_name(value: str) -> tuple[str, str]:
    if " | " not in value:
        raise ValueError(f"Could not parse market name '{value}'.")
    weapon_name, skin_name = value.split(" | ", 1)
    return weapon_name.strip(), skin_name.strip()


def _normalize_separator(value: str) -> str:
    collapsed = " ".join(str(value).replace("\t", " ").split())
    return re.sub(r"\s*\|\s*", " | ", collapsed).strip()


def _canonical_weapon_name(
    weapon_name: str,
    known_market_names: list[str] | tuple[str, ...] | None,
) -> str:
    weapon_map = {name.lower(): name for name in _weapon_names(known_market_names)}
    return weapon_map.get(weapon_name.strip().lower(), weapon_name.strip())


def _weapon_names(known_market_names: list[str] | tuple[str, ...] | None) -> set[str]:
    names = set(COMMON_WEAPONS)
    if known_market_names:
        for market_name in known_market_names:
            if " | " in market_name:
                weapon_name, _skin_name = market_name.split(" | ", 1)
                names.add(weapon_name)
    return names


def _parse_wear(value: str) -> Wear:
    try:
        return Wear(value)
    except ValueError as exc:
        raise ValueError(f"Unsupported wear '{value}'.") from exc


def _extract_wear_from_market_name(value: str) -> tuple[str, Wear | None]:
    normalized = str(value).strip()
    if " (" not in normalized or not normalized.endswith(")"):
        return normalized, None
    name_part, suffix = normalized.rsplit(" (", 1)
    wear_text = suffix[:-1]
    try:
        wear = Wear(wear_text)
    except ValueError:
        return normalized, None
    return name_part.strip(), wear


def _parse_price(value: str) -> float:
    cleaned = re.sub(r"[^\d,.\-]", "", value).strip()
    if not cleaned:
        raise ValueError(f"Price must be positive, got '{value}'.")
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        if cleaned.count(",") > 1 or len(cleaned.rsplit(",", 1)[1]) == 3:
            cleaned = cleaned.replace(",", "")
        else:
            cleaned = cleaned.replace(",", ".")
    elif "." in cleaned and len(cleaned.rsplit(".", 1)[1]) == 3:
        cleaned = cleaned.replace(".", "")
    price = float(cleaned)
    if price <= 0:
        raise ValueError(f"Price must be positive, got '{value}'.")
    return price


def _parse_timestamp(value: str) -> datetime:
    normalized = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ValueError(
            f"Invalid timestamp '{value}'. Use ISO 8601 like 2026-03-27T09:30:00 or 2026-03-27T09:30:00+00:00."
        ) from exc


def _parse_quantity(value: object) -> int | None:
    if value in (None, ""):
        return None
    quantity = int(str(value))
    if quantity < 0:
        raise ValueError(f"Quantity must be >= 0, got '{value}'.")
    return quantity


def _to_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def _strip_quality_prefixes(value: str) -> str:
    stripped = value.strip()
    for prefix in ("StatTrak™ ", "StatTrakâ„¢ ", "Souvenir "):
        if stripped.startswith(prefix):
            return stripped[len(prefix) :].strip()
    return stripped


def _optional_bool(row: dict[str, object], key: str) -> bool | None:
    value = row.get(key)
    if value in (None, ""):
        return None
    return _to_bool(value)


def _skip_reason(message: str) -> str:
    lowered = message.lower()
    if "could not parse market hash name" in lowered:
        return "unparseable market hash name"
    if "missing required value" in lowered:
        return "missing required value"
    if "unsupported wear" in lowered:
        return "unsupported wear"
    if "wear mismatch" in lowered:
        return "wear mismatch"
    if "variant mismatch" in lowered:
        return "variant mismatch"
    if "invalid timestamp" in lowered:
        return "invalid timestamp"
    if "price must be positive" in lowered:
        return "invalid price"
    if "could not safely match market name" in lowered:
        if "ambiguous fuzzy match" in lowered:
            return "ambiguous market name"
        return "unmatched market name"
    if "market name mismatch" in lowered:
        return "market name mismatch"
    if "could not parse market name" in lowered:
        return "unparseable market name"
    if "quantity" in lowered:
        return "invalid quantity"
    return "other import error"
