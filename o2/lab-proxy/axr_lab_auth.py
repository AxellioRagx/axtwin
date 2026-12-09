#!/usr/bin/env python3
"""axr-lab-auth: TOTP login for the lab-proxy web front (twin-egress-containment D3).

nginx asks `GET /check` on every request (`auth_request`). The answer is 204 when
the request carries a valid session cookie, or when nginx says the request is
already allowed (`X-Axr-Bypass: 1`: a lab-CA client certificate or the
orchestrator's IP). Otherwise it is 401, and nginx sends browsers to the login page.

  GET  /login?next=/path   the form
  POST /login              user + 6-digit code -> session cookie (12 h), redirect to next
  GET  /logout             clears the cookie

The session cookie is host-scoped, and browsers ignore the port, so one login
covers every proxied port. Sessions are HMAC-signed `user|expiry` tokens; a user
removed from the users file loses access at the next request. TOTP is RFC 6238
(SHA-1, 30 s, 6 digits), so any authenticator app works. Each code is accepted
once per user (replay guard), and failures are rate-limited per user and per
client IP. Stdlib only.

User admin: `axr-lab-auth.py user add|del|list <name>` (as root). `add` prints the
base32 seed for the authenticator app.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ETC = os.environ.get("AXR_LAB_AUTH_ETC", "/etc/axr-lab-proxy")
STATE = os.environ.get("AXR_LAB_AUTH_STATE", "/var/lib/axr-lab-auth")
USERS_FILE = os.path.join(ETC, "users.json")
KEY_FILE = os.path.join(STATE, "session.key")
COOKIE = "axr_lab_session"
SESSION_S = 12 * 3600
STEP_S = 30
WINDOW = 1            # accept the previous/next step too (clock skew)
FAIL_MAX = 5          # failures ...
FAIL_WINDOW_S = 300   # ... per this many seconds, per user and per IP


# ---------------------------------------------------------------- TOTP
def _b32(seed: str) -> bytes:
    s = seed.strip().replace(" ", "").upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def totp(seed: str, step: int) -> str:
    h = hmac.new(_b32(seed), struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000)


def match_step(seed: str, code: str, now: float) -> int | None:
    """The time step `code` matches within the window, or None."""
    # Apps display "123 456" and copy it with the space (Microsoft Authenticator); accept
    # spaces and dashes anywhere.
    code = "".join(ch for ch in (code or "") if ch not in " \t-\u00a0\u2009\u202f")
    if len(code) != 6 or not code.isdigit():
        return None
    cur = int(now) // STEP_S
    for step in range(cur - WINDOW, cur + WINDOW + 1):
        if hmac.compare_digest(totp(seed, step), code):
            return step
    return None


def diagnose(seed: str | None, code: str, now: float, last: int) -> str:
    """Why a code failed, for the log; never the code itself."""
    if seed is None:
        return "unknown-user"
    code = "".join(ch for ch in (code or "") if ch not in " \t-\u00a0\u2009\u202f")
    if len(code) != 6 or not code.isdigit():
        return f"bad-format(len={len(code)},digits={code.isdigit()})"
    cur = int(now) // STEP_S
    for off in range(-20, 21):
        if hmac.compare_digest(totp(seed, cur + off), code):
            if abs(off) <= WINDOW:
                return "replay" if cur + off <= last else "ok?"
            return f"clock-skew({off * STEP_S:+d}s)"
    return "no-match(wrong seed/entry, or skew >10 min)"


def new_seed() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


# ---------------------------------------------------------------- sessions
def make_token(key: bytes, user: str, now: float) -> str:
    payload = base64.urlsafe_b64encode(f"{user}|{int(now) + SESSION_S}".encode()).decode().rstrip("=")
    sig = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def check_token(key: bytes, token: str, users: dict, now: float) -> str | None:
    try:
        payload, sig = token.split(".", 1)
        if not hmac.compare_digest(hmac.new(key, payload.encode(), hashlib.sha256).hexdigest(), sig):
            return None
        user, exp = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode().rsplit("|", 1)
        if int(exp) < now or user not in users:
            return None
        return user
    except Exception:
        return None


def safe_next(nxt: str) -> str:
    """Only a local absolute path; never another host (`//x`, `/\\x`, schemes)."""
    if not nxt or not nxt.startswith("/") or nxt.startswith("//") or nxt.startswith("/\\"):
        return "/"
    return nxt


# ---------------------------------------------------------------- state
class Auth:
    def __init__(self, users_file: str = USERS_FILE, key_file: str = KEY_FILE):
        self.users_file = users_file
        self.key = self._load_key(key_file)
        self.lock = threading.Lock()
        self.last_step: dict[str, int] = {}
        self.fails: dict[str, list[float]] = {}

    @staticmethod
    def _load_key(path: str) -> bytes:
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        with open(path, "rb") as f:
            return f.read()

    def users(self) -> dict:
        try:
            with open(self.users_file) as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def _limited(self, k: str, now: float) -> bool:
        lst = [t for t in self.fails.get(k, []) if now - t < FAIL_WINDOW_S]
        self.fails[k] = lst
        return len(lst) >= FAIL_MAX

    def login(self, user: str, code: str, ip: str, now: float) -> tuple[bool, str]:
        user = (user or "").strip()
        with self.lock:
            if self._limited("u:" + user, now) or self._limited("ip:" + ip, now):
                return False, "Too many attempts. Wait a few minutes."
            rec = self.users().get(user)
            step = match_step(rec["totp"], code, now) if rec else None
            if step is None or step <= self.last_step.get(user, -1):
                self.fails.setdefault("u:" + user, []).append(now)
                self.fails.setdefault("ip:" + ip, []).append(now)
                why = diagnose(rec["totp"] if rec else None, code, now, self.last_step.get(user, -1))
                print(f"login-fail user={user!r} ip={ip} reason={why}", flush=True)
                return False, "Invalid user or code."
            self.last_step[user] = step
            return True, make_token(self.key, user, now)

    def check(self, cookie_header: str, now: float) -> str | None:
        for part in (cookie_header or "").split(";"):
            name, _, val = part.strip().partition("=")
            if name == COOKIE and val:
                return check_token(self.key, val, self.users(), now)
        return None


# ---------------------------------------------------------------- HTTP
PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>axrange lab sign-in</title>
<style>body{{font:15px system-ui,sans-serif;background:#f4f5f7;display:grid;place-items:center;min-height:90vh;margin:0}}
form{{background:#fff;padding:28px 32px;border-radius:8px;box-shadow:0 1px 4px #0002;width:300px}}
h1{{font-size:17px;margin:0 0 4px}}p{{color:#555;margin:0 0 18px;font-size:13px}}
label{{display:block;font-size:13px;margin:12px 0 4px}}input{{width:100%;box-sizing:border-box;padding:8px;font-size:15px}}
button{{margin-top:18px;width:100%;padding:9px;font-size:15px}}.e{{color:#b00020;font-size:13px;margin-top:10px}}</style></head>
<body><form method="post" action="/axr-auth/login"><h1>axrange lab</h1><p>Sign in with your user name and the 6-digit code from your authenticator app.</p>
<input type="hidden" name="next" value="{next}">
<label for="u">User</label><input id="u" name="user" autocomplete="username" required autofocus value="{user}">
<label for="c">Code</label><input id="c" name="code" inputmode="numeric" maxlength="12" autocomplete="one-time-code" required>
<button type="submit">Sign in</button>{err}</form></body></html>"""


