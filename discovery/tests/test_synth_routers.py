"""The router tree a cast rebuilds from TTL hops and router MACs (`synth/routers.py`, IR `1.7`).

Fixture: `catalog/twins/tier-test`'s shape -- edge (inet, dmz, t-edge), core (t-edge, t-a, t-b,
srv), dist-a (t-a, users-a), dist-b (t-b, users-b, lab-b) -- with each flow captured where that
twin's tap plan captures it (srv, lab-b, dmz, t-edge).
"""
from aximprint.synth.routers import (
    EXT, build_router_tree, invented_transit_cidrs, router_leg_addresses, transit_cidr,
)

UA, UB, SRV, LAB, DMZ, INET = ("10.74.31.0/24", "10.74.41.0/24", "10.74.20.0/24",
                               "10.74.42.0/24", "10.74.10.0/24", "100.66.0.0/24")
HOSTS = {UA, UB, SRV, LAB, DMZ}


def r(s, d, hs, hd, ms, md, f=100):
    return dict(src_segment=s, dst_segment=d, src_hops=hs, dst_hops=hd, src_mac=ms, dst_mac=md,
                flows=f)


ROUTES = [r(UA, SRV, 2, 0, "core-srv", "h1"), r(UB, SRV, 2, 0, "core-srv", "h1"),
          r(UA, LAB, 3, 0, "distb-lab", "h2"), r(UB, LAB, 1, 0, "distb-lab", "h2"),
          r(UA, INET, 2, 1, "core-te", "edge-te"), r(UB, INET, 2, 1, "core-te", "edge-te"),
          r(INET, DMZ, 1, 0, "edge-dmz", "h3"),
          r(SRV, "65.182.224.0/24", 0, 14, "h1", "core-srv", 5)]   # the real internet, via WAN


def _by_segments(tree):
    return sorted(sorted(v for v in legs if not v.startswith("T")) for legs in
                  tree.routers.values())


def test_the_tiered_tree_is_rebuilt_router_for_router():
    tree = build_router_tree(ROUTES, HOSTS)
    assert len(tree.routers) == 4
    assert _by_segments(tree) == sorted([
        [UA],                                     # dist-a (+ its invented link to core)
        [SRV, "X:core-te|edge-te"],              # core: srv, the captured t-edge
        [UB, LAB],                                # dist-b
        [DMZ, EXT, "X:core-te|edge-te"],         # edge: dmz, the emulated internet, t-edge
    ])
    assert len(tree.invented_transits()) == 2     # core-dist-a and core-dist-b, never captured
    assert tree.mismatches == []


def test_two_lans_equally_far_from_the_servers_are_not_merged_without_evidence():
    """Minimal sharing: users-a and users-b are both two routers from srv; only the lab
    distances (3 vs 1) separate their routers, and without them they still share only core."""
    tree = build_router_tree([x for x in ROUTES if x["dst_segment"] != LAB], HOSTS)
    gw_of = {seg: r for r, legs in tree.routers.items() for seg in legs}
    assert gw_of[UA] != gw_of[UB]


def test_a_one_router_network_keeps_the_single_gateway():
    one = [r(UA, SRV, 1, 0, "gw-srv", "h1"), r(UB, SRV, 1, 0, "gw-srv", "h1")]
    assert build_router_tree(one, HOSTS) is None
    assert build_router_tree([], HOSTS) is None


def test_the_far_internet_does_not_become_a_chain_of_routers():
    tree = build_router_tree(ROUTES, HOSTS)
    assert all(not v.startswith("65.") for legs in tree.routers.values() for v in legs)


def test_router_legs_are_the_addresses_whose_own_mac_a_routed_side_arrived_with():
    # routed senders arrive with the router's MAC, so it fronts them as well as its own address
    l2 = [{"address": "10.74.20.1", "mac": "core-srv", "flows": 9},
          {"address": "10.74.20.12", "mac": "h1", "flows": 9}] + [
         {"address": f"10.74.1.{i}", "mac": "core-srv", "flows": 3} for i in range(2, 6)]
    assert router_leg_addresses(ROUTES, l2) == {"10.74.20.1"} | {
        f"10.74.1.{i}" for i in range(2, 6)}


