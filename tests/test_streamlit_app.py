from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from cs_tradeup.diagnostics import CollectionDiagnostic
from cs_tradeup.ui.streamlit_app import (
    _ambient_backdrop_markup,
    _auto_refresh_target_options,
    _collection_debug_rows,
    _coverage_heatmap_markup,
    _coverage_heatmap_state,
    _default_refresh_sources,
    _default_refresh_rarities,
    _detail_input_card_markup,
    _filter_results,
    _format_price_metric_label,
    _friendly_issue_label,
    _friendly_refresh_error,
    _go_to_tradeup_detail,
    _has_unseen_updates,
    _issue_rows,
    _latest_update_id,
    _nonzero_items,
    _rarity_name_class,
    _refresh_parallel_defaults,
    _refresh_job_running,
    _refresh_job_progress_summary,
    _result_output_card_markup,
    _recipe_preview,
    _refresh_limit_from_choice,
    _scan_input_rarity_options,
    _scan_context_lines,
    _refresh_run_size_options,
    _skin_image_candidates,
    _sort_results,
    _suggested_refresh_limit,
    _time_ago_label,
    _tradeup_quality_class,
    _tradeup_quality_label,
    _refresh_throttle_defaults,
    _warning_items,
    get_skin_image,
    getSkinImage,
)


def test_friendly_refresh_error_reports_blocked_network_access():
    message = _friendly_refresh_error(
        RuntimeError(
            "Failed to fetch Skinport prices: <urlopen error [WinError 10013] "
            "An attempt was made to access a socket in a way forbidden by its access permissions>"
        )
    )

    assert "Outbound network access appears to be blocked" in message
    assert "project setup" not in message


def test_friendly_refresh_error_reports_dependency_issue_clearly():
    message = _friendly_refresh_error(
        RuntimeError(
            "Skinport requires Brotli-compressed responses. Install the updated project dependencies "
            "and restart the app with the repo venv Python."
        )
    )

    assert "project venv" in message
    assert "project setup" not in message


def test_friendly_refresh_error_reports_unreadable_provider_response():
    message = _friendly_refresh_error(
        RuntimeError(
            "UnicodeDecodeError: 'utf-8' codec can't decode byte 0x8b in position 0: invalid start byte"
        )
    )

    assert "unreadable response" in message
    assert "project setup" not in message


def test_friendly_refresh_error_surfaces_wrapped_provider_detail():
    message = _friendly_refresh_error(
        RuntimeError("Failed to fetch Skinport prices: <urlopen error [Errno 11001] getaddrinfo failed>")
    )

    assert "could not find the pricing service" in message
    assert "try again in a moment" not in message


def test_friendly_refresh_error_reports_rate_limit_clearly():
    message = _friendly_refresh_error(
        RuntimeError("HTTP Error 429: Too Many Requests")
    )

    assert "rate limited" in message
    assert "Wait a minute" in message


def test_scan_input_rarity_options_include_covert():
    assert "Covert" in _scan_input_rarity_options()
    assert "Contraband" not in _scan_input_rarity_options()


def test_nonzero_items_drops_zero_values():
    assert _nonzero_items({"a": 0, "b": 2}) == {"b": 2}


def test_ambient_backdrop_markup_contains_reusable_visual_layers():
    markup = _ambient_backdrop_markup()

    assert "ambient-backdrop" in markup
    assert "ambient-orb orb-top" in markup
    assert "ambient-ring ring-right" in markup


def test_coverage_heatmap_state_treats_blocked_rows_with_some_data_as_partial():
    row = {
        "status": "Blocked",
        "priced_inputs": 2,
        "priced_outputs": 0,
        "fresh_inputs": 1,
        "fresh_outputs": 0,
        "raw_inputs": 2,
        "raw_outputs": 0,
    }

    assert _coverage_heatmap_state(row) == "partial"


