"""The D13 provisioning-window leg render + helpers
(docs/design/twin-egress-containment.md §8.6, adapter_proxmox/window.py).

Pure-render, no Proxmox -- the same test posture as the C2 legs. Asserts the
shell the gated orchestrator runs: the leg comes up on `axprov0`, refuses a
conflicting address, pins apt to the signed mirror, and tears both down.
"""
from __future__ import annotations

import base64
import shutil
import subprocess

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


# ---- the mirror-forwarding SNAT script (brick 1 of part C) ------------------
def test_forward_script_snats_only_mirror_prefix_out_the_leg():
    s = window.render_window_forward_script(twin_token="07f5f5")
    # the rule is SCOPED: only mirror-bound (daddr) traffic, out the leg iface
    assert "oifname wp07f5f5 ip daddr 10.255.244.0/24 counter masquerade" in s
    # iptables fallback is equally scoped (-d <prefix> -o <leg>)
    assert "-o wp07f5f5 -d 10.255.244.0/24 -j MASQUERADE" in s
    # it is NOT a general WAN SNAT: no unscoped masquerade on any oif
    assert "oifname wp07f5f5 counter masquerade" not in s
    # forwarding is (re)asserted and the rule is proven before OK
    assert "net.ipv4.ip_forward=1" in s
    assert "AXR_WIN_FWD_OK" in s
    assert "AXR_WIN_FWD_FAIL" in s


def test_forward_script_uses_its_own_nft_table():
    s = window.render_window_forward_script(twin_token="07f5f5")
    # its own table, rebuilt from scratch (delete-then-define) -> idempotent,
    # and one `delete table` tears the whole rule set down on close.
    assert f"nft delete table ip {window.WIN_NAT_TABLE}" in s
    assert f"nft add table ip {window.WIN_NAT_TABLE}" in s
    # never tangles with configure-router's axrnat or the egress engine's axregress
    assert window.WIN_NAT_TABLE not in ("axrnat", "axregress")


def test_forward_teardown_removes_the_snat_idempotently():
    s = window.render_window_forward_teardown_script(twin_token="07f5f5")
    assert f"nft delete table ip {window.WIN_NAT_TABLE} 2>/dev/null || true" in s
    # iptables fallback deletes every stacked copy, never errors if already gone
    assert "while iptables -t nat -C POSTROUTING -o wp07f5f5" in s
    assert "AXR_WIN_FWD_GONE" in s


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


# ---- the mirror signing-key loader (brick 2 of part C) ----------------------
def test_keyring_b64_roundtrips():
    raw = b"\x00\x01\x02binary-keyring\xff"
    b64 = window.keyring_b64_from_binary(raw)
    assert base64.b64decode(b64) == raw


def test_load_mirror_keyring_missing_file_is_loud():
    with pytest.raises(window.MirrorKeyError) as ei:
        window.load_mirror_keyring_b64("/no/such/lab-pki/key.asc")
    assert "unreadable" in str(ei.value)


def test_load_mirror_keyring_rejects_non_key(tmp_path):
    p = tmp_path / "notakey.asc"
    p.write_text("just some text, not a PGP block\n")
    with pytest.raises(window.MirrorKeyError) as ei:
        window.load_mirror_keyring_b64(str(p))
    assert "armored PGP public key" in str(ei.value)


def test_load_mirror_keyring_reads_dearmors_encodes(tmp_path, monkeypatch):
    # the file-read + header-check + encode path, with dearmor stubbed so the
    # test needs no gpg or real key.
    monkeypatch.setattr(window, "dearmor_asc", lambda _text, **_k: b"BINKEYRING")
    p = tmp_path / "k.asc"
    p.write_text("-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nabc\n-----END PGP PUBLIC KEY BLOCK-----\n")
    assert window.load_mirror_keyring_b64(str(p)) == base64.b64encode(b"BINKEYRING").decode()


