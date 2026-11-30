"""Dimensions first: the site skeleton (`aximprint/site.py`, 2026-11-29).

Shapes are corp-apcn-reader 6.1.1's: one router appliance reported as two device rows (its LLDP
chassis with MACs, its gateway identity with interface IPs), a trunk interface whose `is` list is
polluted with routed hosts, DHCP-declared /20s, and density guesses that must stay out.
"""
from aximprint.events import FlowEvent
from aximprint.site import Site, site_from_axquery
from aximprint.windowing import WindowManager
from aximprint.windowing.segments import segment_of

DIMS = {
    "subnets": [
        {"cidr": "10.80.64.0/20", "confidence": 95, "label": "dhcp-managed", "vlanId": 64,
         "gateway": "10.80.64.1", "evidence": ["dhcp-ground-truth", "vlan:64"]},
        {"cidr": "10.20.192.0/20", "confidence": 95, "vlanId": 192, "gateway": "10.20.196.1",
         "evidence": ["dhcp-ground-truth"]},
        {"cidr": "10.1.10.0/24", "confidence": 40, "evidence": ["density-grouping"]},
        {"cidr": "2600:1404::/64", "confidence": 100, "evidence": ["v6-entity-map"]},
    ],
    "devices": [
        # the LLDP chassis: MACs, a WAN address, a LAN address on an interface that is only itself
        {"kind": {"name": "Router", "evidence": ["role:router", "lldp:router"]}, "roles": ["router"],
         "interfaces": [{"ip": "0.0.0.0", "mac": "08:f1:b3:88:42:3b"},
                        {"ip": "0.0.0.0", "mac": "08:f1:b3:88:42:3c"}],
         "addresses": [
             {"ip": "50.209.234.65", "relation": "is", "hops": 0, "onInterface": "08:f1:b3:88:42:3b"},
             {"ip": "10.1.10.222", "relation": "is", "hops": 0, "onInterface": "08:f1:b3:88:42:3c"}]},
        # the gateway identity: interface IPs, and a trunk whose `is` list carries routed hosts
        {"kind": {"name": "Router", "evidence": ["role:router", "role:gateway"]},
         "roles": ["router", "gateway"],
         "interfaces": [{"ip": "10.80.64.1", "mac": "00:00:00:00:00:00"},
                        {"ip": "0.0.0.0", "mac": "08:f1:b3:88:42:3a"}],
         "addresses": [{"ip": ip, "relation": "is", "hops": 0, "onInterface": "08:f1:b3:88:42:3a"}
                       for ip in ("10.20.196.1", "10.80.20.4", "10.80.72.30", "10.80.78.114")]},
        # a "router" by role inference alone, and a "firewall" that is the sensor itself
        {"kind": {"name": "Router", "evidence": ["role:router"]}, "roles": ["router"],
         "interfaces": [{"ip": "10.60.143.147"}], "addresses": []},
        {"kind": {"name": "Firewall", "evidence": ["role:firewall"]}, "roles": ["firewall"],
         "interfaces": [{"ip": "10.80.65.8"}], "addresses": []},
    ],
}


def test_the_skeleton_keeps_dhcp_subnets_and_merges_one_appliance_by_chassis():
    site = site_from_axquery(DIMS, "test")
    assert [(s.cidr, s.gateway, s.vlan) for s in site.subnets] == [
        ("10.80.64.0/20", "10.80.64.1", 64), ("10.20.192.0/20", "10.20.196.1", 192)]
    assert len(site.routers) == 1
    r = site.routers[0]
    # interface IP + the declared gateway + the self-only interface; NOT the trunk's routed hosts
    assert r.legs == ("10.1.10.222", "10.20.196.1", "10.80.64.1")
    assert r.wan == ("50.209.234.65",)
    assert site.declined["device:router-without-lldp-or-gateway-evidence"] == 2
    assert site.declined["subnet:not-dhcp-ground-truth"] == 1


def test_the_skeleton_round_trips_through_its_rows():
    site = site_from_axquery(DIMS, "test")
    back = Site.from_rows(site.rows())
    assert [(s.cidr, s.gateway, s.vlan) for s in back.subnets] == \
        [(s.cidr, s.gateway, s.vlan) for s in sorted(site.subnets, key=lambda s: s.cidr)]
    assert [(r.legs, r.wan) for r in back.routers] == [(r.legs, r.wan) for r in site.routers]


