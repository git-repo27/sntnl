"""One-command SNTNL launcher guardrails."""

from pathlib import Path


_REPO = Path(__file__).resolve().parent.parent
_SCRIPT = _REPO / "scripts" / "sntnl-up"
_DESKTOP = _REPO / "deploy" / "sntnl.desktop"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_sntnl_up_script_has_shell_guardrails_and_no_sudo():
    src = _src(_SCRIPT)

    assert src.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in src
    assert "sudo" not in src
    assert "shell=True" not in src
    assert "APP_URL=\"http://127.0.0.1:7000/\"" in src
    assert "CHROMADB_URL=\"http://127.0.0.1:8100/api/v2/heartbeat\"" in src
    assert "STT_URL=\"http://127.0.0.1:17010/health\"" in src
    assert "OLLAMA_URL=\"http://127.0.0.1:17012/api/version\"" in src
    assert "JOBS_URL=\"http://127.0.0.1:17014/health\"" in src
    assert "systemctl --user start sntnl.service" in src
    assert "--no-open" in src


def test_sntnl_up_resolves_runtime_idempotently_and_opens_hud():
    src = _src(_SCRIPT)

    assert "for candidate in podman docker; do" in src
    assert "command -v \"$candidate\"" in src
    assert "\"$runtime\" inspect -f '{{.State.Running}}' chromadb" in src
    assert "\"$runtime\" start chromadb" in src
    assert "systemctl --user is-active --quiet sntnl.service" in src
    assert "if command -v sntnl-desktop" in src
    assert "sntnl-desktop" in src
    assert "xdg-open \"$APP_URL\"" in src
    assert "not installed" in src


def test_sntnl_up_script_is_executable():
    assert _SCRIPT.exists()
    assert _SCRIPT.stat().st_mode & 0o111


def test_desktop_entry_points_at_repo_launcher_and_documents_install_copy():
    src = _src(_DESKTOP)

    assert "[Desktop Entry]" in src
    assert "Type=Application" in src
    assert "Name=S.N.T.N.L" in src
    assert "Terminal=false" in src
    assert "Exec=%h/ai-workspace/10-Projects/sntnl/scripts/sntnl-up" in src
    assert "cp deploy/sntnl.desktop ~/.local/share/applications/" in src
