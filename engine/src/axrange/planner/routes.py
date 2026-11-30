"""Static routes for a twin of several Debian routers (tiered routing).

A Debian `kind: router` gets forwarding plus a masquerade out its own WAN uplink and nothing
else (`adapter_proxmox/rest.py::ROUTER_NAT_SCRIPT`). That is a complete answer for ONE router,
which is connected to every segment it routes between. With several -- an edge router, a core,
distribution routers behind it -- an access router knows only its own legs, so a packet for a
segment two routers away leaves by its default route, the WAN, NATed and lost. Dynamic routing
(`routing:`, OSPF/BGP) exists only for VyOS, and a Debian twin should not need a routing
protocol to describe a static tree.

So the planner derives, per Debian router, one route per twin segment the router is NOT on:
`to` the segment's CIDR, `via` the address of the neighbour router -- on the segment the two
share -- that starts the shortest router path to it. The WAN default route stays as it is (each
router keeps its own uplink for apt egress); the masquerade only matches the WAN interface, so
routed twin traffic crosses every router with its real source address.

Deterministic: neighbours, segments and ties are all taken in sorted order, so the same IR
always yields byte-identical route lists (a plan id is a hash over op inputs).
"""
from __future__ import annotations

import ipaddress
from collections import deque
from typing import Any, Iterable


def _is_router(node: Any) -> bool:
    return node.kind is not None and str(node.kind).lower().split(".")[-1] == "router"


def _legs(node: Any) -> dict[str, str]:
    """`{net_id: ip}` for every leg that carries an address (the WAN uplink carries none)."""
    out: dict[str, str] = {}
    for ref in node.nets or []:
        if ref.net and ref.ip:
            out[ref.net] = str(ref.ip)
    return out


def derive_static_routes(nodes: Iterable[Any], networks: Iterable[Any]) -> dict[str, list[dict]]:
    """`{router_id: [{"to": cidr, "via": ip}, ...]}` for every Debian router of a multi-router
    twin; `{}` when there are fewer than two such routers (nothing to route between).

    A router that declares its own `static_routes:` or a `routing:` intent is left alone, and is
    not used as a transit hop either: its forwarding is not ours to assume.
    """
    cidr_of: dict[str, str] = {}
    for net in networks:
        if getattr(net, "id", None) and getattr(net, "cidr", None):
            try:
                cidr_of[net.id] = str(ipaddress.ip_network(str(net.cidr), strict=False))
            except ValueError:
                continue
    routers = {
        n.id: _legs(n) for n in nodes
        if n.id and _is_router(n) and n.routing is None and not n.static_routes
    }
    routers = {rid: legs for rid, legs in routers.items() if legs}
    if len(routers) < 2:
        return {}

    # Router adjacency: two routers sharing a segment, each with an address on it.
    neighbours: dict[str, list[tuple[str, str]]] = {rid: [] for rid in routers}
    ids = sorted(routers)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            for net in sorted(set(routers[a]) & set(routers[b])):
                neighbours[a].append((b, net))
                neighbours[b].append((a, net))
    for rid in neighbours:
        neighbours[rid].sort()

    attached: dict[str, list[str]] = {}
    for rid in ids:
        for net in routers[rid]:
            attached.setdefault(net, []).append(rid)

    out: dict[str, list[dict]] = {}
    for src in ids:
        # BFS over routers: distance and the first hop (neighbour router, shared segment).
        first: dict[str, tuple[str, str]] = {}
        dist = {src: 0}
        queue = deque([src])
        while queue:
            cur = queue.popleft()
            for nxt, net in neighbours[cur]:
                if nxt in dist:
                    continue
                dist[nxt] = dist[cur] + 1
                first[nxt] = (nxt, net) if cur == src else first[cur]
                queue.append(nxt)
        routes = []
        for net_id in sorted(attached):
            if net_id in routers[src] or net_id not in cidr_of:
                continue
            reachable = sorted((dist[r], r) for r in attached[net_id] if r in dist)
            if not reachable:
                continue
            hop, shared = first[reachable[0][1]]
            routes.append({"to": cidr_of[net_id], "via": routers[hop][shared]})
        if routes:
            out[src] = sorted(routes, key=lambda r: ipaddress.ip_network(r["to"]))
    return out