def test_windowing_puts_hosts_in_their_declared_subnet_and_inside_it():
    site = site_from_axquery(DIMS, "test")
    seg = site.segmenter(segment_of)
    assert seg("10.80.72.5") == "10.80.64.0/20"
    assert seg("10.80.64.0") is None and seg("10.80.79.255") is None      # network, broadcast
    assert seg("10.1.10.5") == "10.1.10.0/24"                               # outside: the /24
    wm = WindowManager(window_seconds=3600, segmenter=seg, declared_local=site.declared_local)
    ev = FlowEvent(ts=10.0, src_ip="10.80.72.5", dst_ip="10.80.65.9", proto="tcp", dst_port=443,
                   state_class="established")
    win = (list(wm.process(iter([ev]))) + list(wm.finalize()))[0]
    assert win.nodes["10.80.72.5"]["segments"] == ["10.80.64.0/20"]
    # 10.80.65.9 is inside the declared /20 too; without a skeleton it would be its own /24
    assert win.nodes["10.80.65.9"]["segments"] == ["10.80.64.0/20"]
    plain = WindowManager(window_seconds=3600)
    win0 = (list(plain.process(iter([ev]))) + list(plain.finalize()))[0]
    assert win0.nodes["10.80.72.5"]["segments"] == ["10.80.72.0/24"]

def test_the_cast_takes_the_declared_gateway_at_its_offset_through_relocation():
    from aximprint.synth.compiler import _declared_gateways

    site = site_from_axquery(DIMS, "test")
    segments = [{"name": "seg-10-20-192-0-20", "cidr": "10.78.16.0/20"},
                {"name": "seg-10-80-64-0-20", "cidr": "10.78.32.0/20"}]
    seg_name_of = {"10.20.192.0/20": "seg-10-20-192-0-20", "10.80.64.0/20": "seg-10-80-64-0-20"}
    reloc = {"10.20.192.0/20": "10.78.16.0/20", "10.80.64.0/20": "10.78.32.0/20"}
    caveats = []
    _declared_gateways(site, segments, seg_name_of, cidr_of=reloc.get,
                       prov=lambda *a, **k: None, caveats=caveats)
    # 10.20.196.1 is offset 1025 in 10.20.192.0/20 -> 10.78.20.1, not network+1
    assert [s["gateway"] for s in segments] == ["10.78.20.1", "10.78.32.1"]
    assert caveats and "site skeleton" in caveats[0]


def test_a_vm_router_inside_a_dhcp_subnet_is_nested_and_a_nat_box_is_an_endpoint():
    """Corp, 2026-11-29: `bc:24:11:d2:59:ec` IS 10.20.198.1 at 0 hops and .2/.5 at 1/2 hops --
    a router inside 10.20.192.0/20 fronting a routed 10.20.198.x; `52:54:00:c6:19:01` is only
    10.20.195.83 yet its traffic arrives 2 hops deep -- a NAT box."""
    dims = {**DIMS, "devices": DIMS["devices"] + [
        {"kind": {"name": "Unknown", "evidence": []}, "roles": [],
         "interfaces": [{"ip": "0.0.0.0", "mac": "bc:24:11:d2:59:ec",
                         "interface": {"maxHops": 4, "internalDistinct": 3}}],
         "addresses": [{"ip": "10.20.198.1", "relation": "is", "hops": 0, "onInterface": "bc:24:11:d2:59:ec"},
                       {"ip": "10.20.198.2", "relation": "is", "hops": 1, "onInterface": "bc:24:11:d2:59:ec"},
                       {"ip": "10.20.198.5", "relation": "is", "hops": 2, "onInterface": "bc:24:11:d2:59:ec"}]},
        {"kind": {"name": "Virtual", "evidence": ["role:virtual_machine"]}, "roles": ["virtual_machine"],
         "interfaces": [{"ip": "0.0.0.0", "mac": "52:54:00:c6:19:01",
                         "interface": {"maxHops": 2, "internalDistinct": 1}}],
         "addresses": [{"ip": "10.20.195.83", "relation": "is", "hops": 0, "onInterface": "52:54:00:c6:19:01"}]},
    ]}
    site = site_from_axquery(dims, "test")
    nested = [r for r in site.routers if r.behind]
    assert [(r.legs, r.behind) for r in nested] == [(("10.20.198.1",), ("10.20.198.0/24",))]
    assert "10.20.198.0/24" in [s.cidr for s in site.subnets]
    seg = site.segmenter(segment_of)
    assert seg("10.20.198.5") == "10.20.198.0/24"        # behind the VM router
    assert seg("10.20.198.1") == "10.20.192.0/20"        # its own leg stays on the DHCP subnet
    assert seg("10.20.195.83") == "10.20.192.0/20"
    assert site.nat == {"52:54:00:c6:19:01": "10.20.195.83"}
    back = Site.from_rows(site.rows())
    assert back.pins == site.pins and back.nat == site.nat
