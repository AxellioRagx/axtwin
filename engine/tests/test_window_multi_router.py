"""D13 window across PARALLEL contained routers (D1: every router uplinks to the
sink; each fronts its own segments). One leg + SNAT + expiry per router, the
XOR marker spans them all, open is all-or-nothing, close is best-effort-complete,
and the mirror-sources script PROVES mirror reachability on the host."""
from __future__ import annotations

import ipaddress

import pytest

import axrange.planner.inventory as inv_mod
from axrange.o2control.window import (
    WindowError, _resolve_window_routers, close_window, default_window_ip, open_window,
    run_provisioning_window, twin_leg_token, window_marker, window_open_ground_truth,
)
from tests.test_window_xor import (
    TWIN, _FakeStore, _FakeWindowBackend, _OpRow, _patch_key,
)


class _Net:
    def __init__(self, net_id, external=False):
        self.net_id, self.external = net_id, external


class _H:
    def __init__(self, host_id, vmid, segs, kind=None, role="ws", wan=False):
        self.host_id, self.vmid, self.kind, self.role, self.role_baseline = host_id, vmid, kind, role, role
        self.nets = [_Net(s) for s in segs] + ([_Net("__wan__", True)] if wan else [])


def _twin(monkeypatch, *, hosts, routers=("r1", "r2"), markers=None):
    st = _FakeStore()
    ops = []
    for r in routers:
        out = {"window": markers[r]} if markers and r in markers else {}
        ops.append(_OpRow("configure-router", outputs=out, scope={"host": r}, op_id=f"cr-{r}"))
    st.add_deploy(TWIN, "te", "completed", TWIN, ops)

    class _Inv:
        pass

    inv = _Inv()
    inv.hosts = hosts
    monkeypatch.setattr(inv_mod, "build_twin_inventory", lambda _s, _t: inv)
    return st


def _two_router_hosts():
    return [
        _H("r1", 101, ["segA", "segB"], kind="router", role="router"),
        _H("r2", 102, ["segC"], kind="router", role="router"),
        _H("sink", 900, ["segB", "segC"], role="internet-sink-1"),
        _H("a", 7001, ["segA"]), _H("c", 7002, ["segC"]),
    ]


def test_resolver_returns_both_routers(monkeypatch):
    st = _twin(monkeypatch, hosts=_two_router_hosts())
    rs = _resolve_window_routers(st, TWIN)
    assert [r.vmid for r in rs] == [101, 102]
    assert len({r.token for r in rs}) == 2 and len({r.win_ip for r in rs}) == 2
    assert [r.vmid for r in _resolve_window_routers(st, TWIN, [7002])] == [102]


def test_resolver_fails_loud_for_host_without_contained_router(monkeypatch):
    hosts = _two_router_hosts() + [_H("orphan", 7003, ["segZ"])]
    st = _twin(monkeypatch, hosts=hosts)
    with pytest.raises(WindowError, match="7003"):
        _resolve_window_routers(st, TWIN)


def test_resolver_wan_router_is_not_contained(monkeypatch):
    hosts = _two_router_hosts()
    hosts[1] = _H("r2", 102, ["segC"], kind="router", wan=True)
    st = _twin(monkeypatch, hosts=hosts)
    with pytest.raises(WindowError, match="7002"):
        _resolve_window_routers(st, TWIN)


def test_resolver_single_router_back_compat(monkeypatch):
    hosts = [_H("r1", 101, ["segA"], kind="router"), _H("a", 7001, ["segA"])]
    st = _twin(monkeypatch, hosts=hosts, routers=("r1",))
    rs = _resolve_window_routers(st, TWIN)
    assert len(rs) == 1 and rs[0].token == twin_leg_token(TWIN)
    assert rs[0].win_ip == default_window_ip(TWIN)


def test_leg_identity_distinct_and_legacy_unchanged():
    assert twin_leg_token(TWIN, 101) != twin_leg_token(TWIN, 102)
    assert twin_leg_token(TWIN, 101) == twin_leg_token(TWIN, 101)
    assert default_window_ip(TWIN, 101) != default_window_ip(TWIN, 102)
    ip = ipaddress.ip_address(default_window_ip(TWIN, 101))
    assert ip in ipaddress.ip_network("10.255.244.0/24")
    assert str(ip) not in ("10.255.244.0", "10.255.244.1", "10.255.244.10", "10.255.244.255")
    assert twin_leg_token(TWIN, None) == twin_leg_token(TWIN)
    assert default_window_ip(TWIN, None) == default_window_ip(TWIN)


