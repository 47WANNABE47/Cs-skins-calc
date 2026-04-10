from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from cs_tradeup.app import TradeUpApp
from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear
from cs_tradeup.pricing.skinport_provider import SkinportPriceProvider, SkinportProviderConfig


class _FakeResponse:
    def __init__(self, payload: list[dict[str, object]], *, encoding: str = ""):
        self._payload = payload
        self.headers = {"Content-Encoding": encoding}

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_skinport_provider_normalizes_sales_history_rows(tmp_path: Path):
    calls: list[str] = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return _FakeResponse(
            [
                {
                    "market_hash_name": "AK-47 | Slate (Field-Tested)",
                    "last_7_days": {"median": 1.23, "volume": 11},
                }
            ]
        )

    provider = SkinportPriceProvider(
        SkinportProviderConfig(throttle_seconds=0.0, batch_size=100),
        cache_path=tmp_path / "skinport-cache.json",
        urlopen_func=fake_urlopen,
    )
    entries = provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"])
    assert len(entries) == 1
    assert entries[0].market_name == "AK-47 | Slate"
    assert entries[0].weapon_name == "AK-47"
    assert entries[0].skin_name == "Slate"
    assert entries[0].wear == Wear.FIELD_TESTED
    assert entries[0].price == 1.23
    assert entries[0].quantity == 11
    assert entries[0].currency == "EUR"
    assert "market_hash_name=AK-47%20%7C%20Slate%20%28Field-Tested%29" in calls[0]


def test_skinport_provider_uses_cache_for_same_batch(tmp_path: Path):
    call_count = {"value": 0}

    def fake_urlopen(request, timeout):
        call_count["value"] += 1
        return _FakeResponse(
            [
                {
                    "market_hash_name": "AK-47 | Slate (Field-Tested)",
                    "last_7_days": {"median": 1.23, "volume": 11},
                }
            ]
        )

    provider = SkinportPriceProvider(
        SkinportProviderConfig(throttle_seconds=0.0, cache_ttl_seconds=3600),
        cache_path=tmp_path / "skinport-cache.json",
        urlopen_func=fake_urlopen,
    )
    provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"])
    provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"])
    assert call_count["value"] == 1


def test_skinport_provider_preserves_souvenir_variant(tmp_path: Path):
    def fake_urlopen(request, timeout):
        return _FakeResponse(
            [
                {
                    "market_hash_name": "Souvenir MP9 | Storm (Battle-Scarred)",
                    "last_7_days": {"median": 1.23, "volume": 11},
                }
            ]
        )

    provider = SkinportPriceProvider(
        SkinportProviderConfig(throttle_seconds=0.0, batch_size=100),
        cache_path=tmp_path / "skinport-cache.json",
        urlopen_func=fake_urlopen,
    )

    entries = provider.fetch_prices_for_market_hash_names(["Souvenir MP9 | Storm (Battle-Scarred)"])

    assert len(entries) == 1
    assert entries[0].market_name == "Souvenir MP9 | Storm"
    assert entries[0].weapon_name == "MP9"
    assert entries[0].skin_name == "Storm"
    assert entries[0].souvenir is True
    assert entries[0].stattrak is False


def test_skinport_provider_uses_out_of_stock_fallback_for_missing_history_rows(tmp_path: Path):
    calls: list[str] = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        if "/sales/history" in request.full_url:
            return _FakeResponse([])
        return _FakeResponse(
            [
                {
                    "market_hash_name": "AK-47 | Slate (Field-Tested)",
                    "suggested_price": 1.41,
                    "avg_sale_price": 1.35,
                    "sales_last_90d": 27,
                }
            ]
        )

    provider = SkinportPriceProvider(
        SkinportProviderConfig(throttle_seconds=0.0, batch_size=100, use_out_of_stock_fallback=True),
        cache_path=tmp_path / "skinport-cache.json",
        urlopen_func=fake_urlopen,
    )
    entries = provider.fetch_prices_for_market_hash_names(["AK-47 | Slate (Field-Tested)"])

    assert len(entries) == 1
    assert entries[0].price == 1.35
    assert entries[0].quantity == 27
    assert entries[0].source == "skinport-out-of-stock"
    assert any("/sales/out-of-stock" in url for url in calls)


def test_skinport_provider_keeps_sales_history_results_if_out_of_stock_fallback_fails(tmp_path: Path):
    def fake_urlopen(request, timeout):
        if "/sales/history" in request.full_url:
            return _FakeResponse(
                [
                    {
                        "market_hash_name": "AK-47 | Slate (Field-Tested)",
                        "last_7_days": {"median": 1.23, "volume": 11},
                    }
                ]
            )
        raise RuntimeError("temporary fallback failure")

    provider = SkinportPriceProvider(
        SkinportProviderConfig(throttle_seconds=0.0, batch_size=100, use_out_of_stock_fallback=True),
        cache_path=tmp_path / "skinport-cache.json",
        urlopen_func=fake_urlopen,
    )

    entries = provider.fetch_prices_for_market_hash_names(
        ["AK-47 | Slate (Field-Tested)", "M4A1-S | Basilisk (Field-Tested)"]
    )

    assert len(entries) == 1
    assert entries[0].market_name == "AK-47 | Slate"


