from __future__ import annotations

from datetime import datetime
import json
from unittest.mock import patch

from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Rarity, Wear
from cs_tradeup.ui.helpers import build_transition_health, build_transition_health_display, load_whats_new


class _FakeStore:
    def __init__(self, prices: list[PriceEntry]):
        self._prices = prices

    def load_prices(self) -> list[PriceEntry]:
        return self._prices


class _FakeApp:
    def __init__(self, skins: list[Skin], prices: list[PriceEntry]):
        self._skins = skins
        self.store = _FakeStore(prices)

    def load_active_skins(self) -> list[Skin]:
        return self._skins


def test_build_transition_health_counts_covert_outputs_even_if_not_tradeup_eligible():
    skins = [
        Skin("USP-S", "Briefing", Rarity.CLASSIFIED, "Gamma", 0.0, 0.7, True, False, True),
        Skin("AK-47", "Dragonfire", Rarity.COVERT, "Gamma", 0.0, 0.7, True, False, False),
    ]
    prices = [
        PriceEntry("USP-S | Briefing (Field-Tested)", "USP-S", "Briefing", Wear.FIELD_TESTED, 8.0, datetime.now(), "seed"),
        PriceEntry("AK-47 | Dragonfire (Field-Tested)", "AK-47", "Dragonfire", Wear.FIELD_TESTED, 120.0, datetime.now(), "seed"),
    ]

    rows = build_transition_health(_FakeApp(skins, prices))
    classified_row = next(row for row in rows if row["transition"] == "Classified -> Covert")

    assert classified_row["input_skins"] == 1
    assert classified_row["priced_inputs"] == 1
    assert classified_row["output_skins"] == 1
    assert classified_row["priced_outputs"] == 1
    assert classified_row["collections_ready"] == 1


def test_load_whats_new_sorts_newest_first():
    payload = json.dumps(
        [
            {"title": "Older update", "date": "2026-03-28", "description": "Older note."},
            {"title": "Newer update", "date": "2026-03-30", "description": "Newer note."},
        ]
    )

    with patch("pathlib.Path.read_text", return_value=payload):
        updates = load_whats_new("whats_new.json")

    assert [item["title"] for item in updates] == ["Newer update", "Older update"]
    assert updates[0]["id"] == "2026-03-30-newer-update"


def test_build_transition_health_display_adds_simple_status():
    skins = [
        Skin("USP-S", "Briefing", Rarity.CLASSIFIED, "Gamma", 0.0, 0.7, True, False, True),
        Skin("AK-47", "Dragonfire", Rarity.COVERT, "Gamma", 0.0, 0.7, True, False, False),
    ]
    prices = [
        PriceEntry("USP-S | Briefing (Field-Tested)", "USP-S", "Briefing", Wear.FIELD_TESTED, 8.0, datetime.now(), "seed"),
        PriceEntry("AK-47 | Dragonfire (Field-Tested)", "AK-47", "Dragonfire", Wear.FIELD_TESTED, 120.0, datetime.now(), "seed"),
    ]

    rows = build_transition_health_display(_FakeApp(skins, prices))
    classified_row = next(row for row in rows if row["Tier"] == "Classified -> Covert")

    assert classified_row["Status"] == "Ready"
    assert classified_row["Ready collections"] == 1
