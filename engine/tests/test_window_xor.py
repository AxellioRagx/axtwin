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

    def __init__(self, op_name, *, inputs=None, outputs=None, scope=None):
        self.op_name = op_name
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


def _router_op(window=None):
    out = {}
    if window is not None:
        out["window"] = window
    return _OpRow("configure-router", inputs={"egress": {"phase": "measure"}}, outputs=out)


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
