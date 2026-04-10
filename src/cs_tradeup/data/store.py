"""Simple JSON-backed local data store."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from cs_tradeup.models.catalog import PriceEntry, Skin
from cs_tradeup.models.enums import Rarity, Wear


class DataStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.skins_path = self.root / "skins.json"
        self.prices_path = self.root / "prices.json"
        self.refresh_stats_path = self.root / "refresh_stats.json"
        self.refresh_jobs_root = self.root / "refresh_jobs"
        self.refresh_jobs_root.mkdir(parents=True, exist_ok=True)
        self.latest_refresh_job_path = self.root / "latest_refresh_job.json"
        self.recent_scan_targets_path = self.root / "recent_scan_targets.json"
        self.auto_refresh_status_path = self.root / "auto_refresh_status.json"
        self.auto_refresh_preferences_path = self.root / "auto_refresh_preferences.json"
        self.refresh_coverage_state_path = self.root / "refresh_coverage_state.json"

    def save_skins(self, skins: list[Skin]) -> None:
        payload = [
            {
                **asdict(skin),
                "rarity": skin.rarity.value,
                "next_rarity": skin.next_rarity.value if skin.next_rarity else None,
            }
            for skin in skins
        ]
        self.skins_path.write_text(_json_dumps_compact(payload), encoding="utf-8")

    def load_skins(self) -> list[Skin]:
        if not self.skins_path.exists():
            return []
        rows = _load_json_rows(self.skins_path, self.skins_path.stat().st_mtime_ns)
        return [
            Skin(
                weapon_name=row["weapon_name"],
                skin_name=row["skin_name"],
                rarity=Rarity(row["rarity"]),
                collection=row["collection"],
                float_min=row["float_min"],
                float_max=row["float_max"],
                stattrak_compatible=row["stattrak_compatible"],
                souvenir_compatible=row["souvenir_compatible"],
                tradeup_eligible=row["tradeup_eligible"],
                market_name=row.get("market_name"),
                collection_type=row.get("collection_type", "other"),
                next_rarity=Rarity(row["next_rarity"]) if row.get("next_rarity") else None,
                normal_compatible=row.get("normal_compatible", True),
                output_group_key=row.get("output_group_key"),
            )
            for row in rows
        ]

    def save_prices(self, prices: list[PriceEntry]) -> None:
        payload = [
            {
                **asdict(price),
                "wear": price.wear.value,
                "timestamp": price.timestamp.isoformat(),
            }
            for price in prices
        ]
        self.prices_path.write_text(_json_dumps_compact(payload), encoding="utf-8")

    def append_prices(self, prices: list[PriceEntry]) -> None:
        existing = self.load_prices()
        by_key: dict[tuple[str, str, str, str, bool, bool], PriceEntry] = {}
        for price in existing + prices:
            key = (
                price.market_name,
                price.wear.value,
                price.timestamp.isoformat(),
                price.source,
                price.stattrak,
                price.souvenir,
            )
            by_key[key] = price
        self.save_prices(list(by_key.values()))

    def upsert_prices(self, prices: list[PriceEntry]) -> None:
        existing = self.load_prices()
        by_key: dict[tuple[str, str, str, bool, bool, str, str], PriceEntry] = {}
        for price in existing:
            key = (
                price.weapon_name,
                price.skin_name,
                price.wear.value,
                price.stattrak,
                price.souvenir,
                price.source,
                price.currency,
            )
            by_key[key] = price
        for price in prices:
            key = (
                price.weapon_name,
                price.skin_name,
                price.wear.value,
                price.stattrak,
                price.souvenir,
                price.source,
                price.currency,
            )
            current = by_key.get(key)
            if current is None or price.timestamp >= current.timestamp:
                by_key[key] = price
        updated_prices = list(by_key.values())
        if len(updated_prices) == len(existing) and _price_identity_snapshot(updated_prices) == _price_identity_snapshot(existing):
            return
        self.save_prices(updated_prices)

    def clear_prices(self) -> None:
        self.save_prices([])

    def load_prices(self) -> list[PriceEntry]:
        if not self.prices_path.exists():
            return []
        rows = _load_json_rows(self.prices_path, self.prices_path.stat().st_mtime_ns)
        return [
            PriceEntry(
                market_name=row["market_name"],
                weapon_name=row["weapon_name"],
                skin_name=row["skin_name"],
                wear=Wear(row["wear"]),
                price=row["price"],
                timestamp=datetime.fromisoformat(row["timestamp"]),
                source=row["source"],
                quantity=row["quantity"],
                stattrak=row["stattrak"],
                souvenir=row["souvenir"],
                currency=row.get("currency", "USD"),
                market_hash_name=row.get("market_hash_name"),
                liquidity=row.get("liquidity"),
                source_metadata=row.get("source_metadata"),
            )
            for row in rows
        ]

    def save_refresh_stats(self, stats: dict[str, object]) -> None:
        self.refresh_stats_path.write_text(_json_dumps_compact(stats), encoding="utf-8")

    def load_refresh_stats(self) -> dict[str, object]:
        if not self.refresh_stats_path.exists():
            return {}
        payload = _load_json_rows(self.refresh_stats_path, self.refresh_stats_path.stat().st_mtime_ns)
        return payload if isinstance(payload, dict) else {}

    def save_refresh_job_status(self, job_id: str, status: dict[str, object]) -> None:
        path = self.refresh_jobs_root / f"{job_id}.json"
        path.write_text(_json_dumps_compact(status), encoding="utf-8")
        self.latest_refresh_job_path.write_text(_json_dumps_compact({"job_id": job_id}), encoding="utf-8")

    def load_refresh_job_status(self, job_id: str) -> dict[str, object] | None:
        path = self.refresh_jobs_root / f"{job_id}.json"
        if not path.exists():
            return None
        payload = _load_json_rows(path, path.stat().st_mtime_ns)
        return payload if isinstance(payload, dict) else None

    def load_latest_refresh_job_status(self) -> dict[str, object] | None:
        if not self.latest_refresh_job_path.exists():
            return None
        payload = _load_json_rows(self.latest_refresh_job_path, self.latest_refresh_job_path.stat().st_mtime_ns)
        if not isinstance(payload, dict):
            return None
        job_id = payload.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            return None
        return self.load_refresh_job_status(job_id)

    def save_recent_scan_targets(self, market_hash_names: list[str]) -> None:
        payload = {
            "updated_at": datetime.now().isoformat(),
            "market_hash_names": list(dict.fromkeys(market_hash_names)),
        }
        self.recent_scan_targets_path.write_text(_json_dumps_compact(payload), encoding="utf-8")

    def load_recent_scan_targets(self) -> list[str]:
        if not self.recent_scan_targets_path.exists():
            return []
        payload = _load_json_rows(self.recent_scan_targets_path, self.recent_scan_targets_path.stat().st_mtime_ns)
        if not isinstance(payload, dict):
            return []
        market_hash_names = payload.get("market_hash_names")
        if not isinstance(market_hash_names, list):
            return []
        return [str(name) for name in market_hash_names if str(name).strip()]

    def save_auto_refresh_status(self, status: dict[str, object]) -> None:
        self.auto_refresh_status_path.write_text(_json_dumps_compact(status), encoding="utf-8")

    def load_auto_refresh_status(self) -> dict[str, object] | None:
        if not self.auto_refresh_status_path.exists():
            return None
        payload = _load_json_rows(self.auto_refresh_status_path, self.auto_refresh_status_path.stat().st_mtime_ns)
        return payload if isinstance(payload, dict) else None

    def save_auto_refresh_preferences(self, preferences: dict[str, object]) -> None:
        self.auto_refresh_preferences_path.write_text(_json_dumps_compact(preferences), encoding="utf-8")

    def load_auto_refresh_preferences(self) -> dict[str, object] | None:
        if not self.auto_refresh_preferences_path.exists():
            return None
        payload = _load_json_rows(
            self.auto_refresh_preferences_path,
            self.auto_refresh_preferences_path.stat().st_mtime_ns,
        )
        return payload if isinstance(payload, dict) else None

    def save_refresh_coverage_state(self, state: dict[str, object]) -> None:
        self.refresh_coverage_state_path.write_text(_json_dumps_compact(state), encoding="utf-8")

    def load_refresh_coverage_state(self) -> dict[str, object] | None:
        if not self.refresh_coverage_state_path.exists():
            return None
        payload = _load_json_rows(self.refresh_coverage_state_path, self.refresh_coverage_state_path.stat().st_mtime_ns)
        return payload if isinstance(payload, dict) else None

    def compact_files(self) -> dict[str, dict[str, int]]:
        report: dict[str, dict[str, int]] = {}
        compact_targets = [
            self.skins_path,
            self.prices_path,
            self.refresh_stats_path,
            self.latest_refresh_job_path,
            self.recent_scan_targets_path,
            self.auto_refresh_status_path,
            self.auto_refresh_preferences_path,
            self.refresh_coverage_state_path,
        ]
        compact_targets.extend(sorted(self.refresh_jobs_root.glob("*.json")))
        for path in compact_targets:
            if not path.exists():
                continue
            before_bytes = path.stat().st_size
            payload = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(_json_dumps_compact(payload), encoding="utf-8")
            after_bytes = path.stat().st_size
            report[path.name] = {
                "before_bytes": before_bytes,
                "after_bytes": after_bytes,
                "saved_bytes": max(before_bytes - after_bytes, 0),
            }
        return report


@lru_cache(maxsize=16)
def _load_json_rows(path: Path, _mtime_ns: int) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _json_dumps_compact(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _price_identity_snapshot(prices: list[PriceEntry]) -> tuple[tuple[object, ...], ...]:
    return tuple(
        sorted(
            (
                price.weapon_name,
                price.skin_name,
                price.wear.value,
                price.stattrak,
                price.souvenir,
                price.source,
                price.currency,
                round(float(price.price), 8),
                price.timestamp.isoformat(),
                price.quantity,
                price.market_hash_name,
            )
            for price in prices
        )
    )
