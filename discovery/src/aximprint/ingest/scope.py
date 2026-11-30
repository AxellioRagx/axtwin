"""Operator-declared address scope for an ingest run (`aximprint ingest --scope CIDR`, 2026-11-25).

**Why.** A sensor is often shared: two twins tapped to one packet sink, or a sink that also carries
someone else's test traffic. Nothing in the traffic says which flows belong to the network being
discovered -- the same reason `--network` is operator-declared -- so the operator names the address
space instead, and everything outside it is dropped BEFORE windowing. A flow is kept when EITHER
endpoint is in scope (the network's own hosts and whoever they talk to, the internet included);
an identity or service fact is kept when its address is. Events that name no address (sensor
health, capture profile) always pass.

The drop is counted and reported, never silent: `ScopeFilter.dropped` per event class, printed by
the CLI and recorded in the run's provenance (`run_meta["scope"]`).
"""
from __future__ import annotations

import ipaddress
from collections import Counter
from typing import Iterable, Iterator

from aximprint.events import AlertEvent, Event, FlowEvent, IdentityEvent, ServiceEvent


def parse_scope(cidrs: Iterable[str]) -> tuple:
    """CIDR strings -> networks; a malformed one raises `ValueError` naming it."""
    out = []
    for c in cidrs:
        try:
            out.append(ipaddress.ip_network(str(c).strip(), strict=False))
        except ValueError as exc:
            raise ValueError(f"--scope {c!r} is not a CIDR: {exc}") from None
    return tuple(out)


class ScopeFilter:
    def __init__(self, networks: tuple):
        self.networks = networks
        self.dropped: Counter = Counter()
        self.kept: Counter = Counter()
        self._memo: dict[str, bool] = {}

    def inside(self, addr: str) -> bool:
        hit = self._memo.get(addr)
        if hit is None:
            try:
                ip = ipaddress.ip_address(addr)
                hit = any(ip.version == n.version and ip in n for n in self.networks)
            except ValueError:
                hit = False
            self._memo[addr] = hit
        return hit

    def keep(self, ev: Event) -> bool:
        if isinstance(ev, FlowEvent):
            return self.inside(ev.src_ip) or self.inside(ev.dst_ip)
        if isinstance(ev, (IdentityEvent, ServiceEvent)):
            return not ev.ip or self.inside(ev.ip)
        if isinstance(ev, AlertEvent):
            return self.inside(ev.ip) or self.inside(ev.peer_ip)
        return True

    def __call__(self, events: Iterable[Event]) -> Iterator[Event]:
        for ev in events:
            name = type(ev).__name__
            if self.keep(ev):
                self.kept[name] += 1
                yield ev
            else:
                self.dropped[name] += 1
