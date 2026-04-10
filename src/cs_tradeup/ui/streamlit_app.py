"""Streamlit app for the local trade-up analyzer."""

from __future__ import annotations

import tempfile
from datetime import datetime
from dataclasses import asdict
from html import escape
from pathlib import Path
from urllib.parse import quote, unquote
from zoneinfo import ZoneInfo

import streamlit as st

from cs_tradeup.app import ScanOptions, TradeUpApp
from cs_tradeup.models.enums import PriceAggregation, Rarity
from cs_tradeup.parsers.price_parser import PriceImportError, load_prices
from cs_tradeup.pricing.enrichment import PriceCleaningConfig
from cs_tradeup.runtime import (
    resolve_complete_metadata_path,
    resolve_whats_new_path,
    resolve_workspace_root,
)
from cs_tradeup.ui.helpers import (
    build_home_summary,
    build_results_payload,
    build_transition_health_display,
    load_whats_new,
    preview_price_import,
)

PAGES = {
    "Home": "⌂ Home",
    "Refresh Prices": "↻ Refresh Prices",
    "Scan Trade-Ups": "⌕ Scan Trade-Ups",
    "Results": "▤ Results",
    "Trade-Up Detail": "◎ Trade-Up Detail",
    "Data Health": "✚ Data Health",
}

NAV_LABELS = {
    "Home": "Home",
    "Refresh Prices": "Refresh",
    "Scan Trade-Ups": "Scan",
    "Results": "Results",
    "Trade-Up Detail": "Detail",
    "Data Health": "Data Health",
}

SWEDEN_TZ = ZoneInfo("Europe/Stockholm")
_WHATS_NEW_STORAGE_KEY = "cs_tradeup_whats_new_seen"
_IMAGE_FALLBACK_WEAR_ORDER = (
    "Field-Tested",
    "Minimal Wear",
    "Factory New",
    "Well-Worn",
    "Battle-Scarred",
)
_DIAGNOSTIC_LABELS = {
    "metadata_not_loaded": "Metadata is not loaded",
    "no_price_data_loaded": "No price data loaded",
    "price_rows_not_matching_metadata": "Price rows did not match metadata",
    "unmatched_skins_count": "Unknown skin names",
    "no_collections_with_valid_rarity_transitions": "No valid rarity transitions",
    "no_scannable_collections": "No collections are ready to scan",
    "missing_input_prices": "Missing input prices",
    "missing_output_prices": "Missing output prices",
    "missing_wear_specific_prices": "Missing wear-specific prices",
    "stale_prices_excluded": "Stale prices excluded",
    "low_confidence_prices_excluded": "Candidates removed by quality checks",
    "single_observation_prices_excluded": "Single-observation prices excluded",
    "all_candidate_tradeups_negative_ev": "All candidates are negative EV",
    "all_candidate_tradeups_filtered_by_default_backend_rules": "Default backend rules removed all candidates",
    "input_stale": "Input prices are stale",
    "output_stale": "Output prices are stale",
    "input_single_observation": "Inputs only have one observation",
    "output_single_observation": "Outputs only have one observation",
    "missing_output_wear_prices": "Outputs are missing wear prices",
    "missing_wear_prices": "Skins are missing wear prices",
    "removed_by_quality_filters": "Removed by quality checks",
    "below_confidence_threshold": "Below confidence threshold",
    "below_min_ev": "Below minimum EV",
    "below_min_profit_chance": "Below minimum profit chance",
    "above_max_worst_case_loss": "Above max worst-case loss",
    "wear_target_miss": "Missed the requested wear target",
}


def _go_to_tradeup_detail(tradeup_id: int) -> None:
    st.session_state["selected_tradeup_id"] = tradeup_id
    st.session_state["pending_active_page"] = "Trade-Up Detail"
    st.rerun()


def _ui_rarity_options() -> list[str]:
    return [rarity.value for rarity in Rarity if rarity != Rarity.CONTRABAND]


def _ambient_backdrop_markup() -> str:
    return """
    <div class="ambient-backdrop" aria-hidden="true">
      <div class="ambient-grid"></div>
      <div class="ambient-orb orb-top"></div>
      <div class="ambient-orb orb-side"></div>
      <div class="ambient-orb orb-bottom"></div>
      <div class="ambient-ring ring-left"></div>
      <div class="ambient-ring ring-right"></div>
      <div class="ambient-corner corner-top"></div>
      <div class="ambient-corner corner-bottom"></div>
      <div class="ambient-line line-top"></div>
      <div class="ambient-line line-bottom"></div>
    </div>
    """


