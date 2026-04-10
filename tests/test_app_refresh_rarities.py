from __future__ import annotations

from unittest.mock import patch

from cs_tradeup.app import (
    AutoRefreshConfig,
    TradeUpApp,
    _auto_refresh_request_for_mode,
    _build_refresh_scope_summary,
    _effective_refresh_throttle,
    _expand_refresh_rarities,
    _limit_market_hash_names_with_rarity_coverage,
    _order_market_hash_names_with_rarity_coverage,
    _refresh_scope_key,
    _next_auto_refresh_mode,
    _plan_source_refresh,
    _prioritize_refresh_market_hash_names,
    _select_refresh_skins,
)
from cs_tradeup.models.catalog import PriceEntry
from cs_tradeup.models.catalog import Skin
from cs_tradeup.models.enums import Rarity, Wear
from datetime import datetime, timezone


def test_expand_refresh_rarities_includes_next_output_tier():
    expanded = _expand_refresh_rarities((Rarity.CLASSIFIED,))
    assert expanded == (Rarity.CLASSIFIED, Rarity.COVERT)


def test_expand_refresh_rarities_keeps_order_without_duplicates():
    expanded = _expand_refresh_rarities((Rarity.MIL_SPEC, Rarity.RESTRICTED, Rarity.CLASSIFIED))
    assert expanded == (
        Rarity.MIL_SPEC,
        Rarity.RESTRICTED,
        Rarity.CLASSIFIED,
        Rarity.COVERT,
    )