def test_coverage_heatmap_markup_groups_collections_by_tier_and_status():
    markup = _coverage_heatmap_markup(
        {
            "tier_coverage": [
                {
                    "input_rarity": "Mil-Spec",
                    "output_rarity": "Restricted",
                    "ready_collection_groups": 1,
                    "almost_ready_collection_groups": 1,
                    "blocked_collection_groups": 1,
                    "readiness_percent": 33.3,
                }
            ],
            "collection_coverage": [
                {
                    "collection_group": "Alpha",
                    "collection": "Alpha",
                    "input_rarity": "Mil-Spec",
                    "output_rarity": "Restricted",
                    "total_inputs": 4,
                    "fresh_inputs": 4,
                    "priced_inputs": 4,
                    "raw_inputs": 4,
                    "stale_inputs": 0,
                    "total_outputs": 2,
                    "fresh_outputs": 2,
                    "priced_outputs": 2,
                    "raw_outputs": 2,
                    "stale_outputs": 0,
                    "missing_wear_prices": 0,
                    "status": "Ready",
                    "reason": "Ready to scan",
                },
                {
                    "collection_group": "Bravo",
                    "collection": "Bravo",
                    "input_rarity": "Mil-Spec",
                    "output_rarity": "Restricted",
                    "total_inputs": 4,
                    "fresh_inputs": 1,
                    "priced_inputs": 1,
                    "raw_inputs": 2,
                    "stale_inputs": 1,
                    "total_outputs": 2,
                    "fresh_outputs": 0,
                    "priced_outputs": 0,
                    "raw_outputs": 1,
                    "stale_outputs": 1,
                    "missing_wear_prices": 2,
                    "status": "Blocked",
                    "reason": "Coverage is still too thin for this transition.",
                },
            ],
        }
    )

    assert "Mil-Spec -&gt; Restricted" in markup
    assert "Alpha" in markup
    assert "Bravo" in markup
    assert "coverage-card ready" in markup
    assert "coverage-card partial" in markup


def test_format_price_metric_label_is_easy_to_read():
    assert _format_price_metric_label("last_7_days.median") == "Median price from the last 7 days"


def test_tradeup_quality_helpers_mark_tradeups_clearly():
    strong = {
        "tradeup_name": "Strong",
        "expected_value": 18.0,
        "total_cost": 12.0,
        "roi_percent": 15.0,
        "chance_to_profit": 0.64,
        "confidence_level": "high",
        "confidence_score": 0.9,
    }
    weak = {
        "tradeup_name": "Weak",
        "expected_value": 9.0,
        "total_cost": 12.0,
        "roi_percent": -8.0,
        "chance_to_profit": 0.22,
        "confidence_level": "low",
        "confidence_score": 0.2,
    }

    assert _tradeup_quality_label(strong) == "Strong pick"
    assert _tradeup_quality_class(strong) == "quality-strong"
    assert _tradeup_quality_label(weak) == "High risk"
    assert _tradeup_quality_class(weak) == "quality-risk"


def test_warning_items_collects_flags_and_notes():
    detail = {
        "warning_flags": ["Thin data"],
        "notes": ["Check wear spread"],
    }

    assert _warning_items(detail) == ["Thin data", "Check wear spread"]


def test_friendly_issue_label_uses_human_readable_copy():
    assert _friendly_issue_label("missing_output_wear_prices") == "Outputs are missing wear prices"
    assert _friendly_issue_label("validation errors") == "Validation errors"


def test_get_skin_image_uses_steamapis_market_hash_name():
    url = get_skin_image("AK-47 | Slate", "Field-Tested")

    assert url == "https://api.steamapis.com/image/item/730/AK-47%20%7C%20Slate%20%28Field-Tested%29"
    assert getSkinImage("AK-47 | Slate", "Field-Tested") == url


def test_skin_image_candidates_try_exact_wear_then_common_fallbacks():
    candidates = _skin_image_candidates("AK-47 | Slate", "Minimal Wear")

    assert candidates[0].endswith("AK-47%20%7C%20Slate%20%28Minimal%20Wear%29")
    assert candidates[1].endswith("AK-47%20%7C%20Slate%20%28Field-Tested%29")
    assert len(candidates) == 5


def test_rarity_name_class_matches_existing_rarity_palette():
    assert _rarity_name_class("Mil-Spec") == "rarity-mil-spec"
    assert _rarity_name_class("Restricted") == "rarity-restricted"


def test_refresh_throttle_defaults_split_skinport_and_steam():
    assert _refresh_throttle_defaults(("skinport", "steam")) == {"skinport": 40.0, "steam": 1.5}
    assert _refresh_throttle_defaults(("steam",)) == {"steam": 1.5}


def test_refresh_parallel_defaults_expose_steam_parallelism():
    assert _refresh_parallel_defaults(("steam",)) == {"steam": 12}
    assert _refresh_parallel_defaults(("skinport",)) == {}


def test_latest_update_id_uses_first_item():
    assert _latest_update_id([{"id": "newest"}, {"id": "older"}]) == "newest"


def test_has_unseen_updates_compares_seen_id_to_latest():
    updates = [{"id": "newest"}, {"id": "older"}]

    assert _has_unseen_updates(updates, None) is True
    assert _has_unseen_updates(updates, "older") is True
    assert _has_unseen_updates(updates, "newest") is False