def main() -> None:
    st.set_page_config(page_title="CS2 Trade-Up Analyzer", layout="wide")
    _inject_theme()
    st.markdown(_ambient_backdrop_markup(), unsafe_allow_html=True)
    workspace_root = resolve_workspace_root(Path.cwd())
    app = TradeUpApp(workspace_root)
    updates = load_whats_new(resolve_whats_new_path(workspace_root))
    scheduler_status = app.ensure_auto_refresh_scheduler_running()
    if scheduler_status and scheduler_status.get("state") == "error":
        st.session_state["auto_refresh_error"] = scheduler_status.get("message") or scheduler_status.get("error")
    complete_metadata_path = resolve_complete_metadata_path(workspace_root)
    pending_page = st.session_state.pop("pending_active_page", None)
    if pending_page in PAGES:
        st.session_state["active_page"] = pending_page

    with st.sidebar:
        st.markdown(
            """
            <div class="brand">
              <div class="kicker">CS2 TRADE-UPS</div>
              <h1>CS2 Trade-Up Analyzer</h1>
              <p>Clean local scanning.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if "active_page" not in st.session_state:
            st.session_state["active_page"] = "Home"
        page = st.radio(
            "Navigate",
            options=list(PAGES.keys()),
            format_func=lambda key: NAV_LABELS[key],
            label_visibility="collapsed",
            key="active_page",
        )

    if page == "Home":
        _render_top_bar(updates)

    if page == "Home":
        _render_home(app, complete_metadata_path)
    elif page == "Refresh Prices":
        _render_refresh_prices(app)
    elif page == "Scan Trade-Ups":
        _render_scan(app)
    elif page == "Results":
        _render_results()
    elif page == "Trade-Up Detail":
        _render_tradeup_detail()
    elif page == "Data Health":
        _render_data_health(app)


def _inject_theme() -> None:
    st.markdown(
        """
        <style>
        :root { --panel: rgba(11, 20, 31, 0.78); --panel-soft: rgba(15, 25, 38, 0.74); --panel-deep: rgba(9, 17, 27, 0.92); --line: rgba(157, 184, 214, 0.11); --line-strong: rgba(148, 198, 240, 0.18); --text: #edf4fb; --muted: #94a8be; --accent: #68b8ff; --accent-strong: #3f98f2; --accent-soft: rgba(104, 184, 255, 0.12); --cyan: #9cd8ff; --green: #86efc0; --red: #ff8d98; --shadow: 0 26px 70px rgba(0,0,0,0.26); --shadow-soft: 0 16px 36px rgba(2, 8, 15, 0.22); }
        html, body, [data-testid="stAppViewContainer"], [data-testid="stApp"] { background:
            radial-gradient(circle at top left, rgba(133, 206, 255, 0.12), transparent 24%),
            radial-gradient(circle at bottom right, rgba(116, 171, 255, 0.09), transparent 24%),
            linear-gradient(180deg, #061019 0%, #09131d 48%, #0b1520 100%);
            color: var(--text);
            font-family: "Segoe UI", "Helvetica Neue", sans-serif;
        }
        .ambient-backdrop {
            position: fixed;
            inset: 0;
            pointer-events: none;
            z-index: 0;
            overflow: hidden;
        }
        .ambient-grid, .ambient-orb, .ambient-ring, .ambient-corner, .ambient-line {
            position: absolute;
            pointer-events: none;
        }
        .ambient-grid {
            inset: 0;
            opacity: 0.16;
            background-image:
                linear-gradient(rgba(140, 194, 236, 0.035) 1px, transparent 1px),
                linear-gradient(90deg, rgba(140, 194, 236, 0.03) 1px, transparent 1px);
            background-size: 112px 112px;
            mask-image: radial-gradient(circle at center, rgba(0,0,0,0.72), transparent 80%);
        }
        .ambient-orb {
            border-radius: 999px;
            filter: blur(70px);
            opacity: 0.28;
            animation: driftGlow 18s ease-in-out infinite alternate;
        }
        .ambient-orb.orb-top {
            top: -4.5rem;
            right: -3rem;
            width: 20rem;
            height: 20rem;
            background: radial-gradient(circle, rgba(116, 196, 255, 0.22), rgba(33, 82, 130, 0.04) 68%, transparent 76%);
        }
        .ambient-orb.orb-side {
            top: 38%;
            left: -7rem;
            width: 16rem;
            height: 16rem;
            background: radial-gradient(circle, rgba(81, 152, 214, 0.16), rgba(20, 55, 93, 0.03) 72%, transparent 78%);
            animation-delay: 4s;
        }
        .ambient-orb.orb-bottom {
            right: 8%;
            bottom: -8rem;
            width: 22rem;
            height: 22rem;
            background: radial-gradient(circle, rgba(80, 156, 225, 0.14), rgba(14, 33, 54, 0.02) 70%, transparent 78%);
            animation-delay: 7s;
        }
        .ambient-ring {
            width: 18rem;
            height: 18rem;
            border-radius: 999px;
            border: 1px solid rgba(140, 198, 242, 0.08);
            opacity: 0.46;
        }
        .ambient-ring.ring-left { top: 5rem; left: -9rem; }
        .ambient-ring.ring-right { right: -7rem; bottom: 8rem; width: 15rem; height: 15rem; }
        .ambient-corner { width: 14rem; height: 14rem; opacity: 0.5; }
        .ambient-corner.corner-top {
            top: 1.25rem;
            right: 1.15rem;
            border-top: 1px solid rgba(156, 216, 255, 0.2);
            border-right: 1px solid rgba(156, 216, 255, 0.2);
            border-radius: 0 28px 0 0;
        }
        .ambient-corner.corner-bottom {
            left: 1.3rem;
            bottom: 1.2rem;
            border-left: 1px solid rgba(156, 216, 255, 0.14);
            border-bottom: 1px solid rgba(156, 216, 255, 0.14);
            border-radius: 0 0 0 28px;
        }
        .ambient-line {
            height: 1px;
            background: linear-gradient(90deg, transparent, rgba(156, 216, 255, 0.18), transparent);
            opacity: 0.6;
        }
        .ambient-line.line-top { top: 4.4rem; right: 9rem; width: 16rem; }
        .ambient-line.line-bottom { bottom: 5.2rem; left: 5rem; width: 14rem; }
        [data-testid="stAppViewContainer"]::before, [data-testid="stAppViewContainer"]::after {
            content: "";
            position: fixed;
            width: 18rem;
            height: 18rem;
            pointer-events: none;
            opacity: 0.7;
            z-index: 0;
        }
        [data-testid="stAppViewContainer"]::before {
            top: 1.4rem;
            left: 1.4rem;
            border-top: 1px solid rgba(156, 216, 255, 0.26);
            border-left: 1px solid rgba(156, 216, 255, 0.26);
            border-radius: 24px 0 0 0;
        }
        [data-testid="stAppViewContainer"]::after {
            right: 1.4rem;
            bottom: 1.4rem;
            border-right: 1px solid rgba(156, 216, 255, 0.16);
            border-bottom: 1px solid rgba(156, 216, 255, 0.16);
            border-radius: 0 0 24px 0;
        }
        .main .block-container { position: relative; z-index: 1; max-width: 1180px; padding-top: 1.35rem; padding-bottom: 1.4rem; }
        [data-testid="stSidebar"] {
            background:
                radial-gradient(circle at top right, rgba(102, 182, 255, 0.08), transparent 28%),
                linear-gradient(180deg, rgba(8, 17, 27, 0.96), rgba(9, 18, 28, 0.94));
            border-right: 1px solid rgba(156, 216, 255, 0.08);
            backdrop-filter: blur(18px);
            box-shadow: inset -1px 0 0 rgba(255,255,255,0.02);
        }
        .brand { position: relative; margin-bottom: 0.85rem; padding: 0.25rem 0.05rem 0.95rem 0.05rem; }
        .brand:after { content: ""; position: absolute; inset: auto 0 0 0; height: 1px; background: linear-gradient(90deg, rgba(255,255,255,0), rgba(156,216,255,0.26), rgba(255,255,255,0)); }
        .kicker { color: var(--cyan); font-size: 0.7rem; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase; }
        .brand h1 { margin: 0.34rem 0 0.18rem 0; font-size: 1.25rem; line-height: 1.08; letter-spacing: -0.02em; }
        .brand p, .stCaption { color: var(--muted); }
        .stRadio > div[role="radiogroup"] { gap: 0.3rem; }
        .stRadio > div[role="radiogroup"] label { border-radius: 14px; padding: 0.38rem 0.34rem 0.38rem 0.34rem; transition: background 160ms ease, border-color 160ms ease; border: 1px solid transparent; }
        .stRadio > div[role="radiogroup"] label:hover { background: rgba(255,255,255,0.03); }
        .stRadio > div[role="radiogroup"] label[data-checked="true"] { background: rgba(255,255,255,0.04); border: 1px solid rgba(104, 184, 255, 0.26); }
        .hero { position: relative; overflow: hidden; margin-bottom: 0.9rem; padding: 1.05rem 1.15rem; border: 1px solid rgba(156, 216, 255, 0.1); border-radius: 22px; box-shadow: var(--shadow), inset 0 1px 0 rgba(255,255,255,0.025); background: linear-gradient(180deg, rgba(14, 23, 36, 0.95), rgba(10, 18, 28, 0.9)); backdrop-filter: blur(22px); animation: fadeUp 220ms ease; }
        .hero:before { content: ""; position: absolute; inset: 0; background: linear-gradient(135deg, rgba(255,255,255,0.04), transparent 48%); pointer-events: none; }
        .hero:after { content: ""; position: absolute; inset: auto 12% 0 12%; height: 1px; background: linear-gradient(90deg, transparent, rgba(156, 216, 255, 0.18), transparent); pointer-events: none; }
        .hero .eyebrow { color: var(--cyan); font-size: 0.7rem; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase; }
        .hero h2 { margin: 0.28rem 0 0 0; font-size: 1.55rem; line-height: 1.05; letter-spacing: -0.03em; }
        .hero p { max-width: 620px; margin: 0.28rem 0 0 0; color: var(--muted); line-height: 1.5; font-size: 0.94rem; }
        .stat-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 0.75rem; margin-bottom: 0.9rem; }
        .stat-card, .trade-card { background: linear-gradient(180deg, rgba(14, 23, 36, 0.92), rgba(10, 17, 27, 0.88)); border: 1px solid rgba(156, 216, 255, 0.08); border-radius: 18px; box-shadow: var(--shadow-soft), inset 0 1px 0 rgba(255,255,255,0.025); transition: border-color 180ms ease, transform 180ms ease, box-shadow 180ms ease; backdrop-filter: blur(18px); }
        .stat-card:hover, .trade-card:hover { border-color: rgba(156, 216, 255, 0.18); transform: translateY(-1px); box-shadow: 0 22px 48px rgba(5, 12, 22, 0.28), 0 0 0 1px rgba(104, 184, 255, 0.03); }
        .stat-card { padding: 0.9rem; }
        .stat-label { color: var(--muted); text-transform: uppercase; font-size: 0.68rem; font-weight: 700; letter-spacing: 0.10em; }
        .stat-value { margin-top: 0.22rem; font-size: 1.38rem; font-weight: 700; }
        .stat-note { margin-top: 0.18rem; color: var(--muted); font-size: 0.84rem; }
        [data-testid="stVerticalBlockBorderWrapper"], [data-testid="stMetric"], .stExpander { border: 1px solid rgba(156, 216, 255, 0.08) !important; border-radius: 18px !important; background: linear-gradient(180deg, rgba(14, 23, 36, 0.92), rgba(10, 17, 27, 0.88)) !important; box-shadow: var(--shadow-soft), inset 0 1px 0 rgba(255,255,255,0.025); backdrop-filter: blur(16px); }
        .stButton > button, .stDownloadButton > button { border-radius: 14px; border: 1px solid rgba(156,216,255,0.16); background: linear-gradient(180deg, rgba(88, 161, 230, 0.96), rgba(56, 124, 198, 0.96)); color: white; font-weight: 600; box-shadow: 0 12px 26px rgba(20, 63, 109, 0.22), inset 0 1px 0 rgba(255,255,255,0.12); transition: transform 160ms ease, filter 160ms ease, box-shadow 160ms ease, border-color 160ms ease; min-height: 2.7rem; }
        .stButton > button:hover, .stDownloadButton > button:hover { filter: brightness(1.03); transform: translateY(-1px); box-shadow: 0 16px 30px rgba(20, 63, 109, 0.28); border-color: rgba(180, 224, 255, 0.28); }
        .stSelectbox [data-baseweb="select"], .stMultiSelect [data-baseweb="select"], .stNumberInput input, .stTextArea textarea { background: linear-gradient(180deg, rgba(255,255,255,0.05), rgba(255,255,255,0.025)) !important; border-radius: 14px !important; border: 1px solid rgba(151,177,205,0.10) !important; box-shadow: inset 0 1px 0 rgba(255,255,255,0.02); }
        .stCheckbox label, .stRadio label, .stSelectbox label, .stTextArea label, .stNumberInput label, .stMultiSelect label { color: var(--muted) !important; }
        [data-baseweb="slider"] > div > div { background: linear-gradient(90deg, var(--cyan), var(--accent)) !important; }
        .section-title { margin-bottom: 0.35rem; font-size: 0.94rem; font-weight: 700; letter-spacing: 0.01em; }
        .section-note { display: none; }
        .main .block-container > div[data-testid="stButton"]:first-of-type { position: fixed; top: 0.42rem; right: 6.7rem; z-index: 1000; margin: 0; }
        .main .block-container > div[data-testid="stButton"]:first-of-type button {
            position: relative;
            min-height: 2.08rem;
            height: 2.08rem;
            padding: 0 0.9rem;
            border-radius: 999px;
            border: 1px solid rgba(156, 216, 255, 0.16);
            background: linear-gradient(180deg, rgba(19, 29, 42, 0.95), rgba(11, 18, 29, 0.96));
            color: #edf4fb;
            font-size: 0.84rem;
            box-shadow: 0 12px 28px rgba(0,0,0,0.2), inset 0 1px 0 rgba(255,255,255,0.04);
        }
        .main .block-container > div[data-testid="stButton"]:first-of-type button:hover {
            border-color: rgba(104, 184, 255, 0.30);
            background: linear-gradient(180deg, rgba(23, 36, 51, 0.98), rgba(13, 23, 35, 0.98));
        }
        .main .block-container > div[data-testid="stButton"]:first-of-type button[data-unseen="true"]::after {
            content: "!";
            position: absolute;
            top: -0.22rem;
            right: -0.18rem;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 0.98rem;
            height: 0.98rem;
            border-radius: 999px;
            background: #ff4d4f;
            color: #ffffff;
            font-size: 0.66rem;
            font-weight: 800;
            line-height: 1;
            border: 1px solid rgba(255,255,255,0.16);
            box-shadow: 0 8px 18px rgba(255, 77, 79, 0.28);
        }
        .whats-new-badge-floating {
            position: fixed;
            top: 0.28rem;
            right: 6.5rem;
            z-index: 1001;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 0.98rem;
            height: 0.98rem;
            border-radius: 999px;
            background: #ff4d4f;
            color: #ffffff;
            font-size: 0.66rem;
            font-weight: 800;
            line-height: 1;
            border: 1px solid rgba(255,255,255,0.16);
            box-shadow: 0 8px 18px rgba(255, 77, 79, 0.28);
            pointer-events: none;
        }
        @media (max-width: 980px) {
            .main .block-container > div[data-testid="stButton"]:first-of-type { top: 0.62rem; right: 1rem; }
            .whats-new-badge-floating { top: 0.48rem; right: 0.78rem; }
        }
        .updates-dialog-list { display: grid; gap: 0.7rem; margin-top: 0.35rem; }
        .updates-dialog-item { padding: 0.95rem 1rem; border-radius: 16px; border: 1px solid rgba(151,177,205,0.10); background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.02)); box-shadow: inset 0 1px 0 rgba(255,255,255,0.02); }
        .updates-dialog-top { display: flex; align-items: center; gap: 0.55rem; flex-wrap: wrap; margin-bottom: 0.32rem; }
        .updates-dialog-title { font-weight: 700; }
        .updates-dialog-date { color: var(--muted); font-size: 0.82rem; }
        .updates-dialog-desc { color: var(--muted); line-height: 1.45; }
        .updates-dialog-badge { padding: 0.18rem 0.46rem; border-radius: 999px; font-size: 0.7rem; font-weight: 700; color: white; background: linear-gradient(135deg, var(--accent), var(--accent-strong)); }
        .trade-card { position: relative; overflow: hidden; padding: 1rem; margin-bottom: 0.9rem; }
        .trade-card:before { content: ""; position: absolute; inset: 0 0 auto 0; height: 1px; background: linear-gradient(90deg, transparent, rgba(134,215,255,0.34), transparent); }
        .trade-card.selected { border-color: rgba(104, 184, 255, 0.42); box-shadow: 0 22px 44px rgba(32, 78, 124, 0.24); }
        .trade-card.selected:after { content: ""; position: absolute; inset: 0; border: 1px solid rgba(104, 184, 255, 0.28); border-radius: 18px; pointer-events: none; }
        .trade-title { font-size: 1rem; font-weight: 700; line-height: 1.25; }
        .trade-sub { color: var(--muted); font-size: 0.86rem; line-height: 1.45; margin-top: 0.22rem; }
        .trade-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.6rem; margin: 0.7rem 0; }
        .trade-metric { padding: 0.65rem 0.7rem; border-radius: 12px; background: rgba(255,255,255,0.03); border: 1px solid rgba(151,177,205,0.10); }
        .trade-metric .label { color: var(--muted); font-size: 0.68rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; }
        .trade-metric .value { margin-top: 0.2rem; font-size: 1rem; font-weight: 700; }
        .spotlight { margin-bottom: 0.95rem; padding: 1rem 1.05rem; border-radius: 20px; border: 1px solid rgba(104, 184, 255, 0.18); background: linear-gradient(180deg, rgba(16, 27, 41, 0.96), rgba(10, 18, 28, 0.9)); box-shadow: var(--shadow-soft), inset 0 1px 0 rgba(255,255,255,0.03); }
        .spotlight-top { display: flex; align-items: center; justify-content: space-between; gap: 0.8rem; flex-wrap: wrap; }
        .spotlight-kicker { color: var(--cyan); font-size: 0.72rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.12em; }
        .spotlight-title { margin-top: 0.2rem; font-size: 1.18rem; font-weight: 700; letter-spacing: -0.02em; }
        .spotlight-sub { margin-top: 0.22rem; color: var(--muted); line-height: 1.45; }
        .spotlight-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0.65rem; margin-top: 0.85rem; }
        .spotlight-metric { padding: 0.7rem; border-radius: 14px; background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.02)); border: 1px solid rgba(151,177,205,0.10); box-shadow: inset 0 1px 0 rgba(255,255,255,0.02); }
        .spotlight-metric .label { color: var(--muted); font-size: 0.68rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; }
        .spotlight-metric .value { margin-top: 0.18rem; font-size: 1rem; font-weight: 700; }
        .badge-row { display: flex; gap: 0.45rem; flex-wrap: wrap; align-items: center; margin-top: 0.75rem; }
        .good { color: var(--green); }
        .bad { color: var(--red); }
        .chip { display: inline-block; padding: 0.28rem 0.58rem; border-radius: 999px; font-size: 0.73rem; font-weight: 600; border: 1px solid rgba(156,216,255,0.14); background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.02)); color: var(--cyan); box-shadow: inset 0 1px 0 rgba(255,255,255,0.02); }
        .quality-strong { color: #7ef0bd; border-color: rgba(126,240,189,0.18); background: rgba(126,240,189,0.08); }
        .quality-worth { color: #ffd979; border-color: rgba(255,217,121,0.18); background: rgba(255,217,121,0.08); }
        .quality-risk { color: #ff9ca6; border-color: rgba(255,156,166,0.18); background: rgba(255,156,166,0.08); }
        .confidence-high { color: #9fe9c8; }
        .confidence-medium { color: #ffe38f; }
        .confidence-low { color: #ffadb6; }
        .detail-hero { margin-bottom: 0.9rem; padding: 1.05rem 1.15rem; border-radius: 20px; border: 1px solid rgba(156, 216, 255, 0.08); background: linear-gradient(180deg, rgba(14, 23, 36, 0.92), rgba(10, 17, 27, 0.88)); box-shadow: var(--shadow-soft), inset 0 1px 0 rgba(255,255,255,0.025); }
        .detail-side { padding: 0.95rem; border-radius: 18px; border: 1px solid rgba(156, 216, 255, 0.08); background: linear-gradient(180deg, rgba(14, 23, 36, 0.92), rgba(10, 17, 27, 0.88)); box-shadow: var(--shadow-soft), inset 0 1px 0 rgba(255,255,255,0.025); }
        .detail-side h3 { margin: 0 0 0.65rem 0; font-size: 0.98rem; }
        .detail-side p { margin: 0.25rem 0 0 0; color: var(--muted); line-height: 1.45; }
        .mini-list { display: grid; gap: 0.55rem; }
        .mini-card { padding: 0.75rem 0.8rem; border-radius: 14px; border: 1px solid rgba(151,177,205,0.10); background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.02)); box-shadow: inset 0 1px 0 rgba(255,255,255,0.02); }
        .mini-card strong { display: block; margin-bottom: 0.15rem; }
        .warning-stack { display: grid; gap: 0.65rem; }
        .warning-card { padding: 0.85rem 0.9rem; border-radius: 14px; border: 1px solid rgba(255,156,166,0.16); background: rgba(255,156,166,0.05); }
        .clean-card { padding: 0.85rem 0.9rem; border-radius: 14px; border: 1px solid rgba(126,240,189,0.16); background: rgba(126,240,189,0.05); }
        .visual-section { margin-top: 0.82rem; }
        .visual-label { color: var(--muted); font-size: 0.72rem; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; }
        .skin-thumb-strip, .skin-output-grid, .skin-input-grid { display: grid; gap: 0.72rem; margin-top: 0.5rem; }
        .skin-thumb-strip { grid-template-columns: repeat(auto-fit, minmax(92px, 1fr)); }
        .skin-output-grid { grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
        .skin-input-grid { grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); }
        .skin-thumb, .skin-card {
            position: relative;
            overflow: hidden;
            border-radius: 16px;
            border: 1px solid rgba(151,177,205,0.10);
            background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.022));
            transition: transform 160ms ease, border-color 160ms ease, box-shadow 160ms ease;
        }
        .skin-thumb:hover, .skin-card:hover {
            transform: translateY(-1px);
            border-color: rgba(156,216,255,0.20);
            box-shadow: 0 12px 26px rgba(18, 39, 60, 0.26);
        }
        .skin-thumb-link, .skin-image-link { display: block; text-decoration: none; color: inherit; }
        .skin-thumb-image-wrap, .skin-card-image-wrap {
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 0.6rem;
            background:
                radial-gradient(circle at top, rgba(156,216,255,0.12), transparent 58%),
                linear-gradient(180deg, rgba(16,27,40,0.95), rgba(10,18,28,0.92));
        }
        .skin-thumb-image-wrap { min-height: 88px; }
        .skin-card-image-wrap { min-height: 148px; }
        .skin-thumb img, .skin-card img {
            width: 100%;
            height: 100%;
            object-fit: contain;
            transform-origin: center;
            transition: transform 180ms ease, filter 180ms ease;
        }
        .skin-thumb:hover img, .skin-card:hover img { transform: scale(1.035); filter: drop-shadow(0 8px 14px rgba(0,0,0,0.24)); }
        .skin-thumb img { max-width: 76px; max-height: 76px; }
        .skin-card img { max-width: 132px; max-height: 132px; }
        .skin-thumb-copy, .skin-card-copy { padding: 0.62rem 0.72rem 0.75rem; }
        .skin-thumb-name, .skin-card-name { font-weight: 700; line-height: 1.35; }
        .skin-thumb-name { font-size: 0.74rem; }
        .skin-card-name { font-size: 0.9rem; }
        .skin-thumb-meta, .skin-card-meta, .skin-card-note { margin-top: 0.18rem; color: var(--muted); line-height: 1.4; }
        .skin-thumb-meta { font-size: 0.7rem; }
        .skin-card-meta, .skin-card-note { font-size: 0.8rem; }
        .skin-card-float {
            margin-top: 0.35rem;
            padding: 0.42rem 0.55rem;
            border-radius: 12px;
            border: 1px solid rgba(156,216,255,0.14);
            background: rgba(156,216,255,0.06);
            color: var(--text);
            font-size: 0.8rem;
            font-weight: 700;
            line-height: 1.35;
        }
        .skin-card-float .label {
            display: block;
            margin-bottom: 0.14rem;
            color: var(--muted);
            font-size: 0.66rem;
            font-weight: 700;
            text-transform: uppercase;
            letter-spacing: 0.08em;
        }
        .skin-thumb-count {
            position: absolute;
            top: 0.45rem;
            right: 0.45rem;
            padding: 0.18rem 0.42rem;
            border-radius: 999px;
            border: 1px solid rgba(156,216,255,0.20);
            background: rgba(8,17,27,0.82);
            color: var(--cyan);
            font-size: 0.68rem;
            font-weight: 700;
        }
        .skin-card-note strong { color: var(--text); }
        .issue-grid, .readiness-grid { display: grid; gap: 0.7rem; margin-top: 0.75rem; }
        .issue-grid { grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); }
        .readiness-grid { grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); }
        .issue-card, .readiness-card, .list-panel {
            padding: 0.9rem 0.95rem;
            border-radius: 16px;
            border: 1px solid rgba(151,177,205,0.10);
            background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.02));
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.02);
        }
        .issue-card.warn, .list-panel.warn { border-color: rgba(255,217,121,0.18); background: rgba(255,217,121,0.06); }
        .issue-card.danger, .list-panel.danger { border-color: rgba(255,156,166,0.18); background: rgba(255,156,166,0.06); }
        .issue-card.info, .list-panel.info { border-color: rgba(156,216,255,0.16); background: rgba(156,216,255,0.05); }
        .issue-card.good, .list-panel.good, .readiness-card.ready { border-color: rgba(126,240,189,0.18); background: rgba(126,240,189,0.06); }
        .issue-eyebrow, .list-title, .readiness-top { color: var(--muted); font-size: 0.72rem; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; }
        .issue-value { margin-top: 0.18rem; font-size: 1.4rem; font-weight: 700; }
        .issue-label, .readiness-title { margin-top: 0.2rem; font-size: 0.95rem; font-weight: 700; line-height: 1.35; }
        .issue-copy, .list-empty, .readiness-copy, .list-panel li { margin-top: 0.22rem; color: var(--muted); line-height: 1.5; }
        .list-panel ul { margin: 0.45rem 0 0 1rem; padding: 0; }
        .list-panel li + li { margin-top: 0.24rem; }
        .readiness-top { display: flex; align-items: center; justify-content: space-between; gap: 0.6rem; }
        .status-pill {
            display: inline-flex;
            align-items: center;
            padding: 0.2rem 0.5rem;
            border-radius: 999px;
            font-size: 0.72rem;
            font-weight: 700;
            background: rgba(255,255,255,0.05);
            color: var(--cyan);
            border: 1px solid rgba(156,216,255,0.14);
        }
        .status-pill.warn { color: #ffe38f; border-color: rgba(255,217,121,0.18); background: rgba(255,217,121,0.08); }
        .status-pill.good { color: #9fe9c8; border-color: rgba(126,240,189,0.18); background: rgba(126,240,189,0.08); }
        .status-pill.partial { color: #ffcb8b; border-color: rgba(255, 186, 102, 0.18); background: rgba(255, 186, 102, 0.08); }
        .status-pill.blocked { color: #ff9aa5; border-color: rgba(255, 128, 143, 0.18); background: rgba(255, 128, 143, 0.08); }
        .mini-metrics { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.55rem; margin-top: 0.8rem; }
        .mini-metric { padding: 0.65rem 0.7rem; border-radius: 12px; border: 1px solid rgba(151,177,205,0.10); background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.02)); box-shadow: inset 0 1px 0 rgba(255,255,255,0.02); }
        .mini-metric .label { color: var(--muted); font-size: 0.68rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; }
        .mini-metric .value { margin-top: 0.16rem; font-size: 0.95rem; font-weight: 700; }
        .coverage-heatmap { margin-top: 1rem; }
        .coverage-legend { display: flex; flex-wrap: wrap; gap: 0.55rem; margin: 0.5rem 0 1rem 0; }
        .coverage-legend-item {
            display: inline-flex;
            align-items: center;
            gap: 0.45rem;
            padding: 0.38rem 0.62rem;
            border-radius: 999px;
            border: 1px solid rgba(151, 177, 205, 0.10);
            background: rgba(255,255,255,0.03);
            color: var(--muted);
            font-size: 0.76rem;
            font-weight: 600;
        }
        .coverage-legend-dot {
            width: 0.62rem;
            height: 0.62rem;
            border-radius: 999px;
            display: inline-block;
            box-shadow: 0 0 0 1px rgba(255,255,255,0.06), 0 0 16px rgba(0,0,0,0.14);
        }
        .coverage-legend-dot.ready, .coverage-card.ready::before { background: linear-gradient(180deg, rgba(102, 236, 185, 0.98), rgba(57, 186, 128, 0.92)); }
        .coverage-legend-dot.almost, .coverage-card.almost::before { background: linear-gradient(180deg, rgba(255, 222, 122, 0.98), rgba(228, 181, 66, 0.92)); }
        .coverage-legend-dot.partial, .coverage-card.partial::before { background: linear-gradient(180deg, rgba(255, 182, 96, 0.98), rgba(235, 133, 54, 0.92)); }
        .coverage-legend-dot.blocked, .coverage-card.blocked::before { background: linear-gradient(180deg, rgba(255, 126, 141, 0.98), rgba(230, 86, 104, 0.92)); }
        .coverage-legend-dot.empty { background: rgba(146, 163, 185, 0.7); }
        .coverage-tier { margin-top: 1rem; padding: 1rem 1.05rem; border-radius: 20px; border: 1px solid rgba(151,177,205,0.10); background: linear-gradient(180deg, rgba(255,255,255,0.032), rgba(255,255,255,0.016)); box-shadow: var(--shadow-soft); }
        .coverage-tier-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; margin-bottom: 0.9rem; }
        .coverage-tier-title { font-size: 1rem; font-weight: 700; color: var(--text); }
        .coverage-tier-note { color: var(--muted); font-size: 0.82rem; line-height: 1.45; margin-top: 0.18rem; }
        .coverage-tier-pill { padding: 0.12rem 0.42rem; font-size: 0.64rem; min-height: 1.35rem; }
        .coverage-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 0.8rem; }
        .coverage-card {
            position: relative;
            padding: 0.88rem 0.92rem 0.94rem 0.92rem;
            border-radius: 18px;
            overflow: hidden;
            border: 1px solid rgba(151,177,205,0.11);
            background: linear-gradient(180deg, rgba(11, 20, 31, 0.88), rgba(13, 23, 35, 0.82));
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.03), var(--shadow-soft);
        }
        .coverage-card::before {
            content: "";
            position: absolute;
            inset: 0 0 auto 0;
            height: 3px;
        }
        .coverage-card::after {
            content: "";
            position: absolute;
            inset: auto -1.5rem -2rem auto;
            width: 7rem;
            height: 7rem;
            border-radius: 999px;
            filter: blur(28px);
            opacity: 0.12;
            background: currentColor;
        }
        .coverage-card.ready { color: #55d6a4; }
        .coverage-card.almost { color: #f1c75d; }
        .coverage-card.partial { color: #f0a24c; }
        .coverage-card.blocked { color: #ef7384; }
        .coverage-card-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 0.75rem; }
        .coverage-card-name { color: var(--text); font-weight: 700; line-height: 1.35; font-size: 0.93rem; }
        .coverage-card-sub { color: var(--muted); font-size: 0.76rem; margin-top: 0.24rem; }
        .coverage-card-metrics { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.48rem; margin-top: 0.78rem; }
        .coverage-card-metric { padding: 0.56rem 0.6rem; border-radius: 13px; border: 1px solid rgba(151,177,205,0.08); background: rgba(255,255,255,0.03); }
        .coverage-card-metric .label { font-size: 0.66rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.08em; font-weight: 700; }
        .coverage-card-metric .value { margin-top: 0.15rem; font-size: 0.92rem; font-weight: 700; color: var(--text); }
        .coverage-card-foot { margin-top: 0.72rem; color: var(--muted); font-size: 0.76rem; line-height: 1.5; }
        .verification-note { margin-top: 0.75rem; }
        .rarity-label { display: flex; align-items: center; min-height: 2.1rem; padding: 0.2rem 0.15rem; font-weight: 700; letter-spacing: 0.01em; }
        .rarity-mil-spec { color: #78b8ff; }
        .rarity-restricted { color: #bb8cff; }
        .rarity-classified { color: #ff8fd2; }
        .rarity-covert { color: #ff7f88; }
        .rarity-consumer { color: #d5dde8; }
        .rarity-industrial { color: #bdd1e3; }
        .rarity-base-grade { color: #d5dde8; }
        [data-testid="stDataFrame"] { border-radius: 18px; overflow: hidden; border: 1px solid var(--line); }
        [data-baseweb="tab-list"] { gap: 0.35rem; }
        button[kind="tab"] { border-radius: 999px !important; background: rgba(255,255,255,0.03) !important; border: 1px solid transparent !important; }
        button[kind="tab"][aria-selected="true"] { border-color: rgba(156,216,255,0.24) !important; background: rgba(255,255,255,0.05) !important; }
        @media (max-width: 980px) {
            .spotlight-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
            .mini-metrics { grid-template-columns: 1fr; }
        }
        @keyframes fadeUp { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: translateY(0); } }
        @keyframes driftGlow { from { transform: translate3d(0, 0, 0) scale(1); } to { transform: translate3d(0, 10px, 0) scale(1.03); } }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _hero(eyebrow: str, title: str, body: str = "") -> None:
    body_html = f"<p>{body}</p>" if body else ""
    st.markdown(f"<div class='hero'><div class='eyebrow'>{eyebrow}</div><h2>{title}</h2>{body_html}</div>", unsafe_allow_html=True)


def _stat_strip(items: list[tuple[str, object, str]]) -> None:
    html = "".join(
        f"<div class='stat-card'><div class='stat-label'>{label}</div><div class='stat-value'>{value}</div><div class='stat-note'>{note}</div></div>"
        for label, value, note in items
    )
    st.markdown(f"<div class='stat-strip'>{html}</div>", unsafe_allow_html=True)


def _money(value: object) -> str:
    return "N/A" if value is None else f"{float(value):.2f}"


def _pct(value: object) -> str:
    return "N/A" if value is None else f"{float(value):.1f}%"


def _swedish_time(value: object) -> str:
    if not value:
        return "No prices yet"
    from datetime import datetime

    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        parsed = value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SWEDEN_TZ)
    else:
        parsed = parsed.astimezone(SWEDEN_TZ)
    return parsed.strftime("%Y-%m-%d %H:%M")


def _friendly_refresh_error(exc: Exception) -> str:
    message = _refresh_error_detail(str(exc))
    lowered = message.lower()
    if (
        "winerror 10013" in lowered
        or "socket" in lowered
        or "forbidden by its access permissions" in lowered
    ):
        return (
            "Automatic refresh could not reach the pricing service. "
            "Outbound network access appears to be blocked by this environment, Windows, or a firewall."
        )
    if "getaddrinfo failed" in lowered or "temporary failure in name resolution" in lowered:
        return "Automatic refresh could not find the pricing service. Check your internet connection and try again."
    if "http error 429" in lowered or "too many requests" in lowered or "rate limit" in lowered:
        return "Automatic refresh is being rate limited right now. Wait a minute, then try again or refresh fewer items at once."
    if "brotli-compressed responses" in lowered or "http 406" in lowered:
        return "Automatic refresh needs the app to run with the project venv and its installed dependencies."
    if (
        "unicode decode" in lowered
        or "codec can't decode" in lowered
        or "content-encoding" in lowered
        or "out-of-stock response" in lowered
        or "gzip" in lowered
    ):
        return "Automatic refresh got an unreadable response from the pricing service. Try again in a moment."
    if "timed out" in lowered or "timeout" in lowered:
        return "Automatic refresh timed out while waiting for the pricing service. Try again in a moment."
    if "skinport" in lowered or "refresh-skinport-prices" in lowered:
        cleaned = message.removeprefix("RuntimeError: ").strip()
        if cleaned and cleaned.lower() != "skinport refresh subprocess failed.":
            return cleaned
        return "Automatic refresh failed while talking to the pricing service. Try again in a moment."
    return message


def _refresh_error_detail(message: str) -> str:
    trimmed = message.strip()
    if "Traceback" in trimmed:
        lines = [line.strip() for line in trimmed.splitlines() if line.strip()]
        for line in reversed(lines):
            if not line.startswith("File "):
                trimmed = line
                break
    for prefix in (
        "Failed to fetch Skinport prices:",
        "RuntimeError: Failed to fetch Skinport prices:",
    ):
        if prefix in trimmed:
            detail = trimmed.split(prefix, 1)[1].strip()
            if detail:
                return detail
    return trimmed


def _scan_input_rarity_options() -> list[str]:
    return ["All"] + _ui_rarity_options()


def _rarity_css_class(value: str) -> str:
    return (
        value.lower()
        .replace(" ", "-")
        .replace("/", "-")
    )


def _rarity_name_class(value: str | None) -> str:
    return f"rarity-{_rarity_css_class(value or 'consumer')}"


def _render_rarity_filter_checklist(
    *,
    key_prefix: str,
    options: list[str],
    default: list[str],
) -> list[str]:
    selected: list[str] = []
    columns = st.columns(2, gap="small")
    for index, option in enumerate(options):
        state_key = f"{key_prefix}_{_rarity_css_class(option)}"
        if state_key not in st.session_state:
            st.session_state[state_key] = option in default
        with columns[index % 2]:
            toggle_col, label_col = st.columns([0.18, 0.82], gap="small")
            with toggle_col:
                checked = st.checkbox(option, key=state_key, label_visibility="collapsed")
            with label_col:
                st.markdown(
                    f"<div class='rarity-label rarity-{_rarity_css_class(option)}'>{option}</div>",
                    unsafe_allow_html=True,
                )
            if checked:
                selected.append(option)
    return selected


def _nonzero_items(values: dict[str, int]) -> dict[str, int]:
    return {key: value for key, value in values.items() if value}


def _tradeup_score(item: dict[str, object]) -> float:
    cost = float(item.get("total_cost") or 0.0)
    ev = float(item.get("expected_value") or 0.0)
    roi = float(item.get("roi_percent") or 0.0)
    chance = float(item.get("chance_to_profit") or 0.0)
    confidence = float(item.get("confidence_score") or 0.0)
    profit = ev - cost
    return (profit * 1.8) + (roi * 0.55) + (chance * 35.0) + (confidence * 12.0)


def _tradeup_quality_label(item: dict[str, object]) -> str:
    ev = float(item.get("expected_value") or 0.0)
    cost = float(item.get("total_cost") or 0.0)
    roi = float(item.get("roi_percent") or 0.0)
    chance = float(item.get("chance_to_profit") or 0.0)
    confidence = str(item.get("confidence_level") or "").lower()
    if ev >= cost and roi >= 8.0 and chance >= 0.60 and confidence in {"high", "medium"}:
        return "Strong pick"
    if ev >= cost and chance >= 0.45:
        return "Worth a look"
    return "High risk"


def _tradeup_quality_class(item: dict[str, object]) -> str:
    label = _tradeup_quality_label(item)
    if label == "Strong pick":
        return "quality-strong"
    if label == "Worth a look":
        return "quality-worth"
    return "quality-risk"


def _confidence_class(level: str) -> str:
    normalized = (level or "").lower()
    if normalized == "high":
        return "confidence-high"
    if normalized == "medium":
        return "confidence-medium"
    return "confidence-low"


def _sort_results(results: list[dict[str, object]], sort_by: str) -> list[dict[str, object]]:
    if sort_by == "Best opportunities":
        return sorted(results, key=_tradeup_score, reverse=True)
    if sort_by == "Highest ROI":
        return sorted(results, key=lambda item: float(item.get("roi_percent") or 0.0), reverse=True)
    if sort_by == "Highest chance to profit":
        return sorted(results, key=lambda item: float(item.get("chance_to_profit") or 0.0), reverse=True)
    if sort_by == "Lowest cost":
        return sorted(results, key=lambda item: float(item.get("total_cost") or 0.0))
    return results


def _filter_results(
    results: list[dict[str, object]],
    *,
    confidence_filter: str,
) -> list[dict[str, object]]:
    return [
        item for item in results if confidence_filter == "all" or item["confidence_level"] == confidence_filter
    ]


def _format_update_date(raw: str) -> str:
    from datetime import date

    return date.fromisoformat(raw).strftime("%B %d, %Y")


def _latest_update_id(updates: list[dict[str, str]]) -> str:
    if not updates:
        return ""
    return str(updates[0].get("id") or "").strip()


def _has_unseen_updates(updates: list[dict[str, str]], seen_update_id: str | None) -> bool:
    latest_id = _latest_update_id(updates)
    return bool(latest_id and latest_id != str(seen_update_id or "").strip())


def _read_seen_update_id() -> str | None:
    seen = st.session_state.get("whats_new_seen_id")
    if isinstance(seen, str) and seen.strip():
        return seen.strip()
    cookies = getattr(getattr(st, "context", None), "cookies", None)
    if cookies is None:
        return None
    raw = cookies.get(_WHATS_NEW_STORAGE_KEY)
    if raw is None:
        return None
    value = unquote(str(raw)).strip()
    if value:
        st.session_state["whats_new_seen_id"] = value
        return value
    return None


def _store_seen_update_id(update_id: str) -> None:
    clean_id = str(update_id).strip()
    if not clean_id:
        return
    st.session_state["whats_new_seen_id"] = clean_id


@st.dialog("What's New")
def _show_whats_new_dialog(updates: list[dict[str, str]]) -> None:
    if not updates:
        st.write("No updates yet.")
        return
    latest_id = _latest_update_id(updates)
    cards = []
    for update in updates:
        badge = "<span class='updates-dialog-badge'>Latest</span>" if str(update.get("id")) == latest_id else ""
        cards.append(
            (
                "<div class='updates-dialog-item'>"
                f"<div class='updates-dialog-top'><span class='updates-dialog-title'>{escape(update['title'])}</span>{badge}</div>"
                f"<div class='updates-dialog-date'>{escape(_format_update_date(update['date']))}</div>"
                f"<div class='updates-dialog-desc'>{escape(update['description'])}</div>"
                "</div>"
            )
        )
    st.markdown("<div class='updates-dialog-list'>" + "".join(cards) + "</div>", unsafe_allow_html=True)


def _render_top_bar(updates: list[dict[str, str]]) -> None:
    has_unseen = _has_unseen_updates(updates, _read_seen_update_id())
    if has_unseen:
        st.markdown("<div class='whats-new-badge-floating'>!</div>", unsafe_allow_html=True)
    if st.button("What's New", key="open_whats_new_button", type="secondary"):
        latest_id = _latest_update_id(updates)
        if latest_id:
            _store_seen_update_id(latest_id)
        _show_whats_new_dialog(updates)


def _price_metric_options() -> list[str]:
    return [
        "last_7_days.median",
        "last_30_days.median",
        "last_90_days.median",
        "last_24_hours.median",
    ]


def _format_price_metric_label(raw: str) -> str:
    labels = {
        "last_7_days.median": "Median price from the last 7 days",
        "last_30_days.median": "Median price from the last 30 days",
        "last_90_days.median": "Median price from the last 90 days",
        "last_24_hours.median": "Median price from the last 24 hours",
    }
    return labels.get(raw, raw.replace("_", " ").replace(".", " ").title())


def _format_price_aggregation_label(raw: str) -> str:
    labels = {
        "lowest": "Lowest valid price",
        "median": "Median across sources",
        "latest": "Latest fetched price",
        "steam-only": "Steam only",
        "skinport-only": "Skinport only",
        "source-priority": "Steam first, then Skinport",
    }
    return labels.get(raw, raw.replace("-", " ").replace("_", " ").title())


def _refresh_throttle_defaults(selected_sources: tuple[str, ...]) -> dict[str, float]:
    normalized = tuple(source.lower() for source in selected_sources)
    defaults: dict[str, float] = {}
    if "skinport" in normalized:
        defaults["skinport"] = 40.0
    if "steam" in normalized:
        defaults["steam"] = 1.5
    return defaults


def _refresh_parallel_defaults(selected_sources: tuple[str, ...]) -> dict[str, int]:
    normalized = tuple(source.lower() for source in selected_sources)
    defaults: dict[str, int] = {}
    if "steam" in normalized:
        defaults["steam"] = 12
    return defaults


def _default_refresh_sources() -> list[str]:
    return ["Skinport", "Steam"]


def _default_refresh_rarities() -> list[str]:
    return _ui_rarity_options()


def _suggested_refresh_limit(selected_sources: tuple[str, ...]) -> int:
    normalized = tuple(source.lower() for source in selected_sources)
    return 500 if "steam" in normalized else 500


def _refresh_run_size_options() -> list[str]:
    return ["Light (100)", "Medium (500)", "Large (1000)", "Full sweep"]


def _auto_refresh_target_options() -> list[int]:
    return [10, 25, 50, 75, 90]


def _refresh_limit_from_choice(choice: str) -> int | None:
    mapping = {
        "Light (100)": 100,
        "Medium (500)": 500,
        "Large (1000)": 1000,
        "Full sweep": None,
    }
    return mapping.get(choice, 500)


def _refresh_scope_hint(
    selected_sources: tuple[str, ...],
    limit_market_hash_names: int | None,
    *,
    total_targets: int | None = None,
) -> str:
    normalized = tuple(source.lower() for source in selected_sources)
    if limit_market_hash_names is None:
        total_text = f" all {int(total_targets)}" if total_targets else " all"
        return f"Full sweep checks{total_text} in-scope wear-level market names before it stops."
    if "steam" in normalized:
        return (
            f"Steam refresh is one request per market name. "
            f"Keeping this around {limit_market_hash_names} makes repeat refreshes much faster."
        )
    return f"Skinport batches requests, so {limit_market_hash_names} names is usually still practical."


def _refresh_job_running(status: dict[str, object] | None) -> bool:
    if not status:
        return False
    return str(status.get("state") or "").lower() in {"queued", "running", "cancel-requested"}


def _render_auto_refresh_controls(
    app: TradeUpApp,
    *,
    key_prefix: str,
    show_save_button: bool = True,
) -> dict[str, object]:
    preferences = app.auto_refresh_preferences()
    target_options = _auto_refresh_target_options()
    current_target = int(round(float(preferences.get("target_usable_coverage_percent", 50.0) or 50.0)))
    if current_target not in target_options:
        target_options = sorted(set(target_options + [current_target]))
    expansion_enabled = bool(preferences.get("expansion_enabled", True))
    maintenance_enabled = bool(preferences.get("maintenance_enabled", True))
    require_full_sweep = bool(preferences.get("require_full_sweep_before_maintenance", False))
    with st.container(border=True):
        st.markdown("<div class='section-title'>Auto-refresh goal</div>", unsafe_allow_html=True)
        st.caption("Pick a target and let the scheduler keep working until coverage gets there.")
        left, right = st.columns([1.1, 0.9], gap="large")
        with left:
            target_value = st.selectbox(
                "Keep refreshing until",
                options=target_options,
                index=target_options.index(current_target),
                format_func=lambda value: f"{int(value)}% usable coverage",
                key=f"{key_prefix}_target_coverage",
            )
        with right:
            full_sweep_gate = st.checkbox(
                "Wait for a full sweep first",
                value=require_full_sweep,
                key=f"{key_prefix}_require_full_sweep",
                help="Only switch to maintenance after the target is met and a full sweep has completed.",
            )
        toggles_left, toggles_right = st.columns(2, gap="large")
        with toggles_left:
            expansion_value = st.checkbox(
                "Use expansion mode",
                value=expansion_enabled,
                key=f"{key_prefix}_expansion_enabled",
            )
        with toggles_right:
            maintenance_value = st.checkbox(
                "Use maintenance mode",
                value=maintenance_enabled,
                key=f"{key_prefix}_maintenance_enabled",
            )
        if show_save_button and st.button(
            "Save auto-refresh goal",
            key=f"{key_prefix}_save_auto_refresh_goal",
            use_container_width=True,
        ):
            app.save_auto_refresh_preferences(
                target_usable_coverage_percent=float(target_value),
                expansion_enabled=expansion_value,
                maintenance_enabled=maintenance_value,
                require_full_sweep_before_maintenance=full_sweep_gate,
            )
            st.success(f"Auto-refresh will now aim for {int(target_value)}% usable coverage.")
            st.rerun()
    return {
        "target_usable_coverage_percent": float(target_value),
        "expansion_enabled": bool(expansion_value),
        "maintenance_enabled": bool(maintenance_value),
        "require_full_sweep_before_maintenance": bool(full_sweep_gate),
    }


def _refresh_job_progress_summary(job_status: dict[str, object] | None) -> dict[str, object]:
    sources = job_status.get("sources") if isinstance(job_status, dict) and isinstance(job_status.get("sources"), dict) else {}
    scope = job_status.get("scope") if isinstance(job_status, dict) and isinstance(job_status.get("scope"), dict) else {}
    total = int(scope.get("requested_market_hash_names_count", 0) or 0)
    if total <= 0:
        total = sum(int(source_status.get("pending_market_hash_names", 0) or 0) for source_status in sources.values() if isinstance(source_status, dict))
    completion_ratios: list[float] = []
    saved = 0
    unavailable = 0
    source_lines: list[str] = []
    for source_name, source_status in sorted(sources.items()):
        if not isinstance(source_status, dict):
            continue
        pending = int(source_status.get("pending_market_hash_names", 0) or 0)
        done = int(source_status.get("completed_market_hash_names", 0) or 0)
        fetched = int(source_status.get("fetched_rows", 0) or 0)
        missing = int(source_status.get("unavailable_market_hash_names", max(done - fetched, 0)) or 0)
        completion_ratios.append(1.0 if pending <= 0 else min(max(done / pending, 0.0), 1.0))
        saved += fetched
        unavailable += missing
        source_lines.append(f"{source_name.title()}: {done}/{pending} checked | {fetched} saved | {missing} unavailable")
    progress = 0.0 if not completion_ratios else sum(completion_ratios) / len(completion_ratios)
    completed = int(round(progress * total)) if total > 0 else 0
    left = max(total - completed, 0)
    return {
        "total": total,
        "completed": completed,
        "left": left,
        "saved": saved,
        "unavailable": unavailable,
        "progress": progress,
        "source_lines": source_lines,
    }


def _time_ago_label(raw: object) -> str:
    if not isinstance(raw, str) or not raw:
        return "Not yet"
    try:
        then = datetime.fromisoformat(raw)
    except ValueError:
        return str(raw)
    now = datetime.now(then.tzinfo) if then.tzinfo is not None else datetime.now()
    delta = now - then
    minutes = max(int(delta.total_seconds() // 60), 0)
    if minutes < 1:
        return "Just now"
    if minutes == 1:
        return "1 minute ago"
    if minutes < 60:
        return f"{minutes} minutes ago"
    hours = minutes // 60
    if hours == 1:
        return "1 hour ago"
    return f"{hours} hours ago"


def _render_auto_refresh_status(status: dict[str, object] | None, *, title: str = "Automatic refresh") -> None:
    if not status:
        return
    state = str(status.get("state") or "unknown").replace("-", " ").title()
    mode = str(status.get("coverage_mode") or "idle").replace("-", " ").title()
    latest_job = status.get("latest_job") if isinstance(status.get("latest_job"), dict) else {}
    coverage = status.get("coverage") if isinstance(status.get("coverage"), dict) else {}
    target_coverage = float(
        coverage.get("target_usable_coverage_percent", status.get("target_usable_coverage_percent", 0.0)) or 0.0
    )
    current_coverage = float(
        coverage.get("usable_coverage_percent", status.get("current_usable_coverage_percent", 0.0)) or 0.0
    )
    sweep_checked = int(coverage.get("sweep_checked_targets", 0) or 0)
    sweep_total = int(coverage.get("full_scope_targets", 0) or 0)
    ready_groups = int(coverage.get("ready_collection_groups", 0) or 0)
    almost_ready_groups = int(coverage.get("almost_ready_collection_groups", 0) or 0)
    next_fast = _swedish_time(status.get("next_fast_refresh_at"))
    next_full = _swedish_time(status.get("next_full_refresh_at"))
    st.markdown(f"<div class='section-title'>{escape(title)}</div>", unsafe_allow_html=True)
    _stat_strip(
        [
            ("Status", state, str(status.get("message") or "Automatic refresh scheduler status")),
            ("Mode", mode, "Expansion keeps sweeping until the coverage target is reached"),
            ("Target", f"{target_coverage:.0f}%", "Target usable market coverage"),
            ("Current", f"{current_coverage:.1f}%", "Current usable market coverage"),
            ("Sweep", f"{sweep_checked}/{sweep_total}" if sweep_total else "0/0", "Progress through the full market scope"),
            ("Ready / close", f"{ready_groups} / {almost_ready_groups}", "Ready collection groups and those close to ready"),
            ("Last updated", _time_ago_label(status.get("updated_at")), "Scheduler heartbeat"),
            ("Next fast", next_fast, "Next incremental background refresh"),
            ("Next full", next_full, "Next full consistency refresh"),
        ]
    )
    if target_coverage > 0:
        if current_coverage >= target_coverage:
            st.caption(
                f"Target reached. Maintenance mode keeps prices fresh across {ready_groups} ready collection groups."
            )
        else:
            st.caption(
                f"Auto-refreshing until {target_coverage:.0f}% coverage."
                f" Current usable coverage is {current_coverage:.1f}%."
            )
    if latest_job and latest_job.get("state"):
        st.caption(f"Latest job: {str(latest_job.get('state')).replace('-', ' ')}")
    if status.get("last_error"):
        st.warning(str(status["last_error"]))


def _render_refresh_scope_stats(scope_summary: dict[str, object] | None, *, title: str = "Refresh coverage") -> None:
    if not scope_summary:
        return
    total_targets = int(scope_summary.get("total_targets", 0) or 0)
    requested_targets = int(scope_summary.get("requested_market_hash_names_count", 0) or 0)
    full_sweep = bool(scope_summary.get("full_sweep"))
    fresh_targets = int(scope_summary.get("fresh_targets", 0) or 0)
    stale_targets = int(scope_summary.get("stale_targets", 0) or 0)
    missing_targets = int(scope_summary.get("missing_targets", 0) or 0)
    coverage_percent = float(scope_summary.get("usable_coverage_percent", 0.0) or 0.0)
    requested_scope_percent = float(scope_summary.get("requested_scope_percent", 0.0) or 0.0)
    estimated_runs = int(scope_summary.get("estimated_runs_to_full_sweep", 0) or 0)
    st.markdown(f"<div class='section-title'>{escape(title)}</div>", unsafe_allow_html=True)
    _stat_strip(
        [
            ("This run", f"All {total_targets}" if full_sweep and total_targets else requested_targets, "Wear-level market names this refresh will try to update"),
            ("Full scope", total_targets, "Total wear-level market names in this refresh universe"),
            ("Coverage", f"{coverage_percent:.1f}%", "Targets with a fresh price from the selected sources"),
            ("Fresh / stale", f"{fresh_targets} / {stale_targets}", "Fresh and stale targets in this scope"),
            ("Missing", missing_targets, "Targets still missing any price in the full scope"),
        ]
    )
    if full_sweep:
        st.caption("This run will check the full current scope.")
    else:
        st.caption(
            f"This batch covers {requested_scope_percent:.1f}% of the full scope."
            + (f" About {estimated_runs} runs cover the full scope at this size." if estimated_runs else "")
        )
    by_source = scope_summary.get("by_source") if isinstance(scope_summary.get("by_source"), dict) else {}
    if by_source:
        lines = [
            (
                f"{source.title()}: {row.get('fresh_targets', 0)} fresh"
                f" | {row.get('stale_targets', 0)} stale"
                f" | {row.get('missing_targets', 0)} missing"
                f" | sweep {float(row.get('progress_percent', 0.0) or 0.0):.1f}%"
            )
            for source, row in sorted(by_source.items())
        ]
        _render_text_panel("By source", lines, tone="info")


def _coverage_heatmap_state(row: dict[str, object]) -> str:
    status = str(row.get("status") or "").strip().lower()
    if status == "ready":
        return "ready"
    if status == "almost ready":
        return "almost"
    priced_inputs = int(row.get("priced_inputs", 0) or 0)
    priced_outputs = int(row.get("priced_outputs", 0) or 0)
    fresh_inputs = int(row.get("fresh_inputs", 0) or 0)
    fresh_outputs = int(row.get("fresh_outputs", 0) or 0)
    raw_inputs = int(row.get("raw_inputs", 0) or 0)
    raw_outputs = int(row.get("raw_outputs", 0) or 0)
    if any(value > 0 for value in (priced_inputs, priced_outputs, fresh_inputs, fresh_outputs, raw_inputs, raw_outputs)):
        return "partial"
    return "blocked"


def _coverage_heatmap_markup(coverage: dict[str, object]) -> str:
    collection_rows = list(coverage.get("collection_coverage", []))
    tier_rows = list(coverage.get("tier_coverage", []))
    if not collection_rows:
        return ""

    state_labels = {
        "ready": "Ready",
        "almost": "Almost ready",
        "partial": "Partial",
        "blocked": "Blocked",
        "empty": "No data",
    }
    counts = {key: 0 for key in ("ready", "almost", "partial", "blocked")}
    grouped: dict[tuple[str, str], list[dict[str, object]]] = {}
    for row in collection_rows:
        state = _coverage_heatmap_state(row)
        counts[state] += 1
        enriched = dict(row)
        enriched["heatmap_state"] = state
        total_units = int(row.get("total_inputs", 0) or 0) + int(row.get("total_outputs", 0) or 0)
        covered_units = int(row.get("fresh_inputs", 0) or 0) + int(row.get("fresh_outputs", 0) or 0)
        enriched["heatmap_coverage"] = (covered_units / total_units) if total_units else 0.0
        key = (str(row.get("input_rarity") or ""), str(row.get("output_rarity") or ""))
        grouped.setdefault(key, []).append(enriched)

    legend = "".join(
        f"<span class='coverage-legend-item'><span class='coverage-legend-dot {key}'></span>{label}</span>"
        for key, label in state_labels.items()
    )
    tier_lookup = {
        (str(row.get("input_rarity") or ""), str(row.get("output_rarity") or "")): row
        for row in tier_rows
    }
    order = {
        "Consumer Grade": 0,
        "Industrial Grade": 1,
        "Mil-Spec": 2,
        "Restricted": 3,
        "Classified": 4,
        "Covert": 5,
    }
    state_order = {"ready": 0, "almost": 1, "partial": 2, "blocked": 3}
    tier_sections: list[str] = []
    for key in sorted(grouped, key=lambda item: (order.get(item[0], 99), order.get(item[1], 99), item)):
        rows = sorted(
            grouped[key],
            key=lambda row: (
                state_order.get(str(row["heatmap_state"]), 9),
                -float(row["heatmap_coverage"]),
                str(row.get("collection_group") or row.get("collection") or ""),
            ),
        )
        tier = tier_lookup.get(key, {})
        title = f"{key[0]} -> {key[1]}"
        note = (
            f"{int(tier.get('ready_collection_groups', 0) or 0)} ready"
            f" | {int(tier.get('almost_ready_collection_groups', 0) or 0)} close"
            f" | {int(tier.get('blocked_collection_groups', 0) or 0)} blocked"
        )
        readiness = float(tier.get("readiness_percent", 0.0) or 0.0)
        cards = []
        for row in rows:
            collection_name = escape(str(row.get("collection_group") or row.get("collection") or "Unknown collection"))
            state = str(row["heatmap_state"])
            reason = escape(str(row.get("reason") or ""))
            status_label = state_labels[state]
            cards.append(
                f"<div class=\"coverage-card {state}\" title=\"{reason}\">"
                f"<div class=\"coverage-card-top\">"
                f"<div><div class=\"coverage-card-name\">{collection_name}</div>"
                f"<div class=\"coverage-card-sub\">{escape(title)}</div></div>"
                f"<span class=\"status-pill {'good' if state == 'ready' else 'warn' if state == 'almost' else 'partial' if state == 'partial' else 'blocked'}\">{escape(status_label)}</span>"
                f"</div>"
                f"<div class=\"coverage-card-metrics\">"
                f"<div class=\"coverage-card-metric\"><div class=\"label\">Inputs</div><div class=\"value\">{int(row.get('fresh_inputs', 0) or 0)} / {int(row.get('total_inputs', 0) or 0)}</div></div>"
                f"<div class=\"coverage-card-metric\"><div class=\"label\">Outputs</div><div class=\"value\">{int(row.get('fresh_outputs', 0) or 0)} / {int(row.get('total_outputs', 0) or 0)}</div></div>"
                f"</div>"
                f"<div class=\"coverage-card-foot\">Stale {int(row.get('stale_inputs', 0) or 0) + int(row.get('stale_outputs', 0) or 0)}"
                f" &nbsp;|&nbsp; Wear gaps {int(row.get('missing_wear_prices', 0) or 0)}</div>"
                f"</div>"
            )
        tier_sections.append(
            f"<div class=\"coverage-tier\">"
            f"<div class=\"coverage-tier-head\">"
            f"<div><div class=\"coverage-tier-title\">{escape(title)}</div>"
            f"<div class=\"coverage-tier-note\">{escape(note)}</div></div>"
            f"<span class=\"status-pill coverage-tier-pill {'good' if readiness >= 50 else 'warn' if readiness > 0 else 'blocked'}\">{readiness:.0f}% ready</span>"
            f"</div>"
            f"<div class=\"coverage-grid\">{''.join(cards)}</div>"
            f"</div>"
        )

    summary_cards = [
        ("Ready", counts["ready"], "Can scan now"),
        ("Almost ready", counts["almost"], "Close to ready"),
        ("Partial", counts["partial"], "Some prices are there"),
        ("Blocked", counts["blocked"], "Still missing key prices"),
    ]
    summary_html = "".join(
        f"<div class='stat-card'><div class='stat-label'>{escape(label)}</div><div class='stat-value'>{value}</div><div class='stat-note'>{escape(note)}</div></div>"
        for label, value, note in summary_cards
    )
    return (
        "<div class='coverage-heatmap'>"
        f"<div class='stat-strip'>{summary_html}</div>"
        f"<div class='coverage-legend'>{legend}</div>"
        + "".join(tier_sections)
        + "</div>"
    )


def _render_coverage_heatmap(app: TradeUpApp) -> None:
    coverage = app.coverage_report(PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False))
    global_row = coverage.get("global", {})
    st.markdown("<div class='section-title'>Coverage heatmap</div>", unsafe_allow_html=True)
    st.caption(
        f"{int(global_row.get('usable_priced_skins', 0) or 0)} / {int(global_row.get('total_tradeup_eligible_skins', 0) or 0)} skins have usable prices."
        f" {int(global_row.get('ready_collection_groups', 0) or 0)} collection groups are ready now."
    )
    heatmap_html = _coverage_heatmap_markup(coverage)
    if heatmap_html:
        st.markdown(heatmap_html, unsafe_allow_html=True)


def _render_refresh_job_status(job_status: dict[str, object] | None, *, title: str = "Background refresh") -> None:
    if not job_status:
        return
    state = str(job_status.get("state") or "unknown").replace("-", " ").title()
    remaining = int(job_status.get("queue_remaining", 0) or 0)
    scope = job_status.get("scope") if isinstance(job_status.get("scope"), dict) else {}
    scope_summary = scope.get("coverage_summary") if isinstance(scope.get("coverage_summary"), dict) else {}
    total_targets = int(scope.get("total_market_hash_names", 0) or scope_summary.get("total_targets", 0) or 0)
    requested_targets = int(scope.get("requested_market_hash_names_count", 0) or scope_summary.get("requested_market_hash_names_count", 0) or 0)
    full_sweep = bool(scope.get("full_sweep") or scope_summary.get("full_sweep"))
    started_at = job_status.get("started_at")
    elapsed = _time_ago_label(started_at).replace(" ago", " elapsed") if started_at else "Not started"
    progress_summary = _refresh_job_progress_summary(job_status)
    st.markdown(f"<div class='section-title'>{escape(title)}</div>", unsafe_allow_html=True)
    _stat_strip(
        [
            ("Job state", state, str(job_status.get("message") or "Latest refresh status")),
            ("This run", f"All {total_targets}" if full_sweep and total_targets else requested_targets, "Wear-level market names this job is trying to refresh"),
            ("Full scope", total_targets, "Total wear-level market names in this refresh universe"),
            ("Checked", progress_summary["completed"], "Source checks finished in this run"),
            ("Left", progress_summary["left"], "Source checks still left in this run"),
            ("Rows refreshed", int(job_status.get("refreshed_rows", 0) or 0), "Rows written by the latest job"),
            ("Updated", _swedish_time(job_status.get("updated_at")), "Latest worker heartbeat"),
        ]
    )
    st.progress(
        float(progress_summary["progress"]),
        text=f"Overall progress: {progress_summary['completed']}/{progress_summary['total']} checked | {progress_summary['left']} left",
    )
    if scope_summary:
        st.caption(
            f"Fresh {int(scope_summary.get('fresh_targets', 0) or 0)}"
            f" | stale {int(scope_summary.get('stale_targets', 0) or 0)}"
            f" | missing {int(scope_summary.get('missing_targets', 0) or 0)}"
            f" | coverage {float(scope_summary.get('usable_coverage_percent', 0.0) or 0.0):.1f}%"
            f" | {elapsed}"
        )
    if job_status.get("error"):
        st.error(str(job_status["error"]))
    for line in progress_summary["source_lines"]:
        st.caption(line)


def _scan_context_lines(scan_run) -> list[str]:
    options = getattr(getattr(scan_run, "report", None), "options", {}) or {}
    lines = [f"Pricing mode: {_format_price_aggregation_label(str(options.get('aggregation', 'lowest')))}"]
    max_price_age = options.get("max_price_age_hours")
    if max_price_age is None:
        lines.append("Freshness window: include older prices")
    else:
        lines.append(f"Freshness window: {max_price_age} hours")
    if options.get("relaxed_quality_filters"):
        lines.append("Quality filter: all results included")
    else:
        lines.append("Quality filter: trust-first defaults")
    return lines


def _recipe_preview(item: dict[str, object], *, max_items: int = 3) -> str:
    recipe_summary = item.get("recipe_summary")
    if isinstance(recipe_summary, list) and recipe_summary:
        preview = []
        for entry in recipe_summary[:max_items]:
            if isinstance(entry, dict):
                skin = str(entry.get("skin") or "").strip()
                count = entry.get("count")
                if skin:
                    preview.append(f"{count}x {skin}" if count else skin)
        if preview:
            return " · ".join(preview)

    recipe = item.get("recipe")
    if isinstance(recipe, str):
        compact = " ".join(recipe.split())
        if compact and not compact.startswith("[{"):
            return compact

    if isinstance(recipe, list) and recipe:
        counts: dict[str, int] = {}
        for entry in recipe:
            if isinstance(entry, dict):
                skin = str(entry.get("skin") or "").strip()
                if skin:
                    counts[skin] = counts.get(skin, 0) + 1
        if counts:
            preview = [f"{count}x {skin}" for skin, count in list(sorted(counts.items(), key=lambda pair: (-pair[1], pair[0])))[:max_items]]
            return " · ".join(preview)

    return "Recipe summary unavailable"


def _warning_items(detail: dict[str, object]) -> list[str]:
    return [str(item) for item in detail.get("warning_flags", []) + detail.get("notes", []) if item]


def _steamapis_item_image_url(market_hash_name: str) -> str:
    return f"https://api.steamapis.com/image/item/730/{quote(market_hash_name, safe='')}"


def _skin_image_candidates(skin_name: str, wear: str | None = None) -> list[str]:
    normalized_skin = str(skin_name).strip()
    normalized_wear = str(wear).strip() if wear else ""
    candidates: list[str] = []
    seen: set[str] = set()
    wear_order = [normalized_wear] if normalized_wear else []
    wear_order.extend(option for option in _IMAGE_FALLBACK_WEAR_ORDER if option != normalized_wear)
    for wear_name in wear_order:
        market_hash_name = f"{normalized_skin} ({wear_name})"
        if market_hash_name in seen:
            continue
        seen.add(market_hash_name)
        candidates.append(_steamapis_item_image_url(market_hash_name))
    return candidates


def get_skin_image(skin_name: str, wear: str | None = None) -> str:
    candidates = _skin_image_candidates(skin_name, wear)
    return candidates[0] if candidates else _skin_placeholder_data_uri("No image")


def getSkinImage(skin_name: str, wear: str | None = None) -> str:
    return get_skin_image(skin_name, wear)


def _skin_placeholder_data_uri(label: str = "No image") -> str:
    safe_label = escape(label)
    svg = (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 240 180'>"
        "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
        "<stop offset='0%' stop-color='#102030'/>"
        "<stop offset='100%' stop-color='#0a1622'/>"
        "</linearGradient></defs>"
        "<rect width='240' height='180' rx='24' fill='url(#g)'/>"
        "<rect x='22' y='22' width='196' height='136' rx='18' fill='none' stroke='#6a91b8' stroke-opacity='0.28'/>"
        "<text x='120' y='94' text-anchor='middle' fill='#d6e7f8' font-size='18' font-family='Segoe UI, Arial, sans-serif'>"
        f"{safe_label}</text></svg>"
    )
    return f"data:image/svg+xml;charset=UTF-8,{quote(svg)}"


def _skin_image_markup(
    skin_name: str,
    wear: str | None,
    *,
    image_class: str,
    title: str,
) -> str:
    candidates = _skin_image_candidates(skin_name, wear)
    primary = candidates[0] if candidates else _skin_placeholder_data_uri("No image")
    fallbacks = "|".join(candidates[1:])
    placeholder = _skin_placeholder_data_uri("No image")
    img_title = escape(title)
    return (
        f"<img class='{image_class}' src='{escape(primary)}' alt='{img_title}' title='{img_title}' loading='lazy' "
        f"data-fallbacks='{escape(fallbacks)}' data-fallback-index='0' "
        f"onerror='const fallbacks=(this.dataset.fallbacks||\"\").split(\"|\").filter(Boolean);"
        f"const idx=Number(this.dataset.fallbackIndex||\"0\");"
        f"if(idx<fallbacks.length){{this.dataset.fallbackIndex=String(idx+1);this.src=fallbacks[idx];}}"
        f"else{{this.onerror=null;this.src=\"{placeholder}\";}}'>"
    )


def _input_thumbnail_markup(entry: dict[str, object]) -> str:
    skin_name = str(entry.get("skin") or "Unknown skin")
    count = int(entry.get("count") or 1)
    rarity_class = _rarity_name_class(str(entry.get("rarity") or ""))
    title = f"{skin_name} x{count}"
    image = _skin_image_markup(skin_name, None, image_class="skin-thumb-image", title=title)
    return (
        "<div class='skin-thumb'>"
        f"<span class='skin-thumb-count'>x{count}</span>"
        f"<a class='skin-thumb-link' href='{escape(get_skin_image(skin_name, None))}' target='_blank' rel='noopener noreferrer' title='{escape(title)}'>"
        f"<div class='skin-thumb-image-wrap'>{image}</div>"
        "<div class='skin-thumb-copy'>"
        f"<div class='skin-thumb-name {rarity_class}'>{escape(skin_name)}</div>"
        "<div class='skin-thumb-meta'>Input skin</div>"
        "</div></a></div>"
    )


def _result_output_card_markup(outcome: dict[str, object]) -> str:
    skin_name = str(outcome.get("skin") or "Unknown skin")
    rarity_class = _rarity_name_class(str(outcome.get("rarity") or ""))
    wear = str(outcome.get("wear") or "").strip() or None
    gross_price = outcome.get("gross_price")
    net_price = outcome.get("net_price_after_fee")
    price_text = _money(gross_price) if gross_price is not None else (_money(net_price) if net_price is not None else "N/A")
    after_fee_markup = (
        f"<div class='skin-card-float'><span class='label'>After fee</span>{escape(_money(net_price))}</div>"
        if net_price is not None and gross_price is not None and float(net_price) != float(gross_price)
        else ""
    )
    title = skin_name if wear is None else f"{skin_name} ({wear})"
    image = _skin_image_markup(skin_name, wear, image_class="skin-card-image", title=title)
    return (
        "<div class='skin-card'>"
        f"<a class='skin-image-link' href='{escape(get_skin_image(skin_name, wear))}' target='_blank' rel='noopener noreferrer' title='{escape(title)}'>"
        f"<div class='skin-card-image-wrap'>{image}</div>"
        "<div class='skin-card-copy'>"
        f"<div class='skin-card-name {rarity_class}'>{escape(skin_name)}</div>"
        f"<div class='skin-card-float'><span class='label'>Wear</span>{escape(wear or 'Wear not available')}</div>"
        f"<div class='skin-card-float'><span class='label'>Market price</span>{escape(price_text)}</div>"
        f"{after_fee_markup}"
        "</div></a></div>"
    )


def _detail_input_card_markup(entry: dict[str, object]) -> str:
    skin_name = str(entry.get("skin") or "Unknown skin")
    rarity_class = _rarity_name_class(str(entry.get("rarity") or ""))
    wear = str(entry.get("wear") or "").strip() or None
    float_value = entry.get("float_value")
    price = entry.get("price")
    title = skin_name if wear is None else f"{skin_name} ({wear})"
    image = _skin_image_markup(skin_name, wear, image_class="skin-card-image", title=title)
    float_text = "Float unavailable" if float_value is None else f"{float(float_value):.6f}"
    price_text = _money(price)
    return (
        "<div class='skin-card'>"
        f"<a class='skin-image-link' href='{escape(get_skin_image(skin_name, wear))}' target='_blank' rel='noopener noreferrer' title='{escape(title)}'>"
        f"<div class='skin-card-image-wrap'>{image}</div>"
        "<div class='skin-card-copy'>"
        f"<div class='skin-card-name {rarity_class}'>{escape(skin_name)}</div>"
        f"<div class='skin-card-float'><span class='label'>Float</span>{escape(float_text)}</div>"
        f"<div class='skin-card-float'><span class='label'>Price</span>{escape(price_text)}</div>"
        "</div></a></div>"
    )


def _input_thumb_strip_markup(entries: list[dict[str, object]], *, limit: int = 4) -> str:
    if not entries:
        return ""
    items = "".join(_input_thumbnail_markup(entry) for entry in entries[:limit] if isinstance(entry, dict))
    if not items:
        return ""
    return (
        "<div class='visual-section'>"
        "<div class='visual-label'>Inputs</div>"
        f"<div class='skin-thumb-strip'>{items}</div>"
        "</div>"
    )


def _result_output_grid_markup(outcomes: list[dict[str, object]], *, limit: int = 4) -> str:
    if not outcomes:
        return ""
    items = "".join(_result_output_card_markup(outcome) for outcome in outcomes[:limit] if isinstance(outcome, dict))
    if not items:
        return ""
    return (
        "<div class='visual-section'>"
        "<div class='visual-label'>Possible outputs</div>"
        f"<div class='skin-output-grid'>{items}</div>"
        "</div>"
    )


def _detail_input_grid_markup(recipe: list[dict[str, object]]) -> str:
    if not recipe:
        return "<div class='clean-card'>No input skins available.</div>"
    items = "".join(_detail_input_card_markup(entry) for entry in recipe if isinstance(entry, dict))
    return (
        "<div class='visual-section'>"
        "<div class='visual-label'>All input skins</div>"
        f"<div class='skin-input-grid'>{items}</div>"
        "</div>"
    )


def _detail_output_grid_markup(outcomes: list[dict[str, object]]) -> str:
    if not outcomes:
        return "<div class='warning-card'>No outputs are available for preview.</div>"
    items = "".join(_result_output_card_markup(outcome) for outcome in outcomes if isinstance(outcome, dict))
    return (
        "<div class='visual-section'>"
        "<div class='visual-label'>All possible outputs</div>"
        f"<div class='skin-output-grid'>{items}</div>"
        "</div>"
    )


def _friendly_issue_label(raw: str) -> str:
    return _DIAGNOSTIC_LABELS.get(raw, raw.replace("_", " ").strip().capitalize())


def _issue_rows(values: dict[str, int]) -> list[dict[str, object]]:
    rows = [
        {
            "key": key,
            "label": _friendly_issue_label(key),
            "value": value,
        }
        for key, value in values.items()
        if value
    ]
    return sorted(rows, key=lambda row: (-int(row["value"]), str(row["label"])))


def _render_issue_cards(title: str, values: dict[str, int], *, tone: str = "warn", empty_text: str | None = None) -> None:
    rows = _issue_rows(values)
    if not rows:
        if empty_text:
            st.markdown(
                (
                    f"<div class='list-panel good'><div class='list-title'>{escape(title)}</div>"
                    f"<div class='list-empty'>{escape(empty_text)}</div></div>"
                ),
                unsafe_allow_html=True,
            )
        return
    cards = "".join(
        (
            f"<div class='issue-card {tone}'>"
            f"<div class='issue-eyebrow'>Count</div>"
            f"<div class='issue-value'>{row['value']}</div>"
            f"<div class='issue-label'>{escape(str(row['label']))}</div>"
            "</div>"
        )
        for row in rows
    )
    st.markdown(
        f"<div class='list-title'>{escape(title)}</div><div class='issue-grid'>{cards}</div>",
        unsafe_allow_html=True,
    )


def _render_text_panel(title: str, items: list[str] | tuple[str, ...], *, tone: str = "info", empty_text: str | None = None) -> None:
    if not items:
        if empty_text:
            st.markdown(
                (
                    f"<div class='list-panel good'><div class='list-title'>{escape(title)}</div>"
                    f"<div class='list-empty'>{escape(empty_text)}</div></div>"
                ),
                unsafe_allow_html=True,
            )
        return
    list_html = "".join(f"<li>{escape(str(item))}</li>" for item in items)
    st.markdown(
        (
            f"<div class='list-panel {tone}'>"
            f"<div class='list-title'>{escape(title)}</div>"
            f"<ul>{list_html}</ul>"
            "</div>"
        ),
        unsafe_allow_html=True,
    )


def _render_tier_readiness_cards(rows: list[dict[str, object]]) -> None:
    cards = []
    for row in rows:
        is_ready = row["Status"] == "Ready"
        cards.append(
            (
                f"<div class='readiness-card {'ready' if is_ready else ''}'>"
                f"<div class='readiness-top'><span>{escape(str(row['Tier']))}</span>"
                f"<span class='status-pill {'good' if is_ready else 'warn'}'>{escape(str(row['Status']))}</span></div>"
                f"<div class='readiness-title'>{escape(str(row['Blocked by']))}</div>"
                f"<div class='readiness-copy'>Inputs {row['Priced inputs']}/{row['Total inputs']} priced"
                f" and outputs {row['Priced outputs']}/{row['Total outputs']} priced.</div>"
                f"<div class='mini-metrics'>"
                f"<div class='mini-metric'><div class='label'>Ready collections</div><div class='value'>{row['Ready collections']}</div></div>"
                f"<div class='mini-metric'><div class='label'>Priced inputs</div><div class='value'>{row['Priced inputs']}</div></div>"
                f"<div class='mini-metric'><div class='label'>Priced outputs</div><div class='value'>{row['Priced outputs']}</div></div>"
                "</div></div>"
            )
        )
    st.markdown(f"<div class='readiness-grid'>{''.join(cards)}</div>", unsafe_allow_html=True)


def _collection_debug_rows(collection_diagnostics: list[object] | tuple[object, ...]) -> list[dict[str, object]]:
    return [
        {
            "Collection": row.collection,
            "Tier": f"{row.input_rarity} -> {row.output_rarity}",
            "Status": row.status,
            "Reason": row.reason,
            "Priced inputs": f"{row.priced_inputs}/{row.total_inputs}",
            "Priced outputs": f"{row.priced_outputs}/{row.total_outputs}",
            "Candidates": row.candidate_tradeups,
        }
        for row in collection_diagnostics
    ]


def _render_whats_new_section(updates: list[dict[str, str]]) -> None:
    if not updates:
        return
    latest = updates[:3]
    st.markdown(
        """
        <div class="whats-new-shell">
          <div class="whats-new-head">
            <div>
              <div class="whats-new-title"><span class="whats-new-icon">✦</span>What's New</div>
              <div class="whats-new-note">Recent changes.</div>
            </div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("<div class='whats-new-list'>", unsafe_allow_html=True)
    for index, update in enumerate(latest):
        badge = "<span class='whats-new-badge'>New</span>" if index == 0 else ""
        st.markdown(
            f"""
            <div class="whats-new-item">
              <div class="whats-new-top">
                <span class="whats-new-item-title">{update['title']}</span>
                {badge}
              </div>
              <div class="whats-new-date">{_format_update_date(update['date'])}</div>
              <div class="whats-new-desc">{update['description']}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    st.markdown("</div>", unsafe_allow_html=True)
    with st.expander("View all updates"):
        for index, update in enumerate(updates):
            badge = " `New`" if index == 0 else ""
            st.markdown(f"**{update['title']}**{badge}")
            st.caption(_format_update_date(update["date"]))
            st.write(update["description"])


def _render_home(app: TradeUpApp, complete_metadata_path: Path) -> None:
    summary = build_home_summary(app)
    metadata = app.metadata_health()
    auto_refresh_status = app.auto_refresh_status()
    _hero("Home", "Overview")
    _stat_strip(
        [
            ("Loaded skins", summary["skin_count"], "Catalog ready"),
            ("Trade-up eligible", summary["tradeup_eligible_skins"], "Usable skins"),
            ("Stored price rows", summary["price_count"], "Saved prices"),
            ("Last updated", _time_ago_label(summary["last_import_timestamp"]), "Latest saved price"),
        ]
    )
    _render_auto_refresh_status(auto_refresh_status, title="Automatic price refresh")
    _render_auto_refresh_controls(app, key_prefix="home_auto_refresh", show_save_button=True)
    with st.container(border=True):
        st.markdown("<div class='section-title'>Metadata</div>", unsafe_allow_html=True)
        if metadata["loaded"]:
            st.success(f"Ready: {summary['collections_loaded']} collections loaded.")
        elif st.button("Load bundled metadata", key="home_load_metadata", type="primary"):
            skins = app.load_metadata_file(complete_metadata_path)
            st.success(f"Loaded {len(skins)} metadata rows from {complete_metadata_path.name}.")
        else:
            st.warning("Metadata is not loaded.")
    if metadata["loaded"]:
        with st.container(border=True):
            _render_coverage_heatmap(app)
    if summary["warnings"]:
        _render_text_panel("Needs attention", summary["warnings"][:8], tone="warn")


def _render_import_prices(app: TradeUpApp) -> None:
    _hero("Price Intake", "Preview imports before they ever touch the live store.", "Use the preview to catch malformed names, stale timestamps, and rows that still need manual attention.")
    left, right = st.columns(2, gap="large")
    with left, st.container(border=True):
        st.markdown("<div class='section-title'>Upload file</div><div class='section-note'>CSV, JSON, or plain text exports.</div>", unsafe_allow_html=True)
        file_upload = st.file_uploader("Upload CSV, JSON, or pasted-table text", type=["csv", "json", "txt"], label_visibility="collapsed")
    with right, st.container(border=True):
        st.markdown("<div class='section-title'>Paste table text</div><div class='section-note'>Tab-delimited rows with headers work best here.</div>", unsafe_allow_html=True)
        pasted_text = st.text_area("Paste rows", height=170, label_visibility="collapsed")

    if st.button("Preview import", type="primary"):
        try:
            entries, format_name, import_summary = _load_preview_entries(file_upload, pasted_text)
            st.session_state["import_preview"] = {"entries": entries, "format_name": format_name, "summary": import_summary}
            st.session_state["import_preview_summary"] = preview_price_import(app, entries)
        except (PriceImportError, ValueError) as exc:
            st.error(f"Import preview failed: {exc}")

    import_result = st.session_state.get("import_preview")
    preview_dataset = st.session_state.get("import_preview_summary")
    if import_result and preview_dataset:
        summary = import_result.get("summary") or {}
        _stat_strip(
            [
                ("Parsed rows", len(import_result["entries"]), import_result["format_name"]),
                ("Matched", summary.get("matched_rows", 0), "Rows linked to metadata"),
                ("Corrected", summary.get("corrected_rows", 0), "Auto-normalized names"),
                ("Rejected", preview_dataset.summary.rejected_rows, "Excluded before save"),
            ]
        )
        with st.container(border=True):
            if summary.get("examples_of_fixes"):
                st.info("Examples of fixes applied")
                st.write("\n".join(summary["examples_of_fixes"][:10]))
            if summary.get("unmatched_examples"):
                st.warning("Examples still unmatched")
                st.write("\n".join(summary["unmatched_examples"][:10]))
            if preview_dataset.summary.warnings:
                st.warning("Warnings")
                st.write("\n".join(preview_dataset.summary.warnings[:15]))
            if preview_dataset.rejected_rows:
                st.error("Rejected rows")
                st.write("\n".join(f"{row.entry.market_name}: {row.reason}" for row in preview_dataset.rejected_rows[:15]))
            st.dataframe(
                [{"market_name": e.market_name, "wear": e.wear.value, "price": e.price, "timestamp": _swedish_time(e.timestamp), "source": e.source, "quantity": e.quantity} for e in import_result["entries"][:100]],
                use_container_width=True,
            )
            if st.button("Save imported prices"):
                app.store.append_prices(import_result["entries"])
                st.success("Imported prices were saved to local storage.")


def _render_refresh_prices(app: TradeUpApp) -> None:
    _hero("Refresh", "Price refresh")
    metadata = app.metadata_health()
    if not metadata["loaded"]:
        st.error("Metadata must be loaded before automatic price refresh can build market names.")
        return
    auto_refresh_status = app.auto_refresh_status()
    _render_auto_refresh_status(auto_refresh_status, title="Automatic scheduler")
    refresh_preferences = app.auto_refresh_preferences()
    latest_job = app.refresh_job_status()
    if latest_job is not None:
        _render_refresh_job_status(latest_job, title="Refresh status")
    selected_sources = ("skinport", "steam")
    currency = "EUR"
    rarities = tuple(Rarity(value) for value in _default_refresh_rarities())
    collections: tuple[str, ...] = ()
    limit_market_hash_names = None
    price_metric = "last_24_hours.median"
    batch_size = int(refresh_preferences.get("batch_size", 100) or 100)
    throttle_defaults = _refresh_throttle_defaults(selected_sources)
    parallel_defaults = _refresh_parallel_defaults(selected_sources)
    skinport_throttle_seconds = float(
        refresh_preferences.get("skinport_throttle_seconds", throttle_defaults["skinport"])
        or throttle_defaults["skinport"]
    )
    steam_throttle_seconds = float(
        refresh_preferences.get("steam_throttle_seconds", throttle_defaults["steam"])
        or throttle_defaults["steam"]
    )
    steam_max_workers = int(
        refresh_preferences.get("steam_max_workers", parallel_defaults["steam"])
        or parallel_defaults["steam"]
    )
    replace_existing = False
    incremental_after_hours = 0
    st.caption("Full sweep • Steam + Skinport • 24 h median price")
    try:
        refresh_preview = app.preview_price_refresh(
            sources=selected_sources,
            currency=currency,
            rarities=rarities,
            collections=collections,
            limit_market_hash_names=limit_market_hash_names,
            incremental_after_hours=None if incremental_after_hours <= 0 else int(incremental_after_hours),
        )
    except Exception as exc:
        st.error(f"Could not build a refresh plan: {exc}")
        return
    scope_summary = refresh_preview.get("coverage_summary") if isinstance(refresh_preview.get("coverage_summary"), dict) else {}
    target_coverage = float(refresh_preferences.get("target_usable_coverage_percent", 50.0) or 50.0)
    st.caption(
        f"Collection names refresh the whole collection. This refresh also updates the background auto-refresh target ({target_coverage:.0f}%). "
        + _refresh_scope_hint(
            selected_sources,
            limit_market_hash_names,
            total_targets=int(scope_summary.get("total_targets", 0) or 0),
        )
    )
    _render_refresh_scope_stats(scope_summary, title="Refresh coverage")
    preview_rows = [
        (
            f"{source.title()}: {plan['pending_market_hash_names_count']} queued"
            f" | checked {plan['requested_market_hash_names']}/{int(scope_summary.get('total_targets', 0) or 0)} this run"
            f" | skipped recent {plan['skipped_recent_market_hash_names']}"
            + (
                f" | sweep {float(plan.get('sweep_progress_percent', 0.0) or 0.0):.1f}%"
                if plan.get("sweep_progress_percent") is not None
                else ""
            )
            + (
                f" | recent scan priority {plan['recent_priority_market_hash_names']}"
                if plan["recent_priority_market_hash_names"]
                else ""
            )
        )
        for source, plan in sorted(refresh_preview["source_plans"].items())
    ]
    _render_text_panel(
        "Planned refresh scope",
        preview_rows,
        tone="info",
        empty_text="No market names are waiting for refresh with the current filters.",
    )
    if _refresh_job_running(latest_job):
        st.info("A background refresh is already running. Scans still use the last saved prices instantly while this finishes.")
        action_left, action_right = st.columns(2, gap="large")
        with action_left:
            if st.button("Check refresh status", key="refresh_status_button", use_container_width=True):
                st.rerun()
        with action_right:
            if st.button("Cancel refresh", key="cancel_refresh_button", use_container_width=True):
                app.cancel_refresh_job(str(latest_job.get("job_id") or ""))
                st.warning("Stopping the background refresh after the current provider step.")
                st.rerun()
        return
    if st.button("Start refresh and keep auto-refresh going", type="primary"):
        try:
            app.save_auto_refresh_preferences(
                sources=selected_sources,
                currency=currency,
                full_limit_market_hash_names=limit_market_hash_names,
                skinport_throttle_seconds=skinport_throttle_seconds,
                steam_throttle_seconds=steam_throttle_seconds,
                steam_max_workers=int(steam_max_workers),
                batch_size=int(batch_size),
                price_metric=price_metric,
            )
            app.ensure_auto_refresh_scheduler_running()
            job = app.start_refresh_prices_job(
                sources=selected_sources,
                currency=currency,
                throttle_seconds=max(
                    [value for value in (skinport_throttle_seconds, steam_throttle_seconds, 5.0) if value is not None]
                ),
                skinport_throttle_seconds=skinport_throttle_seconds,
                steam_throttle_seconds=steam_throttle_seconds,
                steam_max_workers=None if steam_max_workers is None else int(steam_max_workers),
                batch_size=batch_size,
                price_metric=price_metric,
                rarities=tuple(Rarity(value) for value in rarities),
                collections=collections,
                limit_market_hash_names=limit_market_hash_names,
                replace_existing=replace_existing,
                incremental_after_hours=(
                    None
                    if limit_market_hash_names is None or incremental_after_hours <= 0
                    else int(incremental_after_hours)
                ),
            )
        except Exception as exc:
            st.error(f"Could not start the background refresh: {_friendly_refresh_error(exc)}")
            return
        st.session_state["latest_refresh_job_id"] = job["job_id"]
        st.success(
            f"Background refresh started. Auto-refresh is now using these same refresh settings."
        )
        st.rerun()
    if latest_job is not None and latest_job.get("state") == "completed":
        refresh_stats = app.store.load_refresh_stats()
        if refresh_stats.get("sources"):
            summary_lines = [
                (
                    f"{name}: {summary.get('fetched_rows', 0)} rows in {float(summary.get('duration_seconds', 0) or 0):.1f}s"
                    + (
                        f" | skipped recent {summary.get('skipped_recent_market_hash_names', 0)}"
                        if summary.get("skipped_recent_market_hash_names")
                        else ""
                    )
                )
                for name, summary in sorted(refresh_stats["sources"].items())
            ]
            st.caption(" | ".join(summary_lines))


def _render_scan(app: TradeUpApp) -> None:
    _hero("Scanner", "Scan trade-ups")
    metadata = app.metadata_health()
    if not metadata["loaded"]:
        st.error("Metadata is missing. Load a metadata file before scanning trade-ups.")
        return
    auto_refresh_status = app.auto_refresh_status()
    refresh_note = ""
    if auto_refresh_status is not None:
        refresh_note = (
            f" Automatic refresh: {str(auto_refresh_status.get('state') or 'unknown').replace('-', ' ')}"
            f" | last heartbeat {_time_ago_label(auto_refresh_status.get('updated_at'))}."
        )
    st.caption("Scans use saved prices only." + refresh_note)
    with st.form("scan_form"):
        left, right = st.columns([1.1, 0.9], gap="large")
        with left, st.container(border=True):
            st.markdown("<div class='section-title'>Scan</div>", unsafe_allow_html=True)
            budget_cap = st.number_input("Budget cap", min_value=0.0, value=25.0, step=1.0)
            rarity_value = st.selectbox("Input rarity", options=_scan_input_rarity_options())
        with right, st.container(border=True):
            st.markdown("<div class='section-title'>Price setup</div>", unsafe_allow_html=True)
            aggregation_options = [member.value for member in PriceAggregation]
            aggregation = st.selectbox(
                "Pricing mode",
                options=aggregation_options,
                index=aggregation_options.index("source-priority") if "source-priority" in aggregation_options else 0,
                format_func=_format_price_aggregation_label,
            )
            max_price_age_hours = st.number_input(
                "Price freshness (hours)",
                min_value=1,
                value=24,
                step=1,
            )
            st.caption("Low-confidence results are included by default.")
        submitted = st.form_submit_button("Run scan", type="primary", use_container_width=True)
    if submitted:
        with st.spinner("Running scan and pricing outcomes..."):
            options = ScanOptions(
                aggregation=PriceAggregation(aggregation),
                budget_cap=budget_cap or None,
                rarity=Rarity(rarity_value) if rarity_value != "All" else None,
                target_rarity=None,
                min_ev=None,
                min_chance_to_profit=None,
                steam_fee=True,
                require_full_wear=False,
                max_price_age_hours=int(max_price_age_hours),
                min_confidence_score=None,
                only_high_confidence=False,
                relaxed_quality_filters=True,
            )
            try:
                scan_run = app.scan_tradeups(options)
            except Exception as exc:
                st.error(f"Scan failed: {exc}")
                return
        payload = build_results_payload(scan_run)
        st.session_state["scan_run"] = scan_run
        st.session_state["results"] = payload["results"]
        st.session_state["results_csv"] = payload["csv"]
        st.session_state["results_json"] = payload["json"]
        _stat_strip(
            [
                ("Usable trade-ups", len(payload["results"]), "Contracts after active rules"),
                ("Raw candidates", scan_run.quality_summary.total_trades_found, "Before final filters"),
                ("High confidence", scan_run.quality_summary.high_confidence_trades, "Fresh and well-covered"),
                ("Filtered out", scan_run.quality_summary.filtered_trades, "Removed by rules"),
            ]
        )
        st.caption(
            " | ".join(
                [
                    f"Scan time {scan_run.performance['scan_duration_seconds']}s",
                    f"Validation {scan_run.performance['validation_duration_seconds']}s",
                    f"Collections {scan_run.performance['collections_scanned']}",
                    f"Prices loaded {scan_run.performance['prices_loaded']}",
                    f"Candidates {scan_run.performance['candidate_tradeups_generated']}",
                ]
            )
        )
        st.caption(" | ".join(_scan_context_lines(scan_run)))
        verification = scan_run.scan_validation
        st.caption(
            f"Math checked: {verification.verified_results} verified"
            + (f" | {verification.flagged_results} flagged and hidden" if verification.flagged_results else " | no issues flagged")
        )
        st.success(f"Scan finished. Found {len(payload['results'])} usable trade-ups.")
        if not payload["results"]:
            diagnostics = scan_run.diagnostics
            with st.container(border=True):
                st.error("No usable trade-ups were found for this scan.")
                _stat_strip(
                    [
                        ("Raw candidates", diagnostics.raw_possible_tradeups, "Contracts built before quality checks"),
                        ("Usable after checks", diagnostics.validated_tradeups, "Passed backend quality rules"),
                        ("After active filters", diagnostics.filtered_tradeups, "Still visible after this scan"),
                        ("Scannable collections", diagnostics.scannable_collections, "Collections with enough priced inputs"),
                    ]
                )
                if diagnostics.raw_possible_tradeups > 0:
                    st.markdown(
                        "<div class='clean-card'>The scanner did build candidate contracts, but market quality checks or pricing math removed them before they became usable picks.</div>",
                        unsafe_allow_html=True,
                    )
                    if not include_low_confidence:
                        st.caption("Turn on 'Include low-confidence trade-ups' if you want to inspect thin or stale candidates instead of only trust-first results.")
                else:
                    st.markdown(
                        "<div class='warning-card'>The scan never reached a usable contract. Coverage gaps or missing prices are blocking candidate generation earlier in the pipeline.</div>",
                        unsafe_allow_html=True,
                    )
                if diagnostics.raw_possible_tradeups > 0:
                    if diagnostics.filter_reason_counts["input_single_observation"] or diagnostics.filter_reason_counts["output_single_observation"]:
                        st.caption(
                            "Single-observation pricing removed candidates: "
                            f"inputs {diagnostics.filter_reason_counts['input_single_observation']} | "
                            f"outputs {diagnostics.filter_reason_counts['output_single_observation']}"
                        )
                    quality_reasons = _nonzero_items(
                        {
                            "input_single_observation": diagnostics.filter_reason_counts["input_single_observation"],
                            "output_single_observation": diagnostics.filter_reason_counts["output_single_observation"],
                            "all_candidate_tradeups_negative_ev": int(diagnostics.all_candidate_tradeups_negative_ev),
                            "removed_by_quality_filters": diagnostics.removed_by_quality_filters,
                        }
                    )
                    _render_issue_cards(
                        "Why candidates were removed",
                        quality_reasons,
                        tone="warn",
                        empty_text="No removal counts were reported for this scan.",
                    )
                else:
                    blockers = _nonzero_items(diagnostics.blocker_counts)
                    filter_reasons = _nonzero_items(diagnostics.filter_reason_counts)
                    _render_issue_cards(
                        "Main blockers",
                        blockers,
                        tone="danger",
                        empty_text="No hard blockers were reported for this scan.",
                    )
                    _render_issue_cards(
                        "Filter reasons",
                        filter_reasons,
                        tone="info",
                        empty_text="No extra filter fallout was reported for this scan.",
                    )
                example_left, example_right = st.columns(2, gap="large")
                with example_left:
                    _render_text_panel("Example unmatched skin names", diagnostics.examples.unmatched_skin_names, tone="danger")
                    if diagnostics.raw_possible_tradeups == 0:
                        _render_text_panel(
                            "Example collections missing outputs",
                            diagnostics.examples.collections_missing_outputs,
                            tone="warn",
                        )
                        _render_text_panel(
                            "Example skins missing input prices",
                            diagnostics.examples.missing_input_price_skins,
                            tone="warn",
                        )
                with example_right:
                    if diagnostics.raw_possible_tradeups == 0:
                        _render_text_panel(
                            "Example skins missing output prices",
                            diagnostics.examples.missing_output_price_skins,
                            tone="info",
                        )
                    _render_text_panel(
                        "Example skins missing wear prices",
                        diagnostics.examples.missing_wear_price_skins,
                        tone="info",
                    )
                    _render_text_panel(
                        "What to try next",
                        diagnostics.suggestions,
                        tone="good",
                        empty_text="The scan did not return extra next-step suggestions.",
                    )
                collection_rows = _collection_debug_rows(diagnostics.collection_diagnostics)
                if collection_rows:
                    with st.expander("Open collection coverage debug"):
                        st.dataframe(collection_rows, use_container_width=True)


def _render_results() -> None:
    _hero("Results", "Trade-ups")
    results = st.session_state.get("results", [])
    scan_run = st.session_state.get("scan_run")
    if not results:
        st.info("Run a scan first to see ranked trade-ups.")
        return
    if "results_sort_by" not in st.session_state:
        st.session_state["results_sort_by"] = "Best opportunities"
    with st.container(border=True):
        left, middle, right = st.columns([0.34, 0.30, 0.36], gap="large")
        with left:
            confidence_filter = st.selectbox("Confidence", options=["all", "high", "medium", "low"])
        with middle:
            sort_by = st.selectbox(
                "Sort results",
                options=["Best opportunities", "Highest ROI", "Highest chance to profit", "Lowest cost"],
                index=["Best opportunities", "Highest ROI", "Highest chance to profit", "Lowest cost"].index(
                    st.session_state["results_sort_by"]
                ),
                label_visibility="collapsed",
            )
            if sort_by != st.session_state["results_sort_by"]:
                st.session_state["results_sort_by"] = sort_by
        with right:
            st.download_button("Export results CSV", st.session_state["results_csv"], file_name="results.csv", use_container_width=True)
            st.download_button("Export results JSON", st.session_state["results_json"], file_name="scan-report.json", use_container_width=True)
    page_col, size_col = st.columns([0.55, 0.45], gap="large")
    with page_col:
        page_size = st.selectbox("Cards per page", options=[8, 12, 16, 24], index=1)
    filtered = _filter_results(
        results,
        confidence_filter=confidence_filter,
    )
    filtered = _sort_results(filtered, sort_by)
    strong_count = sum(1 for item in filtered if _tradeup_quality_label(item) == "Strong pick")
    worth_count = sum(1 for item in filtered if _tradeup_quality_label(item) == "Worth a look")
    _stat_strip(
        [
            ("Showing", len(filtered), "Contracts after quick filters"),
            ("Strong picks", strong_count, "Best mix of EV, ROI, and win chance"),
            ("Worth a look", worth_count, "Positive or close enough to inspect"),
            ("High risk", max(len(filtered) - strong_count - worth_count, 0), "Weak value or thin confidence"),
        ]
    )
    if scan_run is not None:
        st.caption(" | ".join(_scan_context_lines(scan_run)))
        verification = scan_run.scan_validation
        st.caption(
            f"Math checked: {verification.verified_results} verified"
            + (f" | {verification.flagged_results} flagged and hidden" if verification.flagged_results else " | no issues flagged")
        )
        diagnostics = scan_run.diagnostics
        if diagnostics.duplicate_tradeups_removed or diagnostics.near_duplicate_tradeups_removed:
            st.caption(
                "Validated before display"
                f" | Exact duplicates hidden: {diagnostics.duplicate_tradeups_removed}"
                f" | Similar trade-ups hidden: {diagnostics.near_duplicate_tradeups_removed}"
            )
        if verification.flagged_results:
            st.warning(
                f"Math verification hid {verification.flagged_results} result(s). Open the verification notes below if you want the exact mismatches."
            )
            with st.expander("Open verification notes"):
                _render_text_panel(
                    "Flagged results",
                    [
                        f"Trade-up {issue.tradeup_index}: {issue.metric} | expected {issue.expected} | actual {issue.actual} | {issue.detail}"
                        for issue in verification.issues[:12]
                    ],
                    tone="warn",
                    empty_text="No math verification issues were recorded.",
                )
    if not filtered:
        st.warning("No trade-ups match the active quick filters.")
        return
    total_pages = max((len(filtered) - 1) // page_size + 1, 1)
    with size_col:
        current_page = st.number_input("Page", min_value=1, max_value=total_pages, value=1, step=1)
    start_index = (current_page - 1) * page_size
    paged_results = filtered[start_index : start_index + page_size]
    st.caption(f"Showing {start_index + 1}-{min(start_index + page_size, len(filtered))} of {len(filtered)} trade-ups")
    selected_id = st.session_state.get("selected_tradeup_id")
    top_pick = filtered[0]
    top_pick_quality = _tradeup_quality_label(top_pick)
    top_pick_recipe = _recipe_preview(top_pick)
    st.markdown(
        f"""
        <div class="spotlight">
          <div class="spotlight-top">
            <div>
              <div class="spotlight-kicker">Top pick right now</div>
              <div class="spotlight-title">{top_pick['tradeup_name']}</div>
              <div class="spotlight-sub">{", ".join(top_pick.get('collections', [])) or "Mixed collections"} · {top_pick_recipe}</div>
            </div>
            <div class="badge-row">
              <span class="chip {_tradeup_quality_class(top_pick)}">{top_pick_quality}</span>
              <span class="chip {_confidence_class(str(top_pick['confidence_level']))}">{top_pick['confidence_level']} confidence</span>
            </div>
          </div>
          <div class="spotlight-grid">
            <div class="spotlight-metric"><div class="label">EV</div><div class="value {'good' if top_pick['expected_value'] >= top_pick['total_cost'] else 'bad'}">{_money(top_pick['expected_value'])}</div></div>
            <div class="spotlight-metric"><div class="label">ROI</div><div class="value {'good' if top_pick['roi_percent'] >= 0 else 'bad'}">{_pct(top_pick['roi_percent'])}</div></div>
            <div class="spotlight-metric"><div class="label">Chance</div><div class="value {'good' if top_pick['chance_to_profit'] >= 0.5 else ''}">{round(top_pick['chance_to_profit'] * 100, 1)}%</div></div>
            <div class="spotlight-metric"><div class="label">Cost</div><div class="value">{_money(top_pick['total_cost'])}</div></div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    cols = st.columns(2, gap="large")
    for index, item in enumerate(paged_results):
        quality_label = _tradeup_quality_label(item)
        recipe_preview = _recipe_preview(item)
        is_selected = item["id"] == selected_id
        input_visuals = _input_thumb_strip_markup(item.get("recipe_summary", []), limit=4)
        output_visuals = _result_output_grid_markup(item.get("outcomes", []), limit=4)
        with cols[index % 2]:
            st.markdown(
                f"""
                <div class="trade-card {'selected' if is_selected else ''}">
                  <div class="trade-title">{item['tradeup_name']}</div>
                  <div class="trade-sub">{", ".join(item.get('collections', [])) or "Mixed collections"}<br>{recipe_preview}</div>
                  <div class="trade-grid">
                    <div class="trade-metric"><div class="label">EV</div><div class="value {'good' if item['expected_value'] >= item['total_cost'] else 'bad'}">{_money(item['expected_value'])}</div></div>
                    <div class="trade-metric"><div class="label">ROI</div><div class="value {'good' if item['roi_percent'] >= 0 else 'bad'}">{_pct(item['roi_percent'])}</div></div>
                    <div class="trade-metric"><div class="label">Chance</div><div class="value {'good' if item['chance_to_profit'] >= 0.5 else ''}">{round(item['chance_to_profit'] * 100, 1)}%</div></div>
                  </div>
                  <div class="trade-sub">Cost: {_money(item['total_cost'])} | Worst after fee: {_money(item['worst_case_value'])} | Best after fee: {_money(item['best_case_value'])}</div>
                  {input_visuals}
                  {output_visuals}
                  <div class="badge-row"><span class="chip {_tradeup_quality_class(item)}">{quality_label}</span> <span class="chip {_confidence_class(str(item['confidence_level']))}">{item['confidence_level']} confidence</span>{'<span class="chip">Selected</span>' if is_selected else ''}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button(f"Open detail #{item['id']}", key=f"inspect_{item['id']}", use_container_width=True):
                _go_to_tradeup_detail(item["id"])
def _render_tradeup_detail() -> None:
    results = st.session_state.get("results", [])
    scan_run = st.session_state.get("scan_run")
    _hero("Detail", "Trade-up detail")
    if not results:
        st.info("Run a scan first to inspect an individual trade-up.")
        return
    default_id = st.session_state.get("selected_tradeup_id", results[0]["id"])
    sort_col, select_col = st.columns([0.32, 0.68], gap="large")
    with sort_col:
        sort_by = st.selectbox(
            "Show trade-ups by",
            options=["Best opportunities", "Highest ROI", "Highest chance to profit", "Lowest cost"],
        )
    detail_results = _sort_results(
        _filter_results(results, confidence_filter="all"),
        sort_by,
    )
    if not detail_results:
        st.warning("No trade-ups match the current detail filters.")
        return
    if default_id not in {item["id"] for item in detail_results}:
        default_id = detail_results[0]["id"]
    options = {
        f"{_tradeup_quality_label(item)} | {item['tradeup_name']} | ROI {_pct(item['roi_percent'])} | Chance {round(item['chance_to_profit'] * 100, 1)}%": item["id"]
        for item in detail_results
    }
    labels = list(options.keys())
    default_index = next((idx for idx, label in enumerate(labels) if options[label] == default_id), 0)
    with select_col:
        selected_label = st.selectbox("Choose a trade-up", options=labels, index=default_index)
    detail = next((item for item in detail_results if item["id"] == options[selected_label]), None)
    if detail is None:
        st.warning("Selected trade-up could not be found.")
        return
    quality_label = _tradeup_quality_label(detail)
    warning_items = _warning_items(detail)
    nearby = [item for item in detail_results if item["id"] != detail["id"]][:3]
    detail_recipe = _recipe_preview(detail)
    hero_col, side_col = st.columns([1.35, 0.65], gap="large")
    with hero_col:
        st.markdown(
            f"""
            <div class="detail-hero">
              <div class="kicker">Selected trade-up</div>
              <h2 style="margin:0.4rem 0 0.3rem 0;">{detail['tradeup_name']}</h2>
              <div style="color:var(--muted); line-height:1.6;">
                Collections: {", ".join(detail.get('collections', [])) or "Mixed collections"}<br>
                {detail_recipe}
              </div>
              <div class="badge-row">
                <span class="chip {_tradeup_quality_class(detail)}">{quality_label}</span>
                <span class="chip {_confidence_class(str(detail['confidence_level']))}">{detail['confidence_level']} confidence</span>
                <span class="chip">{len(detail.get('collections', [])) or 1} collections</span>
                <span class="chip">{len(warning_items)} warnings</span>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with side_col:
        st.markdown(
            f"""
            <div class="detail-side">
              <h3>Quick read</h3>
              <div class="mini-list">
                <div class="mini-card">
                  <strong>Why it stands out</strong>
                  <p>After-fee EV {_money(detail['expected_value'])}, ROI {_pct(detail['roi_percent'])}, and profit chance {round(detail['chance_to_profit'] * 100, 1)}%.</p>
                </div>
                <div class="mini-card">
                  <strong>Confidence</strong>
                  <p class="{_confidence_class(str(detail['confidence_level']))}">{detail['confidence_level'].title()} confidence score {detail['confidence_score']}</p>
                </div>
                <div class="mini-card">
                  <strong>Watch out</strong>
                  <p>{warning_items[0] if warning_items else 'No active warnings on this contract.'}</p>
                </div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    _stat_strip(
        [
            ("Total cost", _money(detail["total_cost"]), "Ten-skin recipe cost"),
            ("Expected value", _money(detail["expected_value"]), "After-fee value across all outcomes"),
            ("Worst after fee", _money(detail["worst_case_value"]), "Lowest after-fee output value"),
            ("Best after fee", _money(detail["best_case_value"]), "Highest after-fee output value"),
        ]
    )
    if scan_run is not None:
        st.caption(" | ".join(_scan_context_lines(scan_run)))
    if nearby:
        jump_cols = st.columns(len(nearby), gap="small")
        for column, item in zip(jump_cols, nearby):
            with column:
                if st.button(f"Switch to {item['tradeup_name']}", key=f"switch_tradeup_{item['id']}", use_container_width=True):
                    st.session_state["selected_tradeup_id"] = item["id"]
                    st.rerun()
    tab_recipe, tab_outputs, tab_notes = st.tabs(["Recipe", "Outputs", "Warnings"])
    with tab_recipe:
        st.markdown(_detail_input_grid_markup(detail["recipe"]), unsafe_allow_html=True)
    with tab_outputs:
        st.markdown(_detail_output_grid_markup(detail["outcomes"]), unsafe_allow_html=True)
    with tab_notes:
        if warning_items:
            warning_html = "".join(f"<div class='warning-card'>{item}</div>" for item in warning_items)
            st.markdown(f"<div class='warning-stack'>{warning_html}</div>", unsafe_allow_html=True)
        else:
            st.markdown("<div class='clean-card'>No warnings.</div>", unsafe_allow_html=True)


def _render_data_health(app: TradeUpApp) -> None:
    _hero("Data Health", "Readiness")
    metadata = app.metadata_health()
    auto_refresh_status = app.auto_refresh_status()
    transition_rows = build_transition_health_display(app)
    ready_now = sum(1 for row in transition_rows if row["Status"] == "Ready")
    left, right = st.columns(2, gap="large")
    with left, st.container(border=True):
        st.markdown("<div class='section-title'>Metadata</div>", unsafe_allow_html=True)
        if metadata["loaded"]:
            _stat_strip(
                [
                    ("Total skins", metadata["total_skins"], "Metadata rows loaded"),
                    ("Trade-up eligible", metadata["tradeup_eligible_skins"], "Normal eligible skins"),
                    ("Collections", metadata["collections_loaded"], "Collections available"),
                    ("Transitions", metadata["rarity_transitions_loaded"], "Rarity links ready"),
                ]
            )
            _render_issue_cards(
                "Metadata issues",
                {
                    "validation errors": int(metadata["validation_error_count"]),
                    "missing mappings": int(metadata["missing_mapping_count"]),
                },
                tone="warn",
                empty_text="Metadata validation looks clean.",
            )
            issues_left, issues_right = st.columns(2, gap="large")
            with issues_left:
                _render_text_panel(
                    "Validation errors",
                    list(metadata["validation_errors"][:12]),
                    tone="danger",
                    empty_text="No validation errors were reported.",
                )
            with issues_right:
                _render_text_panel(
                    "Missing mappings",
                    list(metadata["missing_mappings"][:12]),
                    tone="warn",
                    empty_text="No output mappings are missing.",
                )
        else:
            st.error(metadata["message"])
    with right, st.container(border=True):
        st.markdown("<div class='section-title'>Prices</div>", unsafe_allow_html=True)
        try:
            dataset = app.validate_prices(PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False))
            refresh_scope = app.refresh_scope_report(sources=("steam", "skinport"), currency="EUR")
        except Exception as exc:
            st.error(f"Could not analyze data health: {exc}")
            return
        _stat_strip(
            [
                ("Total rows", dataset.summary.total_rows, "Stored price observations"),
                ("Valid rows", dataset.summary.valid_rows, "Rows usable after cleaning"),
                ("Rejected rows", dataset.summary.rejected_rows, "Excluded rows"),
                ("Thin data", dataset.summary.thin_data_count, "Low-depth price groups"),
            ]
        )
        _render_issue_cards(
            "Price coverage checks",
            {
                "ready trade-up tiers": ready_now,
                "low liquidity groups": int(dataset.summary.low_liquidity_count),
                "missing wear groups": len(dataset.summary.missing_data_summary),
                "rows left out": len(dataset.rejected_rows),
            },
            tone="info",
            empty_text="Stored pricing looks healthy enough for scanning.",
        )
        _render_refresh_scope_stats(refresh_scope, title="Full market coverage")
        st.caption(f"Ready trade-up tiers: {ready_now} of {len(transition_rows)}")
        price_left, price_right = st.columns(2, gap="large")
        with price_left:
            _render_text_panel(
                "Missing wear prices",
                list(dataset.summary.missing_data_summary[:12]),
                tone="warn",
                empty_text="No missing wear-price groups were reported.",
            )
            _render_text_panel(
                "Things to review",
                list(dataset.summary.warnings[:12]),
                tone="info",
                empty_text="No extra pricing warnings were reported.",
            )
        with price_right:
            _render_text_panel(
                "Rows left out",
                [f"{row.entry.market_name}: {row.reason}" for row in dataset.rejected_rows[:12]],
                tone="danger",
                empty_text="No stored rows were rejected during cleaning.",
            )
    with st.container(border=True):
        st.markdown("<div class='section-title'>Tier readiness</div>", unsafe_allow_html=True)
        _render_tier_readiness_cards(transition_rows)
        with st.expander("Open tier readiness table"):
            st.dataframe(transition_rows, use_container_width=True)
    with st.expander("Debug price pipeline"):
        debug_report = app.price_debug_report(PriceCleaningConfig(max_price_age_hours=24, require_full_wear=False))
        refresh_scope = app.refresh_scope_report(sources=("steam", "skinport"), currency="EUR")
        reprocessed = debug_report.get("reprocessed_summary") or {}
        cleaning = debug_report.get("cleaning_summary") or {}
        refresh_stats = debug_report.get("refresh_stats") or {}
        latest_refresh_job = debug_report.get("latest_refresh_job") or {}
        source_comparison = debug_report.get("source_comparison") or {}
        _render_auto_refresh_status(auto_refresh_status, title="Automatic scheduler")
        _stat_strip(
            [
                ("Raw rows", debug_report.get("raw_rows", 0), "Rows in local storage"),
                ("Matched rows", reprocessed.get("matched_rows", 0), "Rows linked to metadata"),
                ("Skipped rows", reprocessed.get("skipped_rows", 0), "Rows ignored during reprocess"),
                ("Rejected rows", cleaning.get("rejected_rows", 0), "Rows left out after cleaning"),
            ]
        )
        if latest_refresh_job:
            _render_refresh_job_status(latest_refresh_job, title="Latest background refresh")
        _render_refresh_scope_stats(refresh_scope, title="Refresh scope")
        if refresh_stats.get("sources"):
            refresh_lines = [
                (
                    f"{name}: {summary.get('fetched_rows', 0)} rows, "
                    f"{summary.get('matched_rows', 0)} matched, "
                    f"{summary.get('duration_seconds', 0)}s"
                )
                for name, summary in sorted(refresh_stats["sources"].items())
            ]
            _render_text_panel("Latest refresh by source", refresh_lines, tone="info")
        _stat_strip(
            [
                ("Usable prices", source_comparison.get("usable_price_rows", 0), "Rows the scanner can currently use"),
                ("Steam-first rows", source_comparison.get("steam_primary_count", 0), "Rows where Steam is available first"),
                ("Skinport fallback rows", source_comparison.get("fallback_to_skinport_count", 0), "Rows using Skinport because Steam is missing"),
            ]
        )
        _render_issue_cards(
            "Skipped rows by reason",
            reprocessed.get("skipped_reason_counts", {}),
            tone="info",
            empty_text="No rows were skipped during reprocessing.",
        )
        _render_issue_cards(
            "Rejected rows by reason",
            cleaning.get("rejected_reason_counts", {}),
            tone="warn",
            empty_text="No rows were rejected during the cleaning pass.",
        )
        debug_left, debug_right = st.columns(2, gap="large")
        with debug_left:
            _render_text_panel(
                "Outlier examples",
                list(cleaning.get("outlier_examples", [])[:10]),
                tone="warn",
                empty_text="No outlier examples were reported.",
            )
        with debug_right:
            _render_text_panel(
                "Missing wear prices by skin",
                list(cleaning.get("missing_wear_prices", [])[:10]),
                tone="info",
                empty_text="No missing wear-price examples were reported.",
            )
        compare_left, compare_right = st.columns(2, gap="large")
        with compare_left:
            _render_text_panel(
                "Only on Skinport",
                list(source_comparison.get("only_skinport", [])[:10]),
                tone="warn",
                empty_text="No items are only on Skinport in the cleaned dataset.",
            )
            _render_text_panel(
                "Only on Steam",
                list(source_comparison.get("only_steam", [])[:10]),
                tone="warn",
                empty_text="No items are only on Steam in the cleaned dataset.",
            )
        with compare_right:
            comparison_rows = [
                (
                    f"{row['market_hash_name']}: steam {row['steam_price']:.2f} | "
                    f"skinport {row['skinport_price']:.2f} | diff {row['absolute_difference']:.2f}"
                )
                for row in source_comparison.get("both_sources", [])[:10]
            ]
            _render_text_panel(
                "Price differences across sources",
                comparison_rows,
                tone="info",
                empty_text="No overlapping Steam and Skinport rows were found yet.",
            )
        if st.button("Reprocess stored prices", key="reprocess_prices_button"):
            result = app.reprocess_stored_prices()
            skipped = 0 if result.summary is None else result.summary.skipped_rows
            corrected = 0 if result.summary is None else result.summary.corrected_rows
            st.success(f"Reprocessed {len(result.entries)} rows. Corrected {corrected}. Skipped {skipped}.")


def _load_preview_entries(upload, pasted_text: str):
    app = TradeUpApp(resolve_workspace_root(Path.cwd()))
    known_market_names = [skin.full_name for skin in app.load_active_skins()]
    if upload is not None:
        suffix = Path(upload.name).suffix.lower()
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            handle.write(upload.getbuffer())
            temp_path = Path(handle.name)
        result = load_prices(temp_path, format_hint="auto", known_market_names=known_market_names)
        return result.entries, result.format_name, None if result.summary is None else asdict(result.summary)
    if pasted_text.strip():
        with tempfile.NamedTemporaryFile(delete=False, suffix=".txt", mode="w", encoding="utf-8") as handle:
            handle.write(pasted_text)
            temp_path = Path(handle.name)
        result = load_prices(temp_path, format_hint="pasted-table", known_market_names=known_market_names)
        return result.entries, result.format_name, None if result.summary is None else asdict(result.summary)
    raise ValueError("Upload a file or paste a table first.")


if __name__ == "__main__":
    main()
