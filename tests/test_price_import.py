from __future__ import annotations

from pathlib import Path

import pytest

from cs_tradeup.parsers.price_parser import PriceImportError, load_prices


KNOWN_MARKET_NAMES = [
    "AK-47 | Black Grid",
    "AK-47 | Foundation",
    "AWP | Overcast",
]


def test_load_prices_from_canonical_csv(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_name,wear,price,timestamp,source,quantity,stattrak,souvenir",
                "AK-47 | Foundation (Field-Tested),Field-Tested,1.20,2026-03-27T09:00:00,real,5,false,false",
            ]
        ),
        encoding="utf-8",
    )
    result = load_prices(path, format_hint="canonical-csv")
    assert result.format_name == "canonical-csv"
    assert len(result.entries) == 1
    assert result.entries[0].weapon_name == "AK-47"


def test_load_prices_from_pasted_table(tmp_path: Path):
    path = tmp_path / "prices.txt"
    path.write_text(
        "\n".join(
            [
                "market_name\twear\tprice\tquantity\ttimestamp\tsource",
                "AK-47 | Foundation (Field-Tested)\tField-Tested\t1.20\t5\t2026-03-27T09:00:00\treal",
            ]
        ),
        encoding="utf-8",
    )
    result = load_prices(path, format_hint="pasted-table")
    assert result.format_name == "pasted-table"
    assert len(result.entries) == 1


def test_load_prices_reports_invalid_timestamp(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_name,wear,price,timestamp,source,quantity,stattrak,souvenir",
                "AK-47 | Foundation (Field-Tested),Field-Tested,1.20,yesterday,real,5,false,false",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(PriceImportError, match="Invalid timestamp"):
        load_prices(path, format_hint="canonical-csv")


def test_load_prices_splits_merged_skin_names(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_name,wear,price,timestamp,source,quantity,stattrak,souvenir",
                "\"AK-47 | Black Grid AK-47 | Foundation AWP | Overcast\",Field-Tested,1.20,2026-03-27T09:00:00,real,5,false,false",
            ]
        ),
        encoding="utf-8",
    )
    result = load_prices(path, format_hint="canonical-csv", known_market_names=KNOWN_MARKET_NAMES)
    assert [entry.market_name for entry in result.entries] == KNOWN_MARKET_NAMES
    assert result.summary is not None
    assert result.summary.split_rows == 1
    assert result.summary.matched_rows == 1


def test_load_prices_normalizes_bad_separators_and_whitespace(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_name,wear,price,timestamp,source,quantity,stattrak,souvenir",
                "\"  ak-47|foundation  \",Field-Tested,1.20,2026-03-27T09:00:00,real,5,false,false",
            ]
        ),
        encoding="utf-8",
    )
    result = load_prices(path, format_hint="canonical-csv", known_market_names=KNOWN_MARKET_NAMES)
    assert len(result.entries) == 1
    assert result.entries[0].market_name == "AK-47 | Foundation"
    assert result.summary is not None
    assert result.summary.corrected_rows == 1


def test_load_prices_keeps_low_confidence_partial_names_unmatched(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_name,wear,price,timestamp,source,quantity,stattrak,souvenir",
                "\"AK-47 | Foun\",Field-Tested,1.20,2026-03-27T09:00:00,real,5,false,false",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(PriceImportError, match="Could not safely match market name"):
        load_prices(path, format_hint="canonical-csv", known_market_names=KNOWN_MARKET_NAMES)


def test_load_prices_accepts_market_hash_name_with_inline_wear(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_hash_name,price,timestamp,source,quantity,stattrak,souvenir",
                "AK-47 | Foundation (Field-Tested),1.20,2026-03-27T09:00:00,real,5,false,false",
            ]
        ),
        encoding="utf-8",
    )
    result = load_prices(path, format_hint="canonical-csv", known_market_names=KNOWN_MARKET_NAMES)
    assert len(result.entries) == 1
    assert result.entries[0].market_name == "AK-47 | Foundation"
    assert result.entries[0].wear.value == "Field-Tested"


def test_load_prices_supports_decimal_comma_prices(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_hash_name,price,timestamp,source,quantity",
                "\"AK-47 | Foundation (Field-Tested)\",\"1,54\",2026-03-27T09:00:00,real,5",
            ]
        ),
        encoding="utf-8",
    )
    result = load_prices(path, format_hint="canonical-csv", known_market_names=KNOWN_MARKET_NAMES)
    assert len(result.entries) == 1
    assert result.entries[0].price == 1.54


def test_load_prices_preserves_stattrak_and_souvenir_variants(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_hash_name,price,timestamp,source,quantity",
                "\"StatTrak™ USP-S | Cortex (Minimal Wear)\",3.50,2026-03-27T09:00:00,real,5",
                "\"Souvenir MP9 | Storm (Battle-Scarred)\",0.85,2026-03-27T10:00:00,real,9",
            ]
        ),
        encoding="utf-8",
    )
    result = load_prices(path, format_hint="canonical-csv")
    assert len(result.entries) == 2
    assert result.entries[0].market_name == "StatTrak™ USP-S | Cortex"
    assert result.entries[0].stattrak is True
    assert result.entries[0].souvenir is False
    assert result.entries[0].wear.value == "Minimal Wear"
    assert result.entries[1].market_name == "Souvenir MP9 | Storm"
    assert result.entries[1].souvenir is True
    assert result.entries[1].stattrak is False


def test_load_prices_rejects_wear_mismatch_between_fields(tmp_path: Path):
    path = tmp_path / "prices.csv"
    path.write_text(
        "\n".join(
            [
                "market_hash_name,wear,price,timestamp,source,quantity",
                "AK-47 | Foundation (Field-Tested),Factory New,1.20,2026-03-27T09:00:00,real,5",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(PriceImportError, match="Wear mismatch"):
        load_prices(path, format_hint="canonical-csv", known_market_names=KNOWN_MARKET_NAMES)
