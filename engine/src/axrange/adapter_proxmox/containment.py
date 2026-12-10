"""Twin egress containment: the adapter-side guards.

`docs/design/twin-egress-containment.md` §7.1. Two pure helpers, no Proxmox
calls:

  * `is_engine_bridge(name)`: True for a bridge/vnet the engine itself
    created (`te`/`tfc`/`exr`/`o2` shapes from `naming.py`). A data-plane VM
    NIC may only land on one of these (R2). An allowlist, not a denylist of
    corp bridges, so a cluster whose uplink is not literally `vmbr0` is
    covered without configuration.
  * `duplicate_nat_deletions(rules)`: given `iptables -t nat -S POSTROUTING`,
    the `-D` argument lists that leave ONE copy of every stacked SNAT /
    MASQUERADE rule. PVE renders an SDN subnet's `snat` as a `post-up` hook
    that every `reloadnetworkall` re-runs without its `post-down`, so each
    SDN apply adds another copy (dev45: 246 on 2026-12-02). Running this
    after every apply makes the apply idempotent (R3).
"""
from __future__ import annotations

import re
import shlex
from collections import Counter

from axrange.adapter_proxmox import naming

#: The legacy router uplink leg (`axrange.ops.registry.WAN_NET_ID`). No longer
#: emitted since D1, and no longer exempt from the engine-bridge guard.
from axrange.ops.registry import WAN_NET_ID  # noqa: F401  (re-export)

# Native-switch / underlay bridges and vnets of every engine tier. The `o2`
# vnet is the sensors' transport, also engine-owned.
_ENGINE_BRIDGE_TESTS = (
    naming.is_te_vnet,
    naming.is_te_bridge,
    naming.is_te_switch_bridge,
    naming.is_o2_vnet,
    naming.is_o2_bridge,
)
_ENGINE_BRIDGE_RE = re.compile(r"^(tfcv[0-9a-f]{4}|tfcbr_[0-9a-f]{1,6}|exrv[0-9a-f]{4}|exrbr_[0-9a-f]{1,6})$")


def is_engine_bridge(name: str) -> bool:
    """True if `name` is a bridge or vnet an engine tier created."""
    name = str(name or "")
    return any(t(name) for t in _ENGINE_BRIDGE_TESTS) or bool(_ENGINE_BRIDGE_RE.match(name))


def duplicate_nat_deletions(rules: str) -> list[list[str]]:
    """`iptables -t nat -S POSTROUTING` text -> the rule specs to `-D`.

    Only `-A POSTROUTING ... -j SNAT|MASQUERADE` lines are considered; any
    other rule (and the `-P` policy line) is left alone. A rule present N
    times yields N-1 deletions, so exactly one copy survives: the dedupe does
    not decide whether a rule should exist, only that it exists once.
    """
    counts: Counter[str] = Counter()
    order: list[str] = []
    for raw in rules.splitlines():
        line = raw.strip()
        if not line.startswith("-A POSTROUTING "):
            continue
        if not re.search(r"\s-j\s+(SNAT|MASQUERADE)\b", line):
            continue
        if line not in counts:
            order.append(line)
        counts[line] += 1
    out: list[list[str]] = []
    for line in order:
        spec = shlex.split(line)[1:]  # drop "-A"; keeps "POSTROUTING ..."
        out.extend([spec] * (counts[line] - 1))
    return out


# ---------------------------------------------------------------------------
# Host containment (R3/R12, design §7.1): what the hypervisor itself accepts
# from, and forwards for, the engine's bridges.
# ---------------------------------------------------------------------------

#: Interface-name globs of every engine-created bridge/vnet on a node. The
#: host holds IPv6 link-local addresses on these by default, and sshd /
#: pveproxy / spiceproxy listen on `::`, so a twin VM on the same L2 could
#: reach the hypervisor's SSH and API (observed on dev45, 2026-12-03).
ENGINE_IFACE_GLOBS = ("tev*", "tem*", "tesw_*", "tebr_*", "tfcv*", "tfcbr_*", "exrv*", "exrbr_*", "o2v*", "o2br_*")

#: The per-twin management vnets (D6, `naming.mgmt_vnet_id_for_plan`). The host
#: holds the gateway address on each and serves DHCP there (PVE SDN dnsmasq),
#: so the host table lets exactly DHCP requests in from them, and nothing else
#: new: SSH to a router is host-initiated, so its replies pass as established.
MGMT_IFACE_GLOBS = ("tem*",)

#: The lab-mgmt fabric (design D3): host-internal bridges named `axlab*`, no
#: physical port, no host IP. Covered by the host table and the sysctls like
#: an engine bridge, but NOT an engine bridge for `is_engine_bridge`: a
#: data-plane NIC must never land on it (R2).
LAB_IFACE_GLOBS = ("axlab*",)

#: The D13 provisioning fabric (§8.6): the host-internal bridge `axprov0`, no
#: physical port, no host IP, where the pinned mirror sits and a twin's window
#: leg attaches. Contained exactly like the lab fabric -- the host drops input
#: from it and forwards nothing into/out of it, and holds no IPv6 on it -- so a
#: twin on the provisioning L2 can reach ONLY the mirror (its own L2 peer),
#: never the hypervisor and never off the segment. Router<->mirror traffic is
#: L2 inside the bridge, so it never hits these host hooks; the window leg's
#: reachability is gated by the NIC existing (attach/detach), not by this table.
#: NOT an engine bridge: a data-plane NIC lands here only as D13's sanctioned,
#: hypervisor-gated window-leg exception (R2).
PROV_IFACE_GLOBS = ("axprov*",)

