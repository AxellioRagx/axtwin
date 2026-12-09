#!/usr/bin/env python3
"""caldera-c2 agent filter (twin-egress-containment D5).

Caldera serves its UI, its admin API and the Sandcat HTTP contact on one port
(8888), and the box firewall can only filter by interface and port. So the twin
legs (`c2*`) never see 8888: they reach this filter on C2_FILTER_PORT (8889),
which passes only the agent contact paths to Caldera on loopback and answers
everything else with 404. Cookies and the API `KEY` header are stripped, so a
twin can't use a session or an API key even on an allowed path.

Runs in the Caldera image (it already has aiohttp), host networking, as nobody,
read-only (o2/caldera-c2/setup.sh).
"""
from __future__ import annotations

import logging
import os

from aiohttp import ClientSession, ClientTimeout, web

UPSTREAM = os.environ.get("C2_UPSTREAM", "http://127.0.0.1:8888")
PORT = int(os.environ.get("C2_FILTER_PORT", "8889"))
MAX_BODY = int(os.environ.get("C2_FILTER_MAX_BODY", str(256 * 1024 * 1024)))

#: (method, path) the agents use: the HTTP beacon, payload fetch (Sandcat on
#: Linux POSTs it, the Windows plant GETs it), and exfil upload.
ALLOWED = frozenset({
    ("POST", "/beacon"),
    ("POST", "/file/download"),
    ("GET", "/file/download"),
    ("POST", "/file/upload"),
})
_DROP_REQ = frozenset({
    "host", "connection", "keep-alive", "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade", "content-length", "cookie", "key", "authorization",
})
_DROP_RESP = frozenset({
    "connection", "keep-alive", "transfer-encoding", "upgrade", "content-length",
    "content-encoding", "set-cookie",
})

log = logging.getLogger("c2-filter")


async def handle(request: web.Request) -> web.StreamResponse:
    if (request.method, request.path) not in ALLOWED or request.query_string:
        log.warning("refused %s %s from %s", request.method, request.path_qs, request.remote)
        return web.Response(status=404)
    body = await request.read()
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROP_REQ}
    session: ClientSession = request.app["session"]
    async with session.request(
        request.method, UPSTREAM + request.path, data=body, headers=headers,
        allow_redirects=False,
    ) as up:
        data = await up.read()
        out = {k: v for k, v in up.headers.items() if k.lower() not in _DROP_RESP}
        return web.Response(status=up.status, body=data, headers=out)


async def _session(app: web.Application):
    app["session"] = ClientSession(timeout=ClientTimeout(total=120))
    yield
    await app["session"].close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    app = web.Application(client_max_size=MAX_BODY)
    app.cleanup_ctx.append(_session)
    app.router.add_route("*", "/{tail:.*}", handle)
    web.run_app(app, host="0.0.0.0", port=PORT, access_log=None)


if __name__ == "__main__":
    main()
