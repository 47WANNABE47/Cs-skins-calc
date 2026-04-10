from __future__ import annotations

from pathlib import Path

from cs_tradeup.runtime import (
    ensure_metadata_seeded,
    resolve_cache_root,
    resolve_data_root,
    resolve_metadata_paths,
    resolve_workspace_root,
)


def test_runtime_roots_respect_environment(monkeypatch, tmp_path):
    workspace_root = tmp_path / "workspace"
    data_root = tmp_path / "persist-data"
    cache_root = tmp_path / "persist-cache"
    workspace_root.mkdir()

    monkeypatch.setenv("CS_TRADEUP_WORKSPACE_ROOT", str(workspace_root))
    monkeypatch.setenv("CS_TRADEUP_DATA_DIR", str(data_root))
    monkeypatch.setenv("CS_TRADEUP_CACHE_DIR", str(cache_root))

    resolved_workspace = resolve_workspace_root()
    resolved_data = resolve_data_root(resolved_workspace)
    resolved_cache = resolve_cache_root(resolved_workspace)

    assert resolved_workspace == workspace_root.resolve()
    assert resolved_data == data_root.resolve()
    assert resolved_cache == cache_root.resolve()
    assert resolved_data.exists()
    assert resolved_cache.exists()


def test_metadata_is_seeded_into_active_data_root(monkeypatch, tmp_path):
    workspace_root = tmp_path / "workspace"
    bundled_metadata = workspace_root / "data" / "skins_metadata.csv"
    data_root = tmp_path / "runtime-data"
    workspace_root.joinpath("data").mkdir(parents=True)
    bundled_metadata.write_text("market_name\nAK-47 | Slate\n", encoding="utf-8")

    monkeypatch.setenv("CS_TRADEUP_DATA_DIR", str(data_root))

    bundled_path, active_path = resolve_metadata_paths(workspace_root, resolve_data_root(workspace_root))
    seeded_path = ensure_metadata_seeded(bundled_path=bundled_path, active_path=active_path)

    assert bundled_path == bundled_metadata.resolve()
    assert seeded_path == (data_root / "skins_metadata.csv").resolve()
    assert seeded_path.read_text(encoding="utf-8") == bundled_metadata.read_text(encoding="utf-8")
