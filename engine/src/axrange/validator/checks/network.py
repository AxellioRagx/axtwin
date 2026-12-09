"""NET-* checks — Pass 3, accumulate."""
from __future__ import annotations

import ipaddress
from collections import Counter
from typing import Optional

from axrange.validator._make import make_finding
from axrange.validator.checks import Check, ValidatorContext, node_kind
from axrange.validator.finding import Finding


def _parse_network(cidr: str) -> Optional[ipaddress._BaseNetwork]:
    try:
        return ipaddress.ip_network(cidr, strict=False)
    except (ValueError, TypeError):
        return None


def _parse_address(ip: str) -> Optional[ipaddress._BaseAddress]:
    try:
        return ipaddress.ip_address(ip)
    except (ValueError, TypeError):
        return None


def check_net_010(ctx: ValidatorContext) -> list[Finding]:
    """No two networks have overlapping CIDRs (excluding isolated: true)."""
    findings = []
    if ctx.ir.layers is None:
        return findings
    nets = []
    for net in ctx.ir.layers.infra.networks:
        if net.isolated:
            continue
        parsed = _parse_network(net.cidr or "")
        if parsed is None:
            continue  # NET-020 reports it
        nets.append((net.id, parsed))
    for i, (a_id, a) in enumerate(nets):
        for b_id, b in nets[i + 1 :]:
            if a.overlaps(b):
                findings.append(
                    make_finding(
                        "NET-010",
                        a=a_id,
                        b=b_id,
                        cidr_a=str(a),
                        cidr_b=str(b),
                    )
                )
    return findings


def check_net_020(ctx: ValidatorContext) -> list[Finding]:
    """Every network.cidr is a valid IPv4/IPv6 CIDR."""
    findings = []
    if ctx.ir.layers is None:
        return findings
    for i, net in enumerate(ctx.ir.layers.infra.networks):
        if net.cidr is None:
            findings.append(
                make_finding(
                    "NET-020",
                    net_id=net.id or f"<index {i}>",
                    cidr="<missing>",
                    location=f"layers.infra.networks[{i}]",
                )
            )
            continue
        if _parse_network(net.cidr) is None:
            findings.append(
                make_finding(
                    "NET-020",
                    net_id=net.id or f"<index {i}>",
                    cidr=net.cidr,
                    location=f"layers.infra.networks[{i}]",
                )
            )
    return findings


def check_net_030(ctx: ValidatorContext) -> list[Finding]:
    """Multi-homed node's nets[] entries reference distinct networks."""
    findings = []
    if ctx.ir.layers is None:
        return findings
    for i, node in enumerate(ctx.ir.layers.infra.nodes):
        if not node.nets:
            continue
        net_ids = [n.net for n in node.nets if n.net]
        seen: set[str] = set()
        for n_id in net_ids:
            if n_id in seen:
                findings.append(
                    make_finding(
                        "NET-030",
                        node_id=node.id or f"<index {i}>",
                        net_id=n_id,
                        location=f"layers.infra.nodes[{i}].nets",
                    )
                )
            seen.add(n_id)
    return findings


def check_net_040(ctx: ValidatorContext) -> list[Finding]:
    """Each nets[] entry's IP (if specified) is within the corresponding CIDR."""
    findings = []
    if ctx.ir.layers is None:
        return findings
    nets_by_id = {n.id: n for n in ctx.ir.layers.infra.networks if n.id}
    for i, node in enumerate(ctx.ir.layers.infra.nodes):
        if not node.nets:
            continue
        for j, entry in enumerate(node.nets):
            if entry.net is None or entry.ip is None:
                continue
            net = nets_by_id.get(entry.net)
            if net is None or net.cidr is None:
                continue
            net_obj = _parse_network(net.cidr)
            ip_obj = _parse_address(entry.ip)
            if net_obj is None or ip_obj is None:
                continue
            if ip_obj not in net_obj:
                findings.append(
                    make_finding(
                        "NET-040",
                        node_id=node.id or f"<index {i}>",
                        ip=entry.ip,
                        net_id=entry.net,
                        cidr=net.cidr,
                        location=f"layers.infra.nodes[{i}].nets[{j}]",
                    )
                )
    return findings


