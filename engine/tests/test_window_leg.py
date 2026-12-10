"""The D13 provisioning-window leg render + helpers
(docs/design/twin-egress-containment.md §8.6, adapter_proxmox/window.py).

Pure-render, no Proxmox -- the same test posture as the C2 legs. Asserts the
shell the gated orchestrator runs: the leg comes up on `axprov0`, refuses a
conflicting address, pins apt to the signed mirror, and tears both down.
"""
from __future__ import annotations

import base64

from axrange.adapter_proxmox import window
from axrange.adapter_proxmox.c2 import free_nic_index, nic_on_bridge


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
