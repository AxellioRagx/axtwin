"""The D13 provisioning-window leg (docs/design/twin-egress-containment.md §8.6).

Under D1 a contained twin has no route to a package mirror, so its VMs cannot
`apt install` the servers a real-app traffic mix needs. D13's answer is a
short, hypervisor-gated **egress window** to the pinned lab mirror (the first
brick, `lab-mirror` on `axprov0` at `10.255.244.10`), opened before the twin is
ever armed and closed before it is.

This module is the ADAPTER-SIDE, pure-render half, modelled line-for-line on
`adapter_proxmox/c2.py` (the CALDERA box's twin legs, D5): no Proxmox calls, no
state -- just the shell an attach/detach runs on the guest, and the NIC helpers
the orchestrator uses to pick a free index. The XOR interlock and the live
`qm set` / state wiring live in `o2control/window.py` and the exr arm path.

TWO PIECES, as §8.6's "still to build" lists them:

  * **The router leg + mirror SNAT.** Opening the window = attach one `axprov0`
    NIC to the twin's EDGE ROUTER with `qm set`, bring it up, and source-NAT
    mirror-bound traffic out it. NOTE (the D1 correction, 2026-12-10): an
    earlier plan here was to "flip the egress engine to `provision`", but a D1
    contained twin has NO egress engine installed (`configure-router` lays down
    forwarding only when `uplink: sink`, no `egress` op input -- see
    `o2control/containment` and the D1-topological memory). So D13 installs its
    own scoped forwarding instead of reusing a machine that is not there:
    `render_window_leg_script` brings the hotplugged NIC up on `axprov0`,
    refuses an address another leg already holds (two twins must never share
    the provisioning L2), and proves it can reach the mirror before returning
    `AXR_WIN_OK`; then `render_window_forward_script` adds one SNAT rule --
    scoped to `ip daddr <mirror_prefix>` out the leg -- so the twin LAN, not
    just the router, can reach the mirror. The scope is why this cannot become
    a general WAN path. Both are torn down on close.
  * **The twin-side apt pin.** Every data-plane VM that installs packages needs
    `apt` pointed at the mirror and the mirror's signing key trusted.
    `render_mirror_sources_script` drops the keyring and a single
    `signed-by=` source; `apt` rejects an untrusted repo by default, so a
    poisoned or spoofed mirror cannot deliver unsigned code even with the leg
    up (§8.6, honest residual: the mirror is a trust anchor).

Why this is a leg on `axprov0` and not an engine bridge: `axprov0` is NOT an
`is_engine_bridge` (adapter_proxmox/containment.py) -- a data-plane NIC on it is
exactly what R2's guard refuses. The window leg is the SANCTIONED, transient
exception to R2, which is why it exists only while the hypervisor has attached
it and the XOR says the twin is not armed. Nothing here attaches anything; it
renders the scripts the gated orchestrator runs.

The generic NIC helpers (`free_nic_index`, `nic_on_bridge`, `nic_mac`) are the
same shape the C2 legs use, so they are REUSED from `c2.py` (LES-037) rather
than copied.
"""
from __future__ import annotations

import base64
import ipaddress
import os
import re
import shlex
import subprocess
from typing import Sequence

from axrange.adapter_proxmox.c2 import (  # noqa: F401  (reuse, LES-037)
    free_nic_index,
    nic_mac,
    nic_on_bridge,
)

#: The host-internal provisioning bridge (the first brick, §8.6). No physical
#: port, no host IP, IPv6 off -- the same pattern as `axlab0`, and like it NOT
#: an engine bridge (a data-plane NIC on it is the R2 exception D13 sanctions).
AXPROV_BRIDGE = "axprov0"

#: The pinned mirror's address on `axprov0` and the provisioning subnet.
MIRROR_IP = "10.255.244.10"
AXPROV_SUBNET = "10.255.244.0/24"

#: The router-side NAT table that masquerades twin-LAN -> mirror out the leg
#: (the forwarding brick, §8.6 part C). Its own table so the whole rule set is
#: one `nft delete table` on close and never tangles with configure-router's
#: `axrnat` or the egress engine's `axregress`.
WIN_NAT_TABLE = "axrwin"

#: Debian suite + component the lab mirror serves (the 173-package closure).
MIRROR_SUITE = "bookworm"
MIRROR_COMPONENT = "main"

#: Where the twin-side apt pin lands. The keyring path matches what the mirror
#: build and the 2026-12-10 verification used.
MIRROR_KEYRING = "/etc/apt/keyrings/axr-lab-mirror.gpg"
MIRROR_SOURCES_LIST = "/etc/apt/sources.list.d/axr-mirror.list"

