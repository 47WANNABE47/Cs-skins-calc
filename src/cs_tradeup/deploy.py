"""Hosted web startup helpers."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from cs_tradeup.app import TradeUpApp
from cs_tradeup.runtime import build_project_pythonpath, resolve_streamlit_entrypoint, resolve_workspace_root


def build_streamlit_command(*, workspace_root: str | Path, port: int | None = None, address: str | None = None) -> list[str]:
    workspace_path = resolve_workspace_root(workspace_root)
    app_entrypoint = resolve_streamlit_entrypoint(workspace_path)
    server_port = int(port or os.getenv("PORT") or os.getenv("CS_TRADEUP_PORT") or "8501")
    server_address = str(address or os.getenv("CS_TRADEUP_HOST") or "0.0.0.0").strip() or "0.0.0.0"
    return [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app_entrypoint),
        "--server.address",
        server_address,
        "--server.port",
        str(server_port),
        "--server.headless",
        "true",
        "--server.fileWatcherType",
        "none",
        "--browser.gatherUsageStats",
        "false",
    ]


def main() -> int:
    workspace_root = resolve_workspace_root()
    app = TradeUpApp(workspace_root)
    app.ensure_auto_refresh_scheduler_running()

    env = os.environ.copy()
    env["PYTHONPATH"] = build_project_pythonpath(workspace_root, env.get("PYTHONPATH"))
    command = build_streamlit_command(workspace_root=workspace_root)
    return subprocess.call(command, cwd=workspace_root, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
