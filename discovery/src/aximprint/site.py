"""The SITE SKELETON: a network's declared structure, read before its flows (2026-11-29).

**Dimensions first.** A sensor's dimension tables (axquery's `/api/subnets/discover`,
`/api/devices`) say how the network is BUILT: which subnets a DHCP server hands out, with which
gateway on which VLAN, and which devices route between them. A window of flows can only infer
that -- segments from the /24 an address falls in, routers from TTL arithmetic -- and every step
downstream (windowing, locality, route evidence, the router tree, the tap plan) keys on segment
boundaries. So the skeleton is read FIRST, windowing assigns hosts to its subnets (falling back to
the /24 only outside them), and the flows then fill in what the skeleton cannot know: who was
active, how often, what they said to whom, and the routing the devices table does not describe.

Only HIGH-CONFIDENCE structure enters the skeleton:

  * a subnet the server attributes to DHCP ground truth (the hosts' own configuration) at
    confidence >= `SUBNET_MIN_CONFIDENCE` -- a density grouping is a clustering guess, left out;
  * a router whose kind comes from LLDP or a gateway role, merged across device rows by CHASSIS
    (one appliance reports as several devices: its LLDP chassis, its gateway identity), with legs
    taken from (a) its interface addresses, (b) the gateways of its subnets, and (c) an `is`
    address on an interface MAC that fronts at most `OWN_MAC_MAX_ADDRESSES` addresses -- an
    interface that "is" twenty hosts is a routed trunk whose copies carry the router's MAC, not
    twenty router legs (the merged-copy artifact `synth/routers.py` documents).

Pure: no I/O, no ingest or windowing import, so every layer may use it. Evidence class of
everything here is `imported` -- the sensor's conclusions, never this run's observation.
"""
from __future__ import annotations

import ipaddress
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from typing import Iterable, Optional

#: See the module docstring.
SUBNET_MIN_CONFIDENCE = 90
SUBNET_EVIDENCE = "dhcp-ground-truth"
OWN_MAC_MAX_ADDRESSES = 2
ROUTER_KIND_EVIDENCE = ("lldp:router", "role:gateway")


@dataclass(frozen=True)
class Subnet:
    cidr: str
    gateway: str = ""
    vlan: Optional[int] = None
    label: str = ""
    confidence: int = 0
    evidence: tuple = ()


@dataclass(frozen=True)
class Router:
    """One routing appliance. `legs` are its own addresses on the site's networks; `wan` the
    public ones (its internet side). `macs` are its interface MACs, the chassis identity."""
    id: str
    legs: tuple = ()
    wan: tuple = ()
    macs: tuple = ()
    evidence: tuple = ()
    #: For a NESTED router (one inside a declared subnet): the routed subnets behind it.
    behind: tuple = ()


