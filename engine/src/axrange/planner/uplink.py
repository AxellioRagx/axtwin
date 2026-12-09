"""The twin's way out, and the engine's way in (twin-egress-containment D1 + D6).

D1, the sink uplink. A router no longer gets a leg on the host's corp bridge.
The twin's "internet" is its own sink segment: the segment a sink node sits on
(`role: sink`, `internet-sink`, `internet-sink-<n>`), where the sink answers
for every external address. So:

  * an EDGE router (one with a leg on a sink segment) default-routes to the
    sink's address on that segment, and originates that default into its IGP
    when it runs one (`fabric_render._render_default_origination`);
  * a Debian router behind it takes its default via the neighbour that starts
    its shortest path to the sink segment (`routes.derive_static_routes`
    already computes that path);
  * a twin with routers and no sink still plans: its routers get no default
    route at all (contained, and NET-170 warns that nothing leaves it).

D6, the management leg. VyOS has no guest agent, so the engine configures it
over SSH, which used to ride the corp uplink. Each VyOS router's eth0 now sits
on one per-twin, host-only vnet (`naming.mgmt_vnet_id_for_plan`): PVE's SDN
dnsmasq gives it an address, the node holds the gateway address and is the
only other member, the router refuses the DHCP default route, and the
orchestrator reaches it by SSH through the node. The host table lets DHCP in
from it and nothing else new (`containment.MGMT_IFACE_GLOBS`).

Its subnet comes from 100.64.0.0/10 (RFC 6598 shared space, which no twin
segment of the catalog uses), one /24 picked by the plan id, stepped past any
twin segment it would overlap; the adapter refuses one the node already holds.
"""
from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Iterable
from typing import Any

#: Node roles that stand in for the external world. `sink` is the egress
#: block's own vocabulary (`planner.egress.SINK_ROLE`); the cast generators
#: name sharded sinks `internet-sink` / `internet-sink-<n>`.
_SINK_ROLES = ("sink", "internet-sink")

_MGMT_POOL = ipaddress.ip_network("100.64.0.0/10")
_MGMT_SLOTS = 2 ** (24 - _MGMT_POOL.prefixlen)  # /24s in the pool


def is_sink_node(node: Any) -> bool:
    role = str(getattr(node, "role", None) or "").strip().lower()
    return role in _SINK_ROLES or role.startswith("internet-sink-")


def _legs(node: Any) -> list[tuple[str, str | None]]:
    if getattr(node, "nets", None):
        return [(str(n.net), (str(n.ip) if n.ip else None)) for n in node.nets if n.net]
    if getattr(node, "net", None):
        return [(str(node.net), (str(node.ip) if getattr(node, "ip", None) else None))]
    return []


def sink_addresses(nodes: Iterable[Any]) -> dict[str, str]:
    """`{segment: sink ip}`: for each segment a sink node has an addressed leg
    on, the address of the first such sink by node id (deterministic)."""
    out: dict[str, str] = {}
    for node in sorted((n for n in nodes if is_sink_node(n)), key=lambda n: str(n.id or "")):
        for net_id, ip in _legs(node):
            if ip and net_id not in out:
                out[net_id] = ip
    return out


def default_route_vias(
    routers: Iterable[Any],
    sinks: dict[str, str],
    derived_routes: dict[str, list[dict]],
    cidr_of: dict[str, str],
) -> dict[str, str]:
    """`{router_id: next hop for 0.0.0.0/0}`.

    An edge router: the sink on its sink segment (the lowest segment id, when
    it has legs on several). Any other router: the next hop of its derived
    route to a sink segment, when it has one. A router that authored its own
    default keeps it (no entry here)."""
    out: dict[str, str] = {}
    sink_cidrs: dict[str, str] = {}
    for seg in sinks:
        try:  # normalized the way `routes.derive_static_routes` writes `to`
            sink_cidrs[str(ipaddress.ip_network(cidr_of[seg], strict=False))] = seg
        except (KeyError, ValueError):
            continue
    for r in routers:
        rid = str(r.id or "")
        if not rid:
            continue
        if any(str(sr.to).strip() in ("0.0.0.0/0", "default") for sr in (r.static_routes or [])):
            continue
        on_sink = sorted(net for net, _ip in _legs(r) if net in sinks)
        if on_sink:
            out[rid] = sinks[on_sink[0]]
            continue
        for route in derived_routes.get(rid, []):
            if route.get("to") in sink_cidrs:
                out[rid] = str(route["via"])
                break
    return out