def test_app_refresh_skinport_prices_upserts_latest_value(tmp_path: Path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")

    responses = [
        [
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=1.25,
                timestamp=datetime(2026, 3, 28, 10, 0, tzinfo=timezone.utc),
                source="skinport",
                quantity=8,
                currency="EUR",
            )
        ],
        [
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=1.40,
                timestamp=datetime(2026, 3, 28, 11, 0, tzinfo=timezone.utc),
                source="skinport",
                quantity=10,
                currency="EUR",
            )
        ],
    ]

    class _FakeProvider:
        def __init__(self, *args, **kwargs):
            pass

        def fetch_prices_for_market_hash_names(self, market_hash_names):
            return responses.pop(0)

    monkeypatch.setattr("cs_tradeup.app.SkinportPriceProvider", _FakeProvider)

    app.refresh_skinport_prices(limit_market_hash_names=1)
    app.refresh_skinport_prices(limit_market_hash_names=1)
    stored = [
        entry
        for entry in app.store.load_prices()
        if entry.weapon_name == "AK-47" and entry.skin_name == "Foundation" and entry.source == "skinport"
    ]
    assert len(stored) == 1
    assert stored[0].price == 1.40
    assert stored[0].quantity == 10


def test_app_refresh_skinport_prices_can_replace_existing_source_rows(tmp_path: Path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")
    app.store.append_prices(
        [
            PriceEntry(
                market_name="AK-47 | Legacy Bad Row",
                weapon_name="AK-47",
                skin_name="Legacy Bad Row",
                wear=Wear.FIELD_TESTED,
                price=9.99,
                timestamp=datetime(2026, 3, 20, 10, 0, tzinfo=timezone.utc),
                source="manual",
                quantity=1,
                currency="EUR",
            )
        ]
    )

    class _FakeProvider:
        def __init__(self, *args, **kwargs):
            pass

        def fetch_prices_for_market_hash_names(self, market_hash_names):
            return [
                PriceEntry(
                    market_name="AK-47 | Foundation",
                    weapon_name="AK-47",
                    skin_name="Foundation",
                    wear=Wear.FIELD_TESTED,
                    price=1.40,
                    timestamp=datetime(2026, 3, 28, 11, 0, tzinfo=timezone.utc),
                    source="skinport",
                    quantity=10,
                    currency="EUR",
                )
            ]

    monkeypatch.setattr("cs_tradeup.app.SkinportPriceProvider", _FakeProvider)

    app.refresh_skinport_prices(limit_market_hash_names=1, replace_existing=True)
    stored = app.store.load_prices()
    assert len(stored) == 2
    assert any(entry.skin_name == "Foundation" and entry.source == "skinport" for entry in stored)
    assert any(entry.skin_name == "Legacy Bad Row" and entry.source == "manual" for entry in stored)


def test_app_refresh_skinport_prices_with_fallback_uses_subprocess(tmp_path: Path, monkeypatch):
    repo_root = Path(__file__).resolve().parents[1]
    app = TradeUpApp(tmp_path)
    app.load_metadata_file(repo_root / "sample_data" / "skins.csv")

    def fake_refresh(*args, **kwargs):
        raise RuntimeError(
            "Failed to fetch Skinport prices: Skinport requires Brotli-compressed responses. "
            "Install the updated project dependencies and restart the app with the repo venv Python."
        )

    expected = [
        PriceEntry(
            market_name="AK-47 | Foundation",
            weapon_name="AK-47",
            skin_name="Foundation",
            wear=Wear.FIELD_TESTED,
            price=1.40,
            timestamp=datetime(2026, 3, 28, 11, 0, tzinfo=timezone.utc),
            source="skinport",
            quantity=10,
            currency="EUR",
        )
    ]

    def fake_subprocess(*args, **kwargs):
        app.store.upsert_prices(expected)
        return expected

    monkeypatch.setattr(app, "refresh_skinport_prices", fake_refresh)
    monkeypatch.setattr(app, "_refresh_skinport_prices_subprocess", fake_subprocess)

    prices = app.refresh_skinport_prices_with_fallback(limit_market_hash_names=1)
    assert prices == expected
    stored = [
        entry
        for entry in app.store.load_prices()
        if entry.weapon_name == "AK-47" and entry.skin_name == "Foundation" and entry.source == "skinport"
    ]
    assert len(stored) == 1
    assert stored[0].price == 1.40