def check_net_050(ctx: ValidatorContext) -> list[Finding]:
    """No two networks share the same VLAN ID."""
    findings = []
    if ctx.ir.layers is None:
        return findings
    vlan_to_nets: dict[int, list[str]] = {}
    for net in ctx.ir.layers.infra.networks:
        if net.vlan is None or net.id is None:
            continue
        vlan_to_nets.setdefault(net.vlan, []).append(net.id)
    for vlan, ids in vlan_to_nets.items():
        if len(ids) > 1:
            # Emit a single finding per duplicate-vlan group (pairwise alt OK).
            findings.append(
                make_finding(
                    "NET-050",
                    a=ids[0],
                    b=", ".join(ids[1:]),
                    vlan=vlan,
                )
            )
    return findings


def check_net_060(ctx: ValidatorContext) -> list[Finding]:
    """Cross-scenario VLAN collision. Dormant in single-scenario mode."""
    return []


def check_net_070(ctx: ValidatorContext) -> list[Finding]:
    """Defense observes: a network the defense host can't see, and tap_from is not external-mirror."""
    findings = []
    if ctx.ir.overlays is None or ctx.ir.overlays.defense is None:
        return findings
    if ctx.ir.layers is None:
        return findings
    nodes_by_id = {n.id: n for n in ctx.ir.layers.infra.nodes if n.id}
    for i, d in enumerate(ctx.ir.overlays.defense):
        if not d.observes:
            continue
        if d.tap_from == "external-mirror":
            continue
        if d.host is None or d.host not in nodes_by_id:
            continue
        host = nodes_by_id[d.host]
        host_nets: set[str] = set()
        if host.net:
            host_nets.add(host.net)
        if host.nets:
            host_nets.update(n.net for n in host.nets if n.net)
        for j, o in enumerate(d.observes):
            if o.net is not None and o.net not in host_nets:
                findings.append(
                    make_finding(
                        "NET-070",
                        defense_id=d.id or f"<index {i}>",
                        host_id=d.host,
                        net_id=o.net,
                        location=f"overlays.defense[{i}].observes[{j}]",
                    )
                )
    return findings


def check_net_080(ctx: ValidatorContext) -> list[Finding]:
    """Router has at least one net[].

    Phase 2 (docs/SLICE_ROUTER.md): a router with 1 LAN net is a valid egress/NAT
    gateway (its WAN uplink is the adapter-injected other side); 2+ LAN nets make
    it an inter-segment router. So the floor is 1, not 2.
    """
    findings = []
    if ctx.ir.layers is None:
        return findings
    for i, node in enumerate(ctx.ir.layers.infra.nodes):
        kind = node_kind(node)
        if kind != "router":
            continue
        n = (1 if node.net else 0) + len(node.nets or [])
        if n < 1:
            findings.append(
                make_finding(
                    "NET-080",
                    node_id=node.id or f"<index {i}>",
                    n=n,
                    location=f"layers.infra.nodes[{i}]",
                )
            )
    return findings


def check_net_090(ctx: ValidatorContext) -> list[Finding]:
    """Switch has ≥ 1 net entry.

    The second half this rule carried until 2026-11-07 -- "no `nets[]` entry
    of a switch declares an IP" -- is RETIRED with the device tree
    (`docs/design/topology-layers.md` §2.2, Authority: user): a switch's
    ports are address-less, but a management SVI (the MS120's) or an L3
    switch's VRRP leg (the 9k pair's) legitimately carries one, and the
    twin-config expander already marks a switch's address-less legs L2. A
    compatible relaxation: no previously valid IR becomes invalid."""
    findings = []
    if ctx.ir.layers is None:
        return findings
    for i, node in enumerate(ctx.ir.layers.infra.nodes):
        kind = node_kind(node)
        if kind != "switch":
            continue
        # Switches: validate at least one net is declared.
        n = len(node.nets or [])
        if n == 0 and node.net is None:
            findings.append(
                make_finding(
                    "NET-090",
                    node_id=node.id or f"<index {i}>",
                    detail="switch has no nets attached",
                    location=f"layers.infra.nodes[{i}]",
                )
            )
    return findings


def check_net_100(ctx: ValidatorContext) -> list[Finding]:
    """Orphan network (no nodes attached)."""
    findings = []
    if ctx.ir.layers is None:
        return findings
    used_nets: set[str] = set()
    for node in ctx.ir.layers.infra.nodes:
        if node.net:
            used_nets.add(node.net)
        if node.nets:
            used_nets.update(n.net for n in node.nets if n.net)
    for i, net in enumerate(ctx.ir.layers.infra.networks):
        if net.id and net.id not in used_nets:
            findings.append(
                make_finding(
                    "NET-100",
                    net_id=net.id,
                    location=f"layers.infra.networks[{i}]",
                )
            )
    return findings