@pytest.mark.skipif(not shutil.which("gpg"), reason="gpg not available")
def test_dearmor_asc_roundtrip_with_gpg():
    # enarmor known bytes with the real gpg, then dearmor them back: exercises
    # the subprocess path end-to-end without needing a generated keypair.
    raw = b"\x99\x01\x02\x03axr-dearmor-roundtrip\x00\x7f"
    enarmored = subprocess.run(
        ["gpg", "--enarmor"], input=raw, capture_output=True, check=True,
    ).stdout.decode()
    assert window.dearmor_asc(enarmored) == raw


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
    """Stands in for GuestAgent: returns a scripted exec result, keyed on the
    script so the leg exec and the follow-on forward-SNAT exec get the right
    marker (attach runs both on the same VM)."""

    _result = _ExecRes(0, "AXR_WIN_OK\n")            # the leg / unleg exec
    _fwd_result = _ExecRes(0, "AXR_WIN_FWD_OK\n")    # the forward-SNAT install exec
    _src_result = _ExecRes(0, "AXR_WIN_SRC_OK\n")    # the apt-pin install exec
    _apt_result = _ExecRes(0, "AXR_WIN_APT_OK\n")    # the apt-get install exec
    _raise = False                                   # make exec raise (teardown-skip path)
    _scripts: list[str] = []                         # every script exec'd, in order

    def __init__(self, _client, _node, **_k):
        pass

    def wait_ready(self, *_a, **_k):
        return None

    def exec(self, _vmid, argv, timeout_s=0):
        script = argv[2] if len(argv) > 2 else ""
        type(self)._scripts.append(script)
        if type(self)._raise:
            raise AdapterError("guest agent down", error_class="qga-unreachable")
        if "AXR_WIN_FWD_GONE" in script:             # forward teardown (best effort)
            return _ExecRes(0, "AXR_WIN_FWD_GONE\n")
        if "AXR_WIN_SRC_GONE" in script:             # apt-pin teardown (best effort)
            return _ExecRes(0, "AXR_WIN_SRC_GONE\n")
        if "masquerade" in script:                   # forward SNAT install
            return type(self)._fwd_result
        if "AXR_WIN_APT_OK" in script:               # apt-get install
            return type(self)._apt_result
        if "AXR_WIN_SRC_OK" in script:               # apt-pin install
            return type(self)._src_result
        return type(self)._result                    # the leg / unleg / scripted result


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


def _backend_with_ga(monkeypatch, result, fwd_result=None, src_result=None,
                     apt_result=None, raise_exec=False):
    import axrange.adapter_proxmox.guest_agent as ga_mod

    _FakeGA._result = result
    _FakeGA._fwd_result = fwd_result or _ExecRes(0, "AXR_WIN_FWD_OK\n")
    _FakeGA._src_result = src_result or _ExecRes(0, "AXR_WIN_SRC_OK\n")
    _FakeGA._apt_result = apt_result or _ExecRes(0, "AXR_WIN_APT_OK\n")
    _FakeGA._raise = raise_exec
    _FakeGA._scripts = []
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


