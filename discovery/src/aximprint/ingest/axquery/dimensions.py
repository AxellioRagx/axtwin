"""axquery DIMENSION tables -> `imported` belief-store facts (2026-11-29).

**Why.** `/api/flows` is the fact table. axquery also serves small, untimed DIMENSION tables
describing the things those facts are about, and a 6.1.1 server reads each one completely in a
single bounded call (measured 2026-11-29 on corp-apcn-reader: `/api/devices` 245 rows in 0.24 s,
`/api/addresses` 4,387 rows in 0.24 s, `/api/subnets/discover` 119 rows in 0.02 s, the row count
identical at limit 1,000 and 5,000). The plugin used to decline them on a 2026-08 measurement of
the older server generation (no cursor, a 1.42 M-row `/api/entities` that OOM-killed it); that
reason no longer holds on this generation, and the census they carry is exactly what a window of
flows cannot see:

  * `/api/subnets/discover`: the subnet a DHCP server HANDS OUT (mask, VLAN, gateway), which is the
    host's own configuration rather than an inference from which /24 its address falls in. On
    corp-apcn-reader 10.80.64.0/20 is ONE VLAN with gateway 10.80.64.1 -- a range the windowing
    split into ten /24 "segments" and joined with router hops.
  * `/api/addresses`: per address, the application roles it played over the server's whole
    retention (`KRBServer`, `HTTPSClient`, ...). A host that was quiet in the capture window is
    still the server it was the day before.
  * `/api/devices`: devices with their kind (Router, Switch, Firewall, ...), roles (gateway,
    dhcp_server, ...) and every address they answer for. Saved for provenance and counted as
    UNCARRIED here: no store predicate says "is a router" yet (the router tree is built from
    `ir_route`), so nothing is projected from it until a consumer exists.

**Evidence class.** These are axquery's CONCLUSIONS over its own index, not something this run
observed, so every fact is `imported` -- the reference-ingest door (`ingest/reference/base.py`),
one class per channel, replace-by-source on re-run. `imported` outranks `observed`/`imputed` at
materialization (`ir/materialize.py::resolve`), which is the point for segment membership; for
roles it is made safe by matching the role over the UNION of the imported server ports and the
listens the capture itself observed, so an imported role is never less specific than the census.

**Time bound.** The tables are a CURRENT-STATE view, not a history: measured 2026-11-29 every
`/api/addresses` row had `lastSeen` within the last ~5 h and `firstSeen` in the server's resident
chunks, so the two stamps describe what is resident now rather than when an address was first or
last seen. They are applied to the store's capture on the premise that subnet configuration and
which host serves what are stable over days, and the table's own span is reported
(`table_span`) so a reader can judge that premise. Rows are dated at the store's FIRST window,
so every bake of the store carries them.
"""
from __future__ import annotations

import ipaddress
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from aximprint.ingest.axquery.sources import AxQuerySource, AxQueryError

#: The reference channel's evidence class (`ir/schema.py::EVIDENCE_CLASSES`).
DIMENSIONS_EVIDENCE_CLASS = "imported"

#: Rows asked per dimension read. A table whose count reaches it is re-read at twice the limit,
#: up to `MAX_ROWS`, so a complete read is PROVEN (count < limit) rather than assumed.
FIRST_LIMIT = 20_000
MAX_ROWS = 320_000

#: A discovered subnet becomes segment membership only when the server says it comes from a
#: DHCP server's own lease (the host's configuration) at this confidence or above. Density
#: groupings (`label: general`, confidence 40) are a clustering guess and are left out.
SUBNET_MIN_CONFIDENCE = 90
SUBNET_EVIDENCE = "dhcp-ground-truth"

#: `apps[].type` -> the port/transport it is served or dialled on. axquery names the protocol,
#: not the port, so each maps to its standard port; a type with no fixed port (`TCPUnknown*`,
#: `IPProtocol*`) is not projected.
APP_PORTS: dict[str, tuple[str, ...]] = {
    "HTTPS": ("443/tcp",), "HTTP": ("80/tcp",), "QUIC": ("443/udp",),
    "DNS": ("53/udp",), "NTP": ("123/udp",), "SSH": ("22/tcp",), "RPC": ("135/tcp",),
    "SMB": ("445/tcp",), "LDAP": ("389/tcp",), "KRB": ("88/tcp", "88/udp"),
    "DHCP": ("67/udp",), "Netbios": ("137/udp",), "SMTP": ("25/tcp",), "RDP": ("3389/tcp",),
    "SNMP": ("161/udp",), "SSDP": ("1900/udp",), "PCP": ("5351/udp",),
}


def _ports(app_type: str) -> tuple[str, tuple[str, ...]]:
    """`KRBServer` -> ("server", ("88/tcp", "88/udp")); unknown types -> ("", ())."""
    for side in ("Server", "Client"):
        if app_type.endswith(side):
            return side.lower(), APP_PORTS.get(app_type[: -len(side)], ())
    return "", ()


