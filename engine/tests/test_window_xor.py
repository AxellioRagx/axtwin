"""The D13 window<->arm XOR interlock
(docs/design/twin-egress-containment.md §8.6, o2control/window.py).

Pure, state-derived, fail-closed -- tested against a small fake StateStore that
implements just the surface the gates read (`deploys_matching`,
`ops_for_deploy`, `acquire_lease`/`release_lease`). The op rows mimic `OpRow`
(JSON-column attrs, no `.scope`) so `planner.opview.op_fields` reads them the
way it reads real persisted rows.
"""
from __future__ import annotations

import json

import pytest

from axrange.o2control.window import (
    WindowError,
    arm_gate,
    armed_ground_truth,
    close_window,
    data_plane_vmids,
    default_window_ip,
    open_window,
    run_provisioning_window,
    twin_leg_token,
    window_marker,
    window_open_ground_truth,
    window_open_gate,
    xor_lock,
    xor_scenario_id,
)

TWIN = "corp-hq-trex-f513b88d"


# ---- fakes ------------------------------------------------------------------
class _Status:
    def __init__(self, value):
        self.value = value


class _OpRow:
    """Mimics planner.state.OpRow: JSON-encoded columns, no `.scope` attr (so
    op_fields takes the persisted-row branch and reads outputs)."""

    def __init__(self, op_name, *, inputs=None, outputs=None, scope=None,
                 op_id=None, status="completed"):
        self.op_name = op_name
        self.op_id = op_id or f"{op_name}-op"
        self.status = _Status(status)
        self.scope_json = json.dumps(scope or {})
        self.inputs_resolved_json = json.dumps(inputs or {})
        self.outputs_json = json.dumps(outputs) if outputs is not None else None


class _Deploy:
    def __init__(self, deploy_id, tier, status, plan_id):
        self.deploy_id = deploy_id
        self.tier = tier
        self.status = _Status(status)
        self.plan_id = plan_id


class _FakeStore:
    def __init__(self):
        self._deploys: list[_Deploy] = []
        self._ops: dict[str, list[_OpRow]] = {}
        self._leases: dict[str, str] = {}

    def add_deploy(self, deploy_id, tier, status, plan_id, ops):
        self._deploys.append(_Deploy(deploy_id, tier, status, plan_id))
        self._ops[deploy_id] = ops

    def deploys_matching(self, *, tier=None, plan_id_prefix=None, exclude_destroyed=False):
        out = []
        for d in self._deploys:
            if tier is not None and d.tier != tier:
                continue
            if plan_id_prefix is not None and not d.plan_id.startswith(plan_id_prefix):
                continue
            if exclude_destroyed and d.status.value == "destroyed":
                continue
            out.append(d)
        return out

    def ops_for_deploy(self, deploy_id):
        return self._ops.get(deploy_id, [])

    def get_deploy(self, deploy_id):
        for d in self._deploys:
            if d.deploy_id == deploy_id:
                return d
        return None

    def merge_op_outputs(self, deploy_id, op_id, patch):
        for op in self._ops.get(deploy_id, []):
            if getattr(op, "op_id", None) == op_id:
                cur = json.loads(op.outputs_json) if op.outputs_json else {}
                cur.update(patch)
                op.outputs_json = json.dumps(cur)
                return True
        return False

    # lease surface for xor_lock
    def acquire_lease(self, scenario_id, deploy_id, *, ttl_s=300.0, **_k):
        from axrange.planner.state import LeaseResult

        held = self._leases.get(scenario_id)
        if held is not None and held != deploy_id:
            return LeaseResult(acquired=False, held_by_deploy_id=held, expires_at=0)
        self._leases[scenario_id] = deploy_id
        return LeaseResult(acquired=True, held_by_deploy_id=deploy_id, expires_at=ttl_s)

    def release_lease(self, scenario_id, deploy_id):
        if self._leases.get(scenario_id) == deploy_id:
            del self._leases[scenario_id]


def _adversary_op(host="ws01"):
    return _OpRow("install-agent", inputs={"agent_kind": "adversary", "host_id": host})


def _benign_op():
    return _OpRow("deploy-behavior-agent", inputs={"host_id": "attacker"})


