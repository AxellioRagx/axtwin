"""The D13 provisioning-window leg render + helpers
(docs/design/twin-egress-containment.md §8.6, adapter_proxmox/window.py).

Pure-render, no Proxmox -- the same test posture as the C2 legs. Asserts the
shell the gated orchestrator runs: the leg comes up on `axprov0`, refuses a
conflicting address, pins apt to the signed mirror, and tears both down.
"""
from __future__ import annotations

import base64

import pytest

from axrange.adapter_proxmox import window
from axrange.adapter_proxmox.c2 import free_nic_index, nic_on_bridge
from axrange.adapter_proxmox.config import AdapterConfig
from axrange.adapter_proxmox.rest import RestBackend
from axrange.planner.executor import AdapterError


# ---- iface + path naming ----------------------------------------------------
def test_window_iface_prefixed_and_capped():
    assert window.window_iface("07f5f5") == "wp07f5f5"
    # IFNAMSIZ cap (<= 15 chars), same as c2_iface.
    assert len(window.window_iface("x" * 40)) <= 15


def test_netplan_path_is_per_twin():
    assert window.window_netplan_path("07f5f5") == "/etc/netplan/62-axr-window-07f5f5.yaml"
    assert window.window_netplan_path("a") != window.window_netplan_path("b")


# ---- the router leg script --------------------------------------------------
def test_leg_script_brings_up_axprov_addr_and_proves_mirror():
    s = window.render_window_leg_script(
        twin_token="07f5f5", mac="02:aa:bb:cc:dd:ee",
        win_ip="10.255.244.20", prefix=24,
    )
    assert "wp07f5f5" in s
    assert "10.255.244.20/24" in s
    assert 'match: {macaddress: "02:aa:bb:cc:dd:ee"}' in s
    # Proves reach to the mirror's signed index before returning OK.
    assert f"http://{window.MIRROR_IP}/dists/{window.MIRROR_SUITE}/InRelease" in s
    assert "AXR_WIN_OK" in s
    assert "AXR_WIN_CONFLICT" in s
    assert "AXR_WIN_FAIL" in s


def test_leg_script_has_no_default_route():
    """The leg carries only the connected axprov0 route -- never a default
    route (pinning egress to the mirror is the egress engine's job)."""
    s = window.render_window_leg_script(
        twin_token="t1", mac="02:1:2:3:4:5", win_ip="10.255.244.21", prefix=24,
    )
    assert "to: default" not in s
    assert "routes:" not in s


def test_leg_script_refuses_conflicting_holder():
    s = window.render_window_leg_script(
        twin_token="t1", mac="02:1:2:3:4:5", win_ip="10.255.244.21", prefix=24,
    )
    # The conflict probe excludes the leg's own iface and bails before writing.
    assert "AXR_WIN_CONFLICT" in s
    assert "grep -vx" in s


def test_unleg_script_is_idempotent_teardown():
    s = window.render_window_unleg_script("07f5f5")
    assert "rm -f /etc/netplan/62-axr-window-07f5f5.yaml" in s
    assert "ip -4 addr flush dev wp07f5f5" in s
    assert "AXR_WIN_GONE" in s


# ---- the twin-side apt pin --------------------------------------------------
def test_sources_script_drops_signed_source_and_verifies():
    key_b64 = base64.b64encode(b"BINARY-KEYRING-BYTES").decode()
    s = window.render_mirror_sources_script(key_b64)
    assert key_b64 in s
    assert "base64 -d > /etc/apt/keyrings/axr-lab-mirror.gpg" in s
    assert f"signed-by={window.MIRROR_KEYRING}" in s
    assert f"http://{window.MIRROR_IP}/ {window.MIRROR_SUITE} {window.MIRROR_COMPONENT}" in s
    # apt-get update is the signature proof; it runs before OK.
    assert "apt-get update" in s
    assert "AXR_WIN_SRC_OK" in s


def test_sources_teardown_removes_key_and_list():
    s = window.render_mirror_sources_teardown_script()
    assert window.MIRROR_SOURCES_LIST in s
    assert window.MIRROR_KEYRING in s
    assert "AXR_WIN_SRC_GONE" in s


# ---- reused NIC helpers (LES-037: shared with c2.py) ------------------------
def test_free_nic_index_skips_used():
    cfg = {"net0": "virtio=..,bridge=axlab0", "net1": "virtio=..,bridge=tev1234"}
    assert free_nic_index(cfg) == 2


