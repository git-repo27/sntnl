"""Regression: 2FA must fail closed when enabled but the secret is missing."""
import json

from core.auth import AuthManager


def test_totp_fails_closed_when_enabled_but_secret_missing(tmp_path):
    auth_path = tmp_path / "auth.json"
    auth_path.write_text(json.dumps({"users": {
        "alice": {"password_hash": "x", "totp_enabled": True},  # no totp_secret
    }}))
    mgr = AuthManager(str(auth_path))
    # Previously returned True, bypassing the second factor entirely.
    assert mgr.totp_verify("alice", "123456") is False


def test_totp_passes_when_2fa_disabled(tmp_path):
    auth_path = tmp_path / "auth.json"
    auth_path.write_text(json.dumps({"users": {"bob": {"password_hash": "x"}}}))
    mgr = AuthManager(str(auth_path))
    assert mgr.totp_verify("bob", "000000") is True


# ── 2026-07-13 audit P3-2: backup-code hardening ─────────────────


def _mgr_with_totp(tmp_path, backup_codes):
    auth_path = tmp_path / "auth.json"
    auth_path.write_text(json.dumps({"users": {
        "alice": {
            "password_hash": "x",
            "totp_enabled": True,
            "totp_secret": "JBSWY3DPEHPK3PXP",
            "totp_backup_codes": list(backup_codes),
        },
    }}))
    return AuthManager(str(auth_path))


def test_backup_codes_are_at_least_64_bits(tmp_path, monkeypatch):
    import pyotp

    auth_path = tmp_path / "auth.json"
    auth_path.write_text(json.dumps({"users": {
        "alice": {"password_hash": "x", "totp_secret_pending": "JBSWY3DPEHPK3PXP"},
    }}))
    mgr = AuthManager(str(auth_path))
    code = pyotp.TOTP("JBSWY3DPEHPK3PXP").now()
    assert mgr.totp_confirm_enable("alice", code) is True

    stored = mgr.users["alice"]["totp_backup_codes"]
    assert len(stored) >= 8
    for backup_code in stored:
        # token_hex(8) = 16 hex chars = 64 bits; 32-bit codes are brute-forceable.
        assert len(backup_code) >= 16


def test_backup_code_comparison_is_constant_time():
    from pathlib import Path
    import ast

    source = (Path(__file__).resolve().parent.parent / "core" / "auth.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    verify_fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "totp_verify"
    )
    segment = ast.get_source_segment(source, verify_fn)
    assert "compare_digest" in segment, (
        "backup-code membership must use secrets.compare_digest, not `in`"
    )


def test_backup_code_still_accepted_and_single_use(tmp_path):
    mgr = _mgr_with_totp(tmp_path, ["aabbccddeeff0011", "1122334455667788"])

    assert mgr.totp_verify("alice", "aabbccddeeff0011") is True
    # Single use — the same code must not work twice.
    assert mgr.totp_verify("alice", "aabbccddeeff0011") is False
    assert mgr.users["alice"]["totp_backup_codes"] == ["1122334455667788"]


def test_wrong_backup_code_rejected(tmp_path):
    mgr = _mgr_with_totp(tmp_path, ["aabbccddeeff0011"])
    assert mgr.totp_verify("alice", "0000000000000000") is False
