from __future__ import annotations

from pathlib import Path

from cs_tradeup.deploy import build_streamlit_command


def test_build_streamlit_command_uses_hosted_defaults(monkeypatch, tmp_path):
    workspace_root = tmp_path / "workspace"
    app_path = workspace_root / "app.py"
    workspace_root.mkdir()
    app_path.write_text("print('ok')\n", encoding="utf-8")

    monkeypatch.setenv("CS_TRADEUP_STREAMLIT_APP", str(app_path))
    monkeypatch.setenv("PORT", "4321")
    monkeypatch.delenv("CS_TRADEUP_HOST", raising=False)

    command = build_streamlit_command(workspace_root=workspace_root)

    assert command[0]
    assert command[1:4] == ["-m", "streamlit", "run"]
    assert command[4] == str(app_path.resolve())
    assert "--server.address" in command
    assert command[command.index("--server.address") + 1] == "0.0.0.0"
    assert command[command.index("--server.port") + 1] == "4321"