def make_handler(auth: Auth):
    class H(BaseHTTPRequestHandler):
        server_version = "axr-lab-auth"
        sys_version = ""

        def log_message(self, fmt, *args):  # nginx logs the requests; log only auth events
            pass

        def _ip(self) -> str:
            return self.headers.get("X-Real-IP") or self.client_address[0]

        def _send(self, code: int, body: bytes = b"", headers: dict | None = None):
            self.send_response(code)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)

        def _page(self, nxt: str, user: str = "", err: str = "", code: int = 200):
            body = PAGE.format(next=html.escape(nxt), user=html.escape(user),
                               err=f'<div class="e">{html.escape(err)}</div>' if err else "")
            self._send(code, body.encode(), {"Content-Type": "text/html; charset=utf-8",
                                              "X-Frame-Options": "DENY"})

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/check":
                if self.headers.get("X-Axr-Bypass") == "1":
                    return self._send(204, headers={"X-Auth-User": "-"})
                user = auth.check(self.headers.get("Cookie", ""), time.time())
                return self._send(204, headers={"X-Auth-User": user}) if user else self._send(401)
            if u.path == "/login":
                # nginx appends the raw $request_uri (it cannot URL-encode), so `next` is
                # everything after "next=", `&`s included.
                return self._page(safe_next(u.query[5:] if u.query.startswith("next=") else "/"))
            if u.path == "/logout":
                return self._send(302, headers={
                    "Location": "/axr-auth/login",
                    "Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Lax"})
            self._send(404)

        def do_POST(self):
            if urlparse(self.path).path != "/login":
                return self._send(404)
            n = min(int(self.headers.get("Content-Length") or 0), 4096)
            form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
            user = form.get("user", [""])[0][:64]
            nxt = safe_next(form.get("next", ["/"])[0])
            ok, val = auth.login(user, form.get("code", [""])[0], self._ip(), time.time())
            print(f"login user={user!r} ip={self._ip()} ok={ok}", flush=True)
            if not ok:
                return self._page(nxt, user, val, 401)
            self._send(303, headers={
                "Location": nxt,
                "Set-Cookie": f"{COOKIE}={val}; Path=/; Max-Age={SESSION_S}; Secure; HttpOnly; SameSite=Lax"})

    return H


# ---------------------------------------------------------------- CLI
def _users_write(users: dict) -> None:
    tmp = USERS_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w") as f:
        json.dump(users, f, indent=1, sort_keys=True)
    try:  # the service account reads it; nobody else does
        import grp
        os.chown(tmp, 0, grp.getgrnam("axrauth").gr_gid)
    except (KeyError, PermissionError):
        pass
    os.replace(tmp, USERS_FILE)


def main(argv: list[str]) -> int:
    if argv[:1] == ["user"]:
        users = _read_users()
        op, name = (argv[1:3] + ["", ""])[:2]
        if op == "list":
            print("\n".join(sorted(users)))
            return 0
        if not name or not name.replace("-", "").replace("_", "").replace(".", "").isalnum():
            print("usage: user add|del|list <name>", file=sys.stderr)
            return 2
        if op == "add":
            if name in users:
                print(f"{name} exists (del it first to rotate the seed)", file=sys.stderr)
                return 1
            users[name] = {"totp": new_seed(), "added": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            _users_write(users)
            print(users[name]["totp"])
            return 0
        if op == "del":
            users.pop(name, None)
            _users_write(users)
            return 0
        print("usage: user add|del|list <name>", file=sys.stderr)
        return 2
    host, port = "127.0.0.1", int(os.environ.get("AXR_LAB_AUTH_PORT", "9180"))
    ThreadingHTTPServer((host, port), make_handler(Auth())).serve_forever()
    return 0


def _read_users() -> dict:
    try:
        with open(USERS_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