def test_an_observed_transit_takes_the_slash24_its_router_legs_bind_to():
    l2 = [{"address": "10.74.0.1", "mac": "edge-te", "flows": 3},
          {"address": "10.74.0.2", "mac": "core-te", "flows": 4}]
    assert transit_cidr("X:core-te|edge-te", ("core-te", "edge-te"), l2) == "10.74.0.0/24"


def test_invented_transits_avoid_live_space():
    got = invented_transit_cidrs(3, ["10.254.0.0/28"])
    assert got == ["10.254.0.16/29", "10.254.0.24/29", "10.254.0.32/29"]


def test_the_compiler_emits_the_tree_in_place_of_the_single_gateway():
    from aximprint.synth.compiler import _emit_router_tree, SINK_CIDR, SINK_SEGMENT_NAME

    tree = build_router_tree(ROUTES, HOSTS)
    names = {UA: "seg-ua", UB: "seg-ub", SRV: "seg-srv", LAB: "seg-lab", DMZ: "seg-dmz"}
    segments = [{"name": n, "cidr": c} for c, n in names.items()]
    segments.append({"name": SINK_SEGMENT_NAME, "cidr": SINK_CIDR})
    nodes, caveats, provs = [], [], []
    pit = {"ir_route": ROUTES, "ir_l2": [{"address": "10.74.0.1", "mac": "edge-te", "flows": 3}]}
    _emit_router_tree(tree, pit, nodes, segments, dict(names), conduits_ref=None,
                      prov=lambda *a, **k: provs.append(a[0]), caveats=caveats,
                      cidr_of=lambda c: c, pit_row={})
    legs = {n["name"]: {x["segment"] for x in n["nets"]} for n in nodes}
    assert set(legs) == {"gw", "gw-2", "gw-3", "gw-4"}
    assert legs["gw"] >= {"seg-srv", "seg-10-74-0-0"}            # the core, most legs
    edge = next(n for n, s in legs.items() if "seg-dmz" in s)
    assert SINK_SEGMENT_NAME in legs[edge]                         # the sink sits behind edge
    assert {s["name"] for s in segments} >= {"seg-10-74-0-0", "transit-1", "transit-2"}
    assert "Every observed router distance is reproduced" in caveats[-1]


def test_inbound_internet_clients_become_a_sink_side_persona():
    from aximprint.synth.personas import INTERNET_CLIENT_PERSONA, synthesize_personas

    pit = {"ir_pit": [{"observed_from": 0.0, "observed_to": 3600.0}],
           "ir_entity": [
               {"entity_key": "address:100.66.0.20", "locality": "external", "role": None,
                "listen_ports": "[]", "dial_ports": '["443/tcp"]'},
               {"entity_key": "address:10.74.10.10", "locality": "local", "role": "web-tier",
                "segment": DMZ, "listen_ports": '["443/tcp","80/tcp"]', "dial_ports": "[]"}],
           "ir_edge": [{"src_key": "address:100.66.0.20", "dst_key": "address:10.74.10.10",
                        "proto": "tls", "flows": 720}],
           "ir_traffic_profile": []}
    doc = synthesize_personas(pit)[INTERNET_CLIENT_PERSONA]["persona"]
    assert doc["drive"] == "command"
    assert [(e["proto"], e["peer_role"], e["direction"], e["cadence"]) for e in doc["emits"]] \
        == [("https", "web-tier", "NS", "cyclic:10s")]


def test_one_port_to_a_local_server_and_to_the_internet_keeps_both_emits():
    """The budget composer kept one emit per port, so 443 to srv-web OR to the internet; the
    evidence composer keeps each observed (port, peer)."""
    from aximprint.synth.personas import synthesize_personas

    ents = [{"entity_key": f"address:10.74.31.{i}", "locality": "local", "role": "generic-endpoint",
             "segment": UA, "listen_ports": "[]", "dial_ports": '["443/tcp"]'} for i in (2, 3)]
    ents += [{"entity_key": "address:10.74.20.12", "locality": "local", "role": "web-tier",
              "segment": SRV, "listen_ports": '["443/tcp"]', "dial_ports": "[]"},
             {"entity_key": "address:100.66.0.10", "locality": "external", "role": "web-tier",
              "listen_ports": '["443/tcp"]', "dial_ports": "[]"}]
    edges = []
    for i in (2, 3):
        edges += [{"src_key": f"address:10.74.31.{i}", "dst_key": "address:10.74.20.12",
                   "proto": "tls", "flows": 720},
                  {"src_key": f"address:10.74.31.{i}", "dst_key": "address:100.66.0.10",
                   "proto": "tls", "flows": 480}]
    pit = {"ir_pit": [{"observed_from": 0.0, "observed_to": 3600.0}], "ir_entity": ents,
           "ir_edge": edges, "ir_traffic_profile": []}
    doc = synthesize_personas(pit)["cast-generic-endpoint"]["persona"]
    got = sorted((e["peer_role"], e["direction"], e["cadence"]) for e in doc["emits"])
    assert got == [("internet-sink-1", "NS", "cyclic:15s"), ("web-tier", "EW", "cyclic:10s")]