def mgmt_subnet(plan_id: str, segment_cidrs: Iterable[str]) -> dict[str, Any]:
    """The plan's management /24: `{cidr, gateway, dhcp: {start, end}}`."""
    taken = []
    for c in segment_cidrs:
        try:
            taken.append(ipaddress.ip_network(str(c), strict=False))
        except ValueError:
            continue
    first = int(hashlib.sha256(f"{plan_id}|mgmt-subnet".encode()).hexdigest(), 16) % _MGMT_SLOTS
    for step in range(_MGMT_SLOTS):
        slot = (first + step) % _MGMT_SLOTS
        net = ipaddress.ip_network((int(_MGMT_POOL.network_address) + slot * 256, 24))
        if not any(net.overlaps(t) for t in taken):
            base = int(net.network_address)
            return {
                "cidr": str(net),
                "gateway": str(ipaddress.ip_address(base + 1)),
                "dhcp": {
                    "start": str(ipaddress.ip_address(base + 10)),
                    "end": str(ipaddress.ip_address(base + 250)),
                },
            }
    raise ValueError("no free /24 for the management network in 100.64.0.0/10")


# ---- D5: the CALDERA C2 leg ----------------------------------------------------------

#: The C2 box's host number on the sink segment when it is free (the doc's
#: `O2_CALDERA_C2_URL=http://10.250.0.5:8888` example); stepped past any taken one.
C2_HOST_OFFSET = 5
#: The box's agent filter (o2/caldera-c2/c2-filter.py), not Caldera's own 8888,
#: which also serves the UI and admin API and answers only the lab proxy.
C2_PORT = 8889


def c2_leg(nodes: Iterable[Any], cidr_of: dict[str, str]) -> dict[str, Any] | None:
    """Where the dedicated CALDERA box joins this twin (twin-egress-containment
    D5): on the sink segment of the first sink by node id, the twin's own
    "internet", which every router already defaults toward and which is tapped
    like any segment. `{net_id, c2_ip, prefix, gateway}`; `gateway` is the
    lowest-id router's address there (the box's replies go back through it),
    "" when no router faces the segment (the hosts are on-link). None when the
    twin has no sink, or the sink's segment has no CIDR or no free address."""
    nodes = list(nodes)
    seg = None
    for node in sorted((n for n in nodes if is_sink_node(n)), key=lambda n: str(n.id)):
        for net_id, ip in _legs(node):
            if ip and net_id in cidr_of:
                seg = net_id
                break
        if seg:
            break
    if seg is None:
        return None
    try:
        net = ipaddress.ip_network(cidr_of[seg], strict=False)
    except ValueError:
        return None
    taken: set[str] = set()
    gateway = ""
    for node in sorted(nodes, key=lambda n: str(n.id)):
        for net_id, ip in _legs(node):
            if net_id == seg and ip:
                taken.add(ip.split("/")[0])
                if not gateway and _is_router_node(node):
                    gateway = ip.split("/")[0]
    hosts = int(net.num_addresses) - 2
    for off in range(C2_HOST_OFFSET, hosts + 1):
        cand = str(ipaddress.ip_address(int(net.network_address) + off))
        if cand not in taken:
            return {"net_id": seg, "c2_ip": cand, "prefix": net.prefixlen, "gateway": gateway}
    return None


def _is_router_node(node: Any) -> bool:
    kind = getattr(node, "kind", None)
    return kind is not None and str(kind).lower().split(".")[-1] == "router"