def _router_op(window=None, host="edge"):
    out = {}
    if window is not None:
        out["window"] = window
    return _OpRow(
        "configure-router", inputs={"egress": {"phase": "measure"}},
        outputs=out, scope={"host": host}, op_id="cr-op",
    )


def _clone_op(vmid=5551, host="edge"):
    return _OpRow("clone-vm", outputs={"vmid": vmid}, scope={"host": host}, op_id="clone-op")


def _add_twin_with_router(st, *, twin=TWIN, vmid=5551, window=None):
    """A `te` twin whose configure-router row carries an egress posture (so
    `_router_op_and_vmid` resolves) and a clone-vm row with the router vmid."""
    st.add_deploy(twin, "te", "completed", twin, [_router_op(window=window), _clone_op(vmid=vmid)])


class _FakeWindowBackend:
    """Records attach/detach; stands in for RestBackend's window methods."""

    def __init__(self):
        self.attached = []
        self.detached = []
        self.scheduled = []
        self.cancelled = []
        self.sources_installed = []
        self.packages_installed = []
        self.sources_removed = []
        self.fail_install_on = None  # vmid whose install_packages raises

    def install_mirror_sources(self, **kw):
        self.sources_installed.append(kw)
        return "installed"

    def install_packages(self, **kw):
        self.packages_installed.append(kw)
        if self.fail_install_on is not None and kw.get("vmid") == self.fail_install_on:
            from axrange.planner.executor import AdapterError

            raise AdapterError("apt boom", error_class="apt-install-failed")
        return "installed"

    def remove_mirror_sources(self, **kw):
        self.sources_removed.append(kw)
        return "removed"

    def attach_window_leg(self, **kw):
        self.attached.append(kw)
        from axrange.adapter_proxmox.window import window_iface
        return {
            "win_nic": "net3", "win_iface": window_iface(kw["twin_token"]),
            "win_ip": kw["win_ip"], "win_bridge": "axprov0",
        }

    def detach_window_leg(self, **kw):
        self.detached.append(kw)
        return "removed"

    def schedule_window_expiry(self, **kw):
        self.scheduled.append(kw)
        return "scheduled"

    def cancel_window_expiry(self, **kw):
        self.cancelled.append(kw)
        return "cancelled"


# ---- armed ground truth -----------------------------------------------------
def test_unarmed_twin_has_no_plants():
    st = _FakeStore()
    a = armed_ground_truth(st, TWIN)
    assert not a.armed_now and not a.ever_armed


def test_live_adversary_run_is_armed_now_and_ever():
    st = _FakeStore()
    st.add_deploy(f"exr-{TWIN}-aa11", "exr", "completed", f"exr-{TWIN}-aa11", [_adversary_op()])
    a = armed_ground_truth(st, TWIN)
    assert a.armed_now and a.ever_armed
    assert a.live_plants == [f"exr-{TWIN}-aa11"]


def test_destroyed_adversary_run_is_ever_but_not_now():
    st = _FakeStore()
    st.add_deploy(f"exr-{TWIN}-bb22", "exr", "destroyed", f"exr-{TWIN}-bb22", [_adversary_op()])
    a = armed_ground_truth(st, TWIN)
    assert not a.armed_now
    assert a.ever_armed
    assert a.past_plants == [f"exr-{TWIN}-bb22"]


def test_activity_only_exr_is_not_armed():
    """An exr run with only activity ops (no adversary plant) never arms."""
    st = _FakeStore()
    st.add_deploy(f"exr-{TWIN}-cc33", "exr", "completed", f"exr-{TWIN}-cc33", [_benign_op()])
    a = armed_ground_truth(st, TWIN)
    assert not a.armed_now and not a.ever_armed


def test_armed_scan_is_twin_scoped():
    """A different twin's adversary run must not mark this twin armed."""
    st = _FakeStore()
    st.add_deploy("exr-other-dd44", "exr", "completed", "exr-other-dd44", [_adversary_op()])
    a = armed_ground_truth(st, TWIN)
    assert not a.ever_armed


# ---- window ground truth ----------------------------------------------------
def test_window_closed_when_no_router():
    st = _FakeStore()
    assert window_open_ground_truth(st, TWIN).open is False


