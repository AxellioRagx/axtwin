"""Content-evidence locality (2026-11-25): `windowing/locality_hints.py` + `ir/locality.py`.

Cases are the ones measured on corp-apcn-reader the day this landed: a Kerberos realm and LDAP
base DN naming the site domain, an edge firewall's MAC carrying every root DNS server, a public
name answered with a private appliance address.
"""
from aximprint.events import FlowEvent
from aximprint.ir import locality as L
from aximprint.windowing.locality_hints import domain_from_base_dn, flow_hints, host_name


def _flow(src="10.0.0.5", dst="10.0.0.9", service="", **hints):
    return FlowEvent(ts=0.0, src_ip=src, dst_ip=dst, service=service, hints=hints)


def test_host_name_normalizes_and_refuses_literals():
    assert host_name("Files.Axellio.DOM.") == "files.axellio.dom"
    assert host_name("test-api.swlab.axellio.dom:8443") == "test-api.swlab.axellio.dom"
    assert host_name("10.80.72.52:8080") == ""
    assert host_name("[2001:db8::1]:443") == ""
    assert domain_from_base_dn("CN=X,OU=Axellio Workstations,DC=Axellio,DC=dom") == "axellio.dom"


def test_flow_hints_internal_protocol_marks_both_ends():
    rows = set(flow_hints(_flow(service="krb", realm="AXELLIO.DOM")))
    assert ("10.0.0.5", "internal-protocol", "") in rows
    assert ("10.0.0.9", "internal-protocol", "") in rows
    assert ("10.0.0.9", "site-domain", "axellio.dom") in rows


def test_flow_hints_names_and_certs_attach_to_the_responder():
    rows = set(flow_hints(_flow(dst="20.1.2.3", sni="*.events.data.microsoft.com",
                                cert_issuer="DigiCert Global G2 TLS RSA SHA256 2020 CA1")))
    assert ("20.1.2.3", "name", "events.data.microsoft.com") in rows
    assert ("20.1.2.3", "cert-issuer", "DigiCert Global G2 TLS RSA SHA256 2020 CA1") in rows
    assert not any(a == "10.0.0.5" for a, _h, _d in rows)


def test_name_zone():
    site = ["axellio.dom"]
    assert L.name_zone("test-api.swlab.axellio.dom", site) == "internal"
    assert L.name_zone("printer", site) == "internal"
    assert L.name_zone("nas.lan", site) == "internal"
    assert L.name_zone("chatgpt.com", site) == "public"
    assert L.name_zone("example.co.uk", site) == "public"
    assert L.name_zone("thing.weirdtld", site) is None          # unknown votes for nothing
    assert L.name_zone("4.3.2.1.in-addr.arpa", site) is None


def test_a_shared_mac_is_not_anyones_own():
    l2 = [("10.0.0.5", "aa:aa:aa:aa:aa:01", 3)] + [
        (f"198.41.0.{i}", "fw:fw:fw:fw:fw:fw", 1) for i in range(1, 10)]
    assert L.onlink_addresses(l2) == {"10.0.0.5"}


def test_public_address_speaking_kerberos_is_inside():
    out = L.infer([("15.200.148.171", "internal-protocol", "", 4)], [], [])
    r = out["15.200.148.171"]
    assert r["verdict"] == "local" and r["decisive"]


def test_one_public_name_does_not_push_a_private_address_outside():
    out = L.infer([], [("10.20.196.1", "my.meraki.net")], [])
    r = out["10.20.196.1"]
    assert r["verdict"] == "local" and not r["decisive"]


def test_two_public_signals_push_a_private_address_outside_and_roll_up_its_24():
    hints = [("10.99.1.5", "name", "portal.example.com", 9),
             ("10.99.1.5", "cert-issuer", "R11", 9)]
    out = L.infer(hints, [("10.99.1.6", "something.example.org")], [])
    assert out["10.99.1.5"]["verdict"] == "external" and out["10.99.1.5"]["decisive"]
    # the neighbour had one public name only: carried outside by the /24 roll-up
    assert out["10.99.1.6"]["verdict"] == "external"
    assert "-segment-rollup" in out["10.99.1.6"]["evidence"]
    v, _ = L.entity_verdict(["10.99.1.77"], out, "local")       # never scored itself
    assert v == "external"


def test_on_link_evidence_blocks_the_roll_up():
    hints = [("10.99.1.5", "name", "portal.example.com", 9),
             ("10.99.1.5", "cert-issuer", "R11", 9)]
    out = L.infer(hints, [], [("10.99.1.7", "aa:bb:cc:dd:ee:07", 5)])
    assert out["10.99.1.7"]["verdict"] == "local"
    v, _ = L.entity_verdict(["10.99.1.77"], out, "local")
    assert v == "local"