def test_default_refresh_sources_select_both_sources():
    assert _default_refresh_sources() == ["Skinport", "Steam"]


def test_default_refresh_rarities_select_all_visible_rarities():
    assert _default_refresh_rarities() == [
        "Consumer Grade",
        "Industrial Grade",
        "Mil-Spec",
        "Restricted",
        "Classified",
        "Covert",
    ]


def test_suggested_refresh_limit_defaults_to_a_meaningful_coverage_batch():
    assert _suggested_refresh_limit(("skinport",)) == 500
    assert _suggested_refresh_limit(("skinport", "steam")) == 500


def test_refresh_run_size_options_include_true_full_sweep():
    assert _refresh_run_size_options() == ["Light (100)", "Medium (500)", "Large (1000)", "Full sweep"]
    assert _refresh_limit_from_choice("Light (100)") == 100
    assert _refresh_limit_from_choice("Medium (500)") == 500
    assert _refresh_limit_from_choice("Large (1000)") == 1000
    assert _refresh_limit_from_choice("Full sweep") is None


def test_auto_refresh_target_options_are_simple_and_readable():
    assert _auto_refresh_target_options() == [10, 25, 50, 75, 90]


def test_refresh_job_running_only_flags_queued_or_running_jobs():
    assert _refresh_job_running({"state": "queued"}) is True
    assert _refresh_job_running({"state": "running"}) is True
    assert _refresh_job_running({"state": "completed"}) is False
    assert _refresh_job_running(None) is False


def test_refresh_job_progress_summary_combines_source_progress():
    summary = _refresh_job_progress_summary(
        {
            "scope": {"requested_market_hash_names_count": 500},
            "sources": {
                "skinport": {
                    "pending_market_hash_names": 500,
                    "completed_market_hash_names": 500,
                    "fetched_rows": 496,
                },
                "steam": {
                    "pending_market_hash_names": 500,
                    "completed_market_hash_names": 40,
                    "fetched_rows": 38,
                },
            }
        }
    )

    assert summary["total"] == 500
    assert summary["completed"] == 270
    assert summary["left"] == 230
    assert summary["saved"] == 534
    assert summary["unavailable"] == 6
    assert "Skinport: 500/500 checked | 496 saved | 4 unavailable" in summary["source_lines"]
    assert "Steam: 40/500 checked | 38 saved | 2 unavailable" in summary["source_lines"]


def test_refresh_job_progress_summary_uses_full_scope_for_full_sweep():
    summary = _refresh_job_progress_summary(
        {
            "scope": {"requested_market_hash_names_count": 6484, "full_sweep": True},
            "sources": {
                "steam": {
                    "pending_market_hash_names": 6484,
                    "completed_market_hash_names": 0,
                    "fetched_rows": 0,
                },
                "skinport": {
                    "pending_market_hash_names": 6484,
                    "completed_market_hash_names": 0,
                    "fetched_rows": 0,
                },
            },
        }
    )

    assert summary["total"] == 6484
    assert summary["completed"] == 0
    assert summary["left"] == 6484


def test_time_ago_label_handles_offset_aware_timestamps():
    aware_now = datetime.now(timezone.utc)
    label = _time_ago_label((aware_now - timedelta(minutes=2)).isoformat())

    assert label == "2 minutes ago"


def test_scan_context_lines_explain_freshness_and_quality_mode():
    scan_run = Mock()
    scan_run.report.options = {
        "aggregation": "source-priority",
        "max_price_age_hours": 24,
        "relaxed_quality_filters": False,
    }

    lines = _scan_context_lines(scan_run)

    assert "Pricing mode: Steam first, then Skinport" in lines
    assert "Freshness window: 24 hours" in lines
    assert "Quality filter: trust-first defaults" in lines


def test_scan_context_lines_show_all_results_mode_when_relaxed_filters_are_on():
    scan_run = Mock()
    scan_run.report.options = {
        "aggregation": "source-priority",
        "max_price_age_hours": 24,
        "relaxed_quality_filters": True,
    }

    lines = _scan_context_lines(scan_run)

    assert "Quality filter: all results included" in lines


def test_detail_input_card_shows_exact_float_and_rarity_class():
    markup = _detail_input_card_markup(
        {
            "skin": "XM1014 | Copperflage",
            "rarity": "Mil-Spec",
            "wear": "Well-Worn",
            "float_value": 0.415,
            "price": 0.10,
        }
    )

    assert ">Float<" in markup
    assert "0.415000" in markup
    assert ">Price<" in markup
    assert "0.10" in markup
    assert "rarity-mil-spec" in markup