@dataclass
class Site:
    subnets: list = field(default_factory=list)
    routers: list = field(default_factory=list)
    source: str = ""
    #: What was read and left out, with the reason -- disclosed, never silent.
    declined: dict = field(default_factory=dict)
    #: address -> segment, overriding the longest-prefix match: a nested router's own address
    #: stays on the subnet it is a member of, not on the routed subnet carved out behind it.
    pins: dict = field(default_factory=dict)
    #: interface MAC -> its one address: a NAT box (fronts only itself, traffic arrives hops deep).
    nat: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._nets = sorted(((ipaddress.ip_network(s.cidr), s) for s in self.subnets),
                            key=lambda ns: -ns[0].prefixlen)

    # -- lookups used while windowing -----------------------------------------------------

    def subnet_of(self, addr: str) -> Optional[Subnet]:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return None
        for net, s in self._nets:
            if ip.version == net.version and ip in net:
                return s
        return None

    def segmenter(self, fallback):
        """`addr -> segment cidr`: the declared subnet containing it, else `fallback(addr)`.
        The subnet's network and broadcast addresses name no host, as on a /24."""
        def segment(addr: str) -> Optional[str]:
            if addr in self.pins:
                return self.pins[addr]
            s = self.subnet_of(addr)
            if s is None:
                return fallback(addr)
            net = ipaddress.ip_network(s.cidr)
            ip = ipaddress.ip_address(addr)
            if net.version == 4 and net.prefixlen < 31 and ip in (net.network_address,
                                                                  net.broadcast_address):
                return None
            return s.cidr
        return segment

    def declared_local(self, addr: str) -> bool:
        return self.subnet_of(addr) is not None

    # -- persistence -----------------------------------------------------------------------

    def rows(self) -> list[dict]:
        """`(kind, subject, attr, value)` rows -- the store's `site_facts` and the IR's `ir_site`."""
        out = []
        for s in self.subnets:
            out.append({"kind": "subnet", "subject": s.cidr, "attr": "declared", "value": "1"})
            if s.gateway:
                out.append({"kind": "subnet", "subject": s.cidr, "attr": "gateway",
                            "value": s.gateway})
            if s.vlan is not None:
                out.append({"kind": "subnet", "subject": s.cidr, "attr": "vlan",
                            "value": str(s.vlan)})
            if s.label:
                out.append({"kind": "subnet", "subject": s.cidr, "attr": "label",
                            "value": s.label})
        for r in self.routers:
            for leg in r.legs:
                out.append({"kind": "router", "subject": r.id, "attr": "leg", "value": leg})
            for w in r.wan:
                out.append({"kind": "router", "subject": r.id, "attr": "wan", "value": w})
            for m in r.macs:
                out.append({"kind": "router", "subject": r.id, "attr": "mac", "value": m})
            for b in r.behind:
                out.append({"kind": "router", "subject": r.id, "attr": "behind", "value": b})
        for ip, cidr in self.pins.items():
            out.append({"kind": "address", "subject": ip, "attr": "segment", "value": cidr})
        for mac, ip in self.nat.items():
            out.append({"kind": "nat", "subject": mac, "attr": "address", "value": ip})
        return sorted(out, key=lambda r: (r["kind"], r["subject"], r["attr"], r["value"]))

    @classmethod
    def from_rows(cls, rows: Iterable[dict], source: str = "") -> "Site":
        subs: dict = defaultdict(dict)
        rts: dict = defaultdict(lambda: defaultdict(list))
        pins, nat = {}, {}
        for r in rows:
            if r["kind"] == "subnet":
                subs[r["subject"]][r["attr"]] = r["value"]
            elif r["kind"] == "router":
                rts[r["subject"]][r["attr"]].append(r["value"])
            elif r["kind"] == "address" and r["attr"] == "segment":
                pins[r["subject"]] = r["value"]
            elif r["kind"] == "nat":
                nat[r["subject"]] = r["value"]
        subnets = [Subnet(cidr=c, gateway=a.get("gateway", ""),
                          vlan=int(a["vlan"]) if a.get("vlan") else None,
                          label=a.get("label", ""))
                   for c, a in sorted(subs.items())]
        routers = [Router(id=i, legs=tuple(sorted(a.get("leg", []))),
                          wan=tuple(sorted(a.get("wan", []))),
                          macs=tuple(sorted(a.get("mac", []))),
                          behind=tuple(sorted(a.get("behind", []))))
                   for i, a in sorted(rts.items())]
        return cls(subnets=subnets, routers=routers, source=source, pins=pins, nat=nat)

    def to_json(self) -> str:
        return json.dumps({"source": self.source, "declined": self.declined,
                           "subnets": [asdict(s) for s in self.subnets],
                           "routers": [asdict(r) for r in self.routers],
                           "pins": self.pins, "nat": self.nat}, indent=1)


# -- built from axquery's dimension tables ------------------------------------------------------

def _chassis(mac: str) -> str:
    """An appliance's interfaces share all but the last octet of their MACs (08:f1:b3:88:42:3a..
    :3e on corp-apcn-reader's site router); `00:00:...` is no identity at all."""
    m = (mac or "").lower()
    if not m or m.startswith("00:00:00:00:00"):
        return ""
    return m.rsplit(":", 1)[0]


def _ip(value) -> Optional[ipaddress._BaseAddress]:
    try:
        ip = ipaddress.ip_address(str(value))
    except ValueError:
        return None
    return None if ip.is_unspecified else ip