def test_entity_without_decisive_evidence_keeps_its_window_verdict():
    out = L.infer([], [], [])
    assert L.entity_verdict(["10.0.0.5"], out, "local") == ("local", None)
    assert L.entity_verdict(["10.0.0.5"], out, None) == (None, None)


def test_a_router_wider_than_a_guests_nics_gets_a_sibling_for_its_off_link_legs():
    from aximprint.synth import compiler as C

    n = C.MAX_ROUTER_LEGS + 6
    segments = [{"name": f"seg-{i}", "cidr": f"10.9.{i}.0/24"} for i in range(n)]
    nodes = [{"name": "gw", "role": "gw", "kind": "router", "image": "debian-12-cloud@v1",
              "nets": [{"segment": s["name"]} for s in segments]}]
    # the first 20 segments were seen on-link (own MACs); the rest only through a router
    pit = {"ir_l2": [{"address": f"10.9.{i}.5", "mac": f"aa:00:00:00:00:{i:02x}"}
                     for i in range(20)]}
    caveats = []
    C._split_wide_routers(nodes, segments, pit, cidr_of=lambda c: c,
                          prov=lambda *a, **k: None, caveats=caveats)
    gw, sib = nodes
    assert len(gw["nets"]) == C.MAX_ROUTER_LEGS and sib["name"] == "gw-2"
    moved = [l["segment"] for l in sib["nets"][1:]]
    assert len(moved) == 7 and all(int(m.split("-")[1]) >= 20 for m in moved), moved
    transit = sib["nets"][0]["segment"]
    assert {"segment": transit} in gw["nets"] and transit.startswith("transit-split-")
    assert caveats and "ONE router hop further" in caveats[0]


def test_a_command_persona_loses_only_the_emits_its_tools_cannot_drive():
    from aximprint.synth.personas import drop_undrivable_emits

    personas = {
        "cast-a": {"persona": {"id": "cast-a", "drive": "command", "emits": [
            {"proto": "https", "transport": "udp", "peer_role": "web"},     # QUIC: curl cannot
            {"proto": "https", "transport": "tcp", "peer_role": "web"},
            {"proto": "dns", "transport": "udp", "peer_role": "dns"},
            {"proto": "icmp", "peer_role": "web"}]}},
        "cast-b": {"persona": {"id": "cast-b", "drive": "command", "emits": [
            {"proto": "https", "transport": "udp", "peer_role": "web"}]}},
        "cast-c": {"persona": {"id": "cast-c", "drive": "scripted", "emits": [
            {"proto": "https", "transport": "udp", "peer_role": "web"}]}},
    }
    out, dropped = drop_undrivable_emits(personas)
    assert [e["proto"] for e in out["cast-a"]["persona"]["emits"]] == ["https", "dns", "icmp"]
    assert "cast-b" not in out                     # nothing drivable left
    assert out["cast-c"]["persona"]["emits"]       # scripted sends raw udp: untouched
    assert dropped == ["cast-a: https/udp -> web", "cast-b: https/udp -> web"]


def test_a_host_segment_two_routers_share_names_the_hub_as_its_gateway():
    from aximprint.synth import compiler as C

    segments = [{"name": "seg-a", "cidr": "10.9.1.0/24"},       # hosts + gw + gw-2
                {"name": "seg-b", "cidr": "10.9.2.0/24"},       # hosts + gw only
                {"name": "transit-2", "cidr": "10.254.0.0/29"}, # gw-2 <-> gw-3, no hosts
                {"name": "seg-c", "cidr": "10.9.3.0/24"}]
    nodes = [{"name": "h1", "net": "seg-a"}, {"name": "h2", "net": "seg-b"},
             {"name": "h3", "net": "seg-c"},
             {"name": "gw", "kind": "router", "nets": [{"segment": "seg-a"}, {"segment": "seg-b"}]},
             {"name": "gw-2", "kind": "router", "nets": [{"segment": "transit-2"},
                                                         {"segment": "seg-a"}]},
             {"name": "gw-3", "kind": "router", "nets": [{"segment": "seg-c"},
                                                         {"segment": "transit-2"}]}]
    caveats = []
    C._name_shared_segment_gateways(nodes, segments, prov=lambda *a, **k: None, caveats=caveats)
    assert segments[0]["gateway"] == "10.9.1.1"
    assert not any("gateway" in s for s in segments[1:])    # lone router: the engine's network+1
    assert caveats == ["1 host segment(s) carry more than one router; each names its first "
                       "(hub-most) router as the guests' gateway: seg-a -> gw."]