def test_attach_window_leg_installs_mirror_snat(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"))
    out = backend.attach_window_leg(
        node="dev45", vmid=5551, twin_token="abc12345",
        win_ip="10.255.244.20", prefix=24, plan_id="p1",
    )
    # the forward SNAT ran on the same router, after the leg, and is reported
    assert out["win_forward"] is True
    assert any("masquerade" in s for s in _FakeGA._scripts), "no SNAT script was run"


def test_attach_window_leg_forward_failure_is_loud(monkeypatch):
    # the leg comes up (AXR_WIN_OK) but the SNAT install fails -> attach fails loud
    backend, _ = _backend_with_ga(
        monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"),
        fwd_result=_ExecRes(1, "", "AXR_WIN_FWD_FAIL nft masquerade absent\n"),
    )
    with pytest.raises(AdapterError) as ei:
        backend.attach_window_leg(
            node="dev45", vmid=5551, twin_token="abc12345",
            win_ip="10.255.244.20", prefix=24, plan_id="p1",
        )
    assert ei.value.error_class == "window-config-failed"
    assert "forwarding" in str(ei.value)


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
    # the mirror SNAT is torn down before the NIC comes off
    assert any("AXR_WIN_FWD_GONE" in s for s in _FakeGA._scripts), "SNAT was never torn down"


def test_detach_window_leg_absent_is_noop(monkeypatch):
    backend, client = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_GONE\n"))
    status = backend.detach_window_leg(node="dev45", vmid=5551, twin_token="abc12345")
    assert status == "absent"
    assert not [c for c in client.calls if c[0] == "PUT"]


# ---- live RestBackend.install_mirror_sources / remove_mirror_sources --------
def test_install_mirror_sources_ok(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"))
    status = backend.install_mirror_sources(
        node="dev45", vmid=7001, keyring_b64=base64.b64encode(b"KR").decode(),
    )
    assert status == "installed"
    # the apt-pin script (not the leg/forward) ran on the data-plane VM
    assert any("signed-by=" in s and "apt-get update" in s for s in _FakeGA._scripts)


def test_install_mirror_sources_loud(monkeypatch):
    backend, _ = _backend_with_ga(
        monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"),
        src_result=_ExecRes(100, "", "E: The repository is not signed.\n"),
    )
    with pytest.raises(AdapterError) as ei:
        backend.install_mirror_sources(
            node="dev45", vmid=7001, keyring_b64=base64.b64encode(b"KR").decode(),
        )
    assert ei.value.error_class == "mirror-sources-failed"


def test_remove_mirror_sources_ok(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"))
    assert backend.remove_mirror_sources(node="dev45", vmid=7001) == "removed"


def test_remove_mirror_sources_skipped_when_guest_unreachable(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"), raise_exec=True)
    # a down VM must not fail the close: the leg teardown is the real cut.
    assert backend.remove_mirror_sources(node="dev45", vmid=7001) == "skipped"


# ---- the apt-install render + RestBackend.install_packages (brick 3) --------
def test_apt_install_scopes_to_mirror_only_and_validates():
    s = window.render_apt_install_script(["bind9", "nginx=1.22.1-9"])
    # scoped to the mirror source list: stock debian sources are never consulted
    assert f"-o Dir::Etc::sourcelist={window.MIRROR_SOURCES_LIST} -o Dir::Etc::sourceparts=-" in s
    assert "apt-get install -y --no-install-recommends" in s
    assert "bind9" in s and "nginx=1.22.1-9" in s
    assert "AXR_WIN_APT_OK" in s


def test_apt_install_rejects_unsafe_package_atom():
    with pytest.raises(window.PackageNameError):
        window.render_apt_install_script(["nginx; rm -rf /"])
    with pytest.raises(window.PackageNameError):
        window.render_apt_install_script([])  # nothing to install


def test_install_packages_ok(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"))
    assert backend.install_packages(node="dev45", vmid=7001, packages=["bind9"]) == "installed"
    assert any("apt-get install" in s for s in _FakeGA._scripts)


def test_install_packages_loud_on_apt_failure(monkeypatch):
    backend, _ = _backend_with_ga(
        monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"),
        apt_result=_ExecRes(100, "", "E: Unable to locate package foo\n"),
    )
    with pytest.raises(AdapterError) as ei:
        backend.install_packages(node="dev45", vmid=7001, packages=["bind9"])
    assert ei.value.error_class == "apt-install-failed"


def test_install_packages_rejects_unsafe_atom_before_guest(monkeypatch):
    backend, _ = _backend_with_ga(monkeypatch, _ExecRes(0, "AXR_WIN_OK\n"))
    with pytest.raises(AdapterError) as ei:
        backend.install_packages(node="dev45", vmid=7001, packages=["evil; reboot"])
    assert ei.value.error_class == "adapter-input"
    assert not _FakeGA._scripts  # nothing ran on the guest


# ---- hypervisor-side expiry render + scheduling -----------------------------
def test_expiry_cmd_schedules_node_side_detach():
    s = window.render_window_expiry_cmd(vmid=5551, nic="net3", twin_token="abc12345", seconds=3600)
    # a transient node timer that runs qm set --delete at the deadline
    assert "systemd-run --unit=axr-window-expiry-abc12345 --on-active=3600s" in s
    assert "set 5551 --delete net3" in s
    # pre-cleans any prior timer of the same name so a re-open re-arms
    assert "systemctl stop axr-window-expiry-abc12345.timer" in s
    assert "AXR_WIN_EXP_SCHEDULED" in s
    # the timer is on the node, not in the guest: no netplan / in-guest bits
    assert "netplan" not in s


def test_expiry_cancel_cmd_is_idempotent():
    s = window.render_window_expiry_cancel_cmd("abc12345")
    assert "systemctl stop axr-window-expiry-abc12345.timer" in s
    assert "AXR_WIN_EXP_CANCELLED" in s


def test_expiry_unit_name_is_per_twin():
    assert window.window_expiry_unit("a") != window.window_expiry_unit("b")
    assert window.window_expiry_unit("abc12345") == "axr-window-expiry-abc12345"


class _FakeSSH:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def __call__(self, _cfg, cmd, *, timeout_s=0, host_override=None, **_k):
        self.calls.append((cmd, host_override))
        return self.reply


def test_schedule_window_expiry_runs_on_the_node(monkeypatch):
    import axrange.adapter_proxmox.ssh as ssh_mod

    fake = _FakeSSH("AXR_WIN_EXP_SCHEDULED\n")
    monkeypatch.setattr(ssh_mod, "run_ssh", fake)
    backend = RestBackend(AdapterConfig(), client=_FakeClient())
    status = backend.schedule_window_expiry(
        node="dev45", vmid=5551, nic="net3", twin_token="abc12345", seconds=3600,
    )
    assert status == "scheduled"
    assert fake.calls and fake.calls[0][1] == "dev45"  # ran on the node
    assert "systemd-run" in fake.calls[0][0]


def test_schedule_window_expiry_loud_on_missing_marker(monkeypatch):
    import axrange.adapter_proxmox.ssh as ssh_mod

    monkeypatch.setattr(ssh_mod, "run_ssh", _FakeSSH(""))  # no marker
    backend = RestBackend(AdapterConfig(), client=_FakeClient())
    with pytest.raises(AdapterError) as ei:
        backend.schedule_window_expiry(
            node="dev45", vmid=5551, nic="net3", twin_token="abc12345", seconds=60,
        )
    assert ei.value.error_class == "window-expiry-failed"


def test_cancel_window_expiry_runs_on_the_node(monkeypatch):
    import axrange.adapter_proxmox.ssh as ssh_mod

    fake = _FakeSSH("AXR_WIN_EXP_CANCELLED\n")
    monkeypatch.setattr(ssh_mod, "run_ssh", fake)
    backend = RestBackend(AdapterConfig(), client=_FakeClient())
    assert backend.cancel_window_expiry(node="dev45", twin_token="abc12345") == "cancelled"
    assert fake.calls[0][1] == "dev45"
