"""Steam Community Market price ingestion provider."""

from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.pricing.common import (
    JsonTTLCache,
    display_market_name_from_parts,
    market_hash_name_from_parts,
    parse_market_hash_name,
    price_entry_from_cache,
    price_entry_to_cache,
)
from cs_tradeup.pricing.ingestion import ExternalPriceProvider, PriceFetchProgressCallback

LOGGER = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class SteamProviderConfig:
    base_url: str = "https://steamcommunity.com/market"
    app_id: int = 730
    currency_code: int = 3
    currency: str = "EUR"
    country: str = "SE"
    timeout: float = 15.0
    retry_count: int = 2
    cache_ttl_seconds: int = 600
    user_agent: str = "cs-tradeup-analyzer/0.1"
    throttle_seconds: float = 1.5
    max_workers: int = 12
    source_name: str = "steam"


class SteamPriceProvider(ExternalPriceProvider):
    def __init__(
        self,
        config: SteamProviderConfig,
        *,
        cache_path: str,
        sleep_func: Callable[[float], None] = time.sleep,
        time_func: Callable[[], float] = time.time,
        urlopen_func: Callable[..., object] = urlopen,
    ):
        self.config = config
        self.cache = JsonTTLCache(cache_path)
        self._sleep = sleep_func
        self._time = time_func
        self._urlopen = urlopen_func
        self._request_lock = Lock()
        self._next_request_at = 0.0

    def fetch_prices_for_market_hash_names(
        self,
        market_hash_names: list[str],
        *,
        progress_callback: PriceFetchProgressCallback | None = None,
    ) -> list[PriceEntry]:
        unique_market_hash_names = list(dict.fromkeys(market_hash_names))
        if not unique_market_hash_names:
            return []
        results: dict[str, PriceEntry | None] = {}
        cache_hits = 0
        cache_misses = 0
        requests_made = 0
        errors = 0
        completed = 0
        total = len(unique_market_hash_names)
        entries: list[PriceEntry] = []
        pending_market_hash_names: list[str] = []

        def emit(message: str, **extra: object) -> None:
            if progress_callback is None:
                return
            progress_callback(
                {
                    "phase": "fetching",
                    "total_market_hash_names": total,
                    "completed_market_hash_names": completed,
                    "cache_hits": cache_hits,
                    "cache_misses": cache_misses,
                    "requests_made": requests_made,
                    "errors": errors,
                    "fetched_rows": len([entry for entry in results.values() if entry is not None]),
                    "message": message,
                    **extra,
                }
            )

        emit("Steam refresh queued.")
        for market_hash_name in unique_market_hash_names:
            cached = self.cache.get(market_hash_name, ttl_seconds=self.config.cache_ttl_seconds)
            if isinstance(cached, dict) and cached.get("missing") is True:
                results[market_hash_name] = None
                cache_hits += 1
                completed += 1
                emit(
                    f"Cached miss reused for {market_hash_name}.",
                    current_market_hash_name=market_hash_name,
                )
                continue
            if isinstance(cached, dict):
                results[market_hash_name] = price_entry_from_cache(cached)
                cache_hits += 1
                completed += 1
                emit(
                    f"Cached Steam price reused for {market_hash_name}.",
                    current_market_hash_name=market_hash_name,
                )
                continue
            pending_market_hash_names.append(market_hash_name)

        max_workers = max(1, min(self.config.max_workers, len(pending_market_hash_names) or 1))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(self._fetch_price_for_market_hash_name, market_hash_name): market_hash_name
                for market_hash_name in pending_market_hash_names
            }
            for future in as_completed(futures):
                market_hash_name = futures[future]
                try:
                    entry = future.result()
                except RuntimeError as exc:
                    LOGGER.warning(
                        "Skipping Steam price for %s after repeated fetch failures: %s",
                        market_hash_name,
                        exc,
                    )
                    errors += 1
                    cache_misses += 1
                    requests_made += 1
                    completed += 1
                    emit(
                        f"Steam price failed for {market_hash_name}.",
                        current_market_hash_name=market_hash_name,
                    )
                    continue
                results[market_hash_name] = entry
                cache_misses += 1
                requests_made += 1
                completed += 1
                emit(
                    f"Steam refreshed {market_hash_name}.",
                    current_market_hash_name=market_hash_name,
                )

        for market_hash_name in unique_market_hash_names:
            entry = results.get(market_hash_name)
            if entry is not None:
                entries.append(entry)
        return entries

    def _fetch_price_for_market_hash_name(self, market_hash_name: str) -> PriceEntry | None:
        payload = self._request_with_retry(market_hash_name)
        entry = _normalize_payload(
            payload,
            market_hash_name=market_hash_name,
            source_name=self.config.source_name,
            currency=self.config.currency,
            fetched_at=datetime.now(timezone.utc),
        )
        if entry is None:
            LOGGER.info("Skipping Steam price for %s because no usable price was returned.", market_hash_name)
            self.cache.set(market_hash_name, {"missing": True})
            return None
        self.cache.set(market_hash_name, price_entry_to_cache(entry))
        return entry

    def _request_with_retry(self, market_hash_name: str) -> dict[str, object]:
        last_error: Exception | None = None
        for attempt in range(self.config.retry_count + 1):
            try:
                self._throttle()
                url = (
                    f"{self.config.base_url.rstrip('/')}/priceoverview/"
                    f"?appid={self.config.app_id}"
                    f"&country={quote(self.config.country)}"
                    f"&currency={self.config.currency_code}"
                    f"&market_hash_name={quote(market_hash_name)}"
                    "&format=json"
                )
                request = Request(url, headers={"User-Agent": self.config.user_agent})
                with self._urlopen(request, timeout=self.config.timeout) as response:
                    body = response.read().decode("utf-8")
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise RuntimeError("Steam price response must be an object.")
                return payload
            except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
                last_error = exc
                if attempt >= self.config.retry_count:
                    break
                backoff_seconds = _retry_backoff_seconds(exc, attempt, self.config.throttle_seconds)
                LOGGER.warning(
                    "Steam fetch failed for %s on attempt %s/%s: %s. Retrying in %.1fs.",
                    market_hash_name,
                    attempt + 1,
                    self.config.retry_count + 1,
                    exc,
                    backoff_seconds,
                )
                self._sleep(backoff_seconds)
        raise RuntimeError(f"Failed to fetch Steam price for {market_hash_name}: {last_error}") from last_error

    def _throttle(self) -> None:
        throttle_seconds = max(self.config.throttle_seconds, 0.0)
        if throttle_seconds <= 0:
            return
        with self._request_lock:
            now = self._time()
            scheduled_at = max(now, self._next_request_at)
            self._next_request_at = scheduled_at + throttle_seconds
        wait_seconds = scheduled_at - now
        if wait_seconds > 0:
            LOGGER.info("Steam throttling for %.2fs", wait_seconds)
            self._sleep(wait_seconds)


