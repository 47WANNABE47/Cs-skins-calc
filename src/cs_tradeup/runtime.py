"""Runtime path helpers for local and hosted environments."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def resolve_workspace_root(default: str | Path | None = None) -> Path:
    raw = os.getenv("CS_TRADEUP_WORKSPACE_ROOT")
    if raw:
        return Path(raw).expanduser().resolve()
    if default is not None:
        return Path(default).expanduser().resolve()
    return project_root()


def resolve_data_root(workspace_root: str | Path) -> Path:
    workspace_path = Path(workspace_root).expanduser().resolve()
    raw = os.getenv("CS_TRADEUP_DATA_DIR")
    path = Path(raw).expanduser() if raw else workspace_path / ".cs_tradeup_data"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def resolve_cache_root(workspace_root: str | Path) -> Path:
    workspace_path = Path(workspace_root).expanduser().resolve()
    raw = os.getenv("CS_TRADEUP_CACHE_DIR")
    path = Path(raw).expanduser() if raw else workspace_path / ".cs_tradeup_cache"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def resolve_metadata_paths(workspace_root: str | Path, data_root: str | Path) -> tuple[Path, Path]:
    workspace_path = Path(workspace_root).expanduser().resolve()
    data_path = Path(data_root).expanduser().resolve()
    bundled_path = Path(
        os.getenv("CS_TRADEUP_BUNDLED_METADATA_PATH") or workspace_path / "data" / "skins_metadata.csv"
    ).expanduser()
    active_path = Path(os.getenv("CS_TRADEUP_METADATA_PATH") or data_path / "skins_metadata.csv").expanduser()
    return bundled_path.resolve(), active_path.resolve()


def ensure_metadata_seeded(*, bundled_path: str | Path, active_path: str | Path) -> Path:
    bundled = Path(bundled_path).expanduser().resolve()
    active = Path(active_path).expanduser().resolve()
    active.parent.mkdir(parents=True, exist_ok=True)
    if not active.exists() and bundled.exists() and bundled != active:
        shutil.copyfile(bundled, active)
    return active


def resolve_whats_new_path(workspace_root: str | Path) -> Path:
    workspace_path = Path(workspace_root).expanduser().resolve()
    return Path(os.getenv("CS_TRADEUP_WHATS_NEW_PATH") or workspace_path / "data" / "whats_new.json").expanduser().resolve()


def resolve_complete_metadata_path(workspace_root: str | Path) -> Path:
    workspace_path = Path(workspace_root).expanduser().resolve()
    return Path(
        os.getenv("CS_TRADEUP_COMPLETE_METADATA_PATH") or workspace_path / "sample_data" / "skins_complete.csv"
    ).expanduser().resolve()


def resolve_streamlit_entrypoint(workspace_root: str | Path) -> Path:
    workspace_path = Path(workspace_root).expanduser().resolve()
    return Path(os.getenv("CS_TRADEUP_STREAMLIT_APP") or workspace_path / "app.py").expanduser().resolve()


def build_project_pythonpath(workspace_root: str | Path, existing_pythonpath: str | None = None) -> str:
    workspace_path = Path(workspace_root).expanduser().resolve()
    entries = [str(workspace_path / "src")]
    if existing_pythonpath:
        entries.append(existing_pythonpath)
    seen: set[str] = set()
    ordered: list[str] = []
    for entry in entries:
        if not entry or entry in seen:
            continue
        ordered.append(entry)
        seen.add(entry)
    return os.pathsep.join(ordered)
