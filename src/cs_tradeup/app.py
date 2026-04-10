"""Application-level orchestration."""

from __future__ import annotations

import logging
import os
import json
import shutil
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
import csv
from threading import Lock
from time import perf_counter
from uuid import uuid4

from cs_tradeup.cli.formatting import export_results
from cs_tradeup.data.store import DataStore
from cs_tradeup.diagnostics import ScanDiagnostics, build_scan_diagnostics
from cs_tradeup.ev.ranking import rank_tradeups
from cs_tradeup.metadata import (
    MetadataValidationReport,
    install_metadata,
    load_metadata,
    summarize_metadata,
    validate_metadata as validate_metadata_file,
)
from cs_tradeup.models.enums import PriceAggregation, Rarity, Wear
from cs_tradeup.models.tradeup import FeeConfig, PriceSelectionStrategy, TradeUpResult
from cs_tradeup.parsers.price_parser import PriceImportResult, load_prices, reprocess_price_entries
from cs_tradeup.parsers.skin_parser import load_skins
from cs_tradeup.pricing.enrichment import (
    PriceCleaningConfig,
    ValidatedPriceDataset,
    effective_max_price_age_hours_for_source,
    is_price_entry_stale,
    validate_and_clean_prices,
)
from cs_tradeup.pricing.ingestion import market_hash_names_for_skins, valid_wears_for_skin
from cs_tradeup.pricing.common import display_market_name_from_parts, market_hash_name_from_parts
from cs_tradeup.pricing.provider import InMemoryPriceProvider
from cs_tradeup.pricing.skinport_provider import SkinportPriceProvider, SkinportProviderConfig
from cs_tradeup.pricing.steam_provider import SteamPriceProvider, SteamProviderConfig
from cs_tradeup.pricing.site_provider import HttpSitePriceProvider, SiteProviderConfig
from cs_tradeup.reporting import ScanReport, build_scan_report, export_scan_report
from cs_tradeup.runtime import (
    ensure_metadata_seeded,
    resolve_cache_root,
    resolve_data_root,
    resolve_metadata_paths,
    resolve_workspace_root,
)
from cs_tradeup.time_utils import ensure_utc
from cs_tradeup.tradeups.engine import OpportunityScanner, ScannerFilters, TradeUpEngine
from cs_tradeup.validation import (
    PriceDataValidationReport,
    ScanQualitySummary,
    ScanValidationReport,
    assess_tradeup_quality_batch,
    validate_price_data,
    validate_scan_results,
)


@dataclass(slots=True)
class ScanOptions:
    aggregation: PriceAggregation = PriceAggregation.SOURCE_PRIORITY
    fee_rate: float = 0.0
    steam_fee: bool = False
    budget_cap: float | None = None
    rarity: Rarity | None = None
    target_rarity: Rarity | None = None
    collection: str | None = None
    wear_targets: tuple[Wear, ...] = ()
    min_chance_to_profit: float | None = None
    min_ev: float | None = None
    min_roi_percent: float | None = None
    max_worst_case_loss: float | None = None
    rank_by: str = "ev"
    mode: str | None = None
    max_combinations_per_rarity: int = 250
    stale_after_hours: int = 24
    max_price_age_hours: int | None = 24
    thin_quantity_threshold: int = 2
    require_full_wear: bool = False
    outlier_threshold: float = 0.4
    source_weights: dict[str, float] | None = None
    source_max_price_age_hours: dict[str, int | None] | None = None
    strict_global_age: bool = False
    only_high_confidence: bool = False
    min_confidence_score: int | None = None
    relaxed_quality_filters: bool = False


@dataclass(slots=True)
class ScanRun:
    results: list[TradeUpResult]
    price_validation: PriceDataValidationReport
    scan_validation: ScanValidationReport
    quality_summary: ScanQualitySummary
    report: ScanReport
    diagnostics: ScanDiagnostics
    performance: dict[str, object]


@dataclass(slots=True, frozen=True)
class ScanSelectionSummary:
    raw_candidate_contracts: int
    pre_display_candidates: int
    exact_duplicates_removed: int
    near_duplicates_removed: int
    most_repeated_input_skins: tuple[tuple[str, int], ...] = ()
    most_repeated_collections: tuple[tuple[str, int], ...] = ()
    kept_reasons: tuple[str, ...] = ()


@dataclass(slots=True)
class SourceRefreshSummary:
    source: str
    duration_seconds: float
    requested_market_hash_names: int
    pending_market_hash_names: int
    completed_market_hash_names: int
    skipped_recent_market_hash_names: int
    fetched_rows: int
    matched_rows: int
    unmatched_rows: int
    cache_hits: int = 0
    cache_misses: int = 0
    requests_made: int = 0
    unavailable_market_hash_names: int = 0
    latest_timestamp: str | None = None
    error: str | None = None


@dataclass(slots=True)
class PriceRefreshReport:
    entries: list
    summaries: list[SourceRefreshSummary]
    duration_seconds: float


class RefreshCancelledError(RuntimeError):
    """Raised when a background refresh is canceled by the user."""


@dataclass(slots=True, frozen=True)
class AutoRefreshConfig:
    enabled: bool = True
    sources: tuple[str, ...] = ("steam", "skinport")
    currency: str = "EUR"
    steam_currency_code: int = 3
    steam_country: str = "SE"
    fast_interval_minutes: int = 3
    full_interval_minutes: int = 45
    fast_stale_minutes: int = 10
    fast_limit_market_hash_names: int = 120
    full_limit_market_hash_names: int | None = None
    target_usable_coverage_percent: float = 50.0
    expansion_enabled: bool = True
    maintenance_enabled: bool = True
    require_full_sweep_before_maintenance: bool = False
    poll_seconds: int = 30
    timeout: float = 30.0
    retry_count: int = 2
    cache_ttl_seconds: int = 300
    user_agent: str = "cs-tradeup-analyzer/0.1"
    skinport_throttle_seconds: float = 40.0
    steam_throttle_seconds: float = 1.5
    steam_max_workers: int = 12
    batch_size: int = 100
    price_metric: str = "last_7_days.median"