#: Every interface glob the host table and the sysctls cover.
HOST_CONTAIN_GLOBS = ENGINE_IFACE_GLOBS + LAB_IFACE_GLOBS + PROV_IFACE_GLOBS

NFT_TABLE = "axr_contain"

#: Where the node keeps the script, and the unit that re-runs it at boot. The
#: table and sysctls are runtime state, so a node reboot would otherwise drop
#: them (dev45, 2026-12-03: the outage reboot left the host open again).
HOST_CONTAIN_SCRIPT = "/usr/local/sbin/axr-contain.sh"
HOST_CONTAIN_UNIT = "axr-contain.service"


def render_host_containment_nft() -> str:
    """The `nft -f` text for the host containment table, dual-stack (inet).

    * input: nothing NEW from an engine bridge reaches the host. Replies to
      what the host started (the tap fabric's GRE, its ICMP errors, its SSH
      to a router's mgmt leg) pass as established/related. The one opening:
      DHCP requests on a management vnet (`MGMT_IFACE_GLOBS`, D6), which the
      node's SDN dnsmasq answers.
    * forward: the host routes nothing into or out of an engine bridge. Twin
      traffic is L2 inside the bridges (br_netfilter is not loaded, so bridged
      frames never reach this hook); only host-ROUTED packets match, which is
      the class the o2 SNAT leak belonged to.
    Every drop is counted and rate-limit logged (prefix `axr-contain`), so a
    probe toward the host or across planes is visible (R12).

    Idempotent and atomic: the add/delete/define sequence in one `nft -f`
    replaces the table whole, so re-running never stacks rules.
    """
    ifs = ", ".join(f'"{g}"' for g in HOST_CONTAIN_GLOBS)
    mgmt = ", ".join(f'"{g}"' for g in MGMT_IFACE_GLOBS)
    return (
        f"table inet {NFT_TABLE}\n"
        f"delete table inet {NFT_TABLE}\n"
        f"table inet {NFT_TABLE} {{\n"
        "  chain input {\n"
        "    type filter hook input priority -10; policy accept;\n"
        f"    iifname {{ {ifs} }} ct state established,related accept\n"
        f"    iifname {{ {mgmt} }} udp sport 68 udp dport 67 counter accept\n"
        f"    iifname {{ {ifs} }} limit rate 6/minute log prefix \"axr-contain-in \" counter drop\n"
        f"    iifname {{ {ifs} }} counter drop\n"
        "  }\n"
        "  chain forward {\n"
        "    type filter hook forward priority -10; policy accept;\n"
        f"    iifname {{ {ifs} }} limit rate 6/minute log prefix \"axr-contain-fwd \" counter drop\n"
        f"    iifname {{ {ifs} }} counter drop\n"
        f"    oifname {{ {ifs} }} limit rate 6/minute log prefix \"axr-contain-fwd \" counter drop\n"
        f"    oifname {{ {ifs} }} counter drop\n"
        "  }\n"
        "}\n"
    )


def _render_host_containment_body() -> str:
    globs = " ".join(f"/sys/class/net/{g}" for g in HOST_CONTAIN_GLOBS)
    nft = render_host_containment_nft()
    return (
        "set -e\n"
        f"for p in {globs}; do\n"
        "  [ -e \"$p\" ] || continue\n"
        "  i=$(basename \"$p\")\n"
        "  sysctl -qw \"net.ipv6.conf.$i.disable_ipv6=1\" 2>/dev/null || true\n"
        "  sysctl -qw \"net.ipv4.conf.$i.forwarding=0\" 2>/dev/null || true\n"
        "done\n"
        "nft -f - <<'AXR_CONTAIN_NFT'\n"
        f"{nft}"
        "AXR_CONTAIN_NFT\n"
        "echo AXR_CONTAIN_OK\n"
    )


def render_host_containment_script() -> str:
    """Shell for the node: install the containment script and its boot unit,
    then run it (per-bridge sysctls, then the nft table).

    `disable_ipv6=1` removes the host's link-local address from every engine
    and lab bridge, and `forwarding=0` turns off IPv4 forwarding on each
    (per-interface flags override the global `all=0`). The script re-runs on
    every SDN apply, because each deploy creates new bridges, and at every
    boot via `axr-contain.service` (after `networking.service`, which brings
    the SDN and lab bridges up), so a reboot never leaves the host open.
    """
    body = _render_host_containment_body()
    unit = (
        "[Unit]\n"
        "Description=axrange host containment (twin-egress-containment R3/R12)\n"
        "After=networking.service pve-cluster.service\n"
        "Wants=networking.service\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        f"ExecStart=/bin/bash {HOST_CONTAIN_SCRIPT}\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    return (
        "set -e\n"
        f"cat > {HOST_CONTAIN_SCRIPT}.tmp <<'AXR_CONTAIN_SH'\n"
        "#!/bin/bash\n"
        "# Managed by axrange (adapter_proxmox/containment.py); rewritten on every SDN apply.\n"
        f"{body}"
        "AXR_CONTAIN_SH\n"
        f"chmod 0755 {HOST_CONTAIN_SCRIPT}.tmp && mv -f {HOST_CONTAIN_SCRIPT}.tmp {HOST_CONTAIN_SCRIPT}\n"
        f"cat > /etc/systemd/system/{HOST_CONTAIN_UNIT} <<'AXR_CONTAIN_UNIT'\n"
        f"{unit}"
        "AXR_CONTAIN_UNIT\n"
        "systemctl daemon-reload\n"
        f"systemctl enable -q {HOST_CONTAIN_UNIT}\n"
        f"/bin/bash {HOST_CONTAIN_SCRIPT}\n"
    )