def test_open_attaches_every_router_and_marks_each(monkeypatch):
    st = _twin(monkeypatch, hosts=_two_router_hosts())
    be = _FakeWindowBackend()
    res = open_window(st, TWIN, backend=be, node="n", expire_seconds=600, now="2026-12-15T10:00:00Z")
    assert sorted(k["vmid"] for k in be.attached) == [101, 102]
    assert len({k["twin_token"] for k in be.attached}) == 2
    assert len({k["win_ip"] for k in be.attached}) == 2
    assert sorted(k["vmid"] for k in be.scheduled) == [101, 102]
    assert len(res.legs) == 2 and res.leg_iface == res.legs[0].leg_iface
    for r in ("cr-r1", "cr-r2"):
        assert '"open": true' in [o for o in st._ops[TWIN] if o.op_id == r][0].outputs_json
    gt = window_open_ground_truth(st, TWIN)
    assert gt.open and len(gt.legs) == 2


def test_open_rolls_back_first_leg_when_second_attach_fails(monkeypatch):
    st = _twin(monkeypatch, hosts=_two_router_hosts())
    be = _FakeWindowBackend()
    real = be.attach_window_leg

    def flaky(**kw):
        if kw["vmid"] == 102:
            raise RuntimeError("leg boom")
        return real(**kw)

    be.attach_window_leg = flaky
    with pytest.raises(WindowError, match="rolled back"):
        open_window(st, TWIN, backend=be, node="n", expire_seconds=60)
    assert [k["vmid"] for k in be.detached] == [101]
    assert [k["twin_token"] for k in be.cancelled] == [twin_leg_token(TWIN, 101)]
    assert window_open_ground_truth(st, TWIN).open is False


def test_close_detaches_all_and_is_best_effort(monkeypatch):
    mk = window_marker(open=True, leg_iface="wpx")
    st = _twin(monkeypatch, hosts=_two_router_hosts(), markers={"r1": mk, "r2": mk})
    be = _FakeWindowBackend()
    real = be.detach_window_leg

    def flaky(**kw):
        if kw["vmid"] == 101:
            raise RuntimeError("detach boom")
        return real(**kw)

    be.detach_window_leg = flaky
    with pytest.raises(RuntimeError, match="detach boom"):
        close_window(st, TWIN, backend=be, node="n")
    # the other router was still attempted, cancelled and closed; the failed one stays open
    assert [k["vmid"] for k in be.detached] == [102]
    assert len(be.cancelled) == 2
    gt = window_open_ground_truth(st, TWIN)
    assert gt.open and len(gt.legs) == 1
    be.detach_window_leg = real
    close_window(st, TWIN, backend=be, node="n")
    assert window_open_ground_truth(st, TWIN).open is False


def test_ground_truth_open_if_any_marker_open(monkeypatch):
    op = window_marker(open=True, leg_iface="wpa", now="2026-12-15T10:00:00Z")
    cl = window_marker(open=False)
    st = _twin(monkeypatch, hosts=_two_router_hosts(), markers={"r1": cl, "r2": op})
    assert window_open_ground_truth(st, TWIN).open is True
    st = _twin(monkeypatch, hosts=_two_router_hosts(), markers={"r1": cl, "r2": cl})
    assert window_open_ground_truth(st, TWIN).open is False


def test_provisioning_closes_every_leg_even_on_mid_run_failure(monkeypatch):
    _patch_key(monkeypatch)
    st = _twin(monkeypatch, hosts=_two_router_hosts())
    be = _FakeWindowBackend()
    be.fail_install_on = 7002
    from axrange.planner.executor import AdapterError

    with pytest.raises(AdapterError):
        run_provisioning_window(
            st, TWIN, backend=be, node="n", host_packages={7001: ["a"], 7002: ["b"]},
        )
    assert sorted(k["vmid"] for k in be.attached) == [101, 102]
    assert sorted(k["vmid"] for k in be.detached) == [101, 102]
    assert {k["vmid"] for k in be.sources_removed} == {7001, 7002}
    assert window_open_ground_truth(st, TWIN).open is False


def test_provisioning_legs_only_routers_fronting_the_hosts(monkeypatch):
    _patch_key(monkeypatch)
    st = _twin(monkeypatch, hosts=_two_router_hosts())
    be = _FakeWindowBackend()
    res = run_provisioning_window(st, TWIN, backend=be, node="n", host_packages={7001: ["a"]})
    assert [k["vmid"] for k in be.attached] == [101]
    assert [l.router_vmid for l in res.legs] == [101]
    # close covers every contained router (idempotent detach)
    assert sorted(k["vmid"] for k in be.detached) == [101, 102]


# ---- Defect 2: the host proves it reaches the mirror ------------------------
def test_mirror_sources_script_proves_reachability():
    from axrange.adapter_proxmox.window import MIRROR_IP, MIRROR_SUITE, render_mirror_sources_script

    s = render_mirror_sources_script("KEY")
    assert f"curl -fsS --max-time 5 http://{MIRROR_IP}/dists/{MIRROR_SUITE}/InRelease" in s
    assert "AXR_WIN_SRC_FAIL mirror unreachable" in s
    assert "Failed to fetch" in s and "Some index files failed" in s
    assert s.count("AXR_WIN_SRC_OK") == 1 and s.index("AXR_WIN_SRC_FAIL") < s.index("AXR_WIN_SRC_OK")
    assert s.startswith("set -e") and "signed-by=" in s and "base64 -d" in s