class TradeUpApp:
    def __init__(self, workspace_root: str | Path):
        self.workspace_root = resolve_workspace_root(workspace_root)
        self.data_root = resolve_data_root(self.workspace_root)
        self.cache_root = resolve_cache_root(self.workspace_root)
        bundled_metadata_path, metadata_path = resolve_metadata_paths(self.workspace_root, self.data_root)
        self.bundled_metadata_path = bundled_metadata_path
        self.metadata_path = ensure_metadata_seeded(
            bundled_path=self.bundled_metadata_path,
            active_path=metadata_path,
        )
        self.store = DataStore(self.data_root)

    def auto_refresh_config(self) -> AutoRefreshConfig:
        config = _auto_refresh_config_from_env()
        preferences = self.store.load_auto_refresh_preferences() or {}
        preferred_sources = preferences.get("sources")
        if isinstance(preferred_sources, list):
            normalized_sources = tuple(
                dict.fromkeys(
                    source.lower().strip()
                    for source in preferred_sources
                    if isinstance(source, str) and source.strip()
                )
            )
            if normalized_sources:
                config = replace(config, sources=normalized_sources)
        preferred_currency = preferences.get("currency")
        if isinstance(preferred_currency, str) and preferred_currency.strip():
            config = replace(config, currency=preferred_currency.strip().upper())
        target_coverage = preferences.get("target_usable_coverage_percent")
        if isinstance(target_coverage, (int, float)):
            config = replace(
                config,
                target_usable_coverage_percent=max(0.0, min(float(target_coverage), 100.0)),
            )
        full_limit = preferences.get("full_limit_market_hash_names")
        if isinstance(full_limit, int) or full_limit is None:
            config = replace(config, full_limit_market_hash_names=full_limit)
        skinport_throttle = preferences.get("skinport_throttle_seconds")
        if isinstance(skinport_throttle, (int, float)):
            config = replace(config, skinport_throttle_seconds=max(float(skinport_throttle), 0.0))
        steam_throttle = preferences.get("steam_throttle_seconds")
        if isinstance(steam_throttle, (int, float)):
            config = replace(config, steam_throttle_seconds=max(float(steam_throttle), 0.0))
        steam_workers = preferences.get("steam_max_workers")
        if isinstance(steam_workers, int):
            config = replace(config, steam_max_workers=max(steam_workers, 1))
        batch_size = preferences.get("batch_size")
        if isinstance(batch_size, int):
            config = replace(config, batch_size=max(batch_size, 1))
        price_metric = preferences.get("price_metric")
        if isinstance(price_metric, str) and price_metric.strip():
            config = replace(config, price_metric=price_metric.strip())
        expansion_enabled = preferences.get("expansion_enabled")
        if isinstance(expansion_enabled, bool):
            config = replace(config, expansion_enabled=expansion_enabled)
        maintenance_enabled = preferences.get("maintenance_enabled")
        if isinstance(maintenance_enabled, bool):
            config = replace(config, maintenance_enabled=maintenance_enabled)
        require_full_sweep = preferences.get("require_full_sweep_before_maintenance")
        if isinstance(require_full_sweep, bool):
            config = replace(config, require_full_sweep_before_maintenance=require_full_sweep)
        return config

    def auto_refresh_preferences(self) -> dict[str, object]:
        config = self.auto_refresh_config()
        return {
            "sources": list(config.sources),
            "currency": config.currency,
            "target_usable_coverage_percent": float(config.target_usable_coverage_percent),
            "full_limit_market_hash_names": config.full_limit_market_hash_names,
            "skinport_throttle_seconds": float(config.skinport_throttle_seconds),
            "steam_throttle_seconds": float(config.steam_throttle_seconds),
            "steam_max_workers": int(config.steam_max_workers),
            "batch_size": int(config.batch_size),
            "price_metric": config.price_metric,
            "expansion_enabled": bool(config.expansion_enabled),
            "maintenance_enabled": bool(config.maintenance_enabled),
            "require_full_sweep_before_maintenance": bool(config.require_full_sweep_before_maintenance),
        }

    def save_auto_refresh_preferences(
        self,
        *,
        sources: tuple[str, ...] | None = None,
        currency: str | None = None,
        target_usable_coverage_percent: float | None = None,
        full_limit_market_hash_names: int | None | object = ...,
        skinport_throttle_seconds: float | None = None,
        steam_throttle_seconds: float | None = None,
        steam_max_workers: int | None = None,
        batch_size: int | None = None,
        price_metric: str | None = None,
        expansion_enabled: bool | None = None,
        maintenance_enabled: bool | None = None,
        require_full_sweep_before_maintenance: bool | None = None,
    ) -> dict[str, object]:
        current = self.auto_refresh_preferences()
        if sources is not None:
            current["sources"] = list(
                dict.fromkeys(
                    source.lower().strip()
                    for source in sources
                    if isinstance(source, str) and source.strip()
                )
            )
        if currency is not None and str(currency).strip():
            current["currency"] = str(currency).strip().upper()
        if target_usable_coverage_percent is not None:
            current["target_usable_coverage_percent"] = max(0.0, min(float(target_usable_coverage_percent), 100.0))
        if full_limit_market_hash_names is not ...:
            current["full_limit_market_hash_names"] = (
                None if full_limit_market_hash_names is None else max(int(full_limit_market_hash_names), 1)
            )
        if skinport_throttle_seconds is not None:
            current["skinport_throttle_seconds"] = max(float(skinport_throttle_seconds), 0.0)
        if steam_throttle_seconds is not None:
            current["steam_throttle_seconds"] = max(float(steam_throttle_seconds), 0.0)
        if steam_max_workers is not None:
            current["steam_max_workers"] = max(int(steam_max_workers), 1)
        if batch_size is not None:
            current["batch_size"] = max(int(batch_size), 1)
        if price_metric is not None and str(price_metric).strip():
            current["price_metric"] = str(price_metric).strip()
        if expansion_enabled is not None:
            current["expansion_enabled"] = bool(expansion_enabled)
        if maintenance_enabled is not None:
            current["maintenance_enabled"] = bool(maintenance_enabled)
        if require_full_sweep_before_maintenance is not None:
            current["require_full_sweep_before_maintenance"] = bool(require_full_sweep_before_maintenance)
        self.store.save_auto_refresh_preferences(current)
        status = self.store.load_auto_refresh_status() or {}
        if status:
            config = self.auto_refresh_config()
            status["config"] = asdict(config)
            status["target_usable_coverage_percent"] = float(config.target_usable_coverage_percent)
            self.store.save_auto_refresh_status(status)
        return current

    def auto_refresh_status(self) -> dict[str, object] | None:
        status = self.store.load_auto_refresh_status()
        if status is None:
            return None
        config = self.auto_refresh_config()
        if status.get("state") in {"running", "starting"} and _auto_refresh_status_is_stale(
            status,
            poll_seconds=config.poll_seconds,
        ):
            stale_status = dict(status)
            stale_status["state"] = "stalled"
            stale_status["updated_at"] = datetime.now().isoformat()
            stale_status["message"] = stale_status.get("message") or "The automatic refresh scheduler stopped heartbeating."
            self.store.save_auto_refresh_status(stale_status)
            return stale_status
        return status

    def auto_refresh_coverage_snapshot(self, config: AutoRefreshConfig | None = None) -> dict[str, object]:
        config = config or self.auto_refresh_config()
        cleaning_config = PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False)
        coverage = self.coverage_report(cleaning_config)
        scope = self.refresh_scope_report(
            sources=config.sources,
            currency=config.currency,
            limit_market_hash_names=None,
        )
        global_row = coverage.get("global") if isinstance(coverage.get("global"), dict) else {}
        by_source = scope.get("by_source") if isinstance(scope.get("by_source"), dict) else {}
        sweep_total_targets = int(scope.get("total_targets", 0) or 0)
        checked_rows: list[int] = []
        for row in by_source.values():
            if not isinstance(row, dict):
                continue
            total = int(row.get("total_targets", sweep_total_targets) or sweep_total_targets)
            if total <= 0:
                continue
            cursor = int(row.get("cursor", 0) or 0) % total
            completed_sweeps = int(row.get("completed_sweeps", 0) or 0)
            checked = total if completed_sweeps > 0 and cursor == 0 else min(cursor, total)
            checked_rows.append(checked)
        sweep_checked_targets = round(sum(checked_rows) / len(checked_rows)) if checked_rows else 0
        sweep_progress_percent = (
            round((sweep_checked_targets / sweep_total_targets) * 100.0, 2)
            if sweep_total_targets > 0
            else 100.0
        )
        usable_coverage_percent = float(global_row.get("usable_coverage_percent", 0.0) or 0.0)
        target_coverage_percent = float(config.target_usable_coverage_percent)
        target_reached = _auto_refresh_target_reached(
            config,
            usable_coverage_percent=usable_coverage_percent,
            sweep_progress_percent=sweep_progress_percent,
        )
        return {
            "usable_coverage_percent": usable_coverage_percent,
            "target_usable_coverage_percent": target_coverage_percent,
            "target_reached": target_reached,
            "mode": _auto_refresh_operating_mode(config, target_reached=target_reached),
            "usable_priced_skins": int(global_row.get("usable_priced_skins", 0) or 0),
            "total_tradeup_eligible_skins": int(global_row.get("total_tradeup_eligible_skins", 0) or 0),
            "ready_collection_groups": int(global_row.get("ready_collection_groups", 0) or 0),
            "almost_ready_collection_groups": int(global_row.get("almost_ready_collection_groups", 0) or 0),
            "blocked_collection_groups": int(global_row.get("blocked_collection_groups", 0) or 0),
            "full_scope_targets": sweep_total_targets,
            "fresh_targets": int(scope.get("fresh_targets", 0) or 0),
            "stale_targets": int(scope.get("stale_targets", 0) or 0),
            "missing_targets": int(scope.get("missing_targets", 0) or 0),
            "sweep_checked_targets": sweep_checked_targets,
            "sweep_progress_percent": sweep_progress_percent,
            "scope_summary": scope,
        }

    def ensure_auto_refresh_scheduler_running(self, config: AutoRefreshConfig | None = None) -> dict[str, object] | None:
        config = config or self.auto_refresh_config()
        now = datetime.now().isoformat()
        if not config.enabled:
            disabled_status = {
                "state": "disabled",
                "updated_at": now,
                "message": "Automatic price refresh is disabled by environment configuration.",
                "config": asdict(config),
            }
            self.store.save_auto_refresh_status(disabled_status)
            return disabled_status

        current_status = self.auto_refresh_status()
        if current_status is not None and current_status.get("state") in {"starting", "running", "idle", "waiting"}:
            return current_status

        status = {
            "state": "starting",
            "created_at": now,
            "updated_at": now,
            "message": "Automatic refresh scheduler is starting.",
            "config": asdict(config),
        }
        self.store.save_auto_refresh_status(status)
        command = [
            *_preferred_python_command(self.workspace_root),
            "-m",
            "cs_tradeup.cli.main",
            "run-auto-refresh-scheduler",
        ]
        env = os.environ.copy()
        env["PYTHONPATH"] = _pythonpath_with_project(self.workspace_root, env.get("PYTHONPATH"))
        creationflags = 0
        for flag_name in ("DETACHED_PROCESS", "CREATE_NO_WINDOW"):
            creationflags |= int(getattr(subprocess, flag_name, 0))
        try:
            process = subprocess.Popen(
                command,
                cwd=self.workspace_root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except Exception as exc:
            failed_status = {
                **status,
                "state": "error",
                "updated_at": datetime.now().isoformat(),
                "error": str(exc),
                "message": "Automatic refresh scheduler could not start.",
            }
            self.store.save_auto_refresh_status(failed_status)
            return failed_status
        started_status = {
            **status,
            "state": "running",
            "pid": process.pid,
            "updated_at": datetime.now().isoformat(),
            "message": "Automatic refresh scheduler is running.",
        }
        self.store.save_auto_refresh_status(started_status)
        return started_status

    def run_auto_refresh_scheduler(self, config: AutoRefreshConfig | None = None) -> None:
        config = config or self.auto_refresh_config()
        status = self.store.load_auto_refresh_status() or {}
        status.update(
            {
                "state": "running",
                "started_at": status.get("started_at") or datetime.now().isoformat(),
                "updated_at": datetime.now().isoformat(),
                "message": "Automatic refresh scheduler is running.",
                "config": asdict(config),
                "pid": os.getpid(),
            }
        )
        self.store.save_auto_refresh_status(status)
        while True:
            self.run_auto_refresh_scheduler_cycle(config)
            time.sleep(max(config.poll_seconds, 5))

    def run_auto_refresh_scheduler_cycle(
        self,
        config: AutoRefreshConfig | None = None,
        *,
        now: datetime | None = None,
    ) -> dict[str, object]:
        config = config or self.auto_refresh_config()
        now = now or datetime.now()
        current = self.store.load_auto_refresh_status() or {}
        latest_job = self.refresh_job_status()
        coverage_snapshot = self.auto_refresh_coverage_snapshot(config)
        current["coverage"] = coverage_snapshot
        current["coverage_mode"] = coverage_snapshot.get("mode")
        current["target_usable_coverage_percent"] = coverage_snapshot.get("target_usable_coverage_percent")
        current["current_usable_coverage_percent"] = coverage_snapshot.get("usable_coverage_percent")
        current["target_coverage_reached"] = coverage_snapshot.get("target_reached")
        current.update(
            {
                "state": "running",
                "updated_at": now.isoformat(),
                "message": "Automatic refresh scheduler heartbeat.",
                "config": asdict(config),
                "pid": current.get("pid") or os.getpid(),
            }
        )
        if latest_job is not None:
            current["latest_job"] = {
                "job_id": latest_job.get("job_id"),
                "state": latest_job.get("state"),
                "updated_at": latest_job.get("updated_at"),
                "refreshed_rows": latest_job.get("refreshed_rows", 0),
            }
            active_mode = current.get("active_mode")
            if (
                isinstance(active_mode, str)
                and latest_job.get("job_id")
                and latest_job.get("job_id") == current.get("active_job_id")
                and latest_job.get("state") in {"completed", "failed", "canceled"}
            ):
                finished_at = str(latest_job.get("completed_at") or latest_job.get("updated_at") or now.isoformat())
                refreshed_rows = int(latest_job.get("refreshed_rows", 0) or 0)
                current[f"last_{active_mode}_refresh_completed_at"] = finished_at
                current[f"last_{active_mode}_refresh_rows"] = refreshed_rows
                if active_mode == "expansion":
                    current["last_full_refresh_completed_at"] = finished_at
                    current["last_full_refresh_rows"] = refreshed_rows
                if latest_job.get("state") == "failed":
                    current["last_error"] = latest_job.get("error")
                current.pop("active_job_id", None)
                current.pop("active_mode", None)
        due_mode = _next_auto_refresh_mode(
            current,
            config,
            now=now,
            has_prices=bool(self.store.load_prices()),
            usable_coverage_percent=float(coverage_snapshot.get("usable_coverage_percent", 0.0) or 0.0),
            sweep_progress_percent=float(coverage_snapshot.get("sweep_progress_percent", 0.0) or 0.0),
        )
        current["next_fast_refresh_at"] = _next_refresh_due_iso(current.get("last_fast_refresh_completed_at"), config.fast_interval_minutes, now=now)
        current["next_full_refresh_at"] = _next_refresh_due_iso(current.get("last_full_refresh_completed_at"), config.full_interval_minutes, now=now)
        if latest_job is not None and latest_job.get("state") in {"queued", "running", "cancel-requested"}:
            current["state"] = "waiting"
            active_mode = str(current.get("active_mode") or "").lower()
            if active_mode == "expansion":
                current["coverage_mode"] = "expansion"
            if active_mode == "expansion":
                current["message"] = "Coverage expansion is waiting for the current background sweep to finish."
            else:
                current["message"] = "Automatic refresh is waiting for the current background job to finish."
            current["active_job_id"] = latest_job.get("job_id")
            self.store.save_auto_refresh_status(current)
            return current
        if due_mode is None:
            if str(coverage_snapshot.get("mode") or "") == "maintenance":
                current["message"] = "Maintenance mode is active."
            elif str(coverage_snapshot.get("mode") or "") == "expansion":
                current["message"] = "Coverage expansion is paused."
            else:
                current["message"] = "Automatic refresh is idle."
            self.store.save_auto_refresh_status(current)
            return current

        request = _auto_refresh_request_for_mode(config, due_mode)
        current["active_mode"] = due_mode
        current["coverage_mode"] = "expansion" if due_mode == "expansion" else "maintenance"
        current[f"last_{due_mode}_refresh_started_at"] = now.isoformat()
        if due_mode == "expansion":
            current["message"] = (
                f"Starting coverage expansion toward {float(config.target_usable_coverage_percent):.0f}% usable coverage."
            )
        else:
            current["message"] = f"Starting {due_mode} automatic refresh."
        self.store.save_auto_refresh_status(current)
        job = self.start_refresh_prices_job(**request)
        current["active_job_id"] = job.get("job_id")
        current["latest_job"] = {
            "job_id": job.get("job_id"),
            "state": job.get("state"),
            "updated_at": job.get("updated_at"),
        }
        if due_mode == "expansion":
            current["message"] = "Coverage expansion sweep started."
        else:
            current["message"] = f"{due_mode.title()} automatic refresh started."
        self.store.save_auto_refresh_status(current)
        return current

    def import_skins(self, source_path: str | Path) -> list:
        skins = load_skins(source_path)
        self.store.save_skins(skins)
        return skins

    def load_metadata_file(self, source_path: str | Path | None = None) -> list:
        if source_path is not None:
            install_metadata(source_path, self.metadata_path)
        if not self.metadata_path.exists():
            raise FileNotFoundError(f"Metadata file not found at {self.metadata_path}")
        return load_metadata(self.metadata_path)

    def summarize_metadata(self) -> dict[str, object]:
        skins = self.load_metadata_file()
        return summarize_metadata(skins)

    def validate_metadata(self) -> MetadataValidationReport:
        skins = self.load_metadata_file()
        return validate_metadata_file(skins)

    def load_active_skins(self) -> list:
        return self._load_active_skins()

    def import_prices(self, source_path: str | Path, *, format_hint: str = "auto") -> PriceImportResult:
        import_result = load_prices(
            source_path,
            format_hint=format_hint,
            known_market_names=[skin.full_name for skin in self._load_active_skins()],
        )
        self.store.save_prices(import_result.entries)
        return import_result

    def reprocess_stored_prices(self) -> PriceImportResult:
        import_result = reprocess_price_entries(
            self.store.load_prices(),
            known_market_names=[skin.full_name for skin in self._load_active_skins()],
        )
        self.store.save_prices(import_result.entries)
        return import_result

    def repair_price_mappings(self, *, preview_only: bool = False, clear_existing: bool = False) -> dict[str, object]:
        skins = self._load_active_skins()
        before_rows = self.store.load_prices()
        repaired = reprocess_price_entries(
            before_rows,
            known_market_names=[skin.full_name for skin in skins],
        )
        after_rows = repaired.entries
        if not preview_only:
            if clear_existing:
                self.store.clear_prices()
            self.store.save_prices(after_rows)
        cleaned = validate_and_clean_prices(skins, after_rows, config=PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False))
        return {
            "preview_only": preview_only,
            "before_rows": len(before_rows),
            "after_rows": len(after_rows),
            "removed_rows": max(len(before_rows) - len(after_rows), 0),
            "summary": None if repaired.summary is None else {
                "matched_rows": repaired.summary.matched_rows,
                "unmatched_rows": repaired.summary.unmatched_rows,
                "corrected_rows": repaired.summary.corrected_rows,
                "split_rows": repaired.summary.split_rows,
                "skipped_rows": repaired.summary.skipped_rows,
                "skipped_reason_counts": repaired.summary.skipped_reason_counts,
            },
            "changed_examples": _repair_changed_examples(before_rows, after_rows),
            "mapping_examples": [] if repaired.summary is None else list(repaired.summary.mapping_examples),
            "validation_summary": {
                "valid_rows": cleaned.summary.valid_rows,
                "rejected_rows": cleaned.summary.rejected_rows,
                "rejected_reason_counts": cleaned.summary.rejected_reason_counts,
            },
        }

    def price_debug_report(self, config: PriceCleaningConfig) -> dict[str, object]:
        skins = self._load_active_skins()
        raw_prices = self.store.load_prices()
        reprocessed = None
        if raw_prices:
            reprocessed = reprocess_price_entries(
                raw_prices,
                known_market_names=[skin.full_name for skin in skins],
            )
        cleaned = validate_and_clean_prices(skins, raw_prices, config=config)
        by_name = {skin.full_name: skin for skin in skins}
        raw_rarity_counts: dict[str, int] = {}
        for entry in raw_prices:
            skin = by_name.get(entry.full_name)
            key = skin.rarity.value if skin else "Unknown"
            raw_rarity_counts[key] = raw_rarity_counts.get(key, 0) + 1
        source_debug = self.price_source_debug_report(config)
        duplicates = _duplicate_price_examples(raw_prices)
        suspicious_prices = _suspicious_price_examples(raw_prices)
        return {
            "raw_rows": len(raw_prices),
            "raw_rows_by_rarity": raw_rarity_counts,
            "raw_rows_by_source": dict(Counter(entry.source for entry in raw_prices)),
            "refresh_stats": self.store.load_refresh_stats(),
            "auto_refresh_status": self.auto_refresh_status(),
            "latest_refresh_job": self.refresh_job_status(),
            "reprocessed_summary": None if reprocessed is None or reprocessed.summary is None else {
                "total_input_rows": reprocessed.summary.total_input_rows,
                "produced_rows": reprocessed.summary.produced_rows,
                "matched_rows": reprocessed.summary.matched_rows,
                "unmatched_rows": reprocessed.summary.unmatched_rows,
                "corrected_rows": reprocessed.summary.corrected_rows,
                "split_rows": reprocessed.summary.split_rows,
                "skipped_rows": reprocessed.summary.skipped_rows,
                "ambiguous_rows": reprocessed.summary.ambiguous_rows,
                "duplicate_rows": reprocessed.summary.duplicate_rows,
                "skipped_reason_counts": reprocessed.summary.skipped_reason_counts,
                "skipped_examples": list(reprocessed.summary.skipped_examples),
                "unmatched_examples": list(reprocessed.summary.unmatched_examples),
                "mapping_examples": list(reprocessed.summary.mapping_examples),
            },
            "cleaning_summary": {
                "valid_rows": cleaned.summary.valid_rows,
                "rejected_rows": cleaned.summary.rejected_rows,
                "rejected_reason_counts": cleaned.summary.rejected_reason_counts,
                "outlier_examples": list(cleaned.summary.outlier_examples),
                "missing_wear_prices": list(cleaned.summary.missing_data_summary[:20]),
                "warnings": list(cleaned.summary.warnings[:20]),
            },
            "duplicate_rows": duplicates["count"],
            "duplicate_examples": duplicates["examples"],
            "suspicious_price_examples": suspicious_prices,
            "mapping_preview": _mapping_preview_rows(raw_prices),
            "source_comparison": source_debug,
        }

    def optimize_workspace_storage(self) -> dict[str, object]:
        compacted_files = self.store.compact_files()
        compacted_files.update(_compact_json_files(self.cache_root))
        compacted_files.update(
            _compact_json_files(
                self.workspace_root,
                names=(
                    "results.json",
                    "results-m2.json",
                    "scan-report.json",
                    "scan-report-m2.json",
                ),
            )
        )

        cleanup_targets = [
            self.workspace_root / ".pytest_cache",
            self.workspace_root / ".pytest_cache_dir",
            self.workspace_root / ".pytest_tmp",
            self.workspace_root / ".tmp_test_runs",
            self.workspace_root / "__pycache__",
            self.workspace_root / "tests" / ".tmp",
        ]
        cleanup_targets.extend(self.workspace_root.glob("cs-tradeup-tests-*"))
        cleanup_targets.extend(self.workspace_root.glob("pytest-cache-files-*"))

        removed_paths: list[dict[str, object]] = []
        skipped_paths: list[dict[str, object]] = []
        for path in cleanup_targets:
            if not path.exists():
                continue
            relative_path = str(path.relative_to(self.workspace_root))
            bytes_removed = _path_size_bytes(path)
            try:
                _remove_path(path)
            except PermissionError as exc:
                skipped_paths.append(
                    {
                        "path": relative_path,
                        "reason": str(exc),
                    }
                )
                continue
            removed_paths.append(
                {
                    "path": relative_path,
                    "freed_bytes": bytes_removed,
                }
            )

        return {
            "compacted_files": compacted_files,
            "removed_paths": removed_paths,
            "skipped_paths": skipped_paths,
            "bytes_saved_by_compaction": sum(item["saved_bytes"] for item in compacted_files.values()),
            "bytes_freed_by_cleanup": sum(item["freed_bytes"] for item in removed_paths),
        }

    def validate_prices(self, config: PriceCleaningConfig) -> ValidatedPriceDataset:
        skins = self._load_active_skins()
        prices = self.store.load_prices()
        return validate_and_clean_prices(skins, prices, config=config)

    def price_source_debug_report(self, config: PriceCleaningConfig) -> dict[str, object]:
        dataset = self.validate_prices(config)
        by_market_hash_source: dict[str, dict[str, object]] = {}
        for entry in dataset.cleaned_entries:
            key = entry.market_hash_name or f"{entry.full_name} ({entry.wear.value})"
            by_market_hash_source.setdefault(key, {})[_source_family_name(entry.source)] = entry

        only_skinport: list[str] = []
        only_steam: list[str] = []
        both_sources: list[dict[str, object]] = []
        for key, row in sorted(by_market_hash_source.items()):
            steam_entry = row.get("steam")
            skinport_entry = row.get("skinport")
            if steam_entry and not skinport_entry:
                only_steam.append(key)
            elif skinport_entry and not steam_entry:
                only_skinport.append(key)
            elif steam_entry and skinport_entry:
                difference = abs(float(steam_entry.price) - float(skinport_entry.price))
                both_sources.append(
                    {
                        "market_hash_name": key,
                        "steam_price": round(float(steam_entry.price), 2),
                        "skinport_price": round(float(skinport_entry.price), 2),
                        "absolute_difference": round(difference, 2),
                    }
                )
        both_sources.sort(key=lambda row: row["absolute_difference"], reverse=True)
        return {
            "fallback_to_skinport_count": len(only_skinport),
            "steam_primary_count": len(both_sources) + len(only_steam),
            "usable_price_rows": len(dataset.cleaned_entries),
            "only_skinport": only_skinport[:20],
            "only_steam": only_steam[:20],
            "both_sources": both_sources[:20],
        }

    def coverage_report(self, config: PriceCleaningConfig | None = None) -> dict[str, object]:
        skins = self._load_active_skins()
        raw_prices = self.store.load_prices()
        config = config or PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False)
        cleaned_dataset = validate_and_clean_prices(skins, raw_prices, config=config)
        reprocessed_summary = None
        if raw_prices:
            reprocessed = reprocess_price_entries(
                raw_prices,
                known_market_names=[skin.full_name for skin in skins],
            )
            reprocessed_summary = None if reprocessed.summary is None else {
                "total_input_rows": reprocessed.summary.total_input_rows,
                "produced_rows": reprocessed.summary.produced_rows,
                "matched_rows": reprocessed.summary.matched_rows,
                "unmatched_rows": reprocessed.summary.unmatched_rows,
                "corrected_rows": reprocessed.summary.corrected_rows,
                "split_rows": reprocessed.summary.split_rows,
                "skipped_rows": reprocessed.summary.skipped_rows,
                "ambiguous_rows": reprocessed.summary.ambiguous_rows,
                "duplicate_rows": reprocessed.summary.duplicate_rows,
                "skipped_reason_counts": reprocessed.summary.skipped_reason_counts,
            }
        return _build_coverage_report(
            skins=skins,
            raw_prices=raw_prices,
            cleaned_dataset=cleaned_dataset,
            reprocessed_summary=reprocessed_summary,
            source_debug=self.price_source_debug_report(config),
            config=config,
        )

    def refresh_scope_report(
        self,
        *,
        sources: tuple[str, ...] = ("steam", "skinport"),
        currency: str = "EUR",
        rarities: tuple[Rarity, ...] = (),
        collections: tuple[str, ...] = (),
        limit_market_hash_names: int | None = None,
        market_hash_names: tuple[str, ...] = (),
    ) -> dict[str, object]:
        skins = [
            skin
            for skin in self._load_active_skins()
            if skin.normal_compatible and not skin.souvenir_compatible
        ]
        skins, expanded_rarities = _select_refresh_skins(skins, rarities=rarities, collections=collections)
        explicit_market_hash_names = list(dict.fromkeys(name for name in market_hash_names if name))
        if explicit_market_hash_names:
            ordered_market_hash_names = explicit_market_hash_names
            requested_market_hash_names_count = len(explicit_market_hash_names)
        else:
            ordered_market_hash_names = _order_market_hash_names_with_rarity_coverage(
                skins,
                rarities=expanded_rarities,
            )
            requested_market_hash_names_count = (
                len(ordered_market_hash_names)
                if limit_market_hash_names is None
                else min(int(limit_market_hash_names), len(ordered_market_hash_names))
            )
        return _build_refresh_scope_summary(
            market_hash_names=ordered_market_hash_names,
            existing_prices=self.store.load_prices(),
            sources=tuple(dict.fromkeys(source.lower() for source in sources if source)),
            currency=currency,
            requested_market_hash_names_count=requested_market_hash_names_count,
            coverage_state=self.store.load_refresh_coverage_state() or {},
            scope_key=_refresh_scope_key(
                currency=currency,
                rarities=expanded_rarities,
                collections=collections,
                explicit_market_hash_names=market_hash_names,
            ),
        )

    def repair_coverage(
        self,
        *,
        preview_only: bool = False,
        sources: tuple[str, ...] = ("steam", "skinport"),
        limit_market_hash_names: int = 120,
        currency: str = "EUR",
        incremental_after_hours: float | None = 0,
        timeout: float = 30.0,
        retry_count: int = 2,
        cache_ttl_seconds: int = 300,
        user_agent: str = "cs-tradeup-analyzer/0.1",
        throttle_seconds: float = 5.0,
        skinport_throttle_seconds: float | None = None,
        steam_throttle_seconds: float | None = None,
        steam_max_workers: int | None = None,
        batch_size: int = 100,
        price_metric: str = "last_7_days.median",
        steam_currency_code: int = 3,
        steam_country: str = "SE",
        config: PriceCleaningConfig | None = None,
    ) -> dict[str, object]:
        config = config or PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False)
        before = self.coverage_report(config)
        targets = [
            row["market_hash_name"]
            for row in before.get("priority_targets", [])[: max(limit_market_hash_names, 0)]
        ]
        if preview_only or not targets:
            return {
                "mode": "coverage",
                "preview_only": preview_only,
                "requested_market_hash_names": len(targets),
                "market_hash_names": targets[:20],
                "before": before,
                "after": before,
                "refresh_report": None,
                "usable_skin_gain": 0,
                "ready_collection_gain": 0,
            }
        refresh_report = self.refresh_prices(
            sources=sources,
            currency=currency,
            timeout=timeout,
            retry_count=retry_count,
            cache_ttl_seconds=cache_ttl_seconds,
            user_agent=user_agent,
            throttle_seconds=throttle_seconds,
            skinport_throttle_seconds=skinport_throttle_seconds,
            steam_throttle_seconds=steam_throttle_seconds,
            steam_max_workers=steam_max_workers,
            batch_size=batch_size,
            price_metric=price_metric,
            limit_market_hash_names=None,
            replace_existing=False,
            incremental_after_hours=incremental_after_hours,
            steam_currency_code=steam_currency_code,
            steam_country=steam_country,
            market_hash_names=tuple(targets),
        )
        after = self.coverage_report(config)
        return {
            "mode": "coverage",
            "preview_only": False,
            "requested_market_hash_names": len(targets),
            "market_hash_names": targets[:20],
            "before": before,
            "after": after,
            "refresh_report": {
                "duration_seconds": refresh_report.duration_seconds,
                "summaries": [asdict(summary) for summary in refresh_report.summaries],
            },
            "usable_skin_gain": int(after["global"]["usable_priced_skins"]) - int(before["global"]["usable_priced_skins"]),
            "ready_collection_gain": int(after["global"]["ready_collection_groups"]) - int(before["global"]["ready_collection_groups"]),
        }

    def repair_stale_coverage(
        self,
        *,
        preview_only: bool = False,
        sources: tuple[str, ...] = ("steam", "skinport"),
        limit_market_hash_names: int = 120,
        currency: str = "EUR",
        incremental_after_hours: float | None = 0,
        timeout: float = 30.0,
        retry_count: int = 2,
        cache_ttl_seconds: int = 300,
        user_agent: str = "cs-tradeup-analyzer/0.1",
        throttle_seconds: float = 5.0,
        skinport_throttle_seconds: float | None = None,
        steam_throttle_seconds: float | None = None,
        steam_max_workers: int | None = None,
        batch_size: int = 100,
        price_metric: str = "last_7_days.median",
        steam_currency_code: int = 3,
        steam_country: str = "SE",
        config: PriceCleaningConfig | None = None,
    ) -> dict[str, object]:
        config = config or PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False)
        before = self.coverage_report(config)
        targets = [
            row["market_hash_name"]
            for row in before.get("priority_targets", [])
            if row.get("stale_blocker")
        ][: max(limit_market_hash_names, 0)]
        if preview_only or not targets:
            return {
                "mode": "stale",
                "preview_only": preview_only,
                "requested_market_hash_names": len(targets),
                "market_hash_names": targets[:20],
                "before": before,
                "after": before,
                "refresh_report": None,
                "usable_skin_gain": 0,
                "ready_collection_gain": 0,
            }
        refresh_report = self.refresh_prices(
            sources=sources,
            currency=currency,
            timeout=timeout,
            retry_count=retry_count,
            cache_ttl_seconds=cache_ttl_seconds,
            user_agent=user_agent,
            throttle_seconds=throttle_seconds,
            skinport_throttle_seconds=skinport_throttle_seconds,
            steam_throttle_seconds=steam_throttle_seconds,
            steam_max_workers=steam_max_workers,
            batch_size=batch_size,
            price_metric=price_metric,
            limit_market_hash_names=None,
            replace_existing=False,
            incremental_after_hours=incremental_after_hours,
            steam_currency_code=steam_currency_code,
            steam_country=steam_country,
            market_hash_names=tuple(targets),
        )
        after = self.coverage_report(config)
        return {
            "mode": "stale",
            "preview_only": False,
            "requested_market_hash_names": len(targets),
            "market_hash_names": targets[:20],
            "before": before,
            "after": after,
            "refresh_report": {
                "duration_seconds": refresh_report.duration_seconds,
                "summaries": [asdict(summary) for summary in refresh_report.summaries],
            },
            "usable_skin_gain": int(after["global"]["usable_priced_skins"]) - int(before["global"]["usable_priced_skins"]),
            "ready_collection_gain": int(after["global"]["ready_collection_groups"]) - int(before["global"]["ready_collection_groups"]),
        }

    def summarize_prices(self, config: PriceCleaningConfig) -> ValidatedPriceDataset:
        return self.validate_prices(config)

    def clean_prices(self, config: PriceCleaningConfig, *, output_path: str | Path) -> ValidatedPriceDataset:
        dataset = self.validate_prices(config)
        target = Path(output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["market_name", "weapon_name", "skin_name", "wear", "price", "timestamp", "source", "quantity", "stattrak", "souvenir", "currency"],
            )
            writer.writeheader()
            for entry in dataset.cleaned_entries:
                writer.writerow(
                    {
                        "market_name": entry.market_name,
                        "weapon_name": entry.weapon_name,
                        "skin_name": entry.skin_name,
                        "wear": entry.wear.value,
                        "price": entry.price,
                        "timestamp": entry.timestamp.isoformat(),
                        "source": entry.source,
                        "quantity": entry.quantity,
                        "stattrak": entry.stattrak,
                        "souvenir": entry.souvenir,
                        "currency": entry.currency,
                    }
                )
        return dataset

    def fetch_site_prices(
        self,
        *,
        market_names: list[str],
        base_url: str,
        timeout: float,
        retry_count: int,
        cache_ttl_seconds: int,
        user_agent: str,
        throttle_seconds: float,
        wear: Wear | None = None,
    ) -> list:
        provider = HttpSitePriceProvider(
            SiteProviderConfig(
                base_url=base_url,
                timeout=timeout,
                retry_count=retry_count,
                cache_ttl_seconds=cache_ttl_seconds,
                user_agent=user_agent,
                throttle_seconds=throttle_seconds,
            ),
            cache_path=self.cache_root / "site_prices.json",
        )
        if wear is not None and len(market_names) == 1:
            entry = provider.fetch_price_for_item(market_names[0], wear)
            prices = [entry] if entry else []
        else:
            prices = provider.fetch_prices_for_items(market_names)
        self.store.append_prices(prices)
        return prices

    def clear_prices(self) -> None:
        self.store.clear_prices()

    def refresh_prices(
        self,
        *,
        sources: tuple[str, ...] = ("skinport",),
        currency: str = "EUR",
        timeout: float = 30.0,
        retry_count: int = 2,
        cache_ttl_seconds: int = 300,
        user_agent: str = "cs-tradeup-analyzer/0.1",
        throttle_seconds: float = 40.0,
        skinport_throttle_seconds: float | None = None,
        steam_throttle_seconds: float | None = None,
        steam_max_workers: int | None = None,
        batch_size: int = 100,
        price_metric: str = "last_7_days.median",
        rarities: tuple[Rarity, ...] = (),
        collections: tuple[str, ...] = (),
        limit_market_hash_names: int | None = None,
        replace_existing: bool = False,
        incremental_after_hours: float | None = 6,
        steam_currency_code: int = 3,
        steam_country: str = "SE",
        market_hash_names: tuple[str, ...] = (),
        progress_callback=None,
    ) -> PriceRefreshReport:
        start = perf_counter()
        plan = self.preview_price_refresh(
            sources=sources,
            currency=currency,
            rarities=rarities,
            collections=collections,
            limit_market_hash_names=limit_market_hash_names,
            incremental_after_hours=incremental_after_hours,
            market_hash_names=market_hash_names,
        )
        normalized_sources = tuple(plan["sources"])
        known_market_names = set(plan["known_market_names"])
        existing_prices = self.store.load_prices()
        source_plans = plan["source_plans"]

        summaries: list[SourceRefreshSummary] = []
        collected_entries: list = []
        cancel_error: RefreshCancelledError | None = None
        with ThreadPoolExecutor(max_workers=min(len(normalized_sources), 2)) as executor:
            futures = {
                executor.submit(
                    self._refresh_prices_for_source,
                    source=source,
                    requested_market_hash_names=int(source_plans[source]["requested_market_hash_names"]),
                    pending_market_hash_names=list(source_plans[source]["pending_market_hash_names"]),
                    skipped_recent_market_hash_names=int(source_plans[source]["skipped_recent_market_hash_names"]),
                    known_market_names=known_market_names,
                    currency=currency,
                    timeout=timeout,
                    retry_count=retry_count,
                    cache_ttl_seconds=cache_ttl_seconds,
                    user_agent=user_agent,
                    throttle_seconds=throttle_seconds,
                    skinport_throttle_seconds=skinport_throttle_seconds,
                    steam_throttle_seconds=steam_throttle_seconds,
                    steam_max_workers=steam_max_workers,
                    batch_size=batch_size,
                    price_metric=price_metric,
                    incremental_after_hours=incremental_after_hours,
                    steam_currency_code=steam_currency_code,
                    steam_country=steam_country,
                    progress_callback=progress_callback,
                ): source
                for source in normalized_sources
            }
            for future in as_completed(futures):
                source = futures[future]
                try:
                    summary, entries = future.result()
                except RefreshCancelledError as exc:
                    cancel_error = exc
                    for other_future in futures:
                        if other_future is future:
                            continue
                        other_future.cancel()
                    break
                except Exception as exc:
                    summaries.append(
                        SourceRefreshSummary(
                            source=source,
                            duration_seconds=0.0,
                            requested_market_hash_names=int(source_plans[source]["requested_market_hash_names"]),
                            pending_market_hash_names=int(source_plans[source]["pending_market_hash_names_count"]),
                            completed_market_hash_names=0,
                            skipped_recent_market_hash_names=0,
                            fetched_rows=0,
                            matched_rows=0,
                            unmatched_rows=0,
                            error=str(exc),
                        )
                    )
                    continue
                summaries.append(summary)
                collected_entries.extend(entries)
                if not replace_existing and entries:
                    self.store.upsert_prices(entries)
                if not replace_existing:
                    _advance_refresh_cycle_state(
                        self.store,
                        scope={
                            "scope_key": str(plan.get("scope_key") or ""),
                            "total_market_hash_names": int(plan.get("total_market_hash_names", 0) or 0),
                        },
                        sources_state={
                            summary.source: {
                                "requested_market_hash_names": summary.requested_market_hash_names,
                                "pending_market_hash_names": summary.pending_market_hash_names,
                                "completed_market_hash_names": summary.completed_market_hash_names,
                            }
                        },
                        completed_at=datetime.now().isoformat(),
                    )
        if cancel_error is not None:
            raise cancel_error

        summaries.sort(key=lambda item: item.source)
        successful_sources = [summary for summary in summaries if summary.error is None]
        if not successful_sources:
            details = "; ".join(f"{summary.source}: {summary.error}" for summary in summaries if summary.error)
            raise RuntimeError(f"Price refresh failed for all sources. {details}")

        if replace_existing:
            refreshed_families = {_source_family_name(source) for source in normalized_sources}
            preserved = [entry for entry in existing_prices if _source_family_name(entry.source) not in refreshed_families]
            self.store.save_prices(preserved + collected_entries)
            _advance_refresh_cycle_state(
                self.store,
                scope={
                    "scope_key": str(plan.get("scope_key") or ""),
                    "total_market_hash_names": int(plan.get("total_market_hash_names", 0) or 0),
                },
                sources_state={
                    summary.source: {
                        "requested_market_hash_names": summary.requested_market_hash_names,
                        "pending_market_hash_names": summary.pending_market_hash_names,
                        "completed_market_hash_names": summary.completed_market_hash_names,
                    }
                    for summary in successful_sources
                },
                completed_at=datetime.now().isoformat(),
            )

        report = PriceRefreshReport(
            entries=collected_entries,
            summaries=summaries,
            duration_seconds=perf_counter() - start,
        )
        self.store.save_refresh_stats(
            {
                "updated_at": datetime.now().isoformat(),
                "sources": {summary.source: asdict(summary) for summary in summaries},
                "duration_seconds": report.duration_seconds,
                "job_state": "completed",
            }
        )
        return report

    def _refresh_prices_for_source(
        self,
        *,
        source: str,
        requested_market_hash_names: int,
        pending_market_hash_names: list[str],
        skipped_recent_market_hash_names: int,
        known_market_names: set[str],
        currency: str,
        timeout: float,
        retry_count: int,
        cache_ttl_seconds: int,
        user_agent: str,
        throttle_seconds: float,
        skinport_throttle_seconds: float | None,
        steam_throttle_seconds: float | None,
        steam_max_workers: int | None,
        batch_size: int,
        price_metric: str,
        incremental_after_hours: float | None,
        steam_currency_code: int,
        steam_country: str,
        progress_callback=None,
    ) -> tuple[SourceRefreshSummary, list]:
        source_family = _source_family_name(source)
        started_at = perf_counter()
        progress_state = {
            "requested_market_hash_names": requested_market_hash_names,
            "pending_market_hash_names": len(pending_market_hash_names),
            "completed_market_hash_names": 0,
            "skipped_recent_market_hash_names": skipped_recent_market_hash_names,
            "cache_hits": 0,
            "cache_misses": 0,
            "requests_made": 0,
            "fetched_rows": 0,
            "message": None,
        }

        def emit(update: dict[str, object]) -> None:
            progress_state.update(update)
            if progress_callback is None:
                return
            progress_callback(
                {
                    "source": source_family,
                    **progress_state,
                }
            )

        emit({"message": f"{source_family.title()} refresh queued."})
        if not pending_market_hash_names:
            summary = SourceRefreshSummary(
                source=source_family,
                duration_seconds=0.0,
                requested_market_hash_names=requested_market_hash_names,
                pending_market_hash_names=0,
                completed_market_hash_names=0,
                skipped_recent_market_hash_names=skipped_recent_market_hash_names,
                fetched_rows=0,
                matched_rows=0,
                unmatched_rows=0,
            )
            return summary, []
        provider = _build_external_price_provider(
            source=source_family,
            workspace_root=self.workspace_root,
            cache_root=self.cache_root,
            currency=currency,
            timeout=timeout,
            retry_count=retry_count,
            cache_ttl_seconds=cache_ttl_seconds,
            user_agent=user_agent,
            throttle_seconds=_effective_refresh_throttle(
                source_family,
                default_throttle_seconds=throttle_seconds,
                skinport_throttle_seconds=skinport_throttle_seconds,
                steam_throttle_seconds=steam_throttle_seconds,
            ),
            steam_max_workers=steam_max_workers,
            batch_size=batch_size,
            price_metric=price_metric,
            steam_currency_code=steam_currency_code,
            steam_country=steam_country,
        )
        try:
            entries = provider.fetch_prices_for_market_hash_names(
                pending_market_hash_names,
                progress_callback=emit,
            )
        except TypeError as exc:
            if "progress_callback" not in str(exc):
                raise
            entries = provider.fetch_prices_for_market_hash_names(pending_market_hash_names)
        duration_seconds = perf_counter() - started_at
        matched_rows = sum(1 for entry in entries if entry.full_name in known_market_names)
        unmatched_rows = max(len(entries) - matched_rows, 0)
        latest_timestamp = max((ensure_utc(entry.timestamp).isoformat() for entry in entries), default=None)
        summary = SourceRefreshSummary(
            source=source_family,
            duration_seconds=round(duration_seconds, 4),
            requested_market_hash_names=requested_market_hash_names,
            pending_market_hash_names=len(pending_market_hash_names),
            completed_market_hash_names=int(progress_state["completed_market_hash_names"]),
            skipped_recent_market_hash_names=skipped_recent_market_hash_names,
            fetched_rows=len(entries),
            matched_rows=matched_rows,
            unmatched_rows=unmatched_rows,
            cache_hits=int(progress_state["cache_hits"]),
            cache_misses=int(progress_state["cache_misses"]),
            requests_made=int(progress_state["requests_made"]),
            unavailable_market_hash_names=max(int(progress_state["completed_market_hash_names"]) - len(entries), 0),
            latest_timestamp=latest_timestamp,
        )
        emit(
            {
                "completed_market_hash_names": len(pending_market_hash_names),
                "fetched_rows": len(entries),
                "message": f"{source_family.title()} refresh finished.",
            }
        )
        return summary, entries

    def refresh_skinport_prices(
        self,
        *,
        currency: str = "EUR",
        timeout: float = 30.0,
        retry_count: int = 2,
        cache_ttl_seconds: int = 300,
        user_agent: str = "cs-tradeup-analyzer/0.1",
        throttle_seconds: float = 40.0,
        batch_size: int = 100,
        price_metric: str = "last_7_days.median",
        rarities: tuple[Rarity, ...] = (),
        collections: tuple[str, ...] = (),
        limit_market_hash_names: int | None = None,
        replace_existing: bool = False,
    ) -> list:
        report = self.refresh_prices(
            sources=("skinport",),
            currency=currency,
            timeout=timeout,
            retry_count=retry_count,
            cache_ttl_seconds=cache_ttl_seconds,
            user_agent=user_agent,
            throttle_seconds=throttle_seconds,
            batch_size=batch_size,
            price_metric=price_metric,
            rarities=rarities,
            collections=collections,
            limit_market_hash_names=limit_market_hash_names,
            replace_existing=replace_existing,
            incremental_after_hours=None,
        )
        return report.entries

    def refresh_steam_prices(
        self,
        *,
        currency: str = "EUR",
        timeout: float = 15.0,
        retry_count: int = 2,
        cache_ttl_seconds: int = 600,
        user_agent: str = "cs-tradeup-analyzer/0.1",
        throttle_seconds: float = 1.5,
        steam_max_workers: int | None = None,
        rarities: tuple[Rarity, ...] = (),
        collections: tuple[str, ...] = (),
        limit_market_hash_names: int | None = None,
        replace_existing: bool = False,
        incremental_after_hours: float | None = 6,
        steam_currency_code: int = 3,
        steam_country: str = "SE",
    ) -> list:
        report = self.refresh_prices(
            sources=("steam",),
            currency=currency,
            timeout=timeout,
            retry_count=retry_count,
            cache_ttl_seconds=cache_ttl_seconds,
            user_agent=user_agent,
            throttle_seconds=throttle_seconds,
            steam_max_workers=steam_max_workers,
            rarities=rarities,
            collections=collections,
            limit_market_hash_names=limit_market_hash_names,
            replace_existing=replace_existing,
            incremental_after_hours=incremental_after_hours,
            steam_currency_code=steam_currency_code,
            steam_country=steam_country,
        )
        return report.entries

    def refresh_skinport_prices_with_fallback(
        self,
        *,
        currency: str = "EUR",
        timeout: float = 30.0,
        retry_count: int = 2,
        cache_ttl_seconds: int = 300,
        user_agent: str = "cs-tradeup-analyzer/0.1",
        throttle_seconds: float = 40.0,
        batch_size: int = 100,
        price_metric: str = "last_7_days.median",
        rarities: tuple[Rarity, ...] = (),
        collections: tuple[str, ...] = (),
        limit_market_hash_names: int | None = None,
        replace_existing: bool = False,
    ) -> list:
        try:
            return self.refresh_skinport_prices(
                currency=currency,
                timeout=timeout,
                retry_count=retry_count,
                cache_ttl_seconds=cache_ttl_seconds,
                user_agent=user_agent,
                throttle_seconds=throttle_seconds,
                batch_size=batch_size,
                price_metric=price_metric,
                rarities=rarities,
                collections=collections,
                limit_market_hash_names=limit_market_hash_names,
                replace_existing=replace_existing,
            )
        except RuntimeError as exc:
            if "Brotli-compressed responses" not in str(exc) and "HTTP 406" not in str(exc):
                raise
            return self._refresh_skinport_prices_subprocess(
                currency=currency,
                timeout=timeout,
                retry_count=retry_count,
                cache_ttl_seconds=cache_ttl_seconds,
                user_agent=user_agent,
                throttle_seconds=throttle_seconds,
                batch_size=batch_size,
                price_metric=price_metric,
                rarities=rarities,
                collections=collections,
                limit_market_hash_names=limit_market_hash_names,
                replace_existing=replace_existing,
            )

    def preview_price_refresh(
        self,
        *,
        sources: tuple[str, ...] = ("skinport",),
        currency: str = "EUR",
        rarities: tuple[Rarity, ...] = (),
        collections: tuple[str, ...] = (),
        limit_market_hash_names: int | None = None,
        incremental_after_hours: float | None = 6,
        market_hash_names: tuple[str, ...] = (),
    ) -> dict[str, object]:
        normalized_sources = tuple(dict.fromkeys(source.lower() for source in sources if source))
        if not normalized_sources:
            raise RuntimeError("Choose at least one price source to refresh.")
        skins = [
            skin
            for skin in self._load_active_skins()
            if skin.normal_compatible and not skin.souvenir_compatible
        ]
        skins, expanded_rarities = _select_refresh_skins(skins, rarities=rarities, collections=collections)
        scope_key = _refresh_scope_key(
            currency=currency,
            rarities=expanded_rarities,
            collections=collections,
            explicit_market_hash_names=market_hash_names,
        )
        explicit_market_hash_names = list(dict.fromkeys(name for name in market_hash_names if name))
        if explicit_market_hash_names:
            ordered_market_hash_names = explicit_market_hash_names
            requested_market_hash_names_count = len(explicit_market_hash_names)
        else:
            ordered_market_hash_names = _order_market_hash_names_with_rarity_coverage(
                skins,
                rarities=expanded_rarities,
            )
            requested_market_hash_names_count = (
                len(ordered_market_hash_names)
                if limit_market_hash_names is None
                else min(int(limit_market_hash_names), len(ordered_market_hash_names))
            )
        full_sweep = not explicit_market_hash_names and limit_market_hash_names is None
        known_market_names = {skin.full_name for skin in self._load_active_skins()}
        existing_prices = self.store.load_prices()
        recent_scan_targets = tuple(self.store.load_recent_scan_targets())
        refresh_cycle_state = self.store.load_refresh_coverage_state() or {}
        coverage_priorities = _build_coverage_priority_scores(
            skins=self._load_active_skins(),
            raw_prices=existing_prices,
            cleaned_entries=validate_and_clean_prices(
                self._load_active_skins(),
                existing_prices,
                config=PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False),
            ).cleaned_entries,
            allowed_market_hash_names=set(ordered_market_hash_names),
        )
        coverage_summary = _build_refresh_scope_summary(
            market_hash_names=ordered_market_hash_names,
            existing_prices=existing_prices,
            sources=normalized_sources,
            currency=currency,
            requested_market_hash_names_count=requested_market_hash_names_count,
            coverage_state=refresh_cycle_state,
            scope_key=scope_key,
        )
        source_plans: dict[str, dict[str, object]] = {}
        for source in normalized_sources:
            cycle_row = _refresh_cycle_row(
                refresh_cycle_state,
                source=source,
                scope_key=scope_key,
                total_targets=len(ordered_market_hash_names),
            )
            pending_market_hash_names, skipped_recent_market_hash_names = _plan_source_refresh(
                source,
                _rotate_market_hash_names(ordered_market_hash_names, cycle_row["cursor"]),
                existing_prices,
                currency=currency,
                incremental_after_hours=None if full_sweep else incremental_after_hours,
                limit_market_hash_names=requested_market_hash_names_count,
                recent_market_hash_names=recent_scan_targets,
                coverage_priorities=coverage_priorities,
            )
            source_plans[source] = {
                "requested_market_hash_names": len(pending_market_hash_names),
                "batch_target_market_hash_names": requested_market_hash_names_count,
                "pending_market_hash_names": pending_market_hash_names,
                "pending_market_hash_names_count": len(pending_market_hash_names),
                "skipped_recent_market_hash_names": skipped_recent_market_hash_names,
                "recent_priority_market_hash_names": sum(1 for name in pending_market_hash_names if name in set(recent_scan_targets)),
                "cycle_cursor": int(cycle_row["cursor"]),
                "sweep_progress_percent": float(cycle_row["progress_percent"]),
                "completed_sweeps": int(cycle_row["completed_sweeps"]),
                "last_sweep_completed_at": cycle_row["last_sweep_completed_at"],
                "last_scope_refresh_at": cycle_row["last_scope_refresh_at"],
            }
        return {
            "sources": normalized_sources,
            "currency": currency,
            "scope_key": scope_key,
            "total_market_hash_names": len(ordered_market_hash_names),
            "market_hash_names": ordered_market_hash_names,
            "requested_market_hash_names_count": requested_market_hash_names_count,
            "full_sweep": full_sweep,
            "known_market_names": known_market_names,
            "source_plans": source_plans,
            "coverage_summary": coverage_summary,
            "priority_market_hash_names": [
                name for name, _score in sorted(coverage_priorities.items(), key=lambda item: (-item[1], item[0]))[:25]
            ],
        }

    def refresh_job_status(self, job_id: str | None = None) -> dict[str, object] | None:
        status = self.store.load_refresh_job_status(job_id) if job_id else self.store.load_latest_refresh_job_status()
        if status is None:
            return None
        if status.get("state") in {"queued", "running", "cancel-requested"} and _refresh_job_is_stale(status):
            stalled = dict(status)
            stalled["state"] = "stalled"
            stalled["updated_at"] = datetime.now().isoformat()
            stalled["message"] = stalled.get("message") or "No refresh heartbeat was written recently."
            if stalled.get("job_id"):
                self.store.save_refresh_job_status(str(stalled["job_id"]), stalled)
            return stalled
        return status

    def cancel_refresh_job(self, job_id: str | None = None) -> dict[str, object] | None:
        status = self.refresh_job_status(job_id)
        if status is None:
            return None
        state = str(status.get("state") or "").lower()
        if state not in {"queued", "running", "cancel-requested"}:
            return status
        updated = dict(status)
        updated["cancel_requested"] = True
        updated["cancel_requested_at"] = datetime.now().isoformat()
        if state == "queued":
            updated["state"] = "canceled"
            updated["completed_at"] = datetime.now().isoformat()
            updated["message"] = "Background refresh canceled before it started."
        else:
            updated["state"] = "cancel-requested"
            updated["message"] = "Stopping the background refresh after the current provider step."
        if updated.get("job_id"):
            self.store.save_refresh_job_status(str(updated["job_id"]), updated)
        return updated

    def start_refresh_prices_job(
        self,
        *,
        sources: tuple[str, ...] = ("skinport",),
        currency: str = "EUR",
        timeout: float = 30.0,
        retry_count: int = 2,
        cache_ttl_seconds: int = 300,
        user_agent: str = "cs-tradeup-analyzer/0.1",
        throttle_seconds: float = 40.0,
        skinport_throttle_seconds: float | None = None,
        steam_throttle_seconds: float | None = None,
        steam_max_workers: int | None = None,
        batch_size: int = 100,
        price_metric: str = "last_7_days.median",
        rarities: tuple[Rarity, ...] = (),
        collections: tuple[str, ...] = (),
        limit_market_hash_names: int | None = None,
        replace_existing: bool = False,
        incremental_after_hours: float | None = 6,
        steam_currency_code: int = 3,
        steam_country: str = "SE",
    ) -> dict[str, object]:
        current_job = self.refresh_job_status()
        if current_job is not None and current_job.get("state") in {"queued", "running"}:
            return current_job

        plan = self.preview_price_refresh(
            sources=sources,
            currency=currency,
            rarities=rarities,
            collections=collections,
            limit_market_hash_names=limit_market_hash_names,
            incremental_after_hours=incremental_after_hours,
        )
        normalized_sources = tuple(plan["sources"])
        job_id = uuid4().hex[:12]
        now = datetime.now().isoformat()
        request = {
            "sources": list(normalized_sources),
            "currency": currency,
            "timeout": timeout,
            "retry_count": retry_count,
            "cache_ttl_seconds": cache_ttl_seconds,
            "user_agent": user_agent,
            "throttle_seconds": throttle_seconds,
            "skinport_throttle_seconds": skinport_throttle_seconds,
            "steam_throttle_seconds": steam_throttle_seconds,
            "steam_max_workers": steam_max_workers,
            "batch_size": batch_size,
            "price_metric": price_metric,
            "rarities": [rarity.value for rarity in rarities],
            "collections": list(collections),
            "limit_market_hash_names": limit_market_hash_names,
            "full_sweep": bool(plan.get("full_sweep")),
            "replace_existing": replace_existing,
            "incremental_after_hours": incremental_after_hours,
            "steam_currency_code": steam_currency_code,
            "steam_country": steam_country,
        }
        status = {
            "job_id": job_id,
            "state": "queued",
            "created_at": now,
            "updated_at": now,
            "message": "Background refresh queued.",
            "request": request,
            "scope": {
                "scope_key": str(plan.get("scope_key") or ""),
                "total_market_hash_names": int(plan.get("total_market_hash_names", 0) or 0),
                "requested_market_hash_names_count": int(plan.get("requested_market_hash_names_count", 0) or 0),
                "full_sweep": bool(plan.get("full_sweep")),
                "coverage_summary": dict(plan.get("coverage_summary") or {}),
            },
            "sources": {
                source: {
                    "phase": "queued",
                    "requested_market_hash_names": int(plan["source_plans"][source]["requested_market_hash_names"]),
                    "batch_target_market_hash_names": int(plan["source_plans"][source].get("batch_target_market_hash_names", 0) or 0),
                    "pending_market_hash_names": int(plan["source_plans"][source]["pending_market_hash_names_count"]),
                    "completed_market_hash_names": 0,
                    "skipped_recent_market_hash_names": int(plan["source_plans"][source]["skipped_recent_market_hash_names"]),
                    "cache_hits": 0,
                    "cache_misses": 0,
                    "requests_made": 0,
                    "fetched_rows": 0,
                    "unavailable_market_hash_names": 0,
                    "recent_priority_market_hash_names": int(plan["source_plans"][source]["recent_priority_market_hash_names"]),
                    "cycle_cursor": int(plan["source_plans"][source].get("cycle_cursor", 0) or 0),
                    "sweep_progress_percent": float(plan["source_plans"][source].get("sweep_progress_percent", 0.0) or 0.0),
                    "completed_sweeps": int(plan["source_plans"][source].get("completed_sweeps", 0) or 0),
                    "last_sweep_completed_at": plan["source_plans"][source].get("last_sweep_completed_at"),
                    "last_scope_refresh_at": plan["source_plans"][source].get("last_scope_refresh_at"),
                }
                for source in normalized_sources
            },
        }
        self.store.save_refresh_job_status(job_id, status)

        command = [
            *_preferred_python_command(self.workspace_root),
            "-m",
            "cs_tradeup.cli.main",
            "run-refresh-job",
            "--job-id",
            job_id,
        ]
        env = os.environ.copy()
        env["PYTHONPATH"] = _pythonpath_with_project(self.workspace_root, env.get("PYTHONPATH"))
        creationflags = 0
        for flag_name in ("DETACHED_PROCESS", "CREATE_NO_WINDOW"):
            creationflags |= int(getattr(subprocess, flag_name, 0))
        try:
            process = subprocess.Popen(
                command,
                cwd=self.workspace_root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except Exception as exc:
            failed = dict(status)
            failed["state"] = "failed"
            failed["updated_at"] = datetime.now().isoformat()
            failed["error"] = str(exc)
            failed["message"] = "Could not launch the background refresh worker."
            self.store.save_refresh_job_status(job_id, failed)
            raise RuntimeError(f"Could not start the background refresh worker: {exc}") from exc

        launched = dict(status)
        launched["pid"] = process.pid
        launched["message"] = "Background refresh started."
        launched["updated_at"] = datetime.now().isoformat()
        self.store.save_refresh_job_status(job_id, launched)
        return launched

    def run_refresh_prices_job(self, job_id: str) -> dict[str, object]:
        status = self.store.load_refresh_job_status(job_id)
        if status is None:
            raise RuntimeError(f"Refresh job {job_id} was not found.")
        request = status.get("request")
        if not isinstance(request, dict):
            raise RuntimeError(f"Refresh job {job_id} is missing its request payload.")

        update_lock = Lock()

        def save_snapshot(snapshot: dict[str, object]) -> None:
            self.store.save_refresh_job_status(job_id, snapshot)

        def cancel_requested() -> bool:
            current = self.store.load_refresh_job_status(job_id) or {}
            return bool(current.get("cancel_requested"))

        def update_status(mutator) -> dict[str, object]:
            with update_lock:
                current = self.store.load_refresh_job_status(job_id) or dict(status)
                updated = mutator(dict(current))
                updated["job_id"] = job_id
                updated["updated_at"] = datetime.now().isoformat()
                updated["queue_remaining"] = _remaining_refresh_queue(updated.get("sources"))
                save_snapshot(updated)
                return updated

        if cancel_requested():
            return update_status(
                lambda current: {
                    **current,
                    "state": "canceled",
                    "completed_at": datetime.now().isoformat(),
                    "message": "Background refresh canceled before it started.",
                }
            )

        update_status(
            lambda current: {
                **current,
                "state": "running",
                "started_at": datetime.now().isoformat(),
                "message": "Refreshing stored prices in the background.",
            }
        )

        def on_progress(update: dict[str, object]) -> None:
            source = str(update.get("source") or "")
            if not source:
                return

            def mutate(current: dict[str, object]) -> dict[str, object]:
                sources_state = dict(current.get("sources") or {})
                source_state = dict(sources_state.get(source) or {})
                source_state.update(
                    {
                        key: value
                        for key, value in update.items()
                        if key
                        not in {
                            "source",
                        }
                    }
                )
                source_state["phase"] = str(source_state.get("phase") or "fetching")
                sources_state[source] = source_state
                current["sources"] = sources_state
                if update.get("message"):
                    current["message"] = str(update["message"])
                return current

            update_status(mutate)
            if cancel_requested():
                raise RefreshCancelledError("Background refresh canceled by user request.")

        try:
            report = self.refresh_prices(
                sources=tuple(str(value) for value in request.get("sources", [])),
                currency=str(request.get("currency", "EUR")),
                timeout=float(request.get("timeout", 30.0)),
                retry_count=int(request.get("retry_count", 2)),
                cache_ttl_seconds=int(request.get("cache_ttl_seconds", 300)),
                user_agent=str(request.get("user_agent", "cs-tradeup-analyzer/0.1")),
                throttle_seconds=float(request.get("throttle_seconds", 40.0)),
                skinport_throttle_seconds=request.get("skinport_throttle_seconds"),
                steam_throttle_seconds=request.get("steam_throttle_seconds"),
                steam_max_workers=None if request.get("steam_max_workers") in (None, "") else int(request.get("steam_max_workers")),
                batch_size=int(request.get("batch_size", 100)),
                price_metric=str(request.get("price_metric", "last_7_days.median")),
                rarities=tuple(Rarity(value) for value in request.get("rarities", [])),
                collections=tuple(str(value) for value in request.get("collections", [])),
                limit_market_hash_names=request.get("limit_market_hash_names"),
                replace_existing=bool(request.get("replace_existing", False)),
                incremental_after_hours=request.get("incremental_after_hours"),
                steam_currency_code=int(request.get("steam_currency_code", 3)),
                steam_country=str(request.get("steam_country", "SE")),
                progress_callback=on_progress,
            )
        except RefreshCancelledError:
            return update_status(
                lambda current: {
                    **current,
                    "state": "canceled",
                    "completed_at": datetime.now().isoformat(),
                    "message": "Background refresh canceled.",
                }
            )
        except Exception as exc:
            return update_status(
                lambda current: {
                    **current,
                    "state": "failed",
                    "error": str(exc),
                    "completed_at": datetime.now().isoformat(),
                    "message": "Background refresh failed.",
                }
            )

        def finalize(current: dict[str, object]) -> dict[str, object]:
            sources_state = dict(current.get("sources") or {})
            for summary in report.summaries:
                source_state = dict(sources_state.get(summary.source) or {})
                source_state.update(asdict(summary))
                source_state["phase"] = "completed" if summary.error is None else "failed"
                sources_state[summary.source] = source_state
            current["sources"] = sources_state
            current["state"] = "completed"
            current["completed_at"] = datetime.now().isoformat()
            current["duration_seconds"] = report.duration_seconds
            current["refreshed_rows"] = len(report.entries)
            current["message"] = "Background refresh finished."
            scope = dict(current.get("scope") or {})
            scope["last_completed_at"] = current["completed_at"]
            current["scope"] = scope
            return current
        final_status = update_status(finalize)
        refreshed_scope = self.refresh_scope_report(
            sources=tuple(str(value) for value in request.get("sources", [])),
            currency=str(request.get("currency", "EUR")),
            rarities=tuple(Rarity(value) for value in request.get("rarities", [])),
            collections=tuple(str(value) for value in request.get("collections", [])),
            limit_market_hash_names=request.get("limit_market_hash_names"),
        )
        final_status["scope"] = {
            **dict(final_status.get("scope") or {}),
            "coverage_summary": refreshed_scope,
        }
        self.store.save_refresh_job_status(job_id, final_status)
        return self.refresh_job_status(job_id) or final_status

    def validate_data(self) -> list[str]:
        skins = self._load_active_skins()
        prices = self.store.load_prices()
        issues: list[str] = list(validate_price_data(skins, prices).errors)
        if not skins:
            issues.append("No skins loaded.")
        if not prices:
            issues.append("No prices loaded.")
        return issues

    def validate_price_report(self, *, stale_after_hours: int = 24, thin_quantity_threshold: int = 2) -> PriceDataValidationReport:
        skins = self._load_active_skins()
        prices = self.store.load_prices()
        config = PriceCleaningConfig(max_price_age_hours=stale_after_hours, thin_quantity_threshold=thin_quantity_threshold)
        return validate_price_data(
            skins,
            prices,
            stale_after_hours=stale_after_hours,
            thin_quantity_threshold=thin_quantity_threshold,
            source_max_price_age_hours=config.source_max_price_age_hours,
            strict_global_age=config.strict_global_age,
        )

    def diagnose_scan(self, options: ScanOptions) -> ScanDiagnostics:
        skins = self._load_active_skins()
        raw_prices = self.store.load_prices()
        if not skins or not raw_prices:
            return build_scan_diagnostics(
                skins=skins,
                raw_prices=raw_prices,
                cleaned_dataset=None,
                raw_candidate_contracts=0,
                raw_results=[],
                assessed_results=[],
                pre_display_results=[],
                final_results=[],
                selection_summary=ScanSelectionSummary(
                    raw_candidate_contracts=0,
                    pre_display_candidates=0,
                    exact_duplicates_removed=0,
                    near_duplicates_removed=0,
                ),
                options=options,
            )
        cleaned_dataset = validate_and_clean_prices(
            skins,
            raw_prices,
            config=PriceCleaningConfig(
                aggregation=options.aggregation,
                require_full_wear=options.require_full_wear,
                max_price_age_hours=options.max_price_age_hours,
                thin_quantity_threshold=options.thin_quantity_threshold,
                outlier_threshold=options.outlier_threshold,
                source_weights=options.source_weights or {},
                source_max_price_age_hours=options.source_max_price_age_hours,
                strict_global_age=options.strict_global_age,
            ),
        )
        provider = InMemoryPriceProvider(cleaned_dataset.cleaned_entries)
        engine = TradeUpEngine(skins, provider)
        scanner = OpportunityScanner(engine)
        fee_config = FeeConfig.steam_like() if options.steam_fee else FeeConfig(rate=options.fee_rate)
        strategy = _price_selection_strategy_from_options(options)
        candidate_contracts = scanner.generate_candidates(
            strategy=strategy,
            filters=ScannerFilters(
                budget_cap=options.budget_cap,
                rarity=options.rarity,
                target_rarity=options.target_rarity,
                collection=options.collection,
                mode=options.mode,
            ),
            max_combinations_per_rarity=options.max_combinations_per_rarity,
        )
        raw_results = scanner.evaluate_candidates(candidate_contracts, strategy=strategy, fee_config=fee_config)
        assessed_results = assess_tradeup_quality_batch(
            rank_tradeups(raw_results, options.rank_by),
            skins,
            cleaned_dataset.cleaned_entries,
            stale_after_hours=options.max_price_age_hours or options.stale_after_hours,
            thin_quantity_threshold=options.thin_quantity_threshold,
        )
        pre_display_results = _apply_scan_result_filters(assessed_results, options)
        final_results, selection_summary = _collapse_similar_tradeups(pre_display_results, metric=options.rank_by)
        selection_summary = ScanSelectionSummary(
            raw_candidate_contracts=len(candidate_contracts),
            pre_display_candidates=selection_summary.pre_display_candidates,
            exact_duplicates_removed=selection_summary.exact_duplicates_removed,
            near_duplicates_removed=selection_summary.near_duplicates_removed,
            most_repeated_input_skins=selection_summary.most_repeated_input_skins,
            most_repeated_collections=selection_summary.most_repeated_collections,
            kept_reasons=selection_summary.kept_reasons,
        )
        final_results = rank_tradeups(final_results, options.rank_by)
        return build_scan_diagnostics(
            skins=skins,
            raw_prices=raw_prices,
            cleaned_dataset=cleaned_dataset,
            raw_candidate_contracts=len(candidate_contracts),
            raw_results=raw_results,
            assessed_results=assessed_results,
            pre_display_results=pre_display_results,
            final_results=final_results,
            selection_summary=selection_summary,
            options=options,
        )

    def scan_tradeups(self, options: ScanOptions) -> ScanRun:
        started_at = perf_counter()
        skins = self._load_active_skins()
        if not skins:
            raise RuntimeError(
                f"No metadata loaded. Add a metadata file at {self.metadata_path} or run the load-metadata command first."
            )
        raw_prices = self.store.load_prices()
        load_duration = perf_counter() - started_at
        clean_started = perf_counter()
        cleaned_dataset = validate_and_clean_prices(
            skins,
            raw_prices,
            config=PriceCleaningConfig(
                aggregation=options.aggregation,
                require_full_wear=options.require_full_wear,
                max_price_age_hours=options.max_price_age_hours,
                thin_quantity_threshold=options.thin_quantity_threshold,
                outlier_threshold=options.outlier_threshold,
                source_weights=options.source_weights or {},
            ),
        )
        clean_duration = perf_counter() - clean_started
        strategy = _price_selection_strategy_from_options(options)
        provider = InMemoryPriceProvider(cleaned_dataset.cleaned_entries)
        engine = TradeUpEngine(skins, provider)
        scanner = OpportunityScanner(engine)
        fee_config = FeeConfig.steam_like() if options.steam_fee else FeeConfig(rate=options.fee_rate)
        scan_started = perf_counter()
        candidate_contracts = scanner.generate_candidates(
            strategy=strategy,
            filters=ScannerFilters(
                budget_cap=options.budget_cap,
                rarity=options.rarity,
                target_rarity=options.target_rarity,
                collection=options.collection,
                mode=options.mode,
            ),
            max_combinations_per_rarity=options.max_combinations_per_rarity,
        )
        raw_results = scanner.evaluate_candidates(candidate_contracts, strategy=strategy, fee_config=fee_config)
        scan_duration = perf_counter() - scan_started
        validation_started = perf_counter()
        freshness_config = PriceCleaningConfig(
            aggregation=options.aggregation,
            require_full_wear=options.require_full_wear,
            max_price_age_hours=options.max_price_age_hours,
            thin_quantity_threshold=options.thin_quantity_threshold,
            outlier_threshold=options.outlier_threshold,
            source_weights=options.source_weights or {},
            source_max_price_age_hours=options.source_max_price_age_hours,
            strict_global_age=options.strict_global_age,
        )
        price_validation = validate_price_data(
            skins,
            cleaned_dataset.cleaned_entries,
            stale_after_hours=options.max_price_age_hours or options.stale_after_hours,
            thin_quantity_threshold=options.thin_quantity_threshold,
            source_max_price_age_hours=freshness_config.source_max_price_age_hours,
            strict_global_age=freshness_config.strict_global_age,
        )
        ranked_results = rank_tradeups(raw_results, options.rank_by)
        assessed_results = assess_tradeup_quality_batch(
            ranked_results,
            skins,
            cleaned_dataset.cleaned_entries,
            stale_after_hours=options.max_price_age_hours or options.stale_after_hours,
            thin_quantity_threshold=options.thin_quantity_threshold,
            source_max_price_age_hours=freshness_config.source_max_price_age_hours,
            strict_global_age=freshness_config.strict_global_age,
        )
        validation_duration = perf_counter() - validation_started
        quality_filtered_results = _apply_scan_result_filters(assessed_results, options)
        high_confidence_count = sum(1 for result in quality_filtered_results if result.confidence_level == "high")
        final_results, selection_summary = _collapse_similar_tradeups(quality_filtered_results, metric=options.rank_by)
        selection_summary = ScanSelectionSummary(
            raw_candidate_contracts=len(candidate_contracts),
            pre_display_candidates=selection_summary.pre_display_candidates,
            exact_duplicates_removed=selection_summary.exact_duplicates_removed,
            near_duplicates_removed=selection_summary.near_duplicates_removed,
            most_repeated_input_skins=selection_summary.most_repeated_input_skins,
            most_repeated_collections=selection_summary.most_repeated_collections,
            kept_reasons=selection_summary.kept_reasons,
        )
        final_results = rank_tradeups(final_results, options.rank_by)
        quality_summary = ScanQualitySummary(
            total_trades_found=len(ranked_results),
            high_confidence_trades=high_confidence_count,
            filtered_trades=len(ranked_results) - len(final_results),
        )
        math_validation_started = perf_counter()
        scan_validation = validate_scan_results(
            final_results,
            skins=skins,
            fee_config=fee_config,
            stale_after_hours=options.max_price_age_hours or options.stale_after_hours,
            thin_quantity_threshold=options.thin_quantity_threshold,
        )
        verified_results = [
            result
            for index, result in enumerate(final_results)
            if index not in set(scan_validation.flagged_indexes)
        ]
        math_validation_duration = perf_counter() - math_validation_started
        diagnostics = build_scan_diagnostics(
            skins=skins,
            raw_prices=raw_prices,
            cleaned_dataset=cleaned_dataset,
            raw_candidate_contracts=len(candidate_contracts),
            raw_results=ranked_results,
            assessed_results=assessed_results,
            pre_display_results=quality_filtered_results,
            final_results=verified_results,
            selection_summary=selection_summary,
            options=options,
        )
        performance = {
            "total_duration_seconds": round(perf_counter() - started_at, 4),
            "load_duration_seconds": round(load_duration, 4),
            "clean_duration_seconds": round(clean_duration, 4),
            "scan_duration_seconds": round(scan_duration, 4),
            "validation_duration_seconds": round(validation_duration, 4),
            "math_verification_duration_seconds": round(math_validation_duration, 4),
            "collections_scanned": len({skin.output_group_key or skin.collection for skin in skins}),
            "prices_loaded": len(raw_prices),
            "prices_usable": cleaned_dataset.summary.valid_rows,
            "candidate_contracts_generated": len(candidate_contracts),
            "candidate_tradeups_generated": len(ranked_results),
            "exact_duplicates_removed": selection_summary.exact_duplicates_removed,
            "near_duplicates_removed": selection_summary.near_duplicates_removed,
            "verified_results": scan_validation.verified_results,
            "flagged_results": scan_validation.flagged_results,
        }
        report = build_scan_report(
            generated_at=datetime.now().isoformat(),
            options={
                "aggregation": options.aggregation.value,
                "fee_rate": options.fee_rate,
                "steam_fee": options.steam_fee,
                "budget_cap": options.budget_cap,
                "rarity": options.rarity.value if options.rarity else None,
                "target_rarity": options.target_rarity.value if options.target_rarity else None,
                "collection": options.collection,
                "wear_targets": [wear.value for wear in options.wear_targets],
                "min_chance_to_profit": options.min_chance_to_profit,
                "min_ev": options.min_ev,
                "min_roi_percent": options.min_roi_percent,
                "max_worst_case_loss": options.max_worst_case_loss,
                "rank_by": options.rank_by,
                "mode": options.mode,
                "max_combinations_per_rarity": options.max_combinations_per_rarity,
                "stale_after_hours": options.stale_after_hours,
                "max_price_age_hours": options.max_price_age_hours,
                "thin_quantity_threshold": options.thin_quantity_threshold,
                "require_full_wear": options.require_full_wear,
                "outlier_threshold": options.outlier_threshold,
                "only_high_confidence": options.only_high_confidence,
                "min_confidence_score": options.min_confidence_score,
                "performance": performance,
            },
            quality_summary=quality_summary,
            price_validation=price_validation,
            scan_validation=scan_validation,
            results=verified_results,
            diagnostics=diagnostics,
        )
        self.store.save_recent_scan_targets(_recent_scan_market_hash_names(verified_results or ranked_results))
        return ScanRun(
            results=verified_results,
            price_validation=price_validation,
            scan_validation=scan_validation,
            quality_summary=quality_summary,
            report=report,
            diagnostics=diagnostics,
            performance=performance,
        )

    def metadata_health(self) -> dict[str, object]:
        if not self.metadata_path.exists():
            return {
                "loaded": False,
                "message": f"Metadata file not found at {self.metadata_path}",
            }
        report = self.validate_metadata()
        return {
            "loaded": True,
            "path": str(self.metadata_path),
            "total_skins": report.total_skins,
            "tradeup_eligible_skins": report.tradeup_eligible_skins,
            "collections_loaded": report.collections_loaded,
            "rarity_transitions_loaded": report.rarity_transitions_loaded,
            "validation_error_count": len(report.validation_errors),
            "missing_mapping_count": len(report.missing_mappings),
            "validation_errors": list(report.validation_errors),
            "missing_mappings": list(report.missing_mappings),
        }

    def export_results(self, path: str | Path, results: list[TradeUpResult]) -> None:
        export_results(path, results)

    def export_report(self, path: str | Path, report: ScanReport) -> None:
        export_scan_report(path, report)

    def _load_active_skins(self) -> list:
        if self.metadata_path.exists():
            return _load_cached_metadata(self.metadata_path, self.metadata_path.stat().st_mtime_ns)
        return self.store.load_skins()

    def _refresh_skinport_prices_subprocess(
        self,
        *,
        currency: str,
        timeout: float,
        retry_count: int,
        cache_ttl_seconds: int,
        user_agent: str,
        throttle_seconds: float,
        batch_size: int,
        price_metric: str,
        rarities: tuple[Rarity, ...],
        collections: tuple[str, ...],
        limit_market_hash_names: int | None,
        replace_existing: bool,
    ) -> list:
        current_python = Path(sys.executable).resolve()
        venv_python = self.workspace_root / ".venv" / "Scripts" / "python.exe"
        if not venv_python.exists() or venv_python.resolve() == current_python:
            raise RuntimeError(
                "Skinport requires Brotli-compressed responses. Install the updated project dependencies "
                "and restart the app with the repo venv Python."
            )
        preferred_command = [str(venv_python)]
        before_rows = [entry for entry in self.store.load_prices() if entry.source == "skinport" and entry.currency == currency]
        before_latest = max((ensure_utc(entry.timestamp) for entry in before_rows), default=None)
        command = [
            *preferred_command,
            "-m",
            "cs_tradeup.cli.main",
            "refresh-skinport-prices",
            "--currency",
            currency,
            "--timeout",
            str(timeout),
            "--retry-count",
            str(retry_count),
            "--cache-ttl",
            str(cache_ttl_seconds),
            "--user-agent",
            user_agent,
            "--throttle-seconds",
            str(throttle_seconds),
            "--batch-size",
            str(batch_size),
            "--price-metric",
            price_metric,
        ]
        for rarity in rarities:
            command.extend(["--rarity", rarity.value])
        for collection in collections:
            command.extend(["--collection", collection])
        if limit_market_hash_names is not None:
            command.extend(["--limit-market-hash-names", str(limit_market_hash_names)])
        if replace_existing:
            command.append("--replace-existing")
        env = os.environ.copy()
        env["PYTHONPATH"] = _pythonpath_with_project(self.workspace_root, env.get("PYTHONPATH"))
        result = subprocess.run(
            command,
            cwd=self.workspace_root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(_summarize_refresh_subprocess_error(result.stderr, result.stdout))
        after_rows = [entry for entry in self.store.load_prices() if entry.source == "skinport" and entry.currency == currency]
        if replace_existing or before_latest is None:
            return after_rows
        new_rows = [entry for entry in after_rows if ensure_utc(entry.timestamp) > before_latest]
        return new_rows or after_rows


def _expand_refresh_rarities(rarities: tuple[Rarity, ...]) -> tuple[Rarity, ...]:
    expanded: list[Rarity] = []
    seen: set[Rarity] = set()
    for rarity in rarities:
        if rarity not in seen:
            expanded.append(rarity)
            seen.add(rarity)
        next_rarity = rarity.next_tradeup_rarity()
        if next_rarity is not None and next_rarity not in seen:
            expanded.append(next_rarity)
            seen.add(next_rarity)
    return tuple(expanded)


def _summarize_refresh_subprocess_error(stderr: str, stdout: str) -> str:
    combined = (stderr or stdout or "").strip()
    if not combined:
        return "Skinport refresh subprocess failed."
    lines = [line.strip() for line in combined.splitlines() if line.strip()]
    for line in reversed(lines):
        if line.startswith(("RuntimeError:", "urllib.error.", "TimeoutError:", "Exception:")):
            return line
    return lines[-1]


def _select_refresh_skins(
    skins: list,
    *,
    rarities: tuple[Rarity, ...],
    collections: tuple[str, ...],
) -> tuple[list, tuple[Rarity, ...]]:
    if collections:
        allowed = set(collections)
        # Collection-targeted refreshes should pull the full collection so inputs
        # and future outputs stay in sync instead of only refreshing one tier.
        return [skin for skin in skins if skin.collection in allowed], ()

    expanded_rarities = _expand_refresh_rarities(rarities)
    if expanded_rarities:
        skins = [skin for skin in skins if skin.rarity in expanded_rarities]
    return skins, expanded_rarities


def _limit_market_hash_names_with_rarity_coverage(
    skins: list,
    *,
    rarities: tuple[Rarity, ...],
    limit_market_hash_names: int | None,
) -> list[str]:
    market_hash_names = _order_market_hash_names_with_rarity_coverage(
        skins,
        rarities=rarities,
    )
    if limit_market_hash_names is None or limit_market_hash_names >= len(market_hash_names):
        return market_hash_names
    return market_hash_names[:limit_market_hash_names]


def _order_market_hash_names_with_rarity_coverage(
    skins: list,
    *,
    rarities: tuple[Rarity, ...],
) -> list[str]:
    market_hash_names = market_hash_names_for_skins(skins)
    if not rarities:
        return market_hash_names

    buckets: list[list[str]] = []
    for rarity in rarities:
        rarity_skins = [skin for skin in skins if skin.rarity == rarity]
        if rarity_skins:
            buckets.append(market_hash_names_for_skins(rarity_skins))

    if not buckets:
        return market_hash_names

    selected: list[str] = []
    bucket_indexes = [0] * len(buckets)
    while True:
        progressed = False
        for bucket_index, bucket in enumerate(buckets):
            next_index = bucket_indexes[bucket_index]
            if next_index >= len(bucket):
                continue
            selected.append(bucket[next_index])
            bucket_indexes[bucket_index] += 1
            progressed = True
        if not progressed:
            break
    return selected


def _refresh_scope_key(
    *,
    currency: str,
    rarities: tuple[Rarity, ...],
    collections: tuple[str, ...],
    explicit_market_hash_names: tuple[str, ...] | list[str] = (),
) -> str:
    payload = {
        "currency": currency,
        "rarities": [rarity.value for rarity in rarities],
        "collections": list(collections),
        "explicit_market_hash_names": list(explicit_market_hash_names),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _rotate_market_hash_names(market_hash_names: list[str], offset: int) -> list[str]:
    if not market_hash_names:
        return []
    safe_offset = offset % len(market_hash_names)
    if safe_offset == 0:
        return list(market_hash_names)
    return list(market_hash_names[safe_offset:]) + list(market_hash_names[:safe_offset])


def _refresh_cycle_row(
    refresh_cycle_state: dict[str, object],
    *,
    source: str,
    scope_key: str,
    total_targets: int,
) -> dict[str, object]:
    scopes = refresh_cycle_state.get("scopes") if isinstance(refresh_cycle_state.get("scopes"), dict) else {}
    scope_state = scopes.get(scope_key) if isinstance(scopes, dict) else {}
    source_state = scope_state.get(_source_family_name(source)) if isinstance(scope_state, dict) else {}
    cursor = int(source_state.get("cursor", 0) or 0) if isinstance(source_state, dict) else 0
    if total_targets > 0:
        cursor %= total_targets
        progress_percent = round((cursor / total_targets) * 100.0, 2)
    else:
        progress_percent = 100.0
    return {
        "cursor": cursor,
        "progress_percent": progress_percent,
        "completed_sweeps": int(source_state.get("completed_sweeps", 0) or 0) if isinstance(source_state, dict) else 0,
        "last_sweep_completed_at": source_state.get("last_sweep_completed_at") if isinstance(source_state, dict) else None,
        "last_scope_refresh_at": source_state.get("last_scope_refresh_at") if isinstance(source_state, dict) else None,
    }


def _build_refresh_scope_summary(
    *,
    market_hash_names: list[str],
    existing_prices: list,
    sources: tuple[str, ...],
    currency: str,
    requested_market_hash_names_count: int,
    coverage_state: dict[str, object] | None = None,
    scope_key: str | None = None,
) -> dict[str, object]:
    normalized_sources = tuple(dict.fromkeys(_source_family_name(source) for source in sources if source))
    freshness_config = PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False)
    latest_by_source: dict[str, dict[str, object]] = defaultdict(dict)
    for entry in existing_prices:
        if entry.currency != currency:
            continue
        source_family = _source_family_name(entry.source)
        if normalized_sources and source_family not in normalized_sources:
            continue
        key = entry.market_hash_name or f"{entry.full_name} ({entry.wear.value})"
        current = latest_by_source[source_family].get(key)
        if current is None or ensure_utc(entry.timestamp) > ensure_utc(current.timestamp):
            latest_by_source[source_family][key] = entry

    total_targets = len(market_hash_names)
    fresh_targets = 0
    stale_targets = 0
    missing_targets = 0
    source_rows: dict[str, dict[str, object]] = {}
    for source in normalized_sources:
        fresh_count = 0
        stale_count = 0
        latest_rows = latest_by_source.get(source, {})
        for market_hash_name in market_hash_names:
            entry = latest_rows.get(market_hash_name)
            if entry is None:
                continue
            if is_price_entry_stale(entry, config=freshness_config):
                stale_count += 1
            else:
                fresh_count += 1
        cycle_row = _refresh_cycle_row(
            coverage_state or {},
            source=source,
            scope_key=scope_key or "",
            total_targets=total_targets,
        )
        source_rows[source] = {
            "fresh_targets": fresh_count,
            "stale_targets": stale_count,
            "missing_targets": max(total_targets - fresh_count - stale_count, 0),
            "usable_coverage_percent": round((fresh_count / total_targets) * 100.0, 2) if total_targets else 100.0,
            **cycle_row,
        }

    for market_hash_name in market_hash_names:
        fresh_found = False
        stale_found = False
        for source in normalized_sources:
            entry = latest_by_source.get(source, {}).get(market_hash_name)
            if entry is None:
                continue
            if is_price_entry_stale(entry, config=freshness_config):
                stale_found = True
            else:
                fresh_found = True
                break
        if fresh_found:
            fresh_targets += 1
        elif stale_found:
            stale_targets += 1
        else:
            missing_targets += 1

    requested_count = min(max(int(requested_market_hash_names_count), 0), total_targets)
    estimated_runs_to_full_sweep = 0 if requested_count <= 0 else (total_targets + requested_count - 1) // requested_count
    return {
        "total_targets": total_targets,
        "requested_market_hash_names_count": requested_count,
        "full_sweep": total_targets > 0 and requested_count >= total_targets,
        "requested_scope_percent": round((requested_count / total_targets) * 100.0, 2) if total_targets else 100.0,
        "fresh_targets": fresh_targets,
        "stale_targets": stale_targets,
        "missing_targets": missing_targets,
        "usable_coverage_percent": round((fresh_targets / total_targets) * 100.0, 2) if total_targets else 100.0,
        "estimated_runs_to_full_sweep": estimated_runs_to_full_sweep,
        "by_source": source_rows,
    }


def _advance_refresh_cycle_state(
    store: DataStore,
    *,
    scope: dict[str, object],
    sources_state: dict[str, object],
    completed_at: str,
) -> None:
    scope_key = str(scope.get("scope_key") or "").strip()
    total_targets = int(scope.get("total_market_hash_names", 0) or 0)
    if not scope_key or total_targets <= 0:
        return
    state = store.load_refresh_coverage_state() or {}
    scopes = dict(state.get("scopes") or {})
    scope_state = dict(scopes.get(scope_key) or {})
    for source, source_state in sources_state.items():
        if not isinstance(source_state, dict):
            continue
        completed = int(source_state.get("completed_market_hash_names", 0) or 0)
        requested = int(source_state.get("requested_market_hash_names", 0) or 0)
        pending = int(source_state.get("pending_market_hash_names", 0) or 0)
        processed = max(completed, min(requested, pending))
        if processed <= 0:
            continue
        source_key = _source_family_name(source)
        current_row = dict(scope_state.get(source_key) or {})
        previous_cursor = int(current_row.get("cursor", 0) or 0) % total_targets
        absolute_position = previous_cursor + processed
        completed_sweeps = int(current_row.get("completed_sweeps", 0) or 0)
        last_sweep_completed_at = current_row.get("last_sweep_completed_at")
        if absolute_position >= total_targets:
            completed_sweeps += absolute_position // total_targets
            last_sweep_completed_at = completed_at
        new_cursor = absolute_position % total_targets
        scope_state[source_key] = {
            "cursor": new_cursor,
            "completed_sweeps": completed_sweeps,
            "last_sweep_completed_at": last_sweep_completed_at,
            "last_scope_refresh_at": completed_at,
            "last_requested_market_hash_names_count": requested,
            "last_processed_market_hash_names_count": processed,
            "total_targets": total_targets,
        }
    scopes[scope_key] = scope_state
    state["updated_at"] = completed_at
    state["scopes"] = scopes
    store.save_refresh_coverage_state(state)


def _price_selection_strategy_from_options(options: ScanOptions) -> PriceSelectionStrategy:
    source_priority = ()
    if options.source_weights:
        source_priority = tuple(
            name for name, _weight in sorted(options.source_weights.items(), key=lambda item: item[1], reverse=True)
        )
    return PriceSelectionStrategy(aggregation=options.aggregation, source_priority=source_priority)


def _source_family_name(source: str) -> str:
    lowered = source.lower()
    if lowered.startswith("steam"):
        return "steam"
    if lowered.startswith("skinport"):
        return "skinport"
    return lowered


def _build_coverage_report(
    *,
    skins: list,
    raw_prices: list,
    cleaned_dataset: ValidatedPriceDataset,
    reprocessed_summary: dict[str, object] | None,
    source_debug: dict[str, object],
    config: PriceCleaningConfig,
) -> dict[str, object]:
    known_by_name = {skin.full_name: skin for skin in skins}
    input_eligible = [
        skin
        for skin in skins
        if skin.tradeup_eligible and skin.normal_compatible and not skin.souvenir_compatible
    ]
    input_eligible_names = {skin.full_name for skin in input_eligible}
    normal_catalog = [skin for skin in skins if skin.normal_compatible and not skin.souvenir_compatible]
    raw_matched = [entry for entry in raw_prices if entry.full_name in known_by_name and not entry.souvenir]
    raw_by_name: dict[str, list] = defaultdict(list)
    cleaned_by_name: dict[str, list] = defaultdict(list)
    fresh_by_name: dict[str, list] = defaultdict(list)
    stale_by_name: dict[str, list] = defaultdict(list)
    for entry in raw_matched:
        raw_by_name[entry.full_name].append(entry)
        if is_price_entry_stale(entry, config=config):
            stale_by_name[entry.full_name].append(entry)
        else:
            fresh_by_name[entry.full_name].append(entry)
    for entry in cleaned_dataset.cleaned_entries:
        cleaned_by_name[entry.full_name].append(entry)

    tier_rows, collection_rows = _coverage_transition_rows(
        normal_catalog,
        raw_by_name,
        cleaned_by_name,
        fresh_by_name,
        stale_by_name,
    )
    missing_wear_counts = _missing_wear_counts(input_eligible, cleaned_dataset.cleaned_entries)
    priority_targets = _build_priority_target_rows(
        normal_catalog,
        raw_by_name,
        cleaned_by_name,
        collection_rows,
    )

    usable_skin_names = {entry.full_name for entry in cleaned_dataset.cleaned_entries if entry.full_name in input_eligible_names}
    raw_skin_names = {entry.full_name for entry in raw_matched if entry.full_name in input_eligible_names}
    ready_collection_groups = {
        row["collection_group"]
        for row in collection_rows
        if row["status"] == "Ready"
    }
    return {
        "global": {
            "total_tradeup_eligible_skins": len(input_eligible),
            "raw_matched_skins": len(raw_skin_names),
            "usable_priced_skins": len(usable_skin_names),
            "missing_tradeup_eligible_skins": max(len(input_eligible) - len(usable_skin_names), 0),
            "usable_coverage_percent": round((len(usable_skin_names) / len(input_eligible) * 100.0), 2) if input_eligible else 0.0,
            "ready_collection_groups": len(ready_collection_groups),
            "almost_ready_collection_groups": sum(1 for row in collection_rows if row["status"] == "Almost ready"),
            "blocked_collection_groups": sum(1 for row in collection_rows if row["status"] == "Blocked"),
        },
        "pipeline": {
            "fetched_rows_by_source": _refresh_source_fetched_rows(raw_prices),
            "stored_rows": len(raw_prices),
            "fresh_rows": sum(len(entries) for entries in fresh_by_name.values()),
            "stale_rows": sum(len(entries) for entries in stale_by_name.values()),
            "parsed_rows": 0 if reprocessed_summary is None else int(reprocessed_summary.get("produced_rows", 0)),
            "matched_rows": 0 if reprocessed_summary is None else int(reprocessed_summary.get("matched_rows", 0)),
            "unmatched_rows": 0 if reprocessed_summary is None else int(reprocessed_summary.get("unmatched_rows", 0)),
            "skipped_rows": 0 if reprocessed_summary is None else int(reprocessed_summary.get("skipped_rows", 0)),
            "usable_rows": cleaned_dataset.summary.valid_rows,
            "rejected_rows": cleaned_dataset.summary.rejected_rows,
            "rejected_reason_counts": cleaned_dataset.summary.rejected_reason_counts,
            "skipped_reason_counts": {} if reprocessed_summary is None else dict(reprocessed_summary.get("skipped_reason_counts", {})),
        },
        "tier_coverage": tier_rows,
        "collection_coverage": collection_rows,
        "source_coverage": {
            "steam_only_count": len(source_debug.get("only_steam", [])),
            "skinport_only_count": len(source_debug.get("only_skinport", [])),
            "combined_count": len(source_debug.get("both_sources", [])),
            "fallback_to_skinport_count": int(source_debug.get("fallback_to_skinport_count", 0) or 0),
            "steam_primary_count": int(source_debug.get("steam_primary_count", 0) or 0),
            "usable_price_rows": int(source_debug.get("usable_price_rows", 0) or 0),
        },
        "freshness": _build_freshness_report(raw_prices, cleaned_dataset, config=config),
        "wear_coverage": missing_wear_counts,
        "priority_targets": priority_targets,
    }


def _refresh_source_fetched_rows(raw_prices: list) -> dict[str, int]:
    return dict(Counter(_source_family_name(entry.source) for entry in raw_prices))


def _coverage_transition_rows(
    skins: list,
    raw_by_name: dict[str, list],
    cleaned_by_name: dict[str, list],
    fresh_by_name: dict[str, list],
    stale_by_name: dict[str, list],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    by_group_rarity: dict[tuple[str, Rarity], list] = defaultdict(list)
    for skin in skins:
        by_group_rarity[(skin.output_group_key or skin.collection, skin.rarity)].append(skin)

    collection_rows: list[dict[str, object]] = []
    tier_rollup: dict[tuple[str, str], dict[str, object]] = {}
    for (group_key, input_rarity), input_skins in sorted(by_group_rarity.items(), key=lambda item: (item[0][0], item[0][1].value)):
        output_rarity = input_rarity.next_tradeup_rarity()
        if output_rarity is None:
            continue
        output_skins = by_group_rarity.get((group_key, output_rarity), [])
        if not output_skins:
            continue
        priced_inputs = sum(1 for skin in input_skins if cleaned_by_name.get(skin.full_name))
        priced_outputs = sum(1 for skin in output_skins if cleaned_by_name.get(skin.full_name))
        raw_inputs = sum(1 for skin in input_skins if raw_by_name.get(skin.full_name))
        raw_outputs = sum(1 for skin in output_skins if raw_by_name.get(skin.full_name))
        fresh_inputs = sum(1 for skin in input_skins if fresh_by_name.get(skin.full_name))
        fresh_outputs = sum(1 for skin in output_skins if fresh_by_name.get(skin.full_name))
        stale_inputs = sum(
            1 for skin in input_skins if stale_by_name.get(skin.full_name) and not cleaned_by_name.get(skin.full_name)
        )
        stale_outputs = sum(
            1 for skin in output_skins if stale_by_name.get(skin.full_name) and not cleaned_by_name.get(skin.full_name)
        )
        missing_input_count = len(input_skins) - priced_inputs
        missing_output_count = len(output_skins) - priced_outputs
        missing_wear_count = sum(
            max(len(valid_wears_for_skin(skin)) - len({entry.wear for entry in cleaned_by_name.get(skin.full_name, [])}), 0)
            for skin in [*input_skins, *output_skins]
            if cleaned_by_name.get(skin.full_name)
        )
        if priced_inputs and priced_outputs and missing_wear_count == 0:
            status = "Ready"
            reason = "Inputs and outputs have usable prices."
        elif priced_inputs and priced_outputs:
            status = "Almost ready"
            reason = "Usable prices exist, but wear coverage is still incomplete."
        elif priced_inputs == 0 and raw_inputs:
            status = "Blocked"
            reason = "Only stale or filtered input prices exist."
        elif priced_outputs == 0 and raw_outputs:
            status = "Blocked"
            reason = "Only stale or filtered output prices exist."
        elif priced_inputs == 0:
            status = "Blocked"
            reason = "Missing input prices."
        elif priced_outputs == 0:
            status = "Blocked"
            reason = "Missing output prices."
        elif (missing_input_count + missing_output_count) <= 2:
            status = "Almost ready"
            reason = "Only a small number of usable prices are still missing."
        else:
            status = "Blocked"
            reason = "Coverage is still too thin for this transition."

        input_blockers = tuple(
            skin.full_name
            for skin in input_skins
            if not cleaned_by_name.get(skin.full_name)
        )
        output_blockers = tuple(
            skin.full_name
            for skin in output_skins
            if not cleaned_by_name.get(skin.full_name)
        )
        row = {
            "collection_group": group_key,
            "collection": group_key,
            "input_rarity": input_rarity.value,
            "output_rarity": output_rarity.value,
            "total_inputs": len(input_skins),
            "priced_inputs": priced_inputs,
            "raw_inputs": raw_inputs,
            "fresh_inputs": fresh_inputs,
            "stale_inputs": stale_inputs,
            "total_outputs": len(output_skins),
            "priced_outputs": priced_outputs,
            "raw_outputs": raw_outputs,
            "fresh_outputs": fresh_outputs,
            "stale_outputs": stale_outputs,
            "missing_inputs": missing_input_count,
            "missing_outputs": missing_output_count,
            "missing_wear_prices": missing_wear_count,
            "status": status,
            "reason": reason,
            "blocked_by_stale_prices": "stale or filtered" in reason.lower(),
            "almost_ready": status == "Almost ready",
            "blocking_inputs": input_blockers[:8],
            "blocking_outputs": output_blockers[:8],
        }
        collection_rows.append(row)

        tier_key = (input_rarity.value, output_rarity.value)
        tier = tier_rollup.setdefault(
            tier_key,
            {
                "input_rarity": input_rarity.value,
                "output_rarity": output_rarity.value,
                "total_inputs": 0,
                "priced_inputs": 0,
                "fresh_inputs": 0,
                "stale_inputs": 0,
                "total_outputs": 0,
                "priced_outputs": 0,
                "fresh_outputs": 0,
                "stale_outputs": 0,
                "ready_collection_groups": 0,
                "almost_ready_collection_groups": 0,
                "blocked_collection_groups": 0,
                "missing_wear_prices": 0,
            },
        )
        tier["total_inputs"] += len(input_skins)
        tier["priced_inputs"] += priced_inputs
        tier["fresh_inputs"] += fresh_inputs
        tier["stale_inputs"] += stale_inputs
        tier["total_outputs"] += len(output_skins)
        tier["priced_outputs"] += priced_outputs
        tier["fresh_outputs"] += fresh_outputs
        tier["stale_outputs"] += stale_outputs
        tier["missing_wear_prices"] += missing_wear_count
        if status == "Ready":
            tier["ready_collection_groups"] += 1
        elif status == "Almost ready":
            tier["almost_ready_collection_groups"] += 1
        else:
            tier["blocked_collection_groups"] += 1

    tier_rows = []
    for row in tier_rollup.values():
        total_groups = row["ready_collection_groups"] + row["almost_ready_collection_groups"] + row["blocked_collection_groups"]
        row["readiness_percent"] = round((row["ready_collection_groups"] / total_groups * 100.0), 2) if total_groups else 0.0
        tier_rows.append(row)
    tier_rows.sort(key=lambda row: (row["input_rarity"], row["output_rarity"]))
    return tier_rows, collection_rows


def _missing_wear_counts(skins: list, cleaned_entries: list) -> dict[str, int]:
    available: dict[str, set[Wear]] = defaultdict(set)
    for entry in cleaned_entries:
        available[entry.full_name].add(entry.wear)
    counts = {wear.value: 0 for wear in Wear}
    for skin in skins:
        valid_wears = valid_wears_for_skin(skin)
        present = available.get(skin.full_name, set())
        for wear in valid_wears:
            if wear not in present:
                counts[wear.value] += 1
    return counts


def _build_priority_target_rows(
    skins: list,
    raw_by_name: dict[str, list],
    cleaned_by_name: dict[str, list],
    collection_rows: list[dict[str, object]],
    *,
    limit: int = 240,
) -> list[dict[str, object]]:
    skin_by_name = {skin.full_name: skin for skin in skins}
    targets: dict[str, dict[str, object]] = {}
    for row in collection_rows:
        closeness = 0.0
        total_possible = row["total_inputs"] + row["total_outputs"]
        if total_possible:
            closeness = (row["priced_inputs"] + row["priced_outputs"]) / total_possible
        for full_name in row["blocking_inputs"]:
            skin = skin_by_name.get(full_name)
            if skin is None:
                continue
            _add_priority_target(
                targets,
                skin=skin,
                raw_entries=raw_by_name.get(full_name, []),
                cleaned_entries=cleaned_by_name.get(full_name, []),
                score=int(420 + closeness * 100),
                reason=(
                    f"Stale or filtered input price is blocking {row['collection']} {row['input_rarity']} -> {row['output_rarity']}"
                    if row["raw_inputs"] and row["priced_inputs"] == 0
                    else f"Missing usable input price for {row['collection']} {row['input_rarity']} -> {row['output_rarity']}"
                ),
                limit_to_primary_wear=True,
            )
        for full_name in row["blocking_outputs"]:
            skin = skin_by_name.get(full_name)
            if skin is None:
                continue
            _add_priority_target(
                targets,
                skin=skin,
                raw_entries=raw_by_name.get(full_name, []),
                cleaned_entries=cleaned_by_name.get(full_name, []),
                score=int(360 + closeness * 100),
                reason=(
                    f"Stale or filtered output price is blocking {row['collection']} {row['input_rarity']} -> {row['output_rarity']}"
                    if row["raw_outputs"] and row["priced_outputs"] == 0
                    else f"Missing usable output price for {row['collection']} {row['input_rarity']} -> {row['output_rarity']}"
                ),
                limit_to_primary_wear=True,
            )
        if row["status"] != "Ready":
            continue
        related_names = [*row["blocking_inputs"], *row["blocking_outputs"]]
        for full_name in related_names:
            skin = skin_by_name.get(full_name)
            if skin is None:
                continue
            _add_priority_target(
                targets,
                skin=skin,
                raw_entries=raw_by_name.get(full_name, []),
                cleaned_entries=cleaned_by_name.get(full_name, []),
                score=int(220 + closeness * 80),
                reason=f"Missing wear coverage for {row['collection']}",
                limit_to_primary_wear=False,
            )

    sorted_rows = sorted(
        targets.values(),
        key=lambda row: (-int(row["score"]), str(row["market_hash_name"])),
    )
    return sorted_rows[:limit]


def _add_priority_target(
    targets: dict[str, dict[str, object]],
    *,
    skin,
    raw_entries: list,
    cleaned_entries: list,
    score: int,
    reason: str,
    limit_to_primary_wear: bool,
) -> None:
    raw_wears = {entry.wear for entry in raw_entries}
    cleaned_wears = {entry.wear for entry in cleaned_entries}
    valid_wears = tuple(wear for wear in _preferred_wear_order() if wear in valid_wears_for_skin(skin))
    candidate_wears = [wear for wear in valid_wears if wear not in cleaned_wears]
    if limit_to_primary_wear and candidate_wears:
        candidate_wears = candidate_wears[:1]
    for wear in candidate_wears:
        market_hash_name = market_hash_name_from_parts(skin.full_name, wear, stattrak=False, souvenir=False)
        bonus = 40 if wear not in raw_wears else 20
        target = targets.setdefault(
            market_hash_name,
            {
                "market_hash_name": market_hash_name,
                "skin": skin.full_name,
                "wear": wear.value,
                "score": 0,
                "reasons": [],
                "stale_blocker": False,
            },
        )
        target["score"] = max(int(target["score"]), int(score + bonus + _wear_priority_bonus(wear)))
        if reason not in target["reasons"]:
            target["reasons"].append(reason)
        if "stale or filtered" in reason.lower():
            target["stale_blocker"] = True


def _build_freshness_report(
    raw_prices: list,
    cleaned_dataset: ValidatedPriceDataset,
    *,
    config: PriceCleaningConfig,
) -> dict[str, object]:
    fresh_rows = 0
    stale_rows = 0
    by_source: dict[str, dict[str, object]] = defaultdict(lambda: {"fresh_rows": 0, "stale_rows": 0, "usable_rows": 0})
    for entry in raw_prices:
        source_family = _source_family_name(entry.source)
        row = by_source[source_family]
        if is_price_entry_stale(entry, config=config):
            stale_rows += 1
            row["stale_rows"] = int(row["stale_rows"]) + 1
        else:
            fresh_rows += 1
            row["fresh_rows"] = int(row["fresh_rows"]) + 1
        row["max_age_hours"] = effective_max_price_age_hours_for_source(entry.source, config)
    for entry in cleaned_dataset.cleaned_entries:
        source_family = _source_family_name(entry.source)
        by_source[source_family]["usable_rows"] = int(by_source[source_family]["usable_rows"]) + 1
    return {
        "stored_rows": len(raw_prices),
        "fresh_rows": fresh_rows,
        "stale_rows": stale_rows,
        "usable_rows": cleaned_dataset.summary.valid_rows,
        "by_source": {name: dict(values) for name, values in sorted(by_source.items())},
    }


def _preferred_wear_order() -> tuple[Wear, ...]:
    return (
        Wear.FIELD_TESTED,
        Wear.MINIMAL_WEAR,
        Wear.FACTORY_NEW,
        Wear.WELL_WORN,
        Wear.BATTLE_SCARRED,
    )


def _wear_priority_bonus(wear: Wear) -> int:
    bonuses = {
        Wear.FIELD_TESTED: 30,
        Wear.MINIMAL_WEAR: 24,
        Wear.FACTORY_NEW: 18,
        Wear.WELL_WORN: 12,
        Wear.BATTLE_SCARRED: 8,
    }
    return bonuses[wear]


def _build_coverage_priority_scores(
    *,
    skins: list,
    raw_prices: list,
    cleaned_entries: list,
    allowed_market_hash_names: set[str] | None = None,
) -> dict[str, int]:
    raw_by_name: dict[str, list] = defaultdict(list)
    cleaned_by_name: dict[str, list] = defaultdict(list)
    fresh_by_name: dict[str, list] = defaultdict(list)
    stale_by_name: dict[str, list] = defaultdict(list)
    freshness_config = PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False)
    for entry in raw_prices:
        raw_by_name[entry.full_name].append(entry)
        if is_price_entry_stale(entry, config=freshness_config):
            stale_by_name[entry.full_name].append(entry)
        else:
            fresh_by_name[entry.full_name].append(entry)
    for entry in cleaned_entries:
        cleaned_by_name[entry.full_name].append(entry)
    _tier_rows, collection_rows = _coverage_transition_rows(
        skins,
        raw_by_name,
        cleaned_by_name,
        fresh_by_name,
        stale_by_name,
    )
    rows = _build_priority_target_rows(skins, raw_by_name, cleaned_by_name, collection_rows, limit=500)
    priorities = {row["market_hash_name"]: int(row["score"]) for row in rows}
    if allowed_market_hash_names is None:
        return priorities
    return {name: score for name, score in priorities.items() if name in allowed_market_hash_names}


def _effective_refresh_throttle(
    source: str,
    *,
    default_throttle_seconds: float,
    skinport_throttle_seconds: float | None,
    steam_throttle_seconds: float | None,
) -> float:
    source_family = _source_family_name(source)
    if source_family == "skinport" and skinport_throttle_seconds is not None:
        return skinport_throttle_seconds
    if source_family == "steam" and steam_throttle_seconds is not None:
        return steam_throttle_seconds
    return default_throttle_seconds


def _prioritize_refresh_market_hash_names(
    source: str,
    market_hash_names: list[str],
    existing_prices: list,
    *,
    recent_market_hash_names: tuple[str, ...] = (),
    coverage_priorities: dict[str, int] | None = None,
) -> list[str]:
    if len(market_hash_names) <= 1:
        return list(market_hash_names)
    source_family = _source_family_name(source)
    recent_seen = set(recent_market_hash_names)
    input_order = {name: index for index, name in enumerate(market_hash_names)}
    source_timestamps: dict[str, datetime] = {}
    any_timestamps: dict[str, datetime] = {}
    for entry in existing_prices:
        name = entry.market_hash_name or f"{entry.full_name} ({entry.wear.value})"
        timestamp = ensure_utc(entry.timestamp).replace(tzinfo=None)
        current_any = any_timestamps.get(name)
        if current_any is None or timestamp > current_any:
            any_timestamps[name] = timestamp
        if _source_family_name(entry.source) != source_family:
            continue
        current_source = source_timestamps.get(name)
        if current_source is None or timestamp > current_source:
            source_timestamps[name] = timestamp

    def priority_group(name: str) -> int:
        if name not in source_timestamps and name in any_timestamps:
            return 0
        if name in source_timestamps:
            return 1
        return 2

    return sorted(
        market_hash_names,
        key=lambda name: (
            -(coverage_priorities or {}).get(name, 0),
            0 if name in recent_seen else 1,
            priority_group(name),
            source_timestamps.get(name, datetime.min),
            any_timestamps.get(name, datetime.max),
            input_order.get(name, len(market_hash_names)),
        ),
    )


def _plan_source_refresh(
    source: str,
    market_hash_names: list[str],
    existing_prices: list,
    *,
    currency: str,
    incremental_after_hours: float | None,
    limit_market_hash_names: int | None = None,
    recent_market_hash_names: tuple[str, ...] = (),
    coverage_priorities: dict[str, int] | None = None,
) -> tuple[list[str], int]:
    source_family = _source_family_name(source)
    relevant_existing = [
        entry
        for entry in existing_prices
        if _source_family_name(entry.source) == source_family and entry.currency == currency
    ]
    fresh_market_hash_names = set()
    if incremental_after_hours is not None:
        fresh_cutoff = datetime.now() - timedelta(hours=incremental_after_hours)
        for entry in relevant_existing:
            if ensure_utc(entry.timestamp).replace(tzinfo=None) >= fresh_cutoff:
                fresh_market_hash_names.add(entry.market_hash_name or f"{entry.full_name} ({entry.wear.value})")
    prioritized_market_hash_names = _prioritize_refresh_market_hash_names(
        source_family,
        list(market_hash_names),
        existing_prices,
        recent_market_hash_names=recent_market_hash_names,
        coverage_priorities=coverage_priorities,
    )
    pending_market_hash_names: list[str] = []
    skipped_recent_market_hash_names = 0
    for name in prioritized_market_hash_names:
        if name in fresh_market_hash_names:
            skipped_recent_market_hash_names += 1
            continue
        pending_market_hash_names.append(name)
        if limit_market_hash_names is not None and len(pending_market_hash_names) >= limit_market_hash_names:
            break
    return pending_market_hash_names, skipped_recent_market_hash_names


def _remaining_refresh_queue(sources: object) -> int:
    if not isinstance(sources, dict):
        return 0
    remaining = 0
    for row in sources.values():
        if not isinstance(row, dict):
            continue
        pending = int(row.get("pending_market_hash_names", 0) or 0)
        completed = int(row.get("completed_market_hash_names", 0) or 0)
        remaining += max(pending - completed, 0)
    return remaining


def _refresh_job_is_stale(status: dict[str, object], *, stale_after_seconds: int = 300) -> bool:
    updated_at = status.get("updated_at")
    if not isinstance(updated_at, str) or not updated_at:
        return False
    try:
        updated = datetime.fromisoformat(updated_at)
    except ValueError:
        return False
    return (datetime.now() - updated).total_seconds() > stale_after_seconds


def _preferred_python_command(workspace_root: Path) -> list[str]:
    current_python = Path(sys.executable).resolve()
    if current_python.exists():
        return [str(current_python)]
    venv_python = workspace_root / ".venv" / "Scripts" / "python.exe"
    if venv_python.exists():
        return [str(venv_python)]
    return ["py", "-3.13"]


def _pythonpath_with_project(workspace_root: Path, existing_pythonpath: str | None) -> str:
    entries = [
        str(workspace_root / "src"),
        str(workspace_root / ".venv" / "Lib" / "site-packages"),
    ]
    if existing_pythonpath:
        entries.append(existing_pythonpath)
    seen: set[str] = set()
    unique_entries: list[str] = []
    for entry in entries:
        if not entry or entry in seen:
            continue
        unique_entries.append(entry)
        seen.add(entry)
    return os.pathsep.join(unique_entries)


def _auto_refresh_config_from_env() -> AutoRefreshConfig:
    return AutoRefreshConfig(
        enabled=_env_flag("CS_TRADEUP_AUTO_REFRESH_ENABLED", default=True),
        fast_interval_minutes=_env_int("CS_TRADEUP_AUTO_REFRESH_FAST_MINUTES", 3, minimum=1),
        full_interval_minutes=_env_int("CS_TRADEUP_AUTO_REFRESH_FULL_MINUTES", 45, minimum=5),
        fast_stale_minutes=_env_int("CS_TRADEUP_AUTO_REFRESH_FAST_STALE_MINUTES", 10, minimum=1),
        fast_limit_market_hash_names=_env_int("CS_TRADEUP_AUTO_REFRESH_FAST_LIMIT", 120, minimum=10),
        full_limit_market_hash_names=_env_optional_int("CS_TRADEUP_AUTO_REFRESH_FULL_LIMIT", None, minimum=40),
        target_usable_coverage_percent=_env_float(
            "CS_TRADEUP_AUTO_REFRESH_TARGET_COVERAGE_PERCENT",
            50.0,
            minimum=0.0,
            maximum=100.0,
        ),
        expansion_enabled=_env_flag("CS_TRADEUP_AUTO_REFRESH_EXPANSION_ENABLED", default=True),
        maintenance_enabled=_env_flag("CS_TRADEUP_AUTO_REFRESH_MAINTENANCE_ENABLED", default=True),
        require_full_sweep_before_maintenance=_env_flag(
            "CS_TRADEUP_AUTO_REFRESH_REQUIRE_FULL_SWEEP",
            default=False,
        ),
        poll_seconds=_env_int("CS_TRADEUP_AUTO_REFRESH_POLL_SECONDS", 30, minimum=5),
        currency=os.getenv("CS_TRADEUP_AUTO_REFRESH_CURRENCY", "EUR").strip().upper() or "EUR",
        steam_country=os.getenv("CS_TRADEUP_AUTO_REFRESH_STEAM_COUNTRY", "SE").strip().upper() or "SE",
        steam_currency_code=_env_int("CS_TRADEUP_AUTO_REFRESH_STEAM_CURRENCY_CODE", 3, minimum=1),
        steam_max_workers=_env_int("CS_TRADEUP_AUTO_REFRESH_STEAM_MAX_WORKERS", 12, minimum=1),
    )


def _env_flag(name: str, *, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _env_int(name: str, default: int, *, minimum: int | None = None) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        value = default
    else:
        try:
            value = int(raw.strip())
        except ValueError:
            value = default
    if minimum is not None:
        value = max(value, minimum)
    return value


def _env_optional_int(name: str, default: int | None, *, minimum: int | None = None) -> int | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered in {"0", "none", "full", "all", "unlimited"}:
        return None
    try:
        value = int(lowered)
    except ValueError:
        return default
    if minimum is not None:
        value = max(value, minimum)
    return value


def _env_float(name: str, default: float, *, minimum: float | None = None, maximum: float | None = None) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        value = default
    else:
        try:
            value = float(raw.strip())
        except ValueError:
            value = default
    if minimum is not None:
        value = max(value, minimum)
    if maximum is not None:
        value = min(value, maximum)
    return value


def _auto_refresh_status_is_stale(status: dict[str, object], *, poll_seconds: int) -> bool:
    updated_at = status.get("updated_at")
    if not isinstance(updated_at, str) or not updated_at:
        return False
    try:
        updated = datetime.fromisoformat(updated_at)
    except ValueError:
        return False
    stale_after_seconds = max(poll_seconds * 3, 90)
    return (datetime.now() - updated).total_seconds() > stale_after_seconds


def _parse_iso_datetime(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _next_refresh_due_iso(last_completed_at: object, interval_minutes: int, *, now: datetime) -> str:
    last_completed = _parse_iso_datetime(last_completed_at)
    if last_completed is None:
        return now.isoformat()
    return (last_completed + timedelta(minutes=interval_minutes)).isoformat()


def _auto_refresh_target_reached(
    config: AutoRefreshConfig,
    *,
    usable_coverage_percent: float,
    sweep_progress_percent: float,
) -> bool:
    if usable_coverage_percent < float(config.target_usable_coverage_percent):
        return False
    if config.require_full_sweep_before_maintenance and sweep_progress_percent < 100.0:
        return False
    return True


def _auto_refresh_operating_mode(config: AutoRefreshConfig, *, target_reached: bool) -> str:
    if config.expansion_enabled and not target_reached:
        return "expansion"
    if config.maintenance_enabled:
        return "maintenance"
    return "idle"


def _next_auto_refresh_mode(
    status: dict[str, object],
    config: AutoRefreshConfig,
    *,
    now: datetime,
    has_prices: bool,
    usable_coverage_percent: float = 0.0,
    sweep_progress_percent: float = 0.0,
) -> str | None:
    target_reached = _auto_refresh_target_reached(
        config,
        usable_coverage_percent=usable_coverage_percent,
        sweep_progress_percent=sweep_progress_percent,
    )
    if config.expansion_enabled and not target_reached:
        return "expansion"
    if not config.maintenance_enabled:
        return None
    last_full = _parse_iso_datetime(status.get("last_full_refresh_completed_at"))
    last_fast = _parse_iso_datetime(status.get("last_fast_refresh_completed_at"))
    if not has_prices and last_full is None:
        return "full"
    if last_full is None or now >= last_full + timedelta(minutes=config.full_interval_minutes):
        return "full"
    if last_fast is None or now >= last_fast + timedelta(minutes=config.fast_interval_minutes):
        return "fast"
    return None


def _apply_scan_result_filters(results: list[TradeUpResult], options: ScanOptions) -> list[TradeUpResult]:
    filtered = list(results) if options.relaxed_quality_filters else [result for result in results if result.is_usable]
    if options.only_high_confidence:
        filtered = [result for result in filtered if result.confidence_level == "high"]
    if options.min_confidence_score is not None:
        filtered = [result for result in filtered if result.confidence_score >= options.min_confidence_score]
    if options.min_roi_percent is not None:
        filtered = [result for result in filtered if result.roi_percent >= options.min_roi_percent]
    if options.min_ev is not None:
        filtered = [result for result in filtered if result.expected_value >= options.min_ev]
    if options.min_chance_to_profit is not None:
        filtered = [result for result in filtered if result.chance_to_profit >= options.min_chance_to_profit]
    if options.wear_targets:
        filtered = [
            result for result in filtered if any(outcome.output_wear in options.wear_targets for outcome in result.outcomes)
        ]
    if options.max_worst_case_loss is not None:
        filtered = [
            result
            for result in filtered
            if result.worst_case_loss is None or result.worst_case_loss <= options.max_worst_case_loss
        ]
    return filtered


def _collapse_similar_tradeups(
    results: list[TradeUpResult],
    *,
    metric: str,
    max_representatives_per_family: int = 2,
) -> tuple[list[TradeUpResult], ScanSelectionSummary]:
    exact_seen: set[tuple[tuple[str, str], ...]] = set()
    recipe_seen: set[tuple[tuple[str, int], ...]] = set()
    family_kept: dict[tuple[object, ...], list[TradeUpResult]] = defaultdict(list)
    kept: list[TradeUpResult] = []
    exact_removed = 0
    near_removed = 0
    ordered = sorted(results, key=lambda result: _result_preference_key(result, metric=metric), reverse=True)

    for result in ordered:
        exact_key = _tradeup_exact_signature(result)
        if exact_key in exact_seen:
            exact_removed += 1
            continue
        exact_seen.add(exact_key)
        recipe_key = _tradeup_recipe_signature(result)
        if recipe_key in recipe_seen:
            near_removed += 1
            continue
        family_key = _tradeup_family_signature(result)
        family_bucket = family_kept[family_key]
        if any(_is_near_duplicate_tradeup(result, existing) for existing in family_bucket):
            near_removed += 1
            continue
        if len(family_bucket) >= max_representatives_per_family:
            near_removed += 1
            continue
        family_bucket.append(result)
        recipe_seen.add(recipe_key)
        kept.append(result)

    input_counts = Counter(
        item.skin.full_name
        for result in results
        for item in result.contract.items
    )
    collection_counts = Counter(
        item.skin.output_group_key or item.skin.collection
        for result in results
        for item in result.contract.items
    )
    kept_reasons = [
        "Validated before display.",
        f"Exact duplicates hidden: {exact_removed}.",
        f"Similar trade-ups hidden: {near_removed}.",
    ]
    if max_representatives_per_family > 0:
        kept_reasons.append(
            f"At most {max_representatives_per_family} close variants were kept for the same collection mix and output pool."
        )
    return kept, ScanSelectionSummary(
        raw_candidate_contracts=0,
        pre_display_candidates=len(results),
        exact_duplicates_removed=exact_removed,
        near_duplicates_removed=near_removed,
        most_repeated_input_skins=tuple(input_counts.most_common(5)),
        most_repeated_collections=tuple(collection_counts.most_common(5)),
        kept_reasons=tuple(kept_reasons),
    )


def _result_preference_key(result: TradeUpResult, *, metric: str) -> tuple[float, ...]:
    metric_value = {
        "ev": result.expected_value,
        "roi": result.roi_percent,
        "profit_chance": result.chance_to_profit,
        "downside": -(result.worst_case_loss or float("inf")),
    }.get(metric, result.expected_value)
    return (
        1.0 if result.is_usable else 0.0,
        float(result.confidence_score),
        float(metric_value),
        float(result.expected_profit),
        float(result.chance_to_profit),
        -(result.contract.total_cost),
    )


def _tradeup_exact_signature(result: TradeUpResult) -> tuple[tuple[str, str], ...]:
    return tuple(
        sorted((item.skin.full_name, item.wear.value) for item in result.contract.items)
    )


def _tradeup_family_signature(result: TradeUpResult) -> tuple[object, ...]:
    collection_mix = tuple(
        sorted(Counter(item.skin.output_group_key or item.skin.collection for item in result.contract.items).items())
    )
    output_pool = tuple(sorted(outcome.skin.full_name for outcome in result.outcomes))
    return (
        result.contract.mode,
        result.contract.input_rarity.value,
        collection_mix,
        output_pool,
    )


def _tradeup_recipe_signature(result: TradeUpResult) -> tuple[tuple[str, int], ...]:
    return tuple(sorted(Counter(item.skin.full_name for item in result.contract.items).items()))


def _is_near_duplicate_tradeup(left: TradeUpResult, right: TradeUpResult) -> bool:
    if _tradeup_family_signature(left) != _tradeup_family_signature(right):
        return False
    cost_tolerance = max(0.35, min(left.contract.total_cost, right.contract.total_cost) * 0.08)
    ev_tolerance = max(0.35, max(abs(left.expected_value), abs(right.expected_value), 1.0) * 0.08)
    roi_tolerance = 5.0
    chance_tolerance = 0.08
    return (
        abs(left.contract.total_cost - right.contract.total_cost) <= cost_tolerance
        and abs(left.expected_value - right.expected_value) <= ev_tolerance
        and abs(left.roi_percent - right.roi_percent) <= roi_tolerance
        and abs(left.chance_to_profit - right.chance_to_profit) <= chance_tolerance
    )


def _auto_refresh_request_for_mode(config: AutoRefreshConfig, mode: str) -> dict[str, object]:
    common = {
        "sources": config.sources,
        "currency": config.currency,
        "timeout": config.timeout,
        "retry_count": config.retry_count,
        "cache_ttl_seconds": config.cache_ttl_seconds,
        "user_agent": config.user_agent,
        "throttle_seconds": max(config.skinport_throttle_seconds, config.steam_throttle_seconds),
        "skinport_throttle_seconds": config.skinport_throttle_seconds,
        "steam_throttle_seconds": config.steam_throttle_seconds,
        "steam_max_workers": config.steam_max_workers,
        "batch_size": config.batch_size,
        "price_metric": config.price_metric,
        "replace_existing": False,
        "steam_currency_code": config.steam_currency_code,
        "steam_country": config.steam_country,
    }
    if mode in {"full", "expansion"}:
        return {
            **common,
            "limit_market_hash_names": config.full_limit_market_hash_names,
            "incremental_after_hours": None,
        }
    return {
        **common,
        "limit_market_hash_names": config.fast_limit_market_hash_names,
        "incremental_after_hours": config.fast_stale_minutes / 60.0,
    }


def _recent_scan_market_hash_names(results: list[TradeUpResult]) -> list[str]:
    market_hash_names: list[str] = []
    for result in results[:20]:
        for item in result.contract.items:
            market_hash_names.append(
                market_hash_name_from_parts(
                    item.skin.full_name,
                    item.wear,
                    stattrak=result.contract.mode == "stattrak",
                    souvenir=False,
                )
            )
        for outcome in result.outcomes:
            market_hash_names.append(outcome.market_name)
    return list(dict.fromkeys(market_hash_names))


def _build_external_price_provider(
    *,
    source: str,
    workspace_root: Path,
    cache_root: Path,
    currency: str,
    timeout: float,
    retry_count: int,
    cache_ttl_seconds: int,
    user_agent: str,
    throttle_seconds: float,
    steam_max_workers: int | None,
    batch_size: int,
    price_metric: str,
    steam_currency_code: int,
    steam_country: str,
):
    if source == "skinport":
        logging.getLogger("cs_tradeup.pricing.skinport_provider").setLevel(logging.INFO)
        return SkinportPriceProvider(
            SkinportProviderConfig(
                currency=currency,
                timeout=timeout,
                retry_count=retry_count,
                cache_ttl_seconds=cache_ttl_seconds,
                user_agent=user_agent,
                throttle_seconds=throttle_seconds,
                batch_size=batch_size,
                price_metric=price_metric,
            ),
            cache_path=cache_root / "skinport_prices.json",
        )
    if source == "steam":
        logging.getLogger("cs_tradeup.pricing.steam_provider").setLevel(logging.INFO)
        return SteamPriceProvider(
            SteamProviderConfig(
                currency=currency,
                currency_code=steam_currency_code,
                country=steam_country,
                timeout=timeout,
                retry_count=retry_count,
                cache_ttl_seconds=cache_ttl_seconds,
                user_agent=user_agent,
                throttle_seconds=throttle_seconds,
                max_workers=max(1, int(steam_max_workers or 12)),
            ),
            cache_path=cache_root / "steam_prices.json",
        )
    raise RuntimeError(f"Unsupported price source: {source}")


def _mapping_preview_rows(entries: list) -> list[str]:
    preview: list[str] = []
    for entry in entries[:10]:
        source_item = entry.market_hash_name or market_hash_name_from_parts(
            entry.full_name,
            entry.wear,
            stattrak=entry.stattrak,
            souvenir=entry.souvenir,
        )
        normalized_item = display_market_name_from_parts(
            entry.full_name,
            stattrak=entry.stattrak,
            souvenir=entry.souvenir,
        )
        preview.append(
            f"{source_item} -> {normalized_item} [{entry.wear.value}] -> "
            f"stored {entry.source} {entry.currency} {entry.price:.2f}"
        )
    return preview


def _compact_json_files(directory: Path, *, names: tuple[str, ...] | None = None) -> dict[str, dict[str, int]]:
    if not directory.exists():
        return {}
    report: dict[str, dict[str, int]] = {}
    paths = [directory / name for name in names] if names is not None else sorted(directory.glob("*.json"))
    for path in paths:
        if not path.exists() or not path.is_file():
            continue
        before_bytes = path.stat().st_size
        payload = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        after_bytes = path.stat().st_size
        report[str(path.relative_to(directory.parent))] = {
            "before_bytes": before_bytes,
            "after_bytes": after_bytes,
            "saved_bytes": max(before_bytes - after_bytes, 0),
        }
    return report


def _path_size_bytes(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    if path.is_dir():
        return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())
    return 0


def _remove_path(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _duplicate_price_examples(entries: list) -> dict[str, object]:
    grouped: dict[tuple[str, Wear, bool, bool, str, str], list] = defaultdict(list)
    for entry in entries:
        grouped[(entry.full_name, entry.wear, entry.stattrak, entry.souvenir, entry.source, entry.currency)].append(entry)
    examples: list[str] = []
    duplicate_rows = 0
    for key, grouped_entries in grouped.items():
        if len(grouped_entries) <= 1:
            continue
        duplicate_rows += len(grouped_entries) - 1
        full_name, wear, stattrak, souvenir, source, currency = key
        examples.append(
            f"{display_market_name_from_parts(full_name, stattrak=stattrak, souvenir=souvenir)} "
            f"[{wear.value}] {source}/{currency} has {len(grouped_entries)} rows"
        )
    return {"count": duplicate_rows, "examples": examples[:10]}


def _suspicious_price_examples(entries: list) -> list[str]:
    wear_rank = {
        Wear.FACTORY_NEW: 0,
        Wear.MINIMAL_WEAR: 1,
        Wear.FIELD_TESTED: 2,
        Wear.WELL_WORN: 3,
        Wear.BATTLE_SCARRED: 4,
    }
    by_item: dict[tuple[str, str, bool, bool, str], list] = defaultdict(list)
    for entry in entries:
        by_item[(entry.full_name, entry.source, entry.stattrak, entry.souvenir, entry.currency)].append(entry)
    examples: list[str] = []
    for (full_name, source, stattrak, souvenir, currency), grouped_entries in by_item.items():
        latest_by_wear: dict[Wear, object] = {}
        for entry in grouped_entries:
            current = latest_by_wear.get(entry.wear)
            if current is None or entry.timestamp >= current.timestamp:
                latest_by_wear[entry.wear] = entry
        ordered = sorted(latest_by_wear.values(), key=lambda item: wear_rank[item.wear])
        for better, worse in zip(ordered, ordered[1:]):
            if better.price <= 0 or worse.price <= 0:
                continue
            if better.price < worse.price * 0.6:
                examples.append(
                    f"{display_market_name_from_parts(full_name, stattrak=stattrak, souvenir=souvenir)} "
                    f"{better.wear.value}={better.price:.2f} is far below {worse.wear.value}={worse.price:.2f} "
                    f"({source}/{currency})"
                )
        price_values = [entry.price for entry in grouped_entries if entry.price > 0]
        if len(price_values) >= 2 and max(price_values) / min(price_values) >= 5.0:
            examples.append(
                f"{display_market_name_from_parts(full_name, stattrak=stattrak, souvenir=souvenir)} "
                f"has a large same-item spread {min(price_values):.2f}-{max(price_values):.2f} ({source}/{currency})"
            )
    return examples[:10]


def _repair_changed_examples(before_rows: list, after_rows: list) -> list[str]:
    def _entry_key(entry):
        return (
            entry.full_name,
            entry.wear,
            entry.stattrak,
            entry.souvenir,
            entry.source,
            entry.currency,
        )

    before_by_key = {_entry_key(entry): entry for entry in before_rows}
    after_by_key = {_entry_key(entry): entry for entry in after_rows}
    examples: list[str] = []
    for key, after in after_by_key.items():
        before = before_by_key.get(key)
        if before is None:
            examples.append(
                f"Added {display_market_name_from_parts(after.full_name, stattrak=after.stattrak, souvenir=after.souvenir)} "
                f"[{after.wear.value}] {after.source} {after.price:.2f}"
            )
            continue
        if before.market_hash_name != after.market_hash_name or before.market_name != after.market_name:
            examples.append(
                f"{before.market_name} -> {after.market_name} "
                f"[{after.wear.value}] {after.source}"
            )
    for key, before in before_by_key.items():
        if key not in after_by_key:
            examples.append(
                f"Removed {display_market_name_from_parts(before.full_name, stattrak=before.stattrak, souvenir=before.souvenir)} "
                f"[{before.wear.value}] {before.source}"
            )
    return examples[:10]


@lru_cache(maxsize=8)
def _load_cached_metadata(path: Path, _mtime_ns: int) -> list:
    return load_metadata(path)