def _epoch(iso: Any) -> Optional[float]:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _complete(src: AxQuerySource, path: str, key: str) -> list[dict]:
    """Every row of one untimed table, PROVEN complete: re-asked at a doubled limit while the
    server returns as many rows as were asked. Refuses past `MAX_ROWS` rather than truncating."""
    limit = FIRST_LIMIT
    while True:
        blob = src.get(path, limit=limit)
        rows = list(blob.get(key) or [])
        count = blob.get("count")
        if len(rows) < limit and (count is None or int(count) == len(rows)):
            return rows
        if limit >= MAX_ROWS:
            raise AxQueryError(f"axquery {path}: {len(rows)} rows at limit {limit} (count "
                               f"{count}); refusing a truncated dimension table")
        limit *= 2


def read_dimensions(src: AxQuerySource) -> dict:
    """The three dimension tables, raw, each read completely."""
    subnets = src.get("/api/subnets/discover")
    return {"subnets": list(subnets.get("subnets") or []),
            "addresses": _complete(src, "/api/addresses", "addresses"),
            "devices": _complete(src, "/api/devices", "devices")}


def dhcp_subnets(subnets: Iterable[dict]) -> list[tuple[ipaddress.IPv4Network, dict]]:
    """The IPv4 subnets a DHCP server hands out, most specific first."""
    out = []
    for s in subnets:
        try:
            net = ipaddress.ip_network(str(s.get("cidr")), strict=False)
        except ValueError:
            continue
        if net.version != 4 or int(s.get("confidence") or 0) < SUBNET_MIN_CONFIDENCE:
            continue
        if SUBNET_EVIDENCE not in (s.get("evidence") or []):
            continue
        out.append((net, s))
    return sorted(out, key=lambda ns: -ns[0].prefixlen)


def project(dims: dict, *, as_of: float, span: tuple[float, float], source: str,
            subjects: set[str], observed_listens: dict[str, set[str]], segments: bool = True):
    """Dimension tables -> a `ReferenceSnapshot` of `imported` facts.

    `subjects` are the store's own entity spellings (bare addresses): a fact about an address the
    capture never saw would join nothing, so it is not written. `observed_listens` is the
    capture's listen census per subject, unioned in before a role is matched.
    """
    from aximprint.catalog import match_role
    from aximprint.ingest.reference.base import ReferenceSnapshot

    lo, hi = span
    subnets = dhcp_subnets(dims.get("subnets") or [])
    facts: list[dict] = []
    uncarried: dict[str, int] = {}

    def fact(subject: str, predicate: str, obj: str, confidence: float) -> None:
        facts.append({"window_start": as_of, "subject": subject, "predicate": predicate,
                      "object": obj, "evidence_class": DIMENSIONS_EVIDENCE_CLASS,
                      "confidence": confidence, "source": source})

    stats = {"segment": 0, "listen": 0, "role": 0, "not_in_store": 0}
    seen = [float("inf"), float("-inf")]
    for a in dims.get("addresses") or []:
        ip = str(a.get("ip") or "")
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        for t in (_epoch(a.get("firstSeen")), _epoch(a.get("lastSeen"))):
            if t is not None:
                seen[0], seen[1] = min(seen[0], t), max(seen[1], t)
        if ip not in subjects:
            stats["not_in_store"] += 1
            continue
        if not addr.is_private:
            continue            # an internet peer's app census is not this twin's business
        serves, dials = set(), set()
        for app in a.get("apps") or []:
            side, ports = _ports(str(app.get("type") or ""))
            (serves if side == "server" else dials if side == "client" else set()).update(ports)
        for p in sorted(serves):
            fact(ip, "listens_on", p, 0.9)
            stats["listen"] += 1
        rule = match_role(sorted(serves | observed_listens.get(ip, set())), sorted(dials))
        if rule is not None and serves:
            fact(ip, "has_role", rule.role, rule.confidence)
            stats["role"] += 1
    # Segment membership for EVERY captured address inside a DHCP subnet, not only those the
    # address table lists: the subnet is the DHCP server's configuration, and a host missing from
    # the table would otherwise stay in its /24 beside the /20 that contains it.
    for ip in sorted(subjects) if segments else ():
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if addr.version != 4:
            continue
        for net, _s in subnets:
            if addr in net:
                fact(ip, "in_segment", str(net), 0.95)
                stats["segment"] += 1
                break
    uncarried["device"] = len(dims.get("devices") or [])
    uncarried["subnet:gateway"] = sum(1 for _n, s in subnets if s.get("gateway"))
    facts.sort(key=lambda r: (r["subject"], r["predicate"], r["object"]))
    snap = ReferenceSnapshot(kind="axquery-dimensions", schema="axquery/6.1",
                             evidence_class=DIMENSIONS_EVIDENCE_CLASS, as_of=as_of,
                             source=source, facts=tuple(facts), uncarried=uncarried)
    return snap, {**stats, "dhcp_subnets": [str(n) for n, _s in subnets],
                  "store_span": [lo, hi],
                  "table_span": [seen[0], seen[1]] if seen[0] <= seen[1] else None}


def save_raw(dims: dict, dest: Path) -> None:
    """The tables as read, beside the store: the provenance of every `imported` fact."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(dims, indent=1, sort_keys=True))