def site_from_axquery(dims: dict, source: str = "") -> Site:
    """`aximprint.ingest.axquery.dimensions.read_dimensions` output -> a `Site`."""
    declined: Counter = Counter()
    subnets = []
    for s in dims.get("subnets") or []:
        try:
            net = ipaddress.ip_network(str(s.get("cidr")), strict=False)
        except ValueError:
            declined["subnet:unparseable"] += 1
            continue
        if net.version != 4:
            declined["subnet:ipv6"] += 1
            continue
        if (int(s.get("confidence") or 0) < SUBNET_MIN_CONFIDENCE
                or SUBNET_EVIDENCE not in (s.get("evidence") or [])):
            declined["subnet:not-dhcp-ground-truth"] += 1
            continue
        gw = str(s.get("gateway") or "")
        subnets.append(Subnet(cidr=str(net), gateway=gw if _ip(gw) and _ip(gw) in net else "",
                              vlan=s.get("vlanId"), label=str(s.get("label") or ""),
                              confidence=int(s.get("confidence") or 0),
                              evidence=tuple(s.get("evidence") or ())))
    gateways = {s.gateway for s in subnets if s.gateway}

    # Routers, grouped by chassis. A device row with no MAC at all joins the chassis whose
    # interface addresses it shares (the gateway identity carries IPs, the LLDP row carries MACs).
    groups: dict[str, dict] = {}
    by_ip: dict[str, str] = {}

    def group(key: str) -> dict:
        return groups.setdefault(key, {"legs": set(), "wan": set(), "macs": set(),
                                       "evidence": set()})

    candidates = []
    for d in dims.get("devices") or []:
        kind = (d.get("kind") or {})
        roles = [r if isinstance(r, str) else (r or {}).get("name") for r in d.get("roles") or []]
        ev = set(kind.get("evidence") or [])
        if not (kind.get("name") == "Router" and (ev & set(ROUTER_KIND_EVIDENCE)
                                                   or "gateway" in roles)):
            if kind.get("name") in ("Router", "Firewall"):
                declined["device:router-without-lldp-or-gateway-evidence"] += 1
            continue
        candidates.append(d)
    for d in candidates:
        macs = {_chassis(i.get("mac") or "") for i in d.get("interfaces") or []}
        macs |= {_chassis(a.get("onInterface") or "") for a in d.get("addresses") or []}
        macs.discard("")
        ips = {str(_ip(i.get("ip"))) for i in d.get("interfaces") or [] if _ip(i.get("ip"))}
        if macs:
            key = sorted(macs)[0]
        else:
            key = next((by_ip[i] for i in sorted(ips) if i in by_ip), "")
            if not key and ips:
                key = f"ip:{sorted(ips)[0]}"
        if not key:
            declined["device:router-without-identity"] += 1
            continue
        g = group(key)
        g["macs"] |= {m for i in d.get("interfaces") or [] for m in [(i.get("mac") or "").lower()]
                      if _chassis(m)}
        g["evidence"] |= set((d.get("kind") or {}).get("evidence") or [])
        # (a) interface addresses, (b) declared gateways among its addresses
        own_is = [a for a in d.get("addresses") or [] if a.get("relation") == "is"]
        per_if = Counter(a.get("onInterface") for a in own_is if _ip(a.get("ip"))
                         and _ip(a.get("ip")).version == 4)
        for ip in ips:
            g["legs"].add(ip)
        for a in own_is:
            ip = _ip(a.get("ip"))
            if ip is None or ip.version != 4:
                continue
            s = str(ip)
            if s in gateways:
                g["legs"].add(s)
            elif per_if[a.get("onInterface")] <= OWN_MAC_MAX_ADDRESSES and a.get("hops") == 0:
                g["legs"].add(s)          # (c) an interface that is only itself
        for ip in list(g["legs"]):
            by_ip[ip] = key
    routers = []
    for key, g in sorted(groups.items()):
        legs = sorted(i for i in g["legs"] if ipaddress.ip_address(i).is_private)
        wan = sorted(i for i in g["legs"] if not ipaddress.ip_address(i).is_private)
        if not legs:
            declined["router:no-private-leg"] += 1
            continue
        routers.append(Router(id=f"router-{key.replace(':', '')}", legs=tuple(legs),
                              wan=tuple(wan), macs=tuple(sorted(g["macs"])),
                              evidence=tuple(sorted(g["evidence"]))))
    # NESTED ROUTERS and NAT BOXES, from the address/hops profile of ONE interface MAC (any
    # device kind -- a VM router reports as `Unknown`/`Virtual`). Measured on corp-apcn-reader
    # 2026-11-29: `bc:24:11:d2:59:ec` IS 10.20.198.1 at 0 hops, .2 at 1, .5 at 2 -- a router
    # inside the DHCP /20 fronting a routed 10.20.198.x network; `52:54:00:c6:19:01` is only
    # 10.20.195.83 yet its traffic arrives 2 hops deep -- a NAT box hiding what is behind it.
    # Folded into the /20, the first erased the stub routers the TTLs need and the second
    # invented routers behind a host.
    top_macs = {m for r in routers for m in r.macs}
    pins: dict = {}
    nat: dict = {}
    base = Site(subnets=subnets)
    nested: list = []
    for d in dims.get("devices") or []:
        per_if: dict = defaultdict(list)
        for a in d.get("addresses") or []:
            ip = _ip(a.get("ip"))
            if a.get("relation") == "is" and ip is not None and ip.version == 4 and ip.is_private:
                per_if[(a.get("onInterface") or "").lower()].append((str(ip), a.get("hops")))
        info = {(i.get("mac") or "").lower(): (i.get("interface") or {})
                for i in d.get("interfaces") or []}
        for mac, addrs in per_if.items():
            if not _chassis(mac) or mac in top_macs:
                continue
            own = [ip for ip, h in addrs if h == 0]
            deep = sorted(ip for ip, h in addrs if isinstance(h, int) and h >= 1)
            if len(own) == 1 and deep:
                nets24 = {str(ipaddress.ip_network(f"{ip}/24", strict=False)) for ip in deep}
                if len(nets24) != 1:
                    declined["nested-router:behind-spans-several-24s"] += 1
                    continue
                behind = nets24.pop()
                encl = base.subnet_of(own[0])
                if encl is not None and ipaddress.ip_address(own[0]) in ipaddress.ip_network(behind):
                    pins[own[0]] = encl.cidr
                nested.append(Router(id=f"router-{mac.replace(':', '')}", legs=(own[0],),
                                     macs=(mac,), evidence=("devices:hops-profile",),
                                     behind=(behind,)))
                if behind not in {x.cidr for x in subnets}:
                    subnets.append(Subnet(cidr=behind, label="routed-behind",
                                          evidence=("devices:hops-profile", mac)))
            elif len(addrs) == 1 and len(own) == 1 and int(info.get(mac, {}).get("maxHops") or 0) >= 1 \
                    and int(info.get(mac, {}).get("internalDistinct") or 0) <= 1:
                nat[mac] = own[0]
    return Site(subnets=subnets, routers=routers + nested, source=source,
                declined=dict(declined), pins=pins, nat=nat)