def test_a_role_on_several_segments_is_qualified_per_segment():
    from aximprint.cli import _qualify_split_roles

    out = {"twin_config": {"twin_config": {
        "segments": [{"name": "seg-10-74-20-0", "cidr": SRV}, {"name": "seg-10-74-10-0", "cidr": DMZ}],
        "nodes": [{"name": "w1", "role": "web-tier", "net": "seg-10-74-20-0"},
                  {"name": "w2", "role": "web-tier", "net": "seg-10-74-10-0"},
                  {"name": "gw", "role": "gw", "kind": "router", "nets": []}]}},
        "traffic_profile": {"traffic-profile": {"assignments": [{"role": "web-tier", "persona": "x"}]}},
        "caveats": []}
    pit = {"ir_entity": [{"entity_key": "a", "role": "web-tier", "locality": "local", "segment": SRV},
                         {"entity_key": "b", "role": "web-tier", "locality": "local", "segment": DMZ}]}
    view = _qualify_split_roles(out, pit)
    roles = [n["role"] for n in out["twin_config"]["twin_config"]["nodes"]]
    assert roles == ["web-tier-10-74-20", "web-tier-10-74-10", "gw"]
    assert sorted(a["role"] for a in out["traffic_profile"]["traffic-profile"]["assignments"]) \
        == ["web-tier-10-74-10", "web-tier-10-74-20"]
    assert [e["role"] for e in view["ir_entity"]] == ["web-tier-10-74-20", "web-tier-10-74-10"]
    assert pit["ir_entity"][0]["role"] == "web-tier"          # the IR itself is untouched



def test_qualifying_roles_per_segment_keeps_the_bands_the_compiler_named_nodes_by():
    """Bands are decided within the BASE role (the compiler named the nodes by them); the
    per-segment view must carry those, not re-band each segment's smaller population. Measured
    on new-corp 2026-11-26: re-banding moved `light` from 10.80.78.114 to 10.80.20.56, so the
    light node had no persona and the light persona had no node."""
    from aximprint.cli import _qualify_split_roles
    from aximprint.synth.personas import activity_bands

    out = {"twin_config": {"twin_config": {
        "segments": [{"name": "seg-10-74-20-0", "cidr": SRV}, {"name": "seg-10-74-10-0", "cidr": DMZ}],
        "nodes": [{"name": "ws-light", "role": "ws", "net": "seg-10-74-10-0"},
                  {"name": "ws", "role": "ws", "net": "seg-10-74-20-0"}]}},
        "traffic_profile": {"traffic-profile": {"assignments": []}}, "caveats": []}
    # base role `ws`: median 1000 -> `q` (10) is light. Per segment, SRV's own median would be
    # 100, and `p` (100) would no longer be light relative to it, nor would `q` stay light alone.
    vols = {"p": 100, "q": 10, "r": 1000, "s": 1000, "t": 5000}
    ents = [{"entity_key": k, "role": "ws", "locality": "local",
             "segment": DMZ if k == "q" else SRV} for k in vols]
    prof = [{"entity_key": k, "bytes_per_window_q": [v, v, v]} for k, v in vols.items()]
    pit = {"ir_entity": ents, "ir_traffic_profile": prof}
    base = activity_bands(pit)
    view = _qualify_split_roles(out, pit)
    assert activity_bands(view) == base
    assert base["q"] == "light"