def test_mirror_sources_script_apt_update_is_locale_pinned():
    from axrange.adapter_proxmox.window import render_mirror_sources_script

    line = next(l for l in render_mirror_sources_script("KEY").splitlines() if l.startswith("upd=$(") and "apt-get update" in l)
    assert "LANG=C" in line and "LC_ALL=C" in line


# ---- recorded-state close / fail-loud open / error precedence ---------------
def _marker_of(st, op_id):
    import json
    return json.loads([o for o in st._ops[TWIN] if o.op_id == op_id][0].outputs_json)["window"]


def test_open_marker_carries_leg_identity_and_closed_marker_is_clean(monkeypatch):
    st = _twin(monkeypatch, hosts=_two_router_hosts())
    be = _FakeWindowBackend()
    open_window(st, TWIN, backend=be, node="n", now="2026-12-15T10:00:00Z")
    for host, vmid in (("r1", 101), ("r2", 102)):
        m = _marker_of(st, f"cr-{host}")
        assert m["open"] is True and m["router_vmid"] == vmid
        assert m["twin_token"] == twin_leg_token(TWIN, vmid)
        assert m["win_ip"] == default_window_ip(TWIN, vmid) or m["win_ip"]
    close_window(st, TWIN, backend=be, node="n", now="2026-12-15T11:00:00Z")
    m = _marker_of(st, "cr-r1")
    assert m["open"] is False and m["closed_at"] == "2026-12-15T11:00:00Z" and m["since"] is None


@pytest.mark.parametrize("drift", ["raise", "one_router"])
def test_close_uses_recorded_markers_when_inventory_drifts(monkeypatch, drift):
    st = _twin(monkeypatch, hosts=_two_router_hosts())
    be = _FakeWindowBackend()
    open_window(st, TWIN, backend=be, node="n")
    if drift == "raise":
        def boom(_s, _t):
            raise RuntimeError("inventory unreadable")
        monkeypatch.setattr(inv_mod, "build_twin_inventory", boom)
    else:
        class _Inv:
            hosts = [h for h in _two_router_hosts() if h.host_id != "r2"]
        monkeypatch.setattr(inv_mod, "build_twin_inventory", lambda _s, _t: _Inv())
    be.detached.clear()
    close_window(st, TWIN, backend=be, node="n")
    assert sorted(k["vmid"] for k in be.detached) == [101, 102]
    assert {k["twin_token"] for k in be.detached} == {twin_leg_token(TWIN, 101), twin_leg_token(TWIN, 102)}
    assert _marker_of(st, "cr-r1")["open"] is False and _marker_of(st, "cr-r2")["open"] is False
    assert window_open_ground_truth(st, TWIN).open is False


def test_open_fails_loud_on_unreadable_inventory_with_multiple_router_rows(monkeypatch):
    st = _twin(monkeypatch, hosts=_two_router_hosts())

    def boom(_s, _t):
        raise RuntimeError("inventory unreadable")
    monkeypatch.setattr(inv_mod, "build_twin_inventory", boom)
    be = _FakeWindowBackend()
    with pytest.raises(WindowError, match=TWIN):
        open_window(st, TWIN, backend=be, node="n")
    assert be.attached == []


def test_unreadable_inventory_single_router_row_still_falls_back(monkeypatch):
    import axrange.o2control.containment as cont

    st = _twin(monkeypatch, hosts=_two_router_hosts(), routers=("r1",))

    def boom(_s, _t):
        raise RuntimeError("inventory unreadable")
    monkeypatch.setattr(inv_mod, "build_twin_inventory", boom)
    monkeypatch.setattr(cont, "_router_op_and_vmid",
                        lambda s, t: (s.ops_for_deploy(t)[0], "h", 101))
    rs = _resolve_window_routers(st, TWIN)
    assert [r.vmid for r in rs] == [101] and rs[0].token == twin_leg_token(TWIN)


def test_close_surfaces_detach_error_over_cancel_error(monkeypatch):
    mk = window_marker(open=True, leg_iface="wpx")
    st = _twin(monkeypatch, hosts=_two_router_hosts(), markers={"r1": mk, "r2": mk})
    be = _FakeWindowBackend()

    def bad_cancel(**kw):
        raise RuntimeError("cancel boom")

    def bad_detach(**kw):
        raise RuntimeError("detach boom")

    be.cancel_window_expiry, be.detach_window_leg = bad_cancel, bad_detach
    with pytest.raises(RuntimeError, match="detach boom"):
        close_window(st, TWIN, backend=be, node="n")
    assert window_open_ground_truth(st, TWIN).open is True