def test_limit_market_hash_names_with_rarity_coverage_round_robins_selected_tiers():
    skins = [
        Skin("A", "Mil", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
        Skin("B", "Restricted", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("C", "Classified", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("D", "Covert", Rarity.COVERT, "Alpha", 0.0, 0.7, True, False, False),
    ]

    selected = _limit_market_hash_names_with_rarity_coverage(
        skins,
        rarities=(Rarity.MIL_SPEC, Rarity.RESTRICTED, Rarity.CLASSIFIED, Rarity.COVERT),
        limit_market_hash_names=4,
    )

    assert selected == [
        "A | Mil (Factory New)",
        "B | Restricted (Factory New)",
        "C | Classified (Factory New)",
        "D | Covert (Factory New)",
    ]


def test_order_market_hash_names_with_rarity_coverage_keeps_round_robin_order_without_truncation():
    skins = [
        Skin("A", "Mil A", Rarity.MIL_SPEC, "Alpha", 0.08, 0.12, True, False, True),
        Skin("A", "Mil B", Rarity.MIL_SPEC, "Alpha", 0.08, 0.12, True, False, True),
        Skin("B", "Restricted A", Rarity.RESTRICTED, "Alpha", 0.08, 0.12, True, False, True),
        Skin("B", "Restricted B", Rarity.RESTRICTED, "Alpha", 0.08, 0.12, True, False, True),
    ]

    ordered = _order_market_hash_names_with_rarity_coverage(
        skins,
        rarities=(Rarity.MIL_SPEC, Rarity.RESTRICTED),
    )

    assert ordered == [
        "A | Mil A (Minimal Wear)",
        "B | Restricted A (Minimal Wear)",
        "A | Mil B (Minimal Wear)",
        "B | Restricted B (Minimal Wear)",
    ]


def test_select_refresh_skins_uses_full_collection_when_collections_are_targeted():
    skins = [
        Skin("A", "Mil", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
        Skin("B", "Restricted", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("C", "Classified", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("D", "Covert", Rarity.COVERT, "Alpha", 0.0, 0.7, True, False, False),
        Skin("E", "Other", Rarity.MIL_SPEC, "Bravo", 0.0, 0.7, True, False, True),
    ]

    selected, expanded = _select_refresh_skins(
        skins,
        rarities=(Rarity.MIL_SPEC,),
        collections=("Alpha",),
    )

    assert [skin.collection for skin in selected] == ["Alpha", "Alpha", "Alpha", "Alpha"]
    assert [skin.rarity for skin in selected] == [
        Rarity.MIL_SPEC,
        Rarity.RESTRICTED,
        Rarity.CLASSIFIED,
        Rarity.COVERT,
    ]
    assert expanded == ()


def test_select_refresh_skins_keeps_rarity_expansion_without_collection_filter():
    skins = [
        Skin("A", "Mil", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
        Skin("B", "Restricted", Rarity.RESTRICTED, "Alpha", 0.0, 0.7, True, False, True),
        Skin("C", "Classified", Rarity.CLASSIFIED, "Alpha", 0.0, 0.7, True, False, True),
    ]

    selected, expanded = _select_refresh_skins(
        skins,
        rarities=(Rarity.MIL_SPEC,),
        collections=(),
    )

    assert [skin.rarity for skin in selected] == [Rarity.MIL_SPEC, Rarity.RESTRICTED]
    assert expanded == (Rarity.MIL_SPEC, Rarity.RESTRICTED)


def test_effective_refresh_throttle_can_split_by_source():
    assert _effective_refresh_throttle(
        "steam",
        default_throttle_seconds=5.0,
        skinport_throttle_seconds=40.0,
        steam_throttle_seconds=1.5,
    ) == 1.5
    assert _effective_refresh_throttle(
        "skinport",
        default_throttle_seconds=5.0,
        skinport_throttle_seconds=40.0,
        steam_throttle_seconds=1.5,
    ) == 40.0


def test_prioritize_refresh_market_hash_names_prefers_cross_source_coverage_before_long_tail_rows():
    timestamp = datetime(2026, 4, 3, 12, 0, tzinfo=timezone.utc)
    existing = [
        PriceEntry(
            market_name="AK-47 | Foundation",
            weapon_name="AK-47",
            skin_name="Foundation",
            wear=Wear.FIELD_TESTED,
            price=1.0,
            timestamp=timestamp,
            source="steam",
            currency="EUR",
            market_hash_name="AK-47 | Foundation (Field-Tested)",
        ),
        PriceEntry(
            market_name="P250 | Exchanger",
            weapon_name="P250",
            skin_name="Exchanger",
            wear=Wear.FIELD_TESTED,
            price=1.0,
            timestamp=timestamp,
            source="skinport",
            currency="EUR",
            market_hash_name="P250 | Exchanger (Field-Tested)",
        ),
    ]

    ordered = _prioritize_refresh_market_hash_names(
        "steam",
        [
            "Nova | Toy Soldier (Field-Tested)",
            "P250 | Exchanger (Field-Tested)",
            "AK-47 | Foundation (Field-Tested)",
        ],
        existing,
    )

    assert ordered == [
        "P250 | Exchanger (Field-Tested)",
        "AK-47 | Foundation (Field-Tested)",
        "Nova | Toy Soldier (Field-Tested)",
    ]


def test_plan_source_refresh_skips_fresh_rows_and_prioritizes_recent_scan_targets():
    timestamp = datetime.now(timezone.utc)
    existing = [
        PriceEntry(
            market_name="AK-47 | Foundation",
            weapon_name="AK-47",
            skin_name="Foundation",
            wear=Wear.FIELD_TESTED,
            price=1.0,
            timestamp=timestamp,
            source="steam",
            currency="EUR",
            market_hash_name="AK-47 | Foundation (Field-Tested)",
        ),
        PriceEntry(
            market_name="P250 | Exchanger",
            weapon_name="P250",
            skin_name="Exchanger",
            wear=Wear.FIELD_TESTED,
            price=1.0,
            timestamp=timestamp,
            source="skinport",
            currency="EUR",
            market_hash_name="P250 | Exchanger (Field-Tested)",
        ),
    ]

    pending, skipped_recent = _plan_source_refresh(
        "steam",
        [
            "AK-47 | Foundation (Field-Tested)",
            "P250 | Exchanger (Field-Tested)",
            "Nova | Toy Soldier (Field-Tested)",
        ],
        existing,
        currency="EUR",
        incremental_after_hours=6,
        recent_market_hash_names=("Nova | Toy Soldier (Field-Tested)",),
    )

    assert skipped_recent == 1
    assert pending == [
        "Nova | Toy Soldier (Field-Tested)",
        "P250 | Exchanger (Field-Tested)",
    ]


def test_plan_source_refresh_refills_after_skipping_recent_rows_to_hit_requested_limit():
    timestamp = datetime.now(timezone.utc)
    existing = [
        PriceEntry(
            market_name="AK-47 | Foundation",
            weapon_name="AK-47",
            skin_name="Foundation",
            wear=Wear.FIELD_TESTED,
            price=1.0,
            timestamp=timestamp,
            source="steam",
            currency="EUR",
            market_hash_name="AK-47 | Foundation (Field-Tested)",
        ),
        PriceEntry(
            market_name="AWP | Sun in Leo",
            weapon_name="AWP",
            skin_name="Sun in Leo",
            wear=Wear.FIELD_TESTED,
            price=1.0,
            timestamp=timestamp,
            source="steam",
            currency="EUR",
            market_hash_name="AWP | Sun in Leo (Field-Tested)",
        ),
    ]

    pending, skipped_recent = _plan_source_refresh(
        "steam",
        [
            "AK-47 | Foundation (Field-Tested)",
            "AWP | Sun in Leo (Field-Tested)",
            "P250 | Exchanger (Field-Tested)",
            "Nova | Toy Soldier (Field-Tested)",
        ],
        existing,
        currency="EUR",
        incremental_after_hours=6,
        limit_market_hash_names=2,
    )

    assert skipped_recent == 2
    assert pending == [
        "P250 | Exchanger (Field-Tested)",
        "Nova | Toy Soldier (Field-Tested)",
    ]


def test_build_refresh_scope_summary_reports_fresh_stale_and_missing_targets():
    timestamp = datetime.now(timezone.utc)
    stale_timestamp = datetime(2026, 4, 1, 12, 0, tzinfo=timezone.utc)
    summary = _build_refresh_scope_summary(
        market_hash_names=[
            "AK-47 | Foundation (Field-Tested)",
            "P250 | Exchanger (Field-Tested)",
            "Nova | Toy Soldier (Field-Tested)",
        ],
        existing_prices=[
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=timestamp,
                source="steam",
                currency="EUR",
                market_hash_name="AK-47 | Foundation (Field-Tested)",
            ),
            PriceEntry(
                market_name="P250 | Exchanger",
                weapon_name="P250",
                skin_name="Exchanger",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=stale_timestamp,
                source="skinport",
                currency="EUR",
                market_hash_name="P250 | Exchanger (Field-Tested)",
            ),
        ],
        sources=("steam", "skinport"),
        currency="EUR",
        requested_market_hash_names_count=2,
    )

    assert summary["total_targets"] == 3
    assert summary["fresh_targets"] == 1
    assert summary["stale_targets"] == 1
    assert summary["missing_targets"] == 1
    assert summary["requested_market_hash_names_count"] == 2


def test_preview_price_refresh_includes_saved_cycle_progress(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("AK-47", "Foundation", Rarity.MIL_SPEC, "Alpha", 0.15, 0.15, True, False, True),
            Skin("P250", "Exchanger", Rarity.MIL_SPEC, "Alpha", 0.15, 0.15, True, False, True),
            Skin("Nova", "Toy Soldier", Rarity.MIL_SPEC, "Alpha", 0.15, 0.15, True, False, True),
        ]
    )
    scope_key = _refresh_scope_key(currency="EUR", rarities=(Rarity.MIL_SPEC, Rarity.RESTRICTED), collections=(), explicit_market_hash_names=())
    app.store.save_refresh_coverage_state(
        {
            "updated_at": "2026-04-05T12:00:00",
            "scopes": {
                scope_key: {
                    "steam": {
                        "cursor": 1,
                        "completed_sweeps": 2,
                        "last_scope_refresh_at": "2026-04-05T11:00:00",
                        "last_sweep_completed_at": "2026-04-05T10:00:00",
                        "total_targets": 3,
                    }
                }
            },
        }
    )

    plan = app.preview_price_refresh(
        sources=("steam",),
        currency="EUR",
        rarities=(Rarity.MIL_SPEC,),
        limit_market_hash_names=2,
        incremental_after_hours=None,
    )

    steam_plan = plan["source_plans"]["steam"]
    assert steam_plan["cycle_cursor"] == 1
    assert steam_plan["completed_sweeps"] == 2
    assert steam_plan["pending_market_hash_names_count"] == 2


def test_start_refresh_prices_job_writes_initial_status_and_spawns_worker(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("AK-47", "Foundation", Rarity.MIL_SPEC, "Alpha", 0.0, 0.7, True, False, True),
            Skin("AWP", "Overcast", Rarity.RESTRICTED, "Alpha", 0.0, 0.5, True, False, True),
        ]
    )

    class _FakeProcess:
        pid = 4321

    with patch("cs_tradeup.app.subprocess.Popen", return_value=_FakeProcess()) as fake_popen:
        status = app.start_refresh_prices_job(
            sources=("steam",),
            rarities=(Rarity.MIL_SPEC,),
            limit_market_hash_names=5,
        )

    assert status["state"] == "queued"
    assert status["job_id"]
    stored = app.refresh_job_status(status["job_id"])
    assert stored is not None
    assert stored["pid"] == 4321
    assert stored["sources"]["steam"]["pending_market_hash_names"] >= 1
    fake_popen.assert_called_once()


def test_cancel_refresh_job_marks_running_job_for_cancellation(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_refresh_job_status(
        "job123",
        {
            "job_id": "job123",
            "state": "running",
            "updated_at": datetime.now().isoformat(),
            "message": "Refreshing stored prices in the background.",
        },
    )

    status = app.cancel_refresh_job("job123")

    assert status is not None
    assert status["state"] == "cancel-requested"
    assert status["cancel_requested"] is True


def test_next_auto_refresh_mode_prefers_full_when_no_prices_exist():
    config = AutoRefreshConfig(target_usable_coverage_percent=25.0)

    mode = _next_auto_refresh_mode(
        {},
        config,
        now=datetime(2026, 4, 3, 12, 0),
        has_prices=False,
        usable_coverage_percent=0.0,
        sweep_progress_percent=0.0,
    )

    assert mode == "expansion"


def test_next_auto_refresh_mode_uses_fast_interval_between_full_runs():
    config = AutoRefreshConfig(fast_interval_minutes=3, full_interval_minutes=45)
    status = {
        "last_full_refresh_completed_at": "2026-04-03T11:30:00",
        "last_fast_refresh_completed_at": "2026-04-03T11:56:00",
    }

    mode = _next_auto_refresh_mode(
        status,
        config,
        now=datetime(2026, 4, 3, 12, 0),
        has_prices=True,
        usable_coverage_percent=50.0,
        sweep_progress_percent=100.0,
    )

    assert mode == "fast"


def test_auto_refresh_request_for_fast_mode_is_incremental():
    config = AutoRefreshConfig(fast_stale_minutes=10, fast_limit_market_hash_names=80, steam_max_workers=20)

    request = _auto_refresh_request_for_mode(config, "fast")

    assert request["limit_market_hash_names"] == 80
    assert request["incremental_after_hours"] == 10 / 60.0
    assert request["steam_max_workers"] == 20


def test_auto_refresh_request_for_full_mode_defaults_to_full_sweep():
    config = AutoRefreshConfig(full_limit_market_hash_names=None)

    request = _auto_refresh_request_for_mode(config, "full")

    assert request["limit_market_hash_names"] is None
    assert request["incremental_after_hours"] is None


def test_auto_refresh_request_for_expansion_mode_uses_full_sweep():
    config = AutoRefreshConfig(full_limit_market_hash_names=None)

    request = _auto_refresh_request_for_mode(config, "expansion")

    assert request["limit_market_hash_names"] is None
    assert request["incremental_after_hours"] is None


def test_auto_refresh_preferences_override_env_defaults(tmp_path):
    app = TradeUpApp(tmp_path)

    app.save_auto_refresh_preferences(
        target_usable_coverage_percent=75.0,
        expansion_enabled=True,
        maintenance_enabled=False,
        require_full_sweep_before_maintenance=True,
    )

    config = app.auto_refresh_config()

    assert config.target_usable_coverage_percent == 75.0
    assert config.expansion_enabled is True
    assert config.maintenance_enabled is False
    assert config.require_full_sweep_before_maintenance is True


def test_ensure_auto_refresh_scheduler_running_does_not_spawn_duplicate_when_starting(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_auto_refresh_status(
        {
            "state": "starting",
            "updated_at": "2026-04-07T12:00:00",
            "message": "Automatic refresh scheduler is starting.",
        }
    )

    with patch("cs_tradeup.app.datetime") as fake_datetime, patch("cs_tradeup.app.subprocess.Popen") as fake_popen:
        fake_datetime.now.return_value = datetime(2026, 4, 7, 12, 0, 10)
        fake_datetime.fromisoformat.side_effect = datetime.fromisoformat

        status = app.ensure_auto_refresh_scheduler_running(AutoRefreshConfig())

    assert status is not None
    assert status["state"] == "starting"
    fake_popen.assert_not_called()


def test_run_auto_refresh_scheduler_cycle_starts_due_fast_job(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_auto_refresh_status(
        {
            "state": "running",
            "last_full_refresh_completed_at": "2026-04-03T11:30:00",
            "last_fast_refresh_completed_at": "2026-04-03T11:55:00",
        }
    )
    app.store.save_prices(
        [
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.FIELD_TESTED,
                price=1.0,
                timestamp=datetime(2026, 4, 3, 11, 0),
                source="steam",
                currency="EUR",
                market_hash_name="AK-47 | Foundation (Field-Tested)",
            )
        ]
    )

    with patch.object(
        app,
        "auto_refresh_coverage_snapshot",
        return_value={
            "usable_coverage_percent": 50.0,
            "target_usable_coverage_percent": 50.0,
            "target_reached": True,
            "mode": "maintenance",
            "ready_collection_groups": 10,
            "almost_ready_collection_groups": 5,
            "blocked_collection_groups": 20,
            "full_scope_targets": 6484,
            "fresh_targets": 1600,
            "stale_targets": 20,
            "missing_targets": 4864,
            "sweep_checked_targets": 6484,
            "sweep_progress_percent": 100.0,
        },
    ), patch.object(app, "refresh_job_status", return_value=None), patch.object(
        app,
        "start_refresh_prices_job",
        return_value={"job_id": "job123", "state": "queued", "updated_at": "2026-04-03T12:00:00"},
    ) as fake_start:
        status = app.run_auto_refresh_scheduler_cycle(
            AutoRefreshConfig(fast_interval_minutes=3, full_interval_minutes=45),
            now=datetime(2026, 4, 3, 12, 0),
        )

    assert status["active_mode"] == "fast"
    assert status["active_job_id"] == "job123"
    fake_start.assert_called_once()


def test_run_auto_refresh_scheduler_cycle_starts_expansion_when_target_is_below_goal(tmp_path):
    app = TradeUpApp(tmp_path)

    with patch.object(
        app,
        "auto_refresh_coverage_snapshot",
        return_value={
            "usable_coverage_percent": 12.5,
            "target_usable_coverage_percent": 50.0,
            "target_reached": False,
            "mode": "expansion",
            "ready_collection_groups": 2,
            "almost_ready_collection_groups": 6,
            "blocked_collection_groups": 40,
            "full_scope_targets": 6484,
            "fresh_targets": 800,
            "stale_targets": 50,
            "missing_targets": 5634,
            "sweep_checked_targets": 2100,
            "sweep_progress_percent": 32.39,
        },
    ), patch.object(app, "refresh_job_status", return_value=None), patch.object(
        app,
        "start_refresh_prices_job",
        return_value={"job_id": "job-expand", "state": "queued", "updated_at": "2026-04-03T12:00:00"},
    ) as fake_start:
        status = app.run_auto_refresh_scheduler_cycle(
            AutoRefreshConfig(target_usable_coverage_percent=50.0),
            now=datetime(2026, 4, 3, 12, 0),
        )

    assert status["coverage_mode"] == "expansion"
    assert status["active_mode"] == "expansion"
    assert status["active_job_id"] == "job-expand"
    fake_start.assert_called_once()


def test_preview_price_refresh_full_sweep_uses_all_targets_even_when_rows_are_recent(tmp_path):
    app = TradeUpApp(tmp_path)
    app.store.save_skins(
        [
            Skin("AK-47", "Foundation", Rarity.MIL_SPEC, "Alpha", 0.15, 0.15, True, False, True),
            Skin("P250", "Exchanger", Rarity.MIL_SPEC, "Alpha", 0.15, 0.15, True, False, True),
        ]
    )
    app.store.save_prices(
        [
            PriceEntry(
                market_name="AK-47 | Foundation",
                weapon_name="AK-47",
                skin_name="Foundation",
                wear=Wear.MINIMAL_WEAR,
                price=1.0,
                timestamp=datetime.now(timezone.utc),
                source="steam",
                currency="EUR",
                market_hash_name="AK-47 | Foundation (Minimal Wear)",
            )
        ]
    )

    plan = app.preview_price_refresh(
        sources=("steam",),
        currency="EUR",
        rarities=(Rarity.MIL_SPEC,),
        limit_market_hash_names=None,
        incremental_after_hours=6,
    )

    assert plan["full_sweep"] is True
    assert plan["requested_market_hash_names_count"] == plan["total_market_hash_names"]
    assert plan["source_plans"]["steam"]["pending_market_hash_names_count"] == plan["total_market_hash_names"]
