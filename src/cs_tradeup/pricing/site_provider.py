"""Single-site narrow price provider with throttling, caching, and retries."""

from __future__ import annotations

import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.enums import Wear
from cs_tradeup.pricing.common import JsonTTLCache, price_entry_from_cache, price_entry_to_cache

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class SiteProviderConfig:
    base_url: str
    timeout: float = 10.0
    retry_count: int = 2
    cache_ttl_seconds: int = 3600
    user_agent: str = "cs-tradeup-analyzer/0.1"
    throttle_seconds: float = 1.0
    source_name: str = "site-provider"


class SitePriceProvider(ABC):
    @abstractmethod
    def fetch_price_for_item(self, market_name: str, wear: Wear) -> PriceEntry | None:
        raise NotImplementedError

    @abstractmethod
    def fetch_prices_for_items(self, market_names: list[str]) -> list[PriceEntry]:
        raise NotImplementedError


class HttpSitePriceProvider(SitePriceProvider):
    def __init__(
        self,
        config: SiteProviderConfig,
        *,
        cache_path: str | Path,
        sleep_func: Callable[[float], None] = time.sleep,
        time_func: Callable[[], float] = time.time,
        urlopen_func: Callable[..., object] = urlopen,
    ):
        self.config = config
        self.cache = JsonTTLCache(cache_path)
        self._sleep = sleep_func
        self._time = time_func
        self._urlopen = urlopen_func
        self._last_request_at = 0.0

    def fetch_price_for_item(self, market_name: str, wear: Wear) -> PriceEntry | None:
        entries = self._fetch_entries_for_market_name(market_name)
        for entry in entries:
            if entry.wear == wear:
                return entry
        LOGGER.info("No wear-specific price found for %s [%s]", market_name, wear.value)
        return None

    def fetch_prices_for_items(self, market_names: list[str]) -> list[PriceEntry]:
        normalized: list[PriceEntry] = []
        for market_name in market_names:
            normalized.extend(self._fetch_entries_for_market_name(market_name))
        return normalized

    def _fetch_entries_for_market_name(self, market_name: str) -> list[PriceEntry]:
        cached = self.cache.get(market_name, ttl_seconds=self.config.cache_ttl_seconds)
        if cached is not None:
            LOGGER.info("Cache hit for %s", market_name)
            return [price_entry_from_cache(row) for row in cached]

        payload = self._request_with_retry(market_name)
        entries = _normalize_payload(payload, source_name=self.config.source_name)
        self.cache.set(market_name, [price_entry_to_cache(entry) for entry in entries])
        return entries

    def _request_with_retry(self, market_name: str) -> dict[str, object]:
        last_error: Exception | None = None
        for attempt in range(self.config.retry_count + 1):
            try:
                self._throttle()
                url = f"{self.config.base_url.rstrip('/')}/items/{quote(market_name)}"
                LOGGER.info("Fetching %s", url)
                request = Request(url, headers={"User-Agent": self.config.user_agent})
                with self._urlopen(request, timeout=self.config.timeout) as response:
                    body = response.read().decode("utf-8")
                self._last_request_at = self._time()
                return json.loads(body)
            except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt >= self.config.retry_count:
                    break
                backoff_seconds = 2**attempt
                LOGGER.warning(
                    "Fetch failed for %s on attempt %s/%s: %s. Retrying in %ss.",
                    market_name,
                    attempt + 1,
                    self.config.retry_count + 1,
                    exc,
                    backoff_seconds,
                )
                self._sleep(backoff_seconds)
        raise RuntimeError(f"Failed to fetch {market_name}: {last_error}") from last_error

    def _throttle(self) -> None:
        elapsed = self._time() - self._last_request_at
        if elapsed < self.config.throttle_seconds:
            sleep_seconds = self.config.throttle_seconds - elapsed
            LOGGER.info("Throttling for %.2fs", sleep_seconds)
            self._sleep(sleep_seconds)

def _normalize_payload(payload: dict[str, object], *, source_name: str) -> list[PriceEntry]:
    market_name = str(payload["market_name"])
    weapon_name, skin_name = market_name.split(" | ", 1)
    rows = payload.get("prices", [])
    if not isinstance(rows, list):
        raise RuntimeError("Site response must contain a 'prices' array.")
    normalized: list[PriceEntry] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        wear = Wear(str(row["wear"]))
        normalized.append(
            PriceEntry(
                market_name=f"{market_name} ({wear.value})",
                weapon_name=weapon_name,
                skin_name=skin_name,
                wear=wear,
                price=float(row["price"]),
                timestamp=datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00")),
                source=str(row.get("source") or source_name),
                quantity=int(row["quantity"]) if row.get("quantity") not in (None, "") else None,
                stattrak=bool(row.get("stattrak", False)),
                souvenir=bool(row.get("souvenir", False)),
                currency=str(row.get("currency") or "USD"),
                market_hash_name=f"{market_name} ({wear.value})",
                liquidity=int(row["quantity"]) if row.get("quantity") not in (None, "") else None,
                source_metadata={"raw": row},
            )
        )
    return normalized
