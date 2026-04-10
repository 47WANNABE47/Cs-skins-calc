"""Skinport sales-history price ingestion provider."""

from __future__ import annotations

import json
import logging
import time
import gzip
from dataclasses import dataclass
from datetime import datetime, timezone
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

try:
    import brotli
except ImportError:  # pragma: no cover - exercised indirectly in runtime environments
    brotli = None


@dataclass(slots=True, frozen=True)
class SkinportProviderConfig:
    base_url: str = "https://api.skinport.com/v1"
    app_id: int = 730
    currency: str = "EUR"
    timeout: float = 30.0
    retry_count: int = 2
    cache_ttl_seconds: int = 300
    user_agent: str = "cs-tradeup-analyzer/0.1"
    throttle_seconds: float = 40.0
    source_name: str = "skinport"
    out_of_stock_source_name: str = "skinport-out-of-stock"
    batch_size: int = 100
    price_metric: str = "last_7_days.median"
    use_out_of_stock_fallback: bool = True


class SkinportPriceProvider(ExternalPriceProvider):
    def __init__(
        self,
        config: SkinportProviderConfig,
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

    def fetch_prices_for_market_hash_names(
        self,
        market_hash_names: list[str],
        *,
        progress_callback: PriceFetchProgressCallback | None = None,
    ) -> list[PriceEntry]:
        entries: list[PriceEntry] = []
        cache_hits = 0
        cache_misses = 0
        requests_made = 0
        completed = 0
        total = len(market_hash_names)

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
                    "errors": 0,
                    "fetched_rows": len(entries),
                    "message": message,
                    **extra,
                }
            )

        batches = _chunked(market_hash_names, self.config.batch_size)
        for batch_index, batch in enumerate(batches, start=1):
            batch_entries, cache_hit = self._fetch_batch(batch)
            entries.extend(batch_entries)
            completed += len(batch)
            if cache_hit:
                cache_hits += len(batch)
            else:
                cache_misses += len(batch)
                requests_made += 1
            emit(f"Skinport batch {batch_index}/{max(len(batches), 1)} completed.")
        if self.config.use_out_of_stock_fallback:
            present = {_entry_market_hash_name(entry) for entry in entries}
            missing = [name for name in market_hash_names if name not in present]
            if missing:
                try:
                    entries.extend(self._fetch_out_of_stock_fallback(missing))
                    requests_made += 1
                    emit(
                        "Skinport out-of-stock fallback filled missing rows.",
                        phase="fallback",
                        completed_market_hash_names=total,
                    )
                except Exception as exc:
                    LOGGER.warning(
                        "Skinport out-of-stock fallback failed for %s items: %s. Keeping sales-history results.",
                        len(missing),
                        exc,
                    )
        return entries

    def _fetch_batch(self, market_hash_names: list[str]) -> tuple[list[PriceEntry], bool]:
        cache_key = "|".join(sorted(market_hash_names))
        cached = self.cache.get(cache_key, ttl_seconds=self.config.cache_ttl_seconds)
        if cached is not None:
            LOGGER.info("Skinport cache hit for batch of %s items", len(market_hash_names))
            return [price_entry_from_cache(row) for row in cached], True

        payload = self._request_with_retry(market_hash_names)
        entries = _normalize_sales_history_payload(
            payload,
            source_name=self.config.source_name,
            currency=self.config.currency,
            fetched_at=datetime.now(timezone.utc),
            price_metric=self.config.price_metric,
        )
        self.cache.set(cache_key, [price_entry_to_cache(entry) for entry in entries])
        return entries, False

    def _fetch_out_of_stock_fallback(self, market_hash_names: list[str]) -> list[PriceEntry]:
        cache_key = f"out_of_stock::{self.config.currency}"
        cached = self.cache.get(cache_key, ttl_seconds=3600)
        if cached is None:
            payload = self._request_out_of_stock()
            entries = _normalize_out_of_stock_payload(
                payload,
                source_name=self.config.out_of_stock_source_name,
                currency=self.config.currency,
                fetched_at=datetime.now(timezone.utc),
            )
            self.cache.set(cache_key, [price_entry_to_cache(entry) for entry in entries])
        else:
            entries = [price_entry_from_cache(row) for row in cached]
        requested = set(market_hash_names)
        return [entry for entry in entries if _entry_market_hash_name(entry) in requested]

    def _request_with_retry(self, market_hash_names: list[str]) -> list[dict[str, object]]:
        last_error: Exception | None = None
        for attempt in range(self.config.retry_count + 1):
            try:
                self._throttle()
                joined_names = ",".join(market_hash_names)
                url = (
                    f"{self.config.base_url.rstrip('/')}/sales/history"
                    f"?app_id={self.config.app_id}"
                    f"&currency={quote(self.config.currency)}"
                    f"&market_hash_name={quote(joined_names)}"
                )
                LOGGER.info("Fetching Skinport sales history for %s market hash names", len(market_hash_names))
                headers = {
                    "User-Agent": self.config.user_agent,
                    "Accept-Encoding": "br",
                    "Accept": "application/json",
                }
                request = Request(url, headers=headers)
                with self._urlopen(request, timeout=self.config.timeout) as response:
                    body = response.read()
                    encoding = ""
                    if hasattr(response, "headers"):
                        encoding = str(response.headers.get("Content-Encoding", "")).lower()
                body = _decode_response_body(body, encoding)
                self._last_request_at = self._time()
                payload = json.loads(body.decode("utf-8"))
                if not isinstance(payload, list):
                    raise RuntimeError("Skinport sales history response must be a list.")
                return payload
            except HTTPError as exc:
                if exc.code == 406:
                    raise RuntimeError(
                        "Skinport returned HTTP 406 Not Acceptable. This endpoint requires the Accept-Encoding: br header "
                        "and a restarted app running with the updated venv dependencies."
                    ) from exc
                if exc.code == 429:
                    last_error = exc
                    if attempt >= self.config.retry_count:
                        break
                    backoff_seconds = _rate_limit_backoff_seconds(exc, attempt, throttle_seconds=self.config.throttle_seconds)
                    LOGGER.warning(
                        "Skinport rate limit hit on attempt %s/%s. Retrying in %.0fs.",
                        attempt + 1,
                        self.config.retry_count + 1,
                        backoff_seconds,
                    )
                    self._sleep(backoff_seconds)
                    continue
                last_error = exc
                if attempt >= self.config.retry_count:
                    break
                backoff_seconds = 2**attempt
                LOGGER.warning(
                    "Skinport fetch failed on attempt %s/%s: %s. Retrying in %ss.",
                    attempt + 1,
                    self.config.retry_count + 1,
                    exc,
                    backoff_seconds,
                )
                self._sleep(backoff_seconds)
            except (URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
                last_error = exc
                if attempt >= self.config.retry_count:
                    break
                backoff_seconds = 2**attempt
                LOGGER.warning(
                    "Skinport fetch failed on attempt %s/%s: %s. Retrying in %ss.",
                    attempt + 1,
                    self.config.retry_count + 1,
                    exc,
                    backoff_seconds,
                )
                self._sleep(backoff_seconds)
        if isinstance(last_error, HTTPError) and last_error.code == 429:
            raise RuntimeError(_rate_limit_error_message(last_error)) from last_error
        raise RuntimeError(f"Failed to fetch Skinport prices: {last_error}") from last_error

    def _throttle(self) -> None:
        elapsed = self._time() - self._last_request_at
        if elapsed < self.config.throttle_seconds:
            wait_seconds = self.config.throttle_seconds - elapsed
            LOGGER.info("Skinport throttling for %.2fs", wait_seconds)
            self._sleep(wait_seconds)

    def _request_out_of_stock(self) -> list[dict[str, object]]:
        url = (
            f"{self.config.base_url.rstrip('/')}/sales/out-of-stock"
            f"?app_id={self.config.app_id}"
            f"&currency={quote(self.config.currency)}"
        )
        headers = {
            "User-Agent": self.config.user_agent,
            "Accept-Encoding": "br",
            "Accept": "application/json",
        }
        request = Request(url, headers=headers)
        with self._urlopen(request, timeout=self.config.timeout) as response:
            body = response.read()
            encoding = ""
            if hasattr(response, "headers"):
                encoding = str(response.headers.get("Content-Encoding", "")).lower()
        body = _decode_response_body(body, encoding)
        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, list):
            raise RuntimeError("Skinport out-of-stock response must be a list.")
        return payload

