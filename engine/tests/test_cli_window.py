"""`axrange te window open|close|status` CLI (D13, §8.6, cli.main.cmd_te_window).

Drives the handler through the real parser with a fake adapter backend (no
Proxmox/SSH), on a seeded twin. Mirrors the `te egress` CLI test idiom
(test_corp_twin_device_parity.py).
"""
from __future__ import annotations

import json

import pytest

from axrange.cli import main as climain
from axrange.cli.main import _build_parser as build_parser
from axrange.o2control.window import twin_leg_token, window_marker
from axrange.planner import StateStore
from axrange.planner.state import OpRow, OpStatus

TWIN = "corp-hq-trex-f513b88d"


def _row(deploy_id, op_id, name, scope, *, inputs=None, outputs=None):
    return OpRow(
        op_id=op_id, deploy_id=deploy_id, op_name=name, op_catalog_id="OP-X",
        kind="action", scope_json=json.dumps(scope),
        inputs_resolved_json=json.dumps(inputs or {}), inputs_from_outputs_json="{}",
        outputs_json=json.dumps(outputs) if outputs is not None else None,
        cleanup_strategy="redo", idempotency_class="infra",
        status=OpStatus.COMPLETED, started_at=0.0, completed_at=0.0,
    )


def _seed(db, *, window=None, ever_armed=False):
    store = StateStore(str(db))
    try:
        store.create_deploy(
            deploy_id=TWIN, scenario_id="corp-hq-trex", scenario_version=1,
            scenario_schema_version=1, plan_id=TWIN, ir_hash="h", placement={},
        )
        cr_out = {"configured": True, "egress_phase": "measure"}
        if window is not None:
            cr_out["window"] = window
        store.insert_ops(TWIN, [
            _row(TWIN, "op-clone", "clone-vm", {"host": "edge"}, outputs={"vmid": 4242}),
            _row(TWIN, "op-cr", "configure-router", {"host": "edge"},
                 inputs={"egress": {"phase": "measure"}}, outputs=cr_out),
        ])
        if ever_armed:
            store.create_deploy(
                deploy_id=f"exr-{TWIN}-dead", scenario_id=f"exr-{TWIN}-dead",
                scenario_version=None, scenario_schema_version=1,
                plan_id=f"exr-{TWIN}-dead", ir_hash="h", placement={}, tier="exr",
            )
            store.insert_ops(f"exr-{TWIN}-dead", [
                _row(f"exr-{TWIN}-dead", "ia", "install-agent", {"host": "ws01"},
                     inputs={"agent_kind": "adversary", "host_id": "ws01"}),
            ])
            store.mark_destroyed(f"exr-{TWIN}-dead")
    finally:
        store.close()


class _FakeBackend:
    def __init__(self):
        self.attached, self.detached, self.scheduled, self.cancelled = [], [], [], []
        self.sources_installed, self.packages_installed, self.sources_removed = [], [], []

    def attach_window_leg(self, **kw):
        self.attached.append(kw)
        from axrange.adapter_proxmox.window import window_iface
        return {"win_nic": "net3", "win_iface": window_iface(kw["twin_token"]),
                "win_ip": kw["win_ip"], "win_bridge": "axprov0"}

    def detach_window_leg(self, **kw):
        self.detached.append(kw)
        return "removed"

    def schedule_window_expiry(self, **kw):
        self.scheduled.append(kw)
        return "scheduled"

    def cancel_window_expiry(self, **kw):
        self.cancelled.append(kw)
        return "cancelled"

    def install_mirror_sources(self, **kw):
        self.sources_installed.append(kw)
        return "installed"

    def install_packages(self, **kw):
        self.packages_installed.append(kw)
        return "installed"

    def remove_mirror_sources(self, **kw):
        self.sources_removed.append(kw)
        return "removed"


def _args(*argv):
    return build_parser().parse_args(["te", "window", *argv])


def _window(db):
    store = StateStore(str(db))
    try:
        from axrange.o2control.window import window_open_ground_truth
        return window_open_ground_truth(store, TWIN)
    finally:
        store.close()


# ---- status -----------------------------------------------------------------
def test_status_on_fresh_twin(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db)
    rc = climain.cmd_te_window(_args("status", TWIN, "--db", str(db)))
    assert rc == 0
    out = capsys.readouterr().out
    assert "window=closed" in out and "armed_now=False" in out and "ever_armed=False" in out


def test_status_json(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db, window=window_marker(open=True, leg_iface="wpx", now="2026-12-10T12:00:00Z"))
    rc = climain.cmd_te_window(_args("status", TWIN, "--db", str(db), "--json"))
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["window"]["open"] is True and data["deploy_id"] == TWIN