def test_window_open_marker_read_back():
    st = _FakeStore()
    marker = window_marker(open=True, leg_iface="wp07f5f5", now="2026-12-10T12:00:00Z")
    st.add_deploy(TWIN, "te", "completed", TWIN, [_router_op(window=marker)])
    w = window_open_ground_truth(st, TWIN)
    assert w.open and w.leg_iface == "wp07f5f5" and w.since == "2026-12-10T12:00:00Z"


def test_closed_marker_reads_closed():
    st = _FakeStore()
    marker = window_marker(open=False, now="2026-12-10T13:00:00Z")
    st.add_deploy(TWIN, "te", "completed", TWIN, [_router_op(window=marker)])
    assert window_open_ground_truth(st, TWIN).open is False


# ---- window_open_gate (fresh-twin-only lifecycle) ---------------------------
def test_window_opens_on_fresh_twin():
    st = _FakeStore()
    st.add_deploy(TWIN, "te", "completed", TWIN, [_router_op()])
    v = window_open_gate(st, TWIN)
    assert v.allowed


def test_window_refused_while_armed_now():
    st = _FakeStore()
    st.add_deploy(f"exr-{TWIN}-aa11", "exr", "completed", f"exr-{TWIN}-aa11", [_adversary_op()])
    v = window_open_gate(st, TWIN)
    assert not v.allowed
    assert "ARMED now" in v.why


def test_window_refused_on_ever_armed_twin():
    """The lifecycle rule: even after the adversary run is destroyed, the twin
    is contaminated and may never host a window again."""
    st = _FakeStore()
    st.add_deploy(f"exr-{TWIN}-bb22", "exr", "destroyed", f"exr-{TWIN}-bb22", [_adversary_op()])
    v = window_open_gate(st, TWIN)
    assert not v.allowed
    assert "armed before" in v.why
    assert "redeployed fresh" in v.why


def test_window_gate_fails_closed_on_unreadable_state():
    class _Boom(_FakeStore):
        def deploys_matching(self, **_k):
            raise RuntimeError("db gone")

    v = window_open_gate(_Boom(), TWIN)
    assert not v.allowed
    assert "could not read" in v.why


# ---- arm_gate ---------------------------------------------------------------
def test_arm_allowed_when_contained_and_no_window():
    st = _FakeStore()
    st.add_deploy(TWIN, "te", "completed", TWIN, [_router_op()])
    v = arm_gate(st, TWIN, egress_contained=True)
    assert v.allowed


def test_arm_refused_while_window_open():
    st = _FakeStore()
    marker = window_marker(open=True, leg_iface="wp07f5f5")
    st.add_deploy(TWIN, "te", "completed", TWIN, [_router_op(window=marker)])
    v = arm_gate(st, TWIN, egress_contained=True)
    assert not v.allowed
    assert "window is OPEN" in v.why


def test_arm_refused_when_not_contained():
    st = _FakeStore()
    st.add_deploy(TWIN, "te", "completed", TWIN, [_router_op()])
    v = arm_gate(st, TWIN, egress_contained=False)
    assert not v.allowed
    assert "measure" in v.why


def test_arm_refused_when_window_open_takes_priority_over_containment():
    """Window-open is checked first: both halves bad still refuses (fail closed)."""
    st = _FakeStore()
    marker = window_marker(open=True, leg_iface="wp07f5f5")
    st.add_deploy(TWIN, "te", "completed", TWIN, [_router_op(window=marker)])
    v = arm_gate(st, TWIN, egress_contained=False)
    assert not v.allowed


# ---- xor_lock ---------------------------------------------------------------
def test_xor_lock_serializes_transitions():
    st = _FakeStore()
    with xor_lock(st, TWIN, "opener-1"):
        # A second transition for the same twin is refused while held.
        with pytest.raises(WindowError, match="in progress"):
            with xor_lock(st, TWIN, "armer-2"):
                pass
    # Released on exit: the next transition acquires cleanly.
    with xor_lock(st, TWIN, "armer-2"):
        pass


def test_xor_lock_released_on_body_exception():
    st = _FakeStore()
    with pytest.raises(ValueError):
        with xor_lock(st, TWIN, "opener-1"):
            raise ValueError("boom")
    assert xor_scenario_id(TWIN) not in st._leases


