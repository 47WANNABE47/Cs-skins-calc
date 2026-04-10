from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil
import tempfile

import pytest

from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Rarity, Wear


@pytest.fixture()
def tmp_path() -> Path:
    root_base = Path(__file__).resolve().parents[1] / ".tmp_test_runs"
    root_base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="cs-tradeup-tests-", dir=root_base))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def sample_skins() -> list[Skin]:
    return [
        Skin("AK-47", "Foundation", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
        Skin("M4A4", "Mainframe", Rarity.MIL_SPEC, "Alpha", 0.05, 0.8, True, False, True),
        Skin("Glock-18", "Groundwire", Rarity.MIL_SPEC, "Bravo", 0.0, 0.6, True, False, True),
        Skin("MP9", "Slipstream", Rarity.MIL_SPEC, "Bravo", 0.02, 0.65, True, False, True),
        Skin("AWP", "Overcast", Rarity.RESTRICTED, "Alpha", 0.0, 0.5, True, False, True),
        Skin("USP-S", "Signal", Rarity.RESTRICTED, "Alpha", 0.06, 0.8, True, False, True),
        Skin("P250", "Undertow", Rarity.RESTRICTED, "Bravo", 0.0, 0.4, True, False, True),
        Skin("FAMAS", "Voltage", Rarity.RESTRICTED, "Bravo", 0.10, 0.9, True, False, True),
        Skin("Desert Eagle", "Heat Sink", Rarity.CLASSIFIED, "Alpha", 0.0, 0.3, True, False, True),
        Skin("Galil AR", "Shockline", Rarity.CLASSIFIED, "Bravo", 0.0, 0.7, True, False, True),
    ]


@pytest.fixture()
def sample_prices() -> list[PriceEntry]:
    ts = datetime.fromisoformat("2026-03-26T09:00:00")
    return [
        PriceEntry("AK-47 | Foundation (Field-Tested)", "AK-47", "Foundation", Wear.FIELD_TESTED, 1.20, ts, "seed"),
        PriceEntry("M4A4 | Mainframe (Field-Tested)", "M4A4", "Mainframe", Wear.FIELD_TESTED, 1.35, ts, "seed"),
        PriceEntry("Glock-18 | Groundwire (Field-Tested)", "Glock-18", "Groundwire", Wear.FIELD_TESTED, 0.95, ts, "seed"),
        PriceEntry("MP9 | Slipstream (Field-Tested)", "MP9", "Slipstream", Wear.FIELD_TESTED, 0.90, ts, "seed"),
        PriceEntry("AWP | Overcast (Field-Tested)", "AWP", "Overcast", Wear.FIELD_TESTED, 9.80, ts, "seed"),
        PriceEntry("USP-S | Signal (Field-Tested)", "USP-S", "Signal", Wear.FIELD_TESTED, 7.40, ts, "seed"),
        PriceEntry("P250 | Undertow (Field-Tested)", "P250", "Undertow", Wear.FIELD_TESTED, 5.60, ts, "seed"),
        PriceEntry("FAMAS | Voltage (Field-Tested)", "FAMAS", "Voltage", Wear.FIELD_TESTED, 4.90, ts, "seed"),
        PriceEntry("Desert Eagle | Heat Sink (Minimal Wear)", "Desert Eagle", "Heat Sink", Wear.MINIMAL_WEAR, 25.0, ts, "seed"),
        PriceEntry("Galil AR | Shockline (Field-Tested)", "Galil AR", "Shockline", Wear.FIELD_TESTED, 15.5, ts, "seed"),
    ]