# check_net_110 "Tapped segment has at least one node attached" RETIRED
# 2026-07-28 (`docs/WORK_ORDER_tap_eligibility.md`, Authority: user) --
# `networks[].tap` no longer exists (NET-110 retired alongside it,
# catalog.py). See that file's comment for the full rationale.


def check_net_120(ctx: ValidatorContext) -> list[Finding]:
    """No device uses one port name on two links (both ends counted)."""
    findings: list[Finding] = []
    if ctx.ir.layers is None:
        return findings
    seen: dict[tuple[str, str], int] = {}
    for i, link in enumerate(ctx.ir.layers.infra.links):
        for end in (link.a, link.b):
            if end is None or not end.device or not end.port:
                continue
            key = (end.device, end.port)
            if key in seen:
                findings.append(make_finding(
                    "NET-120", device=end.device, port=end.port, first=seen[key], second=i,
                    location=f"layers.infra.links[{i}]",
                ))
            else:
                seen[key] = i
    return findings


def check_net_130(ctx: ValidatorContext) -> list[Finding]:
    """A link's two ends are different devices; an `isolated: true` network
    shares its CIDR with exactly one non-isolated network (its anchor) --
    the twin-config expander's rule, repeated on the IR (NET-010 states the
    overlap rule for the non-isolated set)."""
    findings: list[Finding] = []
    if ctx.ir.layers is None:
        return findings
    infra = ctx.ir.layers.infra
    for i, link in enumerate(infra.links):
        if link.a is not None and link.b is not None and link.a.device and link.a.device == link.b.device:
            findings.append(make_finding(
                "NET-130", detail=f"links[{i}]: both ends are device '{link.a.device}'",
                location=f"layers.infra.links[{i}]",
            ))
    plain = []
    for net in infra.networks:
        if net.isolated:
            continue
        parsed = _parse_network(net.cidr or "")
        if parsed is not None:
            plain.append((net.id, parsed))
    for i, net in enumerate(infra.networks):
        if not net.isolated:
            continue
        parsed = _parse_network(net.cidr or "")
        if parsed is None:
            continue  # NET-020
        anchors = [nid for nid, p in plain if p == parsed]
        if len(anchors) != 1:
            findings.append(make_finding(
                "NET-130",
                detail=(
                    f"network '{net.id}' is isolated with cidr {parsed}, which must equal "
                    f"exactly one non-isolated network's (found {len(anchors)}"
                    f"{': ' + ', '.join(str(a) for a in anchors) if anchors else ''})"
                ),
                location=f"layers.infra.networks[{i}]",
            ))
    return findings


def check_net_140(ctx: ValidatorContext) -> list[Finding]:
    """A `kind: switch` node that no `links[]` entry names is unwired: a
    parked device, or the pre-device-tree `nets:` spelling. A warning (the
    canvas blocks Apply and Save on a parked one). A switch with no `nets:`
    at all never reaches this pass: STR-070 halts on it."""
    findings: list[Finding] = []
    if ctx.ir.layers is None:
        return findings
    infra = ctx.ir.layers.infra
    linked = set()
    for link in infra.links:
        for end in (link.a, link.b):
            if end is not None and end.device:
                linked.add(end.device)
    for i, node in enumerate(infra.nodes):
        if node_kind(node) != "switch":
            continue
        if node.id not in linked:
            findings.append(make_finding(
                "NET-140", node_id=node.id or f"<index {i}>",
                location=f"layers.infra.nodes[{i}]",
            ))
    return findings