def _normalize_payload(
    payload: dict[str, object],
    *,
    market_hash_name: str,
    source_name: str,
    currency: str,
    fetched_at: datetime,
) -> PriceEntry | None:
    parsed = parse_market_hash_name(market_hash_name)
    if parsed is None:
        LOGGER.warning("Skipping unparseable Steam market hash name: %s", market_hash_name)
        return None
    success = payload.get("success")
    if success in (False, "false", 0, "0"):
        return None
    price = _parse_price_value(payload.get("lowest_price")) or _parse_price_value(payload.get("median_price"))
    if price is None:
        return None
    volume = _parse_volume(payload.get("volume"))
    wear = parsed.wear
    if wear is None:
        return None
    return PriceEntry(
        market_name=display_market_name_from_parts(
            parsed.full_name,
            stattrak=parsed.stattrak,
            souvenir=parsed.souvenir,
        ),
        weapon_name=parsed.weapon_name,
        skin_name=parsed.skin_name,
        wear=wear,
        price=price,
        timestamp=fetched_at,
        source=source_name,
        quantity=volume,
        stattrak=parsed.stattrak,
        souvenir=parsed.souvenir,
        currency=currency,
        market_hash_name=market_hash_name_from_parts(
            parsed.full_name,
            wear,
            stattrak=parsed.stattrak,
            souvenir=parsed.souvenir,
        ),
        liquidity=volume,
        source_metadata={"raw": payload},
    )


def _parse_price_value(value: object) -> float | None:
    if value in (None, "", "0", "0.0"):
        return None
    text = str(value)
    stripped = re.sub(r"[^\d,.\-]", "", text)
    if not stripped:
        return None
    if "," in stripped and "." in stripped:
        if stripped.rfind(",") > stripped.rfind("."):
            normalized = stripped.replace(".", "").replace(",", ".")
        else:
            normalized = stripped.replace(",", "")
    elif "," in stripped:
        if stripped.count(",") > 1 or len(stripped.rsplit(",", 1)[1]) == 3:
            normalized = stripped.replace(",", "")
        else:
            normalized = stripped.replace(",", ".")
    elif "." in stripped and len(stripped.rsplit(".", 1)[1]) == 3:
        normalized = stripped.replace(".", "")
    else:
        normalized = stripped
    try:
        return float(normalized)
    except ValueError:
        return None


def _parse_volume(value: object) -> int | None:
    if value in (None, ""):
        return None
    digits = re.sub(r"[^\d]", "", str(value))
    if not digits:
        return None
    return int(digits)


def _retry_backoff_seconds(exc: Exception, attempt: int, throttle_seconds: float) -> float:
    if isinstance(exc, HTTPError) and exc.code == 429:
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        if retry_after:
            try:
                return max(float(retry_after), throttle_seconds)
            except ValueError:
                pass
        return max(throttle_seconds * (2 ** (attempt + 1)), 5.0 * (attempt + 1))
    return max(throttle_seconds, 2**attempt)