def test_xor_lock_is_twin_scoped():
    """Two different twins never block each other."""
    st = _FakeStore()
    with xor_lock(st, TWIN, "opener-1"):
        with xor_lock(st, "other-twin", "opener-2"):
            pass


# ---- deterministic leg naming / addressing ----------------------------------
def test_leg_token_is_stable_and_short():
    t = twin_leg_token(TWIN)
    assert t == twin_leg_token(TWIN) and len(t) == 8
    from axrange.adapter_proxmox.window import window_iface
    assert len(window_iface(t)) <= 15


def test_default_window_ip_in_subnet_and_not_mirror():
    import ipaddress
    ip = ipaddress.ip_address(default_window_ip(TWIN))
    assert ip in ipaddress.ip_network("10.255.244.0/24")
    assert str(ip) not in ("10.255.244.0", "10.255.244.1", "10.255.244.10", "10.255.244.255")
    assert default_window_ip(TWIN) == default_window_ip(TWIN)  # deterministic


# ---- open_window / close_window orchestration -------------------------------
def test_open_window_attaches_and_records_marker():
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    res = open_window(st, TWIN, backend=be, node="dev45", now="2026-12-10T12:00:00Z")
    # attached to the resolved router vmid, on the pinned provisioning subnet
    assert len(be.attached) == 1
    assert be.attached[0]["vmid"] == 5551
    assert be.attached[0]["win_ip"] == default_window_ip(TWIN)
    assert res.leg_iface.startswith("wp")
    # marker now reads open via the real ground-truth reader
    w = window_open_ground_truth(st, TWIN)
    assert w.open and w.leg_iface == res.leg_iface and w.since == "2026-12-10T12:00:00Z"


def test_open_window_refused_on_ever_armed_twin_without_attaching():
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    # a destroyed adversary run: contaminated, window must be refused
    st.add_deploy(f"exr-{TWIN}-bb22", "exr", "destroyed", f"exr-{TWIN}-bb22", [_adversary_op()])
    be = _FakeWindowBackend()
    with pytest.raises(WindowError, match="armed before"):
        open_window(st, TWIN, backend=be, node="dev45")
    assert be.attached == []  # the gate fired BEFORE any qm set
    assert window_open_ground_truth(st, TWIN).open is False  # no marker written


def test_open_window_refused_without_router():
    st = _FakeStore()
    st.add_deploy(TWIN, "te", "completed", TWIN, [])  # no configure-router row
    be = _FakeWindowBackend()
    with pytest.raises(WindowError):
        open_window(st, TWIN, backend=be, node="dev45")
    assert be.attached == []


def test_close_window_detaches_and_marks_closed():
    st = _FakeStore()
    marker = window_marker(open=True, leg_iface="wpabc", now="2026-12-10T12:00:00Z")
    _add_twin_with_router(st, vmid=5551, window=marker)
    assert window_open_ground_truth(st, TWIN).open is True
    be = _FakeWindowBackend()
    status = close_window(st, TWIN, backend=be, node="dev45", now="2026-12-10T13:00:00Z")
    assert status == "removed"
    assert be.detached[0]["vmid"] == 5551
    assert window_open_ground_truth(st, TWIN).open is False


def test_open_then_arm_is_refused_end_to_end():
    """The XOR, exercised through the real readers: once a window is open (via
    open_window), arm_gate refuses on the recorded marker."""
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    open_window(st, TWIN, backend=be, node="dev45")
    v = arm_gate(st, TWIN, egress_contained=True)
    assert not v.allowed and "window is OPEN" in v.why


# ---- hypervisor-side expiry wiring ------------------------------------------
def test_open_window_arms_expiry_and_records_deadline():
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    res = open_window(
        st, TWIN, backend=be, node="dev45", expire_seconds=3600, now="2026-12-10T12:00:00Z",
    )
    assert len(be.scheduled) == 1
    assert be.scheduled[0]["vmid"] == 5551 and be.scheduled[0]["seconds"] == 3600
    assert be.scheduled[0]["nic"] == "net3"
    # the operator-facing deadline is recorded on the marker, 1h out
    assert res.expires_at == "2026-12-10T13:00:00Z"
    assert window_open_ground_truth(st, TWIN).expires_at == "2026-12-10T13:00:00Z"