def _normalize_sales_history_payload(
    payload: list[dict[str, object]],
    *,
    source_name: str,
    currency: str,
    fetched_at: datetime,
    price_metric: str,
) -> list[PriceEntry]:
    entries: list[PriceEntry] = []
    for row in payload:
        market_hash_name = str(row.get("market_hash_name") or "")
        parsed = parse_market_hash_name(market_hash_name)
        if parsed is None:
            LOGGER.warning("Skipping unparseable Skinport market hash name: %s", market_hash_name)
            continue
        price, quantity = _extract_price_and_volume(row, preferred_metric=price_metric)
        if price is None:
            LOGGER.info("Skipping %s because Skinport returned no usable price metric", market_hash_name)
            continue
        wear = parsed.wear
        if wear is None:
            LOGGER.warning("Skipping Skinport row without parsed wear: %s", market_hash_name)
            continue
        entries.append(
            PriceEntry(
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
                quantity=quantity,
                stattrak=parsed.stattrak,
                souvenir=parsed.souvenir,
                currency=currency,
                market_hash_name=market_hash_name_from_parts(
                    parsed.full_name,
                    wear,
                    stattrak=parsed.stattrak,
                    souvenir=parsed.souvenir,
                ),
                liquidity=quantity,
                source_metadata={"price_metric": price_metric, "raw": row},
            )
        )
    return entries


