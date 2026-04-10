from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError

from cs_tradeup.models.enums import Wear
from cs_tradeup.pricing.common import JsonTTLCache
from cs_tradeup.pricing.steam_provider import SteamPriceProvider, SteamProviderConfig


class _FakeResponse:
    def __init__(self, payload: dict[str, object]):
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_steam_provider_normalizes_priceoverview_rows(tmp_path: Path):
    calls: list[str] = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return _FakeResponse(
            {
                "success": True,
                "lowest_price": "1,54€",
                "median_price": "1,60€",
                "volume": "1,234",
            }
        )

    provider = SteamPriceProvider(
        SteamProviderConfig(throttle_seconds=0.0, retry_count=0),
        cache_path=tmp_path / "steam-cache.json",
        urlopen_func=fake_urlopen,
    )

    entries = provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"])

    assert len(entries) == 1
    assert entries[0].market_name == "AK-47 | Slate"
    assert entries[0].weapon_name == "AK-47"
    assert entries[0].skin_name == "Slate"
    assert entries[0].wear == Wear.FIELD_TESTED
    assert entries[0].price == 1.54
    assert entries[0].quantity == 1234
    assert entries[0].source == "steam"
    assert "market_hash_name=AK-47%20%7C%20Slate%20%28Field-Tested%29" in calls[0]


def test_steam_provider_uses_cache_for_repeat_lookup(tmp_path: Path):
    call_count = {"value": 0}

    def fake_urlopen(request, timeout):
        call_count["value"] += 1
        return _FakeResponse(
            {
                "success": True,
                "lowest_price": "$1.54",
                "volume": "45",
            }
        )

    provider = SteamPriceProvider(
        SteamProviderConfig(throttle_seconds=0.0, retry_count=0, cache_ttl_seconds=3600),
        cache_path=tmp_path / "steam-cache.json",
        urlopen_func=fake_urlopen,
    )

    provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"])
    provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"])

    assert call_count["value"] == 1


def test_steam_provider_caches_missing_rows_for_repeat_lookup(tmp_path: Path):
    call_count = {"value": 0}

    def fake_urlopen(request, timeout):
        call_count["value"] += 1
        return _FakeResponse({"success": False})

    provider = SteamPriceProvider(
        SteamProviderConfig(throttle_seconds=0.0, retry_count=0, cache_ttl_seconds=3600),
        cache_path=tmp_path / "steam-cache.json",
        urlopen_func=fake_urlopen,
    )

    assert provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"]) == []
    assert provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"]) == []
    assert call_count["value"] == 1


def test_steam_provider_preserves_stattrak_variant(tmp_path: Path):
    def fake_urlopen(request, timeout):
        return _FakeResponse(
            {
                "success": True,
                "lowest_price": "$3.54",
                "volume": "45",
            }
        )

    provider = SteamPriceProvider(
        SteamProviderConfig(throttle_seconds=0.0, retry_count=0),
        cache_path=tmp_path / "steam-cache.json",
        urlopen_func=fake_urlopen,
    )

    entries = provider.fetch_prices_for_market_hash_names(["StatTrak™ USP-S | Cortex (Minimal Wear)"])

    assert len(entries) == 1
    assert entries[0].market_name == "StatTrak™ USP-S | Cortex"
    assert entries[0].weapon_name == "USP-S"
    assert entries[0].skin_name == "Cortex"
    assert entries[0].stattrak is True
    assert entries[0].souvenir is False


def test_steam_provider_skips_repeated_failures_and_keeps_other_rows(tmp_path: Path):
    def fake_urlopen(request, timeout):
        if "USP-S%20%7C%20Check%20Engine" in request.full_url:
            raise HTTPError(request.full_url, 429, "Too Many Requests", hdrs=None, fp=None)
        return _FakeResponse(
            {
                "success": True,
                "lowest_price": "$1.23",
                "volume": "12",
            }
        )

    provider = SteamPriceProvider(
        SteamProviderConfig(throttle_seconds=0.0, retry_count=1),
        cache_path=tmp_path / "steam-cache.json",
        urlopen_func=fake_urlopen,
    )

    entries = provider.fetch_prices_for_market_hash_names(
        [
            "USP-S | Check Engine (Battle-Scarred)",
            "AK-47 | Slate (Field-Tested)",
        ]
    )

    assert len(entries) == 1
    assert entries[0].market_name == "AK-47 | Slate"
    assert entries[0].wear == Wear.FIELD_TESTED


def test_json_ttl_cache_recovers_from_corrupt_cache_file(tmp_path: Path):
    cache_path = tmp_path / "steam-cache.json"
    cache_path.write_text('{"broken":1}{"extra":2}', encoding="utf-8")

    cache = JsonTTLCache(cache_path)

    assert cache.get("missing", ttl_seconds=60) is None
    cache.set("AK-47 | Slate (Field-Tested)", {"price": 1.23})
    assert cache.get("AK-47 | Slate (Field-Tested)", ttl_seconds=60) == {"price": 1.23}