def test_nic_on_bridge_finds_axprov_leg():
    cfg = {"net0": "virtio=A,bridge=axlab0", "net3": "virtio=B,bridge=axprov0"}
    assert nic_on_bridge(cfg, "axprov0") == "net3"
    assert nic_on_bridge(cfg, "vmbr0") is None


# ---- live RestBackend.attach_window_leg / detach_window_leg -----------------
class _ExecRes:
    def __init__(self, exit_code=0, stdout="", stderr=""):
        self.exit_code, self.stdout, self.stderr = exit_code, stdout, stderr


class _FakeGA:
    """Stands in for GuestAgent: returns a scripted exec result."""

    _result = _ExecRes(0, "AXR_WIN_OK\n")

    def __init__(self, _client, _node, **_k):
        pass

    def wait_ready(self, *_a, **_k):
        return None

    def exec(self, _vmid, _argv, timeout_s=0):
        return type(self)._result


class _FakeClient:
    """Records PUTs; GET returns a VM config with only net0 (so the leg takes
    a fresh index), then whatever was PUT."""

    def __init__(self):
        self.cfg = {"net0": "virtio=02:00:00:00:00:01,bridge=axlab0"}
        self.calls = []

    def request(self, method, path, *, params=None, body=None):
        self.calls.append((method, path, body))
        if method == "GET":
            return dict(self.cfg)
        if method == "PUT" and body:
            if "delete" in body:
                self.cfg.pop(body["delete"], None)
            else:
                self.cfg.update(body)
        return {}

    def wait_task(self, *a, **k):
        return None


def _backend_with_ga(monkeypatch, result):
    import axrange.adapter_proxmox.guest_agent as ga_mod

    _FakeGA._result = result
    monkeypatch.setattr(ga_mod, "GuestAgent", _FakeGA)
    client = _FakeClient()
    return RestBackend(AdapterConfig(), client=client), client


def test_attach_window_leg_puts_nic_on_axprov_and_parses_ok(monkeypatch):
    backend, client = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"))
    out = backend.attach_window_leg(
        node="dev45", vmid=5551, twin_token="abc12345",
        win_ip="10.255.244.20", prefix=24, plan_id="p1",
    )
    puts = [c for c in client.calls if c[0] == "PUT"]
    assert puts, "the leg NIC was never PUT"
    # the fresh NIC landed on axprov0 (net1, the first free index), firewall off
    assert any("bridge=axprov0" in str(b) and "firewall=0" in str(b) for _, _, b in puts)
    assert out["win_bridge"] == "axprov0"
    assert out["win_iface"] == "wpabc12345"


def test_attach_window_leg_refuses_non_axprov_bridge(monkeypatch):
    backend, client = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"))
    with pytest.raises(AdapterError) as ei:
        backend.attach_window_leg(
            node="dev45", vmid=5551, twin_token="abc12345", win_ip="10.255.244.20",
            prefix=24, plan_id="p1", bridge="vmbr0",
        )
    assert ei.value.error_class == "containment-violation"
    assert not [c for c in client.calls if c[0] == "PUT"]  # nothing attached


def test_attach_window_leg_conflict_is_loud(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_CONFLICT wpother\n"))
    with pytest.raises(AdapterError) as ei:
        backend.attach_window_leg(
            node="dev45", vmid=5551, twin_token="abc12345",
            win_ip="10.255.244.20", prefix=24, plan_id="p1",
        )
    assert ei.value.error_class == "address-conflict"


def test_attach_window_leg_failure_is_loud(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(1, "", "AXR_WIN_FAIL no addr\n"))
    with pytest.raises(AdapterError) as ei:
        backend.attach_window_leg(
            node="dev45", vmid=5551, twin_token="abc12345",
            win_ip="10.255.244.20", prefix=24, plan_id="p1",
        )
    assert ei.value.error_class == "window-config-failed"


def test_detach_window_leg_removes_nic_when_present(monkeypatch):
    backend, client = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_GONE\n"))
    client.cfg["net1"] = "virtio=02:00:00:00:00:02,bridge=axprov0"
    status = backend.detach_window_leg(node="dev45", vmid=5551, twin_token="abc12345")
    assert status == "removed"
    assert any(c[0] == "PUT" and c[2] == {"delete": "net1"} for c in client.calls)


def test_detach_window_leg_absent_is_noop(monkeypatch):
    backend, client = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_GONE\n"))
    status = backend.detach_window_leg(node="dev45", vmid=5551, twin_token="abc12345")
    assert status == "absent"
    assert not [c for c in client.calls if c[0] == "PUT"]