def test_a_hosts_background_internet_traffic_does_not_move_its_router():
    """Every twin router has its own WAN, so the lab's resolver reaching 1.1.1.1 through its
    own router reads as an external peer 2 routers away; 7 flows must not out-vote thousands."""
    noisy = ROUTES + [r(LAB, "1.1.1.0/24", 0, 2, "h2", "distb-lab", f=7)]
    tree = build_router_tree(noisy, HOSTS)
    assert tree.mismatches == []
    assert _by_segments(tree) == _by_segments(build_router_tree(ROUTES, HOSTS))


def test_a_hosts_sparse_os_background_gets_no_persona():
    """2 NTP flows an hour per server (systemd-timesyncd) is reproduced by the cast's own OS;
    clamping it up to one fire per 600 s over-offered it 7x on the live `tier-test` round trip."""
    from aximprint.synth.personas import below_persona_floor, synthesize_personas

    assert below_persona_floor(2 / 3600) and not below_persona_floor(240 / 3600)
    ents = [{"entity_key": "address:10.74.20.11", "locality": "local", "role": "dns-resolver",
             "segment": SRV, "listen_ports": '["53/udp"]', "dial_ports": '["123/udp"]'},
            {"entity_key": "address:185.125.190.56", "locality": "external", "role": None,
             "listen_ports": '["123/udp"]', "dial_ports": "[]"}]
    pit = {"ir_pit": [{"observed_from": 0.0, "observed_to": 3600.0}], "ir_entity": ents,
           "ir_edge": [{"src_key": "address:10.74.20.11", "dst_key": "address:185.125.190.56",
                        "proto": "ntp", "flows": 2}],
           "ir_traffic_profile": []}
    assert "cast-dns-resolver" not in synthesize_personas(pit)


def test_a_hosts_own_mac_in_a_few_mixed_records_is_not_a_router_leg():
    # Both sides of the router tapped: the sensor merged the copies of a routed flow, so a
    # quiet host's own MAC rides records at hops=1 -- even most of its records. It fronts no one.
    routes = [
        {"src_segment": "10.76.20.0/24", "dst_segment": "10.76.24.0/24", "src_hops": 1,
         "dst_hops": 1, "src_mac": "02:aa", "dst_mac": "02:bb", "flows": 14},
        {"src_segment": "10.76.20.0/24", "dst_segment": "64.131.47.0/24", "src_hops": 0,
         "dst_hops": 18, "src_mac": "02:aa", "dst_mac": "02:gw", "flows": 2},
    ]
    l2 = [{"address": "10.76.20.5", "mac": "02:aa", "flows": 16}] + [
          {"address": f"64.131.47.{i}", "mac": "02:gw", "flows": 1} for i in range(1, 5)] + [
          {"address": "10.76.20.1", "mac": "02:gw", "flows": 3}]
    assert router_leg_addresses(routes, l2) == {"10.76.20.1"} | {
        f"64.131.47.{i}" for i in range(1, 5)}


def test_both_segments_captured_reads_the_far_copy_not_the_sum():
    # Two segments one router apart, both tapped: merged records read (0,0), (0,1), (1,1).
    A, B, C = "10.76.20.0/24", "10.76.34.0/24", "10.76.7.0/24"
    rows = [r(A, B, 0, 0, "a", "b") | {"flows": 3000},
            r(A, B, 1, 1, "a", "b") | {"flows": 900},
            r(A, B, 0, 1, "a", "b") | {"flows": 100},
            r(A, C, 2, 2, "a", "c") | {"flows": 400},   # two routers: far copies read (2,2)
            r(B, C, 0, 2, "b", "c") | {"flows": 300}]
    tree = build_router_tree(rows, [A, B, C], onlink=[A, B, C])
    assert tree is not None and not tree.mismatches
    assert tree.dist(A, B) == 2 and tree.dist(A, C) == 4
    assert not any(v.startswith("X:") for v in tree.kind)     # far+far is not a transit capture


def test_a_band_persona_takes_its_roles_image_os():
    """`image_of` is keyed by role; `cast-<role>-heavy` must still see the role's Windows image."""
    from aximprint.synth.personas import _image_for

    img = {"corp-workstation-10-80-16": "win11-finance@v4"}
    assert _image_for("corp-workstation-10-80-16-heavy", img) == "win11-finance@v4"
    assert _image_for("corp-workstation-10-80-16", img) == "win11-finance@v4"
    assert _image_for("web-tier-light", img) == ""
