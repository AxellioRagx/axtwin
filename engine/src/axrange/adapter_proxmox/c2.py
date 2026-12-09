"""The dedicated CALDERA box's twin legs (docs/design/twin-egress-containment.md D5).

The box (adapter `O2_CALDERA_C2_VMID`) sits on lab-mgmt for its UI (reached only
through the lab proxy) and gets one NIC per twin, on that twin's sink segment.
Twin agents beacon to the leg's address; the box's own firewall
(`o2/caldera-c2/axr-host-fw.nft`) admits only the Caldera contact ports on
`c2*` interfaces and lets nothing out but replies, and it keeps
`ip_forward=0`, so a leg never joins two twins or a twin to lab-mgmt.

Each leg is a netplan file the box applies in place: the interface is renamed
`c2<vnet>` (the firewall's match), carries the twin-side address, and answers
through a routing table of its own (a default via the twin's edge router,
selected by source address), so the box has no default route and two legs
never share one.
"""
from __future__ import annotations

import ipaddress
import re
import shlex

#: Highest PVE NIC index (net0..net31); net0 is the box's lab-mgmt leg.
_MAX_NIC = 31
_NIC_KEY = re.compile(r"^net(\d+)$")


def c2_iface(vnet_id: str) -> str:
    """The leg's interface name on the box: `c2` + the twin vnet (<= 15 chars)."""
    return f"c2{vnet_id}"[:15]


def c2_netplan_path(vnet_id: str) -> str:
    return f"/etc/netplan/61-axr-c2-{vnet_id}.yaml"


def nic_on_bridge(vm_config: dict, bridge: str) -> str | None:
    """The `netN` key of the box NIC already on `bridge`, if any."""
    for key, val in sorted(vm_config.items()):
        if _NIC_KEY.match(str(key)) and f"bridge={bridge}" in str(val).split(","):
            return str(key)
    return None


def free_nic_index(vm_config: dict) -> int | None:
    used = {int(m.group(1)) for k in vm_config if (m := _NIC_KEY.match(str(k)))}
    return next((i for i in range(1, _MAX_NIC + 1) if i not in used), None)


def nic_mac(spec: str) -> str | None:
    """The MAC of a PVE NIC spec (`virtio=AA:BB:..,bridge=..`)."""
    for part in str(spec).split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k in ("virtio", "e1000", "rtl8139", "vmxnet3") or k == "macaddr":
                return v.lower()
    return None


def render_c2_leg_script(
    *, vnet_id: str, mac: str, c2_ip: str, prefix: int, gateway: str, table: int
) -> str:
    """Shell run on the box (as root, via the guest agent): refuse an address
    another leg already holds, write the leg's netplan file, rename the
    hotplugged NIC, apply. Prints `AXR_C2_OK` or `AXR_C2_CONFLICT <iface>`."""
    net = ipaddress.ip_network(f"{c2_ip}/{prefix}", strict=False)
    iface = c2_iface(vnet_id)
    routes = ""
    if gateway:
        routes = (
            "      routes:\n"
            f"        - {{to: {net}, scope: link, table: {table}}}\n"
            f"        - {{to: default, via: {gateway}, table: {table}}}\n"
            "      routing-policy:\n"
            f"        - {{from: {c2_ip}, table: {table}}}\n"
        )
    yaml = (
        "# CALDERA C2 leg (twin-egress-containment D5), written by axrange attach-c2-leg.\n"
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
        f"      addresses: [{c2_ip}/{prefix}]\n"
        f"{routes}"
    )
    path = c2_netplan_path(vnet_id)
    return f"""set -e
held=$(ip -4 -o addr show to {shlex.quote(str(net))} | awk '{{print $2}}' | grep -vx {shlex.quote(iface)} | head -1)
if [ -n "$held" ]; then echo "AXR_C2_CONFLICT $held"; exit 0; fi
umask 077
cat > {shlex.quote(path)} <<'AXR_C2_EOF'
{yaml}AXR_C2_EOF
udevadm trigger --action=add --subsystem-match=net
udevadm settle --timeout=10 || true
netplan apply 2>&1 | grep -v openvswitch || true
for i in 1 2 3 4 5 6 7 8 9 10; do
  ip -4 -o addr show dev {shlex.quote(iface)} 2>/dev/null | grep -q " {c2_ip}/" && {{ echo AXR_C2_OK; exit 0; }}
  sleep 1
done
echo "AXR_C2_FAIL no {c2_ip} on {iface}"; ip -br addr; exit 1
"""


def render_c2_unleg_script(vnet_id: str) -> str:
    """Shell run on the box before its NIC is removed: drop the leg's netplan
    file and address. Prints `AXR_C2_GONE`."""
    iface = c2_iface(vnet_id)
    return f"""rm -f {shlex.quote(c2_netplan_path(vnet_id))}
ip -4 addr flush dev {shlex.quote(iface)} 2>/dev/null || true
netplan apply 2>&1 | grep -v openvswitch || true
echo AXR_C2_GONE
"""
