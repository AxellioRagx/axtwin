"""Tests for axr_lab_auth (run: python -m pytest o2/lab-proxy/test_axr_lab_auth.py)."""
import base64
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import axr_lab_auth as a  # noqa: E402

# RFC 6238 appendix B, SHA-1 seed "12345678901234567890"; 8-digit vectors truncated to 6.
RFC_SEED = base64.b32encode(b"12345678901234567890").decode()


@pytest.mark.parametrize("t,code", [(59, "287082"), (1111111109, "081804"),
                                    (1234567890, "005924"), (2000000000, "279037")])
def test_totp_matches_rfc6238(t, code):
    assert a.totp(RFC_SEED, t // 30) == code


@pytest.fixture
def auth(tmp_path):
    users = tmp_path / "users.json"
    users.write_text(json.dumps({"alice": {"totp": RFC_SEED}}))
    return a.Auth(users_file=str(users), key_file=str(tmp_path / "state" / "session.key"))


def test_login_then_check(auth):
    now = 1234567890
    ok, tok = auth.login("alice", "005924", "1.2.3.4", now)
    assert ok
    assert auth.check(f"x=1; {a.COOKIE}={tok}; y=2", now + 60) == "alice"


def test_code_accepted_once(auth):
    now = 1234567890
    assert auth.login("alice", "005924", "1.2.3.4", now)[0]
    assert not auth.login("alice", "005924", "1.2.3.4", now)[0]


def test_skew_window(auth):
    assert auth.login("alice", a.totp(RFC_SEED, 1234567890 // 30 - 1), "ip", 1234567890)[0]


def test_wrong_code_and_unknown_user(auth):
    assert not auth.login("alice", "000000", "ip", 1234567890)[0]
    assert not auth.login("bob", "005924", "ip", 1234567890)[0]


def test_rate_limit_blocks_even_a_right_code(auth):
    now = 1234567890
    for _ in range(a.FAIL_MAX):
        auth.login("alice", "000000", "9.9.9.9", now)
    ok, msg = auth.login("alice", "005924", "9.9.9.9", now)
    assert not ok and "Too many" in msg


def test_session_expiry_tamper_and_revocation(auth, tmp_path):
    now = 1234567890
    _, tok = auth.login("alice", "005924", "ip", now)
    assert auth.check(f"{a.COOKIE}={tok}", now + a.SESSION_S + 1) is None
    payload, sig = tok.split(".")
    forged = base64.urlsafe_b64encode(b"mallory|9999999999").decode().rstrip("=")
    assert auth.check(f"{a.COOKIE}={forged}.{sig}", now) is None
    (tmp_path / "users.json").write_text("{}")
    assert auth.check(f"{a.COOKIE}={tok}", now) is None


def test_session_key_survives_restart(auth, tmp_path):
    _, tok = auth.login("alice", "005924", "ip", 1234567890)
    again = a.Auth(users_file=auth.users_file, key_file=str(tmp_path / "state" / "session.key"))
    assert again.check(f"{a.COOKIE}={tok}", 1234567900) == "alice"


@pytest.mark.parametrize("nxt,want", [("/axweb/x?y=1", "/axweb/x?y=1"), ("//evil.com/", "/"),
                                      ("https://evil.com", "/"), ("/\\evil.com", "/"), ("", "/")])
def test_safe_next(nxt, want):
    assert a.safe_next(nxt) == want


@pytest.mark.parametrize("typed", ["005 924", " 005924 ", "005-924", "005\u00a0924"])
def test_code_with_display_spacing_is_accepted(auth, typed):
    assert auth.login("alice", typed, "ip", 1234567890)[0]


def test_form_does_not_truncate_a_pasted_spaced_code():
    assert 'maxlength="6"' not in a.PAGE and "pattern=" not in a.PAGE


def test_diagnose_reasons():
    now = 1234567890
    assert a.diagnose(None, "1", now, -1) == "unknown-user"
    assert a.diagnose(RFC_SEED, "12345", now, -1).startswith("bad-format")
    assert a.diagnose(RFC_SEED, a.totp(RFC_SEED, now // 30 + 4), now, -1) == "clock-skew(+120s)"
    assert a.diagnose(RFC_SEED, "005924", now, now // 30) == "replay"
    assert a.diagnose(RFC_SEED, "000000", now, -1).startswith("no-match")
