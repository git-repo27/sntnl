"""The `sntnl` terminal command stays loopback-only and tunnel-literate.

Remote use is an SSH port-forward, never a bind-address change: the CLI
must not suggest or perform any non-loopback exposure, and inside an SSH
session it prints the forward recipe instead of trying to open a browser.
"""
import stat
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_CLI = _REPO / "packaging" / "sntnl"
_INSTALL = _REPO / "packaging" / "install-desktop.sh"


def _src(path: Path) -> str:
    assert path.exists(), f"{path.relative_to(_REPO)} must exist"
    return path.read_text(encoding="utf-8")


def test_cli_exists_and_is_executable():
    assert _CLI.exists()
    assert _CLI.stat().st_mode & stat.S_IXUSR


def test_cli_serves_only_loopback_url():
    src = _src(_CLI)
    assert 'URL="http://127.0.0.1:${PORT}/"' in src
    # never a bind change or wide listen — remote use is the ssh forward
    assert "0.0.0.0" not in src
    assert "ssh -N -L" in src


def test_cli_detects_ssh_sessions_instead_of_opening_a_browser():
    src = _src(_CLI)
    assert "SSH_CONNECTION" in src
    assert "in_ssh_session" in src
    assert "print_tunnel" in src
    assert "xdg-open" in src


def test_cli_covers_the_service_verbs():
    src = _src(_CLI)
    for verb in ("open)", "start)", "stop)", "status)", "logs)", "url)", "tunnel)", "tui)"):
        assert verb in src


def test_cli_tui_execs_repo_venv_with_dependency_hint():
    src = _src(_CLI)
    assert 'REPO="$HOME/ai-workspace/10-Projects/sntnl"' in src
    assert 'exec "$REPO/.venv/bin/python" -m tui' in src
    assert "requirements-optional.txt" in src
    assert "pip install -r requirements-optional.txt" in src
    assert "usage: sntnl [open|start|stop|status|logs|url|tunnel|tui]" in src


def test_installer_places_cli_on_path():
    src = _src(_INSTALL)
    assert 'install -Dm755 "$PKG_DIR/sntnl" "$HOME/.local/bin/sntnl"' in src
