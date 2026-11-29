"""axquery dimension tables -> `imported` facts (`ingest/axquery/dimensions.py`, 2026-11-29).

Shapes are the ones corp-apcn-reader 6.1.1 served the day this landed: DHCP-declared /20 subnets,
per-address app roles without ports, a device census.
"""
import pytest

from aximprint.ingest.axquery import dimensions as D
from aximprint.ingest.axquery.sources import AxQueryError
from aximprint.windowing.segments import segment_name

SUBNETS = [
    {"cidr": "10.80.64.0/20", "confidence": 95, "label": "dhcp-managed", "gateway": "10.80.64.1",
     "evidence": ["dhcp-ground-truth", "vlan:64"]},
    {"cidr": "10.1.10.0/24", "confidence": 40, "label": "general", "evidence": ["density-grouping"]},
    {"cidr": "2600:1404::/64", "confidence": 100, "evidence": ["v6-entity-map"]},
]


def _project(addresses, subjects, listens=None):
    return D.project({"subnets": SUBNETS, "addresses": addresses, "devices": [{"id": 1}]},
                     as_of=100.0, span=(100.0, 200.0), source="axquery-dimensions:test",
                     subjects=set(subjects), observed_listens=listens or {})


def test_every_captured_host_in_a_dhcp_subnet_joins_it_and_guesses_do_not_count():
    snap, stats = _project([], ["10.80.72.5", "10.80.64.9", "10.1.10.4", "8.8.8.8"])
    seg = {(f["subject"], f["object"]) for f in snap.facts if f["predicate"] == "in_segment"}
    # both /24s inside the /20 move into it -- including hosts the address table never listed;
    # the density grouping (confidence 40) and the internet peer stay where the capture put them
    assert seg == {("10.80.72.5", "10.80.64.0/20"), ("10.80.64.9", "10.80.64.0/20")}
    assert stats["dhcp_subnets"] == ["10.80.64.0/20"]
    assert all(f["evidence_class"] == "imported" for f in snap.facts)
    assert snap.uncarried == {"device": 1, "subnet:gateway": 1}


def test_server_apps_become_listens_and_a_role_that_never_undercuts_the_census():
    addresses = [
        # a DC whose table entry shows only DNS + RPC this week: the capture saw 88 and 389, so the
        # union still names it a domain controller, never something less specific
        {"ip": "10.80.20.4", "apps": [{"type": "DNSServer"}, {"type": "RPCServer"}]},
        # a workstation: serves RPC, dials Kerberos
        {"ip": "10.80.20.9", "apps": [{"type": "RPCServer"}, {"type": "KRBClient"}]},
        # an internet server: its census is not this twin's business
        {"ip": "20.1.2.3", "apps": [{"type": "HTTPSServer"}]},
        # a pure client: no server app, so no imported role (the census keeps its own)
        {"ip": "10.80.20.50", "apps": [{"type": "HTTPSClient"}]},
        {"ip": "10.80.20.77", "apps": [{"type": "TCPUnknownServer"}]},
    ]
    snap, _ = _project(addresses, [a["ip"] for a in addresses],
                       listens={"10.80.20.4": {"88/tcp", "389/tcp"}})
    roles = {f["subject"]: f["object"] for f in snap.facts if f["predicate"] == "has_role"}
    assert roles == {"10.80.20.4": "domain-controller", "10.80.20.9": "corp-workstation"}
    listens = {(f["subject"], f["object"]) for f in snap.facts if f["predicate"] == "listens_on"}
    assert ("10.80.20.4", "53/udp") in listens and ("10.80.20.9", "135/tcp") in listens
    assert not any(s in ("20.1.2.3", "10.80.20.77") for s, _ in listens)


def test_an_address_the_store_never_saw_writes_nothing():
    snap, stats = _project([{"ip": "10.80.64.200", "apps": [{"type": "SSHServer"}]}], [])
    assert snap.facts == () and stats["not_in_store"] == 1


class _Src:
    def __init__(self, total):
        self.total, self.asked = total, []

    def get(self, path, limit=None, **_):
        self.asked.append(limit)
        n = min(limit, self.total)
        return {"rows": [{}] * n, "count": n}


def test_a_dimension_read_is_proven_complete_or_refused(monkeypatch):
    monkeypatch.setattr(D, "FIRST_LIMIT", 10)
    monkeypatch.setattr(D, "MAX_ROWS", 40)
    src = _Src(25)
    assert len(D._complete(src, "/api/x", "rows")) == 25 and src.asked == [10, 20, 40]
    with pytest.raises(AxQueryError, match="truncated"):
        D._complete(_Src(100), "/api/x", "rows")


def test_segment_names_carry_a_non_default_prefix():
    assert segment_name("10.80.72.0/24") == "seg-10-80-72-0"
    assert segment_name("10.20.192.0/20") == "seg-10-20-192-0-20"
    assert segment_name("10.20.192.0/24") != segment_name("10.20.192.0/20")
    assert segment_name("fd7a:115c:a1e0::/64") == "seg-fd7a-115c-a1e0--"


def test_a_24_inside_a_wider_segment_is_read_as_that_segment_not_as_an_external_peer():
    """`ir_route` and `segment_of` key on an address's /24; under a DHCP /20 the router tree
    read those /24s as EXTERNAL peers and the tap plan as untapped segments."""
    from aximprint.synth.compiler import _widener

    widen = _widener(["10.80.64.0/20", "10.80.48.0/24", "10.200.254.0/24"])
    assert widen("10.80.72.0/24") == "10.80.64.0/20"
    assert widen("10.80.79.0/24") == "10.80.64.0/20"
    assert widen("10.80.80.0/24") == "10.80.80.0/24"        # just outside: unchanged
    assert widen("10.80.48.0/24") == "10.80.48.0/24"        # a segment itself
    assert widen(None) is None and widen("EXT") == "EXT"