def test_status_flags_ever_armed(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db, ever_armed=True)
    climain.cmd_te_window(_args("status", TWIN, "--db", str(db)))
    out = capsys.readouterr().out
    assert "ever_armed=True" in out and "redeployed fresh" in out


# ---- open -------------------------------------------------------------------
def test_open_attaches_and_records(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db)
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("open", TWIN, "--db", str(db), "--node", "dev45"), backend=be,
    )
    assert rc == 0
    assert len(be.attached) == 1 and be.attached[0]["vmid"] == 4242
    assert len(be.scheduled) == 1 and be.scheduled[0]["seconds"] == 3600  # default expiry
    out = capsys.readouterr().out
    assert "up on axprov0" in out and "expires" in out
    assert _window(db).open is True


def test_open_no_expiry_with_seconds_zero(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db)
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("open", TWIN, "--db", str(db), "--node", "dev45", "--seconds", "0"), backend=be,
    )
    assert rc == 0 and be.scheduled == []
    assert "NO auto-expiry" in capsys.readouterr().out


def test_open_refused_on_ever_armed_twin(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db, ever_armed=True)
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("open", TWIN, "--db", str(db), "--node", "dev45"), backend=be,
    )
    assert rc == 1
    assert be.attached == []  # gate fired, nothing attached
    assert "armed before" in capsys.readouterr().err


def test_open_json(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db)
    rc = climain.cmd_te_window(
        _args("open", TWIN, "--db", str(db), "--node", "dev45", "--json"), backend=_FakeBackend(),
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["opened"] is True and data["win_nic"] == "net3"


# ---- close ------------------------------------------------------------------
def test_close_detaches_and_cancels(tmp_path, capsys):
    db = tmp_path / "state.db"
    _seed(db, window=window_marker(open=True, leg_iface="wpx"))
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("close", TWIN, "--db", str(db), "--node", "dev45"), backend=be,
    )
    assert rc == 0
    assert len(be.detached) == 1 and len(be.cancelled) == 1
    assert be.cancelled[0]["twin_token"] == twin_leg_token(TWIN)
    assert "leg detached" in capsys.readouterr().out
    assert _window(db).open is False


# ---- provision --------------------------------------------------------------
def _patch_key(monkeypatch):
    import axrange.adapter_proxmox.window as aw

    monkeypatch.setattr(aw, "load_mirror_keyring_b64", lambda *_a, **_k: "KEYRING-B64")


def test_provision_runs_full_cycle(tmp_path, capsys, monkeypatch):
    db = tmp_path / "state.db"
    _seed(db)
    _patch_key(monkeypatch)
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("provision", TWIN, "--host", "4242=dnsutils,curl",
              "--db", str(db), "--node", "dev45"),
        backend=be,
    )
    assert rc == 0
    # the full cycle ran: leg attached + detached, source pinned + removed, pkgs installed
    assert len(be.attached) == 1 and len(be.detached) == 1
    assert [k["vmid"] for k in be.sources_installed] == [4242]
    assert be.packages_installed[0]["packages"] == ["dnsutils", "curl"]
    assert [k["vmid"] for k in be.sources_removed] == [4242]
    assert "window closed" in capsys.readouterr().out
    assert _window(db).open is False


def test_provision_dry_run_opens_nothing(tmp_path, capsys, monkeypatch):
    db = tmp_path / "state.db"
    _seed(db)
    _patch_key(monkeypatch)
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("provision", TWIN, "--host", "4242=dnsutils", "--dry-run",
              "--db", str(db), "--node", "dev45"),
        backend=be,
    )
    assert rc == 0
    assert be.attached == [] and be.packages_installed == []  # nothing opened/installed
    assert "dry-run" in capsys.readouterr().out


def test_provision_requires_packages_or_host(tmp_path, capsys, monkeypatch):
    db = tmp_path / "state.db"
    _seed(db)
    _patch_key(monkeypatch)
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("provision", TWIN, "--db", str(db), "--node", "dev45"), backend=be,
    )
    assert rc == 2
    assert be.attached == []
    assert "needs --packages" in capsys.readouterr().err


def test_provision_unknown_host_is_loud(tmp_path, capsys, monkeypatch):
    db = tmp_path / "state.db"
    _seed(db)
    _patch_key(monkeypatch)
    be = _FakeBackend()
    rc = climain.cmd_te_window(
        _args("provision", TWIN, "--host", "nope=dnsutils",
              "--db", str(db), "--node", "dev45"),
        backend=be,
    )
    assert rc == 2
    assert be.attached == []  # refused before any window opened


# ---- resolution / errors ----------------------------------------------------
def test_missing_db(tmp_path, capsys):
    rc = climain.cmd_te_window(_args("status", TWIN, "--db", str(tmp_path / "none.db")))
    assert rc == 2
    assert "no state DB" in capsys.readouterr().err