def _decode_response_body(body: bytes, encoding: str) -> bytes:
    if encoding == "br":
        if brotli is None:
            raise RuntimeError(
                "Skinport requires Brotli-compressed responses. Install the updated project dependencies "
                "and restart the app with the repo venv Python."
            )
        return brotli.decompress(body)
    if encoding == "gzip":
        return gzip.decompress(body)
    return body


def _retry_after_seconds(exc: HTTPError) -> float | None:
    headers = getattr(exc, "headers", None)
    if headers is None:
        return None
    retry_after = headers.get("Retry-After")
    if retry_after in (None, ""):
        return None
    try:
        return max(float(retry_after), 0.0)
    except (TypeError, ValueError):
        return None


def _rate_limit_backoff_seconds(exc: HTTPError, attempt: int, *, throttle_seconds: float) -> float:
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        return max(retry_after, throttle_seconds)
    return max(throttle_seconds, 15.0 * (attempt + 1))


def _rate_limit_error_message(exc: HTTPError) -> str:
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        seconds = int(retry_after) if retry_after.is_integer() else round(retry_after, 1)
        return f"Skinport rate limit reached (HTTP 429). Wait about {seconds} seconds, then try again."
    return "Skinport rate limit reached (HTTP 429). Wait a minute, then try again or refresh fewer items at once."


def _extract_price_and_volume(row: dict[str, object], *, preferred_metric: str) -> tuple[float | None, int | None]:
    metric_paths = [preferred_metric, "last_30_days.median", "last_90_days.median", "last_24_hours.median"]
    for path in metric_paths:
        bucket_name, value_name = path.split(".", 1)
        bucket = row.get(bucket_name)
        if not isinstance(bucket, dict):
            continue
        value = bucket.get(value_name)
        if value in (None, 0, "0", "0.0"):
            continue
        volume = bucket.get("volume")
        return float(value), int(volume) if volume not in (None, "") else None
    return None, None


def _normalize_out_of_stock_payload(
    payload: list[dict[str, object]],
    *,
    source_name: str,
    currency: str,
    fetched_at: datetime,
) -> list[PriceEntry]:
    entries: list[PriceEntry] = []
    for row in payload:
        market_hash_name = str(row.get("market_hash_name") or "")
        parsed = parse_market_hash_name(market_hash_name)
        if parsed is None:
            continue
        price = row.get("avg_sale_price") or row.get("suggested_price")
        if price in (None, 0, "0", "0.0"):
            continue
        quantity = row.get("sales_last_90d")
        wear = parsed.wear
        if wear is None:
            continue
        entries.append(
            PriceEntry(
                market_name=display_market_name_from_parts(
                    parsed.full_name,
                    stattrak=parsed.stattrak,
                    souvenir=parsed.souvenir,
                ),
                weapon_name=parsed.weapon_name,
                skin_name=parsed.skin_name,
                wear=wear,
                price=float(price),
                timestamp=fetched_at,
                source=source_name,
                quantity=int(quantity) if quantity not in (None, "") else None,
                stattrak=parsed.stattrak,
                souvenir=parsed.souvenir,
                currency=currency,
                market_hash_name=market_hash_name_from_parts(
                    parsed.full_name,
                    wear,
                    stattrak=parsed.stattrak,
                    souvenir=parsed.souvenir,
                ),
                liquidity=int(quantity) if quantity not in (None, "") else None,
                source_metadata={"raw": row},
            )
        )
    return entries


def _chunked(values: list[str], size: int) -> list[list[str]]:
    return [values[index : index + size] for index in range(0, len(values), size)]


def _entry_market_hash_name(entry: PriceEntry) -> str:
    return entry.market_hash_name or market_hash_name_from_parts(
        entry.full_name,
        entry.wear,
        stattrak=entry.stattrak,
        souvenir=entry.souvenir,
    )