def check_net_150(ctx: ValidatorContext) -> list[Finding]:
    """A network's `vrrp:` group is well-formed (design D5, 2026-11-21): two
    or more members, each a router node with a leg on the network on a VyOS
    image (`configure-router` renders `high-availability vrrp` on VyOS only);
    the VIP a host address of the network, no node's leg address, and the
    network's gateway; the vrid 1..255; every priority names a member and is
    1..254."""
    findings: list[Finding] = []
    if ctx.ir.layers is None:
        return findings
    infra = ctx.ir.layers.infra
    nodes = {n.id: n for n in infra.nodes if n.id}

    def legs(node) -> list[tuple[str, Optional[str]]]:
        out = [(r.net, getattr(r, "ip", None)) for r in (node.nets or []) if getattr(r, "net", None)]
        if not out and node.net:
            out.append((node.net, None))
        return out

    for i, net in enumerate(infra.networks):
        v = getattr(net, "vrrp", None)
        if v is None:
            continue
        loc = f"layers.infra.networks[{i}].vrrp"
        problems: list[str] = []
        members = list(v.members or [])
        if len(members) < 2:
            problems.append(f"needs two or more members, has {len(members)}")
        if len(set(members)) != len(members):
            problems.append("names a member twice")
        for m in members:
            node = nodes.get(m)
            if node is None:
                problems.append(f"member '{m}' is not a node of the twin")
                continue
            if node_kind(node) != "router":
                problems.append(f"member '{m}' is a {node_kind(node)}, not a router")
                continue
            if net.id not in [nid for nid, _ in legs(node)]:
                problems.append(f"member '{m}' has no leg on it")
            if not (node.image or "").lower().startswith("vyos"):
                problems.append(f"member '{m}' runs '{node.image or '<no image>'}': VRRP is rendered on VyOS only")
        cidr = _parse_network(net.cidr) if net.cidr else None
        vip = _parse_address(v.vip) if v.vip else None
        if vip is None:
            problems.append(f"vip '{v.vip}' is not an IP address")
        elif cidr is not None and (vip not in cidr or vip in (cidr.network_address, cidr.broadcast_address)):
            problems.append(f"vip {vip} is not a host address of {net.cidr}")
        elif vip is not None:
            for n in infra.nodes:
                for nid, ip in legs(n):
                    if nid == net.id and ip and str(ip).split("/")[0] == str(vip):
                        problems.append(f"vip {vip} is also '{n.id}'s leg address")
            if net.gateway and str(net.gateway) != str(vip):
                problems.append(f"gateway {net.gateway} is not the vip {vip}")
        if v.vrid is None or not (1 <= int(v.vrid) <= 255):
            problems.append(f"vrid {v.vrid} is outside 1..255")
        for m, p in (v.priority or {}).items():
            if m not in members:
                problems.append(f"priority names '{m}', not a member")
            elif not (1 <= int(p) <= 254):
                problems.append(f"priority {p} of '{m}' is outside 1..254")
        for detail in problems:
            findings.append(make_finding("NET-150", detail=f"Network '{net.id}' vrrp: {detail}", location=loc))
    return findings


# Twin egress containment (docs/design/twin-egress-containment.md). A sink is
# a node whose role says it stands in for the external world; restated from
# `planner.uplink.is_sink_node`, not imported, because the validator does not
# import the planner.
def _is_sink_role(role: object) -> bool:
    r = str(role or "").strip().lower()
    return r in ("sink", "internet-sink") or r.startswith("internet-sink-")


def check_net_160(ctx: ValidatorContext) -> list[Finding]:
    """No network declares `egress: true` (R3): PVE SNATs such a segment out
    the host's own uplink, which is the corp LAN, so the twin reaches corp."""
    findings: list[Finding] = []
    if ctx.ir.layers is None:
        return findings
    for i, net in enumerate(ctx.ir.layers.infra.networks):
        if net.egress:
            findings.append(make_finding(
                "NET-160", net_id=net.id, location=f"layers.infra.networks[{i}].egress"))
    return findings


def check_net_170(ctx: ValidatorContext) -> list[Finding]:
    """A twin with routers has a sink (R1, D1): a router's uplink is the twin's
    sink segment, so routers in a sinkless twin have no way out. One error per
    router, so each names itself."""
    findings: list[Finding] = []
    if ctx.ir.layers is None:
        return findings
    nodes = ctx.ir.layers.infra.nodes
    if any(_is_sink_role(getattr(n, "role", None)) for n in nodes):
        return findings
    for i, node in enumerate(nodes):
        if node_kind(node) == "router":
            findings.append(make_finding(
                "NET-170", node_id=node.id, location=f"layers.infra.nodes[{i}]"))
    return findings


CHECKS: list[Check] = [
    check_net_010,
    check_net_020,
    check_net_030,
    check_net_040,
    check_net_050,
    check_net_060,
    check_net_070,
    check_net_080,
    check_net_090,
    check_net_100,
    check_net_120,
    check_net_130,
    check_net_140,
    check_net_150,
    check_net_160,
    check_net_170,
]