def test_open_window_without_expire_seconds_arms_no_timer():
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    open_window(st, TWIN, backend=be, node="dev45")
    assert be.scheduled == []


def test_close_window_cancels_pending_expiry():
    st = _FakeStore()
    marker = window_marker(open=True, leg_iface="wpabc")
    _add_twin_with_router(st, vmid=5551, window=marker)
    be = _FakeWindowBackend()
    close_window(st, TWIN, backend=be, node="dev45")
    assert len(be.cancelled) == 1 and be.cancelled[0]["twin_token"] == twin_leg_token(TWIN)
    assert be.detached[0]["vmid"] == 5551


# ---- data-plane host enumeration --------------------------------------------
def test_data_plane_vmids_excludes_routers_and_sinks(monkeypatch):
    import axrange.planner.inventory as inv_mod

    class _H:
        def __init__(self, vmid, kind=None, role=None, role_baseline=None):
            self.vmid, self.kind, self.role, self.role_baseline = vmid, kind, role, role_baseline

    class _Inv:
        hosts = [
            _H(10, kind="router", role="edge"),
            _H(11, role="internet-sink-1"),
            _H(12, role_baseline="sink"),
            _H(13, role="file-server"),
            _H(14, role="ws"),
            _H(None, role="ws"),              # no recorded vmid -> skipped
        ]

    monkeypatch.setattr(inv_mod, "build_twin_inventory", lambda _s, _t: _Inv())
    assert data_plane_vmids(_FakeStore(), TWIN) == [13, 14]


# ---- run_provisioning_window: the full XOR-safe cycle -----------------------
def _patch_key(monkeypatch, *, raises=False):
    import axrange.adapter_proxmox.window as aw

    def _load(_path=None, **_k):
        if raises:
            raise aw.MirrorKeyError("no key here")
        return "KEYRING-B64"

    monkeypatch.setattr(aw, "load_mirror_keyring_b64", _load)


def test_run_provisioning_window_pins_installs_then_removes_and_closes(monkeypatch):
    _patch_key(monkeypatch)
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    res = run_provisioning_window(
        st, TWIN, backend=be, node="dev45",
        host_packages={7001: ["bind9", "nginx"], 7002: []}, expire_seconds=900,
    )
    # window opened (leg attached) and then CLOSED
    assert len(be.attached) == 1
    assert len(be.detached) == 1 and res.closed == "removed"
    # every data-plane VM got the apt pin; only the one with packages installed
    assert {k["vmid"] for k in be.sources_installed} == {7001, 7002}
    assert [k["vmid"] for k in be.packages_installed] == [7001]
    assert be.packages_installed[0]["packages"] == ["bind9", "nginx"]
    # the pin was removed from every touched VM
    assert {k["vmid"] for k in be.sources_removed} == {7001, 7002}
    # the recorded marker is closed again
    assert window_open_ground_truth(st, TWIN).open is False


def test_run_provisioning_window_closes_even_when_an_install_fails(monkeypatch):
    _patch_key(monkeypatch)
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    be.fail_install_on = 7001
    from axrange.planner.executor import AdapterError

    with pytest.raises(AdapterError):
        run_provisioning_window(
            st, TWIN, backend=be, node="dev45",
            host_packages={7001: ["bind9"]},
        )
    # the SAFETY INVARIANT: the window still closed and the pin was removed
    assert len(be.detached) == 1
    assert {k["vmid"] for k in be.sources_removed} == {7001}
    assert window_open_ground_truth(st, TWIN).open is False


def test_run_provisioning_window_reads_key_before_opening(monkeypatch):
    _patch_key(monkeypatch, raises=True)
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    import axrange.adapter_proxmox.window as aw

    with pytest.raises(aw.MirrorKeyError):
        run_provisioning_window(
            st, TWIN, backend=be, node="dev45", host_packages={7001: ["bind9"]},
        )
    assert be.attached == []  # the twin stayed fully contained -- nothing opened


def test_run_provisioning_window_refuses_with_no_hosts(monkeypatch):
    _patch_key(monkeypatch)
    st = _FakeStore()
    _add_twin_with_router(st, vmid=5551)
    be = _FakeWindowBackend()
    with pytest.raises(WindowError):
        run_provisioning_window(st, TWIN, backend=be, node="dev45", host_packages={})
    assert be.attached == []