#: The mirror's ASCII-armored signing public key on the ORCHESTRATOR host (live
#: lab-pki material, never in the repo). Dearmored to binary and base64'd for
#: the in-guest `signed-by=` keyring -- the exact form the 2026-12-10 mirror
#: verification used. Overridable for a relocated lab-pki or a test key.
DEFAULT_MIRROR_KEY_ASC = os.path.expanduser("~/.axrange/lab-pki/lab-mirror-repo.asc")


class MirrorKeyError(RuntimeError):
    """The mirror signing key could not be read or dearmored -- fail loud rather
    than ship a twin an apt source it cannot verify (LES-001)."""


def keyring_b64_from_binary(data: bytes) -> str:
    """Base64 of a binary gpg keyring, the form `render_mirror_sources_script`
    wants (it `base64 -d`s straight to the `signed-by=` file). Pure -- the
    testable half of the key path."""
    return base64.b64encode(data).decode("ascii")


def dearmor_asc(asc_text: str, *, gpg: str = "gpg") -> bytes:
    """ASCII-armored PGP public key -> the binary keyring, via `gpg --dearmor`.
    gpg runs on the orchestrator (ragx-dev has it); the base image's `gpgv`
    cannot dearmor, which is why this happens here, not in the guest. Raises
    `MirrorKeyError` loud on any failure."""
    try:
        proc = subprocess.run(
            [gpg, "--dearmor"], input=asc_text.encode("utf-8"),
            capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MirrorKeyError(f"could not run `{gpg} --dearmor`: {exc}") from exc
    if proc.returncode != 0 or not proc.stdout:
        raise MirrorKeyError(
            f"`{gpg} --dearmor` failed (rc={proc.returncode}): "
            f"{proc.stderr.decode('utf-8', 'replace')[:200]}"
        )
    return proc.stdout


def load_mirror_keyring_b64(asc_path: str | os.PathLike = DEFAULT_MIRROR_KEY_ASC, *,
                            gpg: str = "gpg") -> str:
    """Read the armored mirror key off the orchestrator, dearmor it, and return
    the base64 the in-guest apt-pin script consumes. The single place the live
    key material is read; nothing persists it. Raises `MirrorKeyError` if the
    file is missing/unreadable or not a dearmorable key."""
    try:
        with open(asc_path, "r", encoding="utf-8") as fh:
            asc_text = fh.read()
    except OSError as exc:
        raise MirrorKeyError(
            f"mirror signing key {os.fspath(asc_path)!r} is unreadable: {exc} "
            "(it lives in lab-pki on the orchestrator, never in the repo)"
        ) from exc
    if "PGP PUBLIC KEY BLOCK" not in asc_text:
        raise MirrorKeyError(
            f"{os.fspath(asc_path)!r} is not an ASCII-armored PGP public key"
        )
    return keyring_b64_from_binary(dearmor_asc(asc_text, gpg=gpg))


def window_iface(twin_token: str) -> str:
    """The leg's interface name on the router: `wp` + a twin token (<= 15 chars,
    the Linux IFNAMSIZ limit `c2_iface` also respects). `wp` = window/prov."""
    return f"wp{twin_token}"[:15]


def window_netplan_path(twin_token: str) -> str:
    return f"/etc/netplan/62-axr-window-{twin_token}.yaml"


def render_window_leg_script(
    *, twin_token: str, mac: str, win_ip: str, prefix: int,
    mirror_ip: str = MIRROR_IP,
) -> str:
    """Shell run on the twin's EDGE ROUTER (as root, via the guest agent) when
    the window opens: refuse an address another leg already holds, write the
    leg's netplan file on `axprov0`, rename the hotplugged NIC, apply, and PROVE
    it reaches the mirror before returning. Prints `AXR_WIN_OK`,
    `AXR_WIN_CONFLICT <iface>`, or `AXR_WIN_FAIL ...`.

    The leg carries only the connected `axprov0` route (the mirror is on the
    same L2) -- NO default route out of it, so the router cannot use this leg as
    a general WAN. Pinning egress to the mirror prefix is the egress engine's
    job (`provision` + `mode: cidrs`), flipped separately by the orchestrator;
    this script only makes the mirror reachable on the leg.
    """
    net = ipaddress.ip_network(f"{win_ip}/{prefix}", strict=False)
    iface = window_iface(twin_token)
    yaml = (
        "# D13 provisioning-window leg (twin-egress-containment §8.6),\n"
        "# written by axrange open-window; removed by close-window.\n"
        "network:\n"
        "  version: 2\n"
        "  ethernets:\n"
        f"    {iface}:\n"
        f'      match: {{macaddress: "{mac}"}}\n'
        f"      set-name: {iface}\n"
        "      dhcp4: false\n"
        "      dhcp6: false\n"
        "      accept-ra: false\n"
        "      link-local: []\n"
        f"      addresses: [{win_ip}/{prefix}]\n"
    )
    path = window_netplan_path(twin_token)
    return f"""set -e
held=$(ip -4 -o addr show to {shlex.quote(str(net))} | awk '{{print $2}}' | grep -vx {shlex.quote(iface)} | head -1)
if [ -n "$held" ]; then echo "AXR_WIN_CONFLICT $held"; exit 0; fi
umask 077
cat > {shlex.quote(path)} <<'AXR_WIN_EOF'
{yaml}AXR_WIN_EOF
udevadm trigger --action=add --subsystem-match=net
udevadm settle --timeout=10 || true
netplan apply 2>&1 | grep -v openvswitch || true
ok=
for i in 1 2 3 4 5 6 7 8 9 10; do
  ip -4 -o addr show dev {shlex.quote(iface)} 2>/dev/null | grep -q " {win_ip}/" && {{ ok=1; break; }}
  sleep 1
done
[ -n "$ok" ] || {{ echo "AXR_WIN_FAIL no {win_ip} on {iface}"; ip -br addr; exit 1; }}
for i in 1 2 3 4 5; do
  if curl -fsS --max-time 5 http://{mirror_ip}/dists/{MIRROR_SUITE}/InRelease >/dev/null 2>&1; then
    echo AXR_WIN_OK; exit 0
  fi
  sleep 2
done
echo "AXR_WIN_FAIL mirror {mirror_ip} unreachable from {iface}"; exit 1
"""


def render_window_unleg_script(twin_token: str) -> str:
    """Shell run on the router before its leg NIC is removed: drop the leg's
    netplan file and flush its address. Prints `AXR_WIN_GONE`. Idempotent -- a
    leg that was never fully up still tears down cleanly."""
    iface = window_iface(twin_token)
    return f"""rm -f {shlex.quote(window_netplan_path(twin_token))}
ip -4 addr flush dev {shlex.quote(iface)} 2>/dev/null || true
netplan apply 2>&1 | grep -v openvswitch || true
echo AXR_WIN_GONE
"""


def render_window_forward_script(
    *, twin_token: str, mirror_prefix: str = AXPROV_SUBNET,
) -> str:
    """Shell run on the twin's EDGE ROUTER (after the leg is up) so the twin
    LAN -- not just the router -- can reach the mirror through the leg: a
    source-NAT of mirror-bound traffic out the leg iface (the forwarding brick,
    §8.6 part C).

    WHY SNAT IS REQUIRED, AND WHY IT IS ALL THAT IS. Under D1 the router
    already forwards (`ip_forward=1`, set by `configure-router`) and its default
    route points at the twin sink; the leg's connected `axprov0` route is more
    specific than that default, so mirror-bound packets that funnel up the
    twin's default chain to the edge already leave via the leg. The one missing
    piece is the return path: the mirror has no route back to the twin's LAN
    subnets, so the router must masquerade LAN -> mirror to its own leg address.
    This rule is SCOPED to `ip daddr <mirror_prefix>` out `oifname <leg>`, so it
    touches only mirror-bound traffic on the leg and nothing else the router
    forwards -- it cannot become a general WAN SNAT. No forward-filter rule is
    added: a D1 router's forward policy is already permissive.

    Its own `axrwin` nft table (iptables fallback for a base image without
    `nft`, the same pair `configure-router`/the egress engine choose between),
    rebuilt from scratch on every apply (delete-then-define), so a re-open is
    idempotent. Prints `AXR_WIN_FWD_OK`, or fails loud."""
    iface = window_iface(twin_token)
    pfx = str(ipaddress.ip_network(mirror_prefix, strict=False))
    i = shlex.quote(iface)
    t = WIN_NAT_TABLE
    return f"""set -e
sysctl -qw net.ipv4.ip_forward=1 2>/dev/null || true
if command -v nft >/dev/null 2>&1; then
  nft delete table ip {t} 2>/dev/null || true
  nft add table ip {t}
  nft add chain ip {t} postrouting '{{ type nat hook postrouting priority srcnat ; policy accept ; }}'
  nft add rule ip {t} postrouting oifname {i} ip daddr {pfx} counter masquerade
  nft list table ip {t} 2>/dev/null | grep -q masquerade && {{ echo AXR_WIN_FWD_OK; exit 0; }}
  echo "AXR_WIN_FWD_FAIL nft masquerade absent"; exit 1
fi
command -v iptables >/dev/null 2>&1 || {{ echo "AXR_WIN_FWD_FAIL no nft or iptables"; exit 1; }}
iptables -t nat -C POSTROUTING -o {i} -d {pfx} -j MASQUERADE 2>/dev/null \\
  || iptables -t nat -A POSTROUTING -o {i} -d {pfx} -j MASQUERADE
iptables -t nat -C POSTROUTING -o {i} -d {pfx} -j MASQUERADE 2>/dev/null \\
  && {{ echo AXR_WIN_FWD_OK; exit 0; }}
echo "AXR_WIN_FWD_FAIL iptables masquerade absent"; exit 1
"""


def render_window_forward_teardown_script(
    *, twin_token: str, mirror_prefix: str = AXPROV_SUBNET,
) -> str:
    """Shell run on the router before (or as) the leg comes down: drop the
    mirror SNAT, so a closed window leaves no path from the twin LAN to the
    mirror even for the instant before the NIC itself is removed. Idempotent --
    a rule already gone is fine. Prints `AXR_WIN_FWD_GONE`."""
    iface = window_iface(twin_token)
    pfx = str(ipaddress.ip_network(mirror_prefix, strict=False))
    i = shlex.quote(iface)
    t = WIN_NAT_TABLE
    return f"""if command -v nft >/dev/null 2>&1; then
  nft delete table ip {t} 2>/dev/null || true
fi
if command -v iptables >/dev/null 2>&1; then
  while iptables -t nat -C POSTROUTING -o {i} -d {pfx} -j MASQUERADE 2>/dev/null; do
    iptables -t nat -D POSTROUTING -o {i} -d {pfx} -j MASQUERADE 2>/dev/null || break
  done
fi
echo AXR_WIN_FWD_GONE
"""


def render_mirror_sources_script(keyring_b64: str, *, mirror_ip: str = MIRROR_IP) -> str:
    """Shell run on each data-plane VM that installs packages during the window:
    drop the mirror's signing key (base64 of the binary keyring, so the
    transport carries no armor-parsing step) and a single `signed-by=` apt
    source, then `apt-get update` to PROVE the signature verifies. Prints
    `AXR_WIN_SRC_OK` or fails loud.

    `signed-by=` scopes trust to THIS key for THIS repo only; combined with
    apt's default refusal of an unsigned repo, a spoofed mirror on the
    provisioning L2 cannot inject a package (§8.6)."""
    return f"""set -e
umask 022
mkdir -p /etc/apt/keyrings
printf %s {shlex.quote(keyring_b64)} | base64 -d > {shlex.quote(MIRROR_KEYRING)}
cat > {shlex.quote(MIRROR_SOURCES_LIST)} <<'AXR_WIN_SRC_EOF'
# D13 provisioning window -- pinned lab mirror (twin-egress-containment §8.6).
deb [signed-by={MIRROR_KEYRING}] http://{mirror_ip}/ {MIRROR_SUITE} {MIRROR_COMPONENT}
AXR_WIN_SRC_EOF
# PROVE this host reaches the mirror: `apt-get update` exits 0 even when the
# fetch times out ("W: Failed to fetch ...; ignored"), so it cannot be the proof.
ok=0
for i in 1 2 3 4 5; do
  if curl -fsS --max-time 5 http://{mirror_ip}/dists/{MIRROR_SUITE}/InRelease >/dev/null 2>&1; then
    ok=1; break
  fi
  sleep 2
done
if [ "$ok" != 1 ]; then
  echo "AXR_WIN_SRC_FAIL mirror unreachable ({mirror_ip})" >&2
  exit 1
fi
upd=$(LANG=C LC_ALL=C apt-get update -o Dir::Etc::sourcelist={shlex.quote(MIRROR_SOURCES_LIST)} \\
  -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 2>&1) || {{
  echo "AXR_WIN_SRC_FAIL apt-get update failed: $upd" >&2
  exit 1
}}
if printf '%s\\n' "$upd" | grep -Eq 'Failed to fetch|Some index files failed|Could not resolve|Temporary failure|Connection (timed out|failed)|NO_PUBKEY|not signed'; then
  echo "AXR_WIN_SRC_FAIL apt-get update did not cleanly fetch the mirror: $upd" >&2
  exit 1
fi
echo AXR_WIN_SRC_OK
"""


def render_mirror_sources_teardown_script() -> str:
    """Shell run on each data-plane VM when the window closes: remove the apt
    source and the trusted key, so a destroyed window leaves no path to the
    mirror even if the leg were somehow reattached. Prints `AXR_WIN_SRC_GONE`."""
    return f"""rm -f {shlex.quote(MIRROR_SOURCES_LIST)} {shlex.quote(MIRROR_KEYRING)}
echo AXR_WIN_SRC_GONE
"""


#: A Debian package atom: a name, optionally pinned `=version`. Validated at
#: render time so a crafted name can never reach a shell (LES-001) -- the list
#: comes from a twin config, which is data, not trusted input.
_PKG_ATOM = re.compile(r"^[a-z0-9][a-z0-9+.\-]*(=[A-Za-z0-9+.:~\-]+)?$")


class PackageNameError(ValueError):
    """An apt package atom that failed validation -- raised at render time."""


def render_apt_install_script(packages: Sequence[str]) -> str:
    """Shell run on a data-plane VM during an open window: `apt-get install` the
    given packages FROM THE MIRROR ONLY (§8.6 part C, brick 3). apt is scoped to
    the mirror source list (`-o Dir::Etc::sourcelist=<mirror.list>
    -o sourceparts=-`), the same scoping `render_mirror_sources_script`'s update
    used, so the base image's stock Debian sources (unreachable under
    containment) are never consulted and the pinned, signed mirror is the only
    place a package or a dependency can come from. Prints `AXR_WIN_APT_OK`, or
    fails loud.

    Every atom is validated against `_PKG_ATOM` before it is quoted into the
    command -- the list originates in a twin config (data), so a name with shell
    metacharacters is a render-time `PackageNameError`, never a guest command."""
    atoms = [str(p).strip() for p in packages if str(p).strip()]
    if not atoms:
        raise PackageNameError("render_apt_install_script: no packages to install")
    bad = [a for a in atoms if not _PKG_ATOM.match(a)]
    if bad:
        raise PackageNameError(f"refusing unsafe apt package atom(s): {bad}")
    quoted = " ".join(shlex.quote(a) for a in atoms)
    return f"""set -e
export DEBIAN_FRONTEND=noninteractive
apt-get install -y --no-install-recommends \\
  -o Dir::Etc::sourcelist={MIRROR_SOURCES_LIST} -o Dir::Etc::sourceparts=- \\
  {quoted} </dev/null
echo AXR_WIN_APT_OK
"""


# ---------------------------------------------------------------------------
# Hypervisor-side timed expiry (§8.6 control 4): the deadline is enforced ON
# THE NODE, never in the guest -- an in-guest systemd timer is maskable by a
# root agent and so worthless here. A transient `systemd-run` timer on the
# hypervisor runs `qm set <vmid> --delete <nic>` at the deadline, detaching the
# leg with no cooperation from (and no reachability to) the twin. A node reboot
# drops the transient timer, but it also stops every VM and nothing re-attaches
# a leg on boot, so expiry fails safe (leg gone) either way.
# ---------------------------------------------------------------------------
def window_expiry_unit(twin_token: str) -> str:
    """The node-side transient unit name for a twin's expiry timer."""
    return f"axr-window-expiry-{twin_token}"


def render_window_expiry_cmd(
    *, vmid: int, nic: str, twin_token: str, seconds: int,
    qm_path: str = "/usr/sbin/qm",
) -> str:
    """Node shell: schedule a one-shot detach of the leg NIC in `seconds`.
    Clears any prior timer of the same name first (a re-open re-arms cleanly),
    then `systemd-run`s a transient timer that runs `qm set <vmid> --delete
    <nic>` at the deadline. Prints `AXR_WIN_EXP_SCHEDULED`."""
    unit = window_expiry_unit(twin_token)
    u = shlex.quote(unit)
    return (
        f"systemctl stop {u}.timer {u}.service 2>/dev/null || true\n"
        f"systemctl reset-failed {u}.timer {u}.service 2>/dev/null || true\n"
        f"systemd-run --unit={u} --on-active={int(seconds)}s "
        f"--timer-property=AccuracySec=1s "
        f"{shlex.quote(qm_path)} set {int(vmid)} --delete {shlex.quote(str(nic))}\n"
        "echo AXR_WIN_EXP_SCHEDULED\n"
    )


def render_window_expiry_cancel_cmd(twin_token: str) -> str:
    """Node shell: cancel a pending expiry timer (an explicit close got there
    first). Idempotent -- a timer already gone is fine. Prints
    `AXR_WIN_EXP_CANCELLED`."""
    u = shlex.quote(window_expiry_unit(twin_token))
    return (
        f"systemctl stop {u}.timer {u}.service 2>/dev/null || true\n"
        f"systemctl reset-failed {u}.timer {u}.service 2>/dev/null || true\n"
        "echo AXR_WIN_EXP_CANCELLED\n"
    )