def test_go_to_tradeup_detail_switches_active_page_and_selection():
    fake_session_state = {}
    fake_rerun = Mock()

    with patch("cs_tradeup.ui.streamlit_app.st.session_state", fake_session_state), patch(
        "cs_tradeup.ui.streamlit_app.st.rerun", fake_rerun
    ):
        _go_to_tradeup_detail(7)

    assert fake_session_state["selected_tradeup_id"] == 7
    assert fake_session_state["pending_active_page"] == "Trade-Up Detail"
    fake_rerun.assert_called_once_with()


def test_result_output_card_uses_same_wear_and_price_blocks():
    markup = _result_output_card_markup(
        {
            "skin": "Glock-18 | Glockingbird",
            "rarity": "Restricted",
            "wear": "Well-Worn",
            "gross_price": 1.54,
            "net_price_after_fee": 1.31,
            "probability": 0.5,
        }
    )

    assert ">Wear<" in markup
    assert ">Market price<" in markup
    assert ">After fee<" in markup
    assert "Well-Worn" in markup
    assert "1.54" in markup
    assert "1.31" in markup
    assert "rarity-restricted" in markup


def test_issue_rows_drop_zero_counts_and_sort_largest_first():
    rows = _issue_rows(
        {
            "missing_output_prices": 2,
            "missing_input_prices": 5,
            "input_stale": 0,
        }
    )

    assert rows == [
        {"key": "missing_input_prices", "label": "Missing input prices", "value": 5},
        {"key": "missing_output_prices", "label": "Missing output prices", "value": 2},
    ]


def test_collection_debug_rows_are_ready_for_table_display():
    rows = _collection_debug_rows(
        (
            CollectionDiagnostic(
                collection="Dust 2",
                input_rarity="Mil-Spec",
                output_rarity="Restricted",
                total_inputs=4,
                priced_inputs=3,
                total_outputs=2,
                priced_outputs=1,
                candidate_tradeups=0,
                status="Needs prices",
                reason="Missing output prices",
            ),
        )
    )

    assert rows == [
        {
            "Collection": "Dust 2",
            "Tier": "Mil-Spec -> Restricted",
            "Status": "Needs prices",
            "Reason": "Missing output prices",
            "Priced inputs": "3/4",
            "Priced outputs": "1/2",
            "Candidates": 0,
        }
    ]


def test_recipe_preview_uses_summary_instead_of_raw_recipe_dump():
    item = {
        "recipe_summary": [
            {"skin": "MP5-SD | Co-Processor", "count": 9},
            {"skin": "AUG | Creeper", "count": 1},
        ],
        "recipe": [
            {"skin": "MP5-SD | Co-Processor", "wear": "Field-Tested"},
            {"skin": "AUG | Creeper", "wear": "Battle-Scarred"},
        ],
    }

    assert _recipe_preview(item) == "9x MP5-SD | Co-Processor · 1x AUG | Creeper"


def test_filter_results_can_filter_by_confidence_only():
    results = [
        {
            "tradeup_name": "AK Strong",
            "collections": ["Dust 2"],
            "recipe": "AK-47",
            "top_outputs": "Blaze",
            "expected_value": 18.0,
            "total_cost": 12.0,
            "roi_percent": 15.0,
            "chance_to_profit": 0.64,
            "confidence_level": "high",
            "confidence_score": 0.9,
        },
        {
            "tradeup_name": "Weak Pick",
            "collections": ["Inferno"],
            "recipe": "UMP-45",
            "top_outputs": "Fade",
            "expected_value": 9.0,
            "total_cost": 12.0,
            "roi_percent": -8.0,
            "chance_to_profit": 0.22,
            "confidence_level": "low",
            "confidence_score": 0.2,
        },
    ]

    filtered = _filter_results(results, confidence_filter="high")

    assert len(filtered) == 1
    assert filtered[0]["tradeup_name"] == "AK Strong"


def test_sort_results_defaults_to_best_opportunities_first():
    results = [
        {
            "tradeup_name": "Okay",
            "expected_value": 13.0,
            "total_cost": 12.0,
            "roi_percent": 4.0,
            "chance_to_profit": 0.48,
            "confidence_level": "medium",
            "confidence_score": 0.6,
        },
        {
            "tradeup_name": "Best",
            "expected_value": 18.0,
            "total_cost": 12.0,
            "roi_percent": 15.0,
            "chance_to_profit": 0.64,
            "confidence_level": "high",
            "confidence_score": 0.9,
        },
    ]

    ordered = _sort_results(results, "Best opportunities")

    assert ordered[0]["tradeup_name"] == "Best"
