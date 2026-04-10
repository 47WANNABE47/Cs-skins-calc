from __future__ import annotations

import json
from pathlib import Path
from urllib.error import URLError

from cs_tradeup.models.enums import Wear
from cs_tradeup.pricing.site_provider import HttpSitePriceProvider, SiteProviderConfig


class _FakeResponse:
    def __init__(self, payload: dict[str, object]):
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_fetch_price_for_item_normalizes_response(tmp_path: Path):
    calls: list[str] = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return _FakeResponse(
            {
                "market_name": "AK-47 | Foundation",
                "prices": [
                    {
                        "wear": "Field-Tested",
                        "price": 1.25,
                        "timestamp": "2026-03-27T10:00:00",
                        "quantity": 4,
                    }
                ],
            }
        )

    provider = HttpSitePriceProvider(
        SiteProviderConfig(base_url="https://example.test", throttle_seconds=0.0),
        cache_path=tmp_path / "cache.json",
        urlopen_func=fake_urlopen,
    )
    entry = provider.fetch_price_for_item("AK-47 | Foundation", Wear.FIELD_TESTED)
    assert entry is not None
    assert entry.market_name == "AK-47 | Foundation (Field-Tested)"
    assert entry.price == 1.25
    assert calls == ["https://example.test/items/AK-47%20%7C%20Foundation"]


def test_fetch_prices_for_items_uses_cache(tmp_path: Path):
    call_count = {"value": 0}

    def fake_urlopen(request, timeout):
        call_count["value"] += 1
        return _FakeResponse(
            {
                "market_name": "AK-47 | Foundation",
                "prices": [
                    {
                        "wear": "Field-Tested",
                        "price": 1.25,
                        "timestamp": "2026-03-27T10:00:00",
                        "quantity": 4,
                    }
                ],
            }
        )

    provider = HttpSitePriceProvider(
        SiteProviderConfig(base_url="https://example.test", throttle_seconds=0.0, cache_ttl_seconds=3600),
        cache_path=tmp_path / "cache.json",
        urlopen_func=fake_urlopen,
    )
    provider.fetch_prices_for_items(["AK-47 | Foundation"])
    provider.fetch_prices_for_items(["AK-47 | Foundation"])
    assert call_count["value"] == 1


def test_fetch_prices_for_items_retries_with_backoff_and_throttles(tmp_path: Path):
    call_count = {"value": 0}
    sleep_calls: list[float] = []

    def fake_urlopen(request, timeout):
        call_count["value"] += 1
        if call_count["value"] == 1:
            raise URLError("temporary failure")
        return _FakeResponse(
            {
                "market_name": "AK-47 | Foundation",
                "prices": [
                    {
                        "wear": "Field-Tested",
                        "price": 1.25,
                        "timestamp": "2026-03-27T10:00:00",
                        "quantity": 4,
                    }
                ],
            }
        )

    current_time = {"value": 0.0}

    def fake_time() -> float:
        return current_time["value"]

    def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    provider = HttpSitePriceProvider(
        SiteProviderConfig(base_url="https://example.test", retry_count=1, throttle_seconds=1.0),
        cache_path=tmp_path / "cache.json",
        urlopen_func=fake_urlopen,
        time_func=fake_time,
        sleep_func=fake_sleep,
    )
    provider._last_request_at = -100.0
    provider.fetch_prices_for_items(["AK-47 | Foundation"])
    current_time["value"] = 0.0
    provider.fetch_prices_for_items(["M4A4 | Mainframe"])
    assert sleep_calls[0] == 1
    assert sleep_calls[1] == 1.0
