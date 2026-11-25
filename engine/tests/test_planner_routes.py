"""Tiered Debian routing: planner-derived static routes (`planner/routes.py`), their guest
installer (`rest.router_routes_script`), and conduits implemented by a router chain."""
import pytest

from axrange.ir.schema import NetRef, Network, Node
from axrange.planner.routes import derive_static_routes


def _router(rid, legs, **kw):
    return Node(id=rid, kind="router", nets=[NetRef(net=n, ip=ip) for n, ip in legs], **kw)


def _net(nid, cidr):
    return Network(id=nid, cidr=cidr)


NETS = [_net("inet", "100.66.0.0/24"), _net("dmz", "10.74.10.0/24"),
        _net("t-edge", "10.74.0.0/29"), _net("t-a", "10.74.0.8/29"),
        _net("t-b", "10.74.0.16/29"), _net("srv", "10.74.20.0/24"),
        _net("users-a", "10.74.31.0/24"), _net("users-b", "10.74.41.0/24"),
        _net("lab-b", "10.74.42.0/24")]
TREE = [
    _router("edge", [("inet", "100.66.0.1"), ("dmz", "10.74.10.1"), ("t-edge", "10.74.0.1")]),
    _router("core", [("t-edge", "10.74.0.2"), ("t-a", "10.74.0.9"), ("t-b", "10.74.0.17"),
                     ("srv", "10.74.20.1")]),
    _router("dist-a", [("t-a", "10.74.0.10"), ("users-a", "10.74.31.1")]),
    _router("dist-b", [("t-b", "10.74.0.18"), ("users-b", "10.74.41.1"),
                       ("lab-b", "10.74.42.1")]),
    Node(id="srv-web", kind="host", nets=[NetRef(net="srv", ip="10.74.20.12")]),
]


def test_each_router_routes_every_segment_it_is_not_on_via_the_first_hop():
    r = derive_static_routes(TREE, NETS)
    as_map = {k: {x["to"]: x["via"] for x in v} for k, v in r.items()}
    assert as_map["core"] == {"10.74.10.0/24": "10.74.0.1", "100.66.0.0/24": "10.74.0.1",
                              "10.74.31.0/24": "10.74.0.10", "10.74.41.0/24": "10.74.0.18",
                              "10.74.42.0/24": "10.74.0.18"}
    # A distribution router sends everything it is not on to the core.
    assert set(as_map["dist-a"].values()) == {"10.74.0.9"}
    assert "10.74.31.0/24" not in as_map["dist-a"]            # its own LAN: connected
    assert as_map["edge"]["10.74.42.0/24"] == "10.74.0.2"
    assert "srv-web" not in r


def test_a_single_router_twin_gets_no_routes():
    """Nothing to route between -- and no new op input, so its plan id is unchanged."""
    assert derive_static_routes([TREE[0], TREE[4]], NETS) == {}


def test_a_router_with_its_own_routes_or_routing_intent_is_left_alone():
    from axrange.ir.schema import StaticRoute

    own = _router("dist-a", [("t-a", "10.74.0.10"), ("users-a", "10.74.31.1")],
                  static_routes=[StaticRoute(to="0.0.0.0/0", via="10.74.0.9")])
    r = derive_static_routes([TREE[0], TREE[1], own, TREE[3]], NETS)
    assert "dist-a" not in r
    assert "10.74.31.0/24" not in {x["to"] for x in r["core"]}   # not a transit hop either


def test_routes_are_deterministic_and_sorted_by_prefix():
    a = derive_static_routes(TREE, NETS)
    b = derive_static_routes(list(reversed(TREE)), list(reversed(NETS)))
    assert a == b
    import ipaddress
    for routes in a.values():
        keys = [ipaddress.ip_network(x["to"]) for x in routes]
        assert keys == sorted(keys)


def test_the_route_installer_is_persistent_and_refuses_anything_but_addresses():
    from axrange.adapter_proxmox.rest import router_routes_script

    s = router_routes_script([{"to": "10.74.31.0/24", "via": "10.74.0.10"}])
    assert "ip route replace 10.74.31.0/24 via 10.74.0.10" in s
    assert "axr-router-routes.service" in s and "AXR_ROUTES_OK n=1" in s
    with pytest.raises(ValueError):
        router_routes_script([{"to": "10.0.0.0/24; reboot", "via": "10.74.0.10"}])
    with pytest.raises(ValueError):
        router_routes_script([{"to": "10.0.0.0/24", "via": "$(reboot)"}])


def test_a_conduit_across_a_router_chain_is_implemented():
    from axrange.twinconfig.expand import _Leg, _NodeInstance, conduit_implemented
    from axrange.twinconfig.schema import TwinConfigNode

    def inst(name, kind, segs):
        spec = TwinConfigNode(name=name, kind=kind, image="x", role=name,
                              nets=[{"segment": s} for s in segs])
        return _NodeInstance(node_id=name, spec=spec, legs=[_Leg(segment=s) for s in segs])

    tree = [inst("core", "router", ["t-a", "srv"]), inst("dist-a", "router", ["t-a", "users-a"]),
            inst("lone", "router", ["island", "x"])]
    assert conduit_implemented(tree, "users-a", "srv")
    assert not conduit_implemented(tree, "users-a", "island")
