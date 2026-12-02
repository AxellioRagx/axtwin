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

#: The router uplink leg the planner synthesizes (`pass1_emit`). It is the one
#: data-plane NIC still allowed on a non-engine bridge, until decision D1
#: (design §7.2) moves it to the twin's sink segment.
WAN_NET_ID = "__wan__"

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
