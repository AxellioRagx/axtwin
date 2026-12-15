"""`axrange contain status` -- READ-ONLY report of the twin-egress boundary
(docs/design/twin-egress-containment.md §8.2 D12, Phase 1).

`gather_status` is pure: it takes a `run(cmd) -> stdout` callable (production
wraps `run_ssh`; tests pass fixture strings) and returns a `ContainStatus`.
Every command it issues only READS the node.

Violations (each kind is a gauge in `--format prometheus`):
  * nonengine_bridge -- a `te-`/`tfc-`/`exr-` VM NIC on a bridge that is not an
    engine bridge, EXCEPT the sanctioned D13 window leg on `axprov0` (R2).
  * forward_guard    -- the axr_contain FORWARD/INPUT drop rules are missing or
    incomplete. This -- not the per-bridge `forwarding` sysctl -- is the real
    enforcement: PVE sets `conf/<bridge>/forwarding=1` on EVERY bridge it owns
    (corp and engine alike), so per-bridge forwarding=1 is the steady state and
    is NOT a violation; the nft FORWARD chain's iif+oif drops are what contain.
  * ipv6             -- an engine bridge with IPv6 enabled (disable_ipv6=0).
  * snat             -- a SNAT/MASQUERADE rule that would NAT twin egress: no
    source match (match-all) or a source overlapping an engine subnet CIDR
    (from /etc/pve/sdn/subnets.cfg, engine vnets only). Non-twin SNAT is fine.

Limitation: the D13 window leg (`axprov0`) is exempted by bridge NAME only, not
by whether a window is actually open (the node read alone cannot tell). A twin
left on axprov0 after its window closed is passed silently; bounded -- it
reaches only its L2 mirror peer.

All remote reads go out as ONE combined command (`COMBINED_CMD`) whose output
is split on `===AXR:<name>===` delimiter lines.
"""
from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Callable

from axrange.adapter_proxmox.containment import is_engine_bridge
from axrange.adapter_proxmox.window import AXPROV_BRIDGE

RunFn = Callable[[str], str]

VM_NAME_PREFIXES = ("te-", "tfc-", "exr-")
VIOLATION_KINDS = ("nonengine_bridge", "forward_guard", "ipv6", "snat")

NFT_JSON_CMD = "nft -j list table inet axr_contain 2>/dev/null; true"
NFT_TEXT_CMD = "nft list table inet axr_contain 2>/dev/null; true"
# Every VM's CURRENT config (the part before the first [PENDING]/[snapshot]).
VM_CONF_CMD = (
    "for f in /etc/pve/qemu-server/*.conf; do [ -f \"$f\" ] || continue; "
    "echo \"VMID=$(basename \"$f\" .conf)\"; sed -n '/^\\[/q;p' \"$f\"; done; true"
)
SYSCTL_CMD = (
    "for d in /sys/class/net/*; do b=${d##*/}; "
    "f=$(cat /proc/sys/net/ipv4/conf/$b/forwarding 2>/dev/null); "
    "v=$(cat /proc/sys/net/ipv6/conf/$b/disable_ipv6 2>/dev/null); "
    "echo \"$b ${f:--} ${v:--}\"; done; true"
)
SNAT_CMD = (
    "nft list ruleset 2>/dev/null | grep -Ei 'snat|masquerade'; "
    "iptables -t nat -S 2>/dev/null | grep -E -- '-j (SNAT|MASQUERADE)'; true"
)
SUBNETS_CMD = "cat /etc/pve/sdn/subnets.cfg 2>/dev/null; true"

_SECTIONS = (
    ("nft_json", NFT_JSON_CMD), ("nft_text", NFT_TEXT_CMD),
    ("vmconf", VM_CONF_CMD), ("sysctl", SYSCTL_CMD),
    ("nat", SNAT_CMD), ("subnets", SUBNETS_CMD),
)
_DELIM_RE = re.compile(r"^===AXR:(\w+)===\s*$")
# One SSH round trip; each sub-command already ends `; true`. Units MUST be
# joined with `; ` (not a space): each ends in `true`, so a space would make the
# next unit's `echo` an argument to that `true` and swallow the delimiter,
# collapsing every later section into the first one.
COMBINED_CMD = "; ".join(f"echo '===AXR:{n}==='; {c}" for n, c in _SECTIONS)


def split_sections(blob: str) -> dict[str, str]:
    """Split the combined output on `===AXR:<name>===` lines."""
    out: dict[str, list[str]] = {}
    cur: list[str] | None = None
    for line in blob.splitlines():
        m = _DELIM_RE.match(line)
        if m:
            cur = out.setdefault(m.group(1), [])
        elif cur is not None:
            cur.append(line)
    return {k: "\n".join(v) + "\n" for k, v in out.items()}


@dataclass
class Violation:
    kind: str
    subject: str
    detail: str = ""


@dataclass
class ContainStatus:
    reachable: bool = False
    error: str = ""
    # chain -> {"packets": n, "bytes": n}; absent chain = table not installed
    drops: dict[str, dict[str, int]] = field(default_factory=dict)
    table_present: bool = False
    violations: list[Violation] = field(default_factory=list)

    def count(self, kind: str) -> int:
        return sum(1 for v in self.violations if v.kind == kind)

    @property
    def ok(self) -> bool:
        return self.reachable and self.table_present and not self.violations


def _sum_drops(rules: list[tuple[str, int, int]]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {"input": {"packets": 0, "bytes": 0},
                                      "forward": {"packets": 0, "bytes": 0}}
    for chain, pk, by in rules:
        if chain in out:
            out[chain]["packets"] += pk
            out[chain]["bytes"] += by
    return out


def parse_nft_json(text: str) -> dict[str, dict[str, int]] | None:
    """Per-chain drop-rule counter totals from `nft -j`, or None if unparsable
    / the table is absent."""
    try:
        doc = json.loads(text)
    except (ValueError, TypeError):
        return None
    items = doc.get("nftables") if isinstance(doc, dict) else None
    if not items or not any("table" in i for i in items if isinstance(i, dict)):
        return None
    rules: list[tuple[str, int, int]] = []
    for it in items:
        r = it.get("rule") if isinstance(it, dict) else None
        if not r:
            continue
        exprs = r.get("expr") or []
        if not any(isinstance(e, dict) and "drop" in e for e in exprs):
            continue
        for e in exprs:
            if isinstance(e, dict) and "counter" in e:
                c = e["counter"] or {}
                rules.append((r.get("chain", ""), int(c.get("packets", 0)),
                              int(c.get("bytes", 0))))
    return _sum_drops(rules)


_CHAIN_RE = re.compile(r"^\s*chain\s+(\w+)\s*\{")
_CNT_DROP_RE = re.compile(r"counter packets (\d+) bytes (\d+)\s+drop\b")


def parse_nft_text(text: str) -> dict[str, dict[str, int]] | None:
    if "table inet axr_contain" not in text:
        return None
    chain = ""
    rules: list[tuple[str, int, int]] = []
    for line in text.splitlines():
        m = _CHAIN_RE.match(line)
        if m:
            chain = m.group(1)
        for m in _CNT_DROP_RE.finditer(line):
            rules.append((chain, int(m.group(1)), int(m.group(2))))
    return _sum_drops(rules)


def _guard_from_json(text: str) -> dict[str, bool] | None:
    try:
        doc = json.loads(text)
    except (ValueError, TypeError):
        return None
    items = doc.get("nftables") if isinstance(doc, dict) else None
    if not items or not any("table" in i for i in items if isinstance(i, dict)):
        return None
    inp = iif = oif = False
    for it in items:
        r = it.get("rule") if isinstance(it, dict) else None
        if not r or not any(isinstance(e, dict) and "drop" in e for e in (r.get("expr") or [])):
            continue
        chain = r.get("chain", "")
        metas = {
            e["match"]["left"]["meta"]["key"]
            for e in r.get("expr") or []
            if isinstance(e, dict) and isinstance(e.get("match"), dict)
            and isinstance(e["match"].get("left"), dict)
            and isinstance(e["match"]["left"].get("meta"), dict)
        }
        if chain == "input":
            inp = True
        if chain == "forward" and "iifname" in metas:
            iif = True
        if chain == "forward" and "oifname" in metas:
            oif = True
    return {"input_drop": inp, "forward_iif_drop": iif, "forward_oif_drop": oif}


def _guard_from_text(text: str) -> dict[str, bool] | None:
    if "table inet axr_contain" not in text:
        return None
    chain = ""
    inp = iif = oif = False
    for line in text.splitlines():
        m = _CHAIN_RE.match(line)
        if m:
            chain = m.group(1)
            continue
        if "drop" in line:
            if chain == "input" and "iifname" in line:
                inp = True
            if chain == "forward" and "iifname" in line:
                iif = True
            if chain == "forward" and "oifname" in line:
                oif = True
    return {"input_drop": inp, "forward_iif_drop": iif, "forward_oif_drop": oif}


def forward_guard_ok(nft_json_text: str, nft_text: str) -> bool | None:
    """True if the axr_contain INPUT drop and the FORWARD iif+oif drops are all
    present (the real containment enforcement); False if the table is present
    but any is missing; None if the table can't be parsed (can't tell -> don't
    flag)."""
    g = _guard_from_json(nft_json_text)
    if g is None:
        g = _guard_from_text(nft_text)
    if g is None:
        return None
    return g["input_drop"] and g["forward_iif_drop"] and g["forward_oif_drop"]


def parse_vm_nics(text: str) -> list[tuple[str, str, str, str]]:
    """`VMID=..` + conf lines -> [(vmid, name, netN, bridge)]."""
    out: list[tuple[str, str, str, str]] = []
    vmid = name = ""
    nics: list[tuple[str, str]] = []

    def flush() -> None:
        if vmid and name.startswith(VM_NAME_PREFIXES):
            out.extend((vmid, name, k, br) for k, br in nics)

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("VMID="):
            flush()
            vmid, name, nics = line[5:], "", []
        elif line.startswith("name:"):
            name = line[5:].strip()
        else:
            m = re.match(r"^(net\d+):.*\bbridge=([^,\s]+)", line)
            if m:
                nics.append((m.group(1), m.group(2)))
    flush()
    return out


def parse_engine_cidrs(text: str) -> list[ipaddress.IPv4Network]:
    """`/etc/pve/sdn/subnets.cfg` -> CIDRs of subnets on ENGINE vnets only.

    Stanza: `subnet: <zone>-<ip>-<prefix>` followed by tab-indented `vnet <v>`.
    """
    out: list[ipaddress.IPv4Network] = []
    sid = vnet = ""

    def flush() -> None:
        m = re.search(r"(\d+\.\d+\.\d+\.\d+)-(\d+)$", sid)
        if m and vnet and is_engine_bridge(vnet):
            try:
                out.append(ipaddress.ip_network(f"{m.group(1)}/{m.group(2)}", strict=False))
            except ValueError:
                pass

    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("subnet:"):
            flush()
            sid, vnet = line[7:].strip(), ""
        elif line.startswith("vnet ") and sid:
            vnet = line[5:].strip()
    flush()
    return out


_IPT_SRC_RE = re.compile(r"(!\s+)?-s\s+(\S+)")
_NFT_SRC_RE = re.compile(r"\bip\s+saddr\s+(!=\s*)?(\{[^}]*\}|\S+)")


def _nets(tokens: str) -> list[ipaddress.IPv4Network] | None:
    nets = []
    for t in re.split(r"[,\s{}]+", tokens):
        if not t:
            continue
        try:
            nets.append(ipaddress.ip_network(t, strict=False))  # bare IP -> /32
        except ValueError:
            return None
    return nets or None


def snat_source(line: str) -> list[ipaddress.IPv4Network] | None:
    """Source networks a SNAT/MASQUERADE rule is restricted to; None = no usable
    source match (match-all, negated or unparsable -- treated as matching twins).
    iptables form `-s <cidr>`; nft form `ip saddr <cidr>|{a, b}`."""
    m = _IPT_SRC_RE.search(line)
    if m:
        return None if m.group(1) else _nets(m.group(2))
    m = _NFT_SRC_RE.search(line)
    if m:
        return None if m.group(1) else _nets(m.group(2))
    return None


def snat_hits_twins(line: str, engine: list[ipaddress.IPv4Network]) -> bool:
    src = snat_source(line)
    if src is None:
        return True
    return any(s.overlaps(e) for s in src for e in engine)


def is_window_leg(bridge: str) -> bool:
    """The D13 sanctioned window leg: a twin NIC on the provisioning bridge.

    Exempted by bridge name ONLY -- not by whether a window is actually open
    (the node read can't tell); a twin left on axprov0 after its window closed
    passes silently (bounded: it reaches only its L2 mirror peer)."""
    return bridge == AXPROV_BRIDGE


def gather_status(run: RunFn) -> ContainStatus:
    st = ContainStatus()
    try:
        sec = split_sections(run(COMBINED_CMD))
    except Exception as e:  # noqa: BLE001 -- unreachable node is a status, not a crash
        st.error = f"{type(e).__name__}: {e}"
        return st
    drops = parse_nft_json(sec.get("nft_json", ""))
    if drops is None:
        drops = parse_nft_text(sec.get("nft_text", ""))
    vm_text = sec.get("vmconf", "")
    sysctl_text = sec.get("sysctl", "")
    snat_text = sec.get("nat", "")
    engine_cidrs = parse_engine_cidrs(sec.get("subnets", ""))
    st.reachable = True
    st.table_present = drops is not None
    st.drops = drops or {}

    for vmid, name, net, br in parse_vm_nics(vm_text):
        if is_engine_bridge(br) or is_window_leg(br):
            continue
        st.violations.append(Violation(
            "nonengine_bridge", f"{name} ({vmid}) {net}", f"bridge={br}"))

    # The real forward enforcement is the nft FORWARD chain's drop rules, NOT
    # the per-bridge forwarding sysctl (PVE sets forwarding=1 on every bridge it
    # owns, so that would be permanently true). Flag only a missing/incomplete
    # axr_contain guard.
    if st.table_present and forward_guard_ok(
            sec.get("nft_json", ""), sec.get("nft_text", "")) is False:
        st.violations.append(Violation(
            "forward_guard", "axr_contain",
            "INPUT/FORWARD drop rules missing or incomplete"))

    for line in sysctl_text.splitlines():
        parts = line.split()
        if len(parts) != 3 or not is_engine_bridge(parts[0]):
            continue
        br, _fwd, dis6 = parts
        if dis6 == "0":
            st.violations.append(Violation("ipv6", br, "disable_ipv6=0"))

    for raw in snat_text.splitlines():
        line = raw.strip()
        if not line or re.match(r"(chain|table)\b", line):
            continue
        if snat_hits_twins(line, engine_cidrs):
            st.violations.append(Violation("snat", "host", line[:160]))
    return st


def summary_line(st: ContainStatus) -> str:
    if not st.reachable:
        return f"containment: unreachable ({st.error})"
    if not st.table_present:
        return f"containment: axr_contain table ABSENT, {len(st.violations)} violation(s)"
    return (f"containment: drops in={st.drops['input']['packets']} "
            f"fwd={st.drops['forward']['packets']} pkts, "
            f"{len(st.violations)} violation(s)")


def render_human(st: ContainStatus) -> str:
    lines = [summary_line(st)]
    if st.reachable:
        for ch in ("input", "forward"):
            d = st.drops.get(ch)
            if d:
                lines.append(f"  drops[{ch}]: {d['packets']} packets, {d['bytes']} bytes")
        if not st.table_present:
            lines.append("  [VIOLATION] nft table inet axr_contain not installed")
        for v in st.violations:
            lines.append(f"  [VIOLATION] {v.kind}: {v.subject} {v.detail}".rstrip())
        if st.ok:
            lines.append("  clean: no violations")
    return "\n".join(lines) + "\n"


def render_prometheus(st: ContainStatus) -> str:
    o = [
        "# HELP axrange_contain_up 1 if the PVE node was reachable for the containment check.",
        "# TYPE axrange_contain_up gauge",
        f"axrange_contain_up {1 if st.reachable else 0}",
    ]
    if st.reachable:
        o += [
            "# HELP axrange_contain_drops_total Packets dropped by the axr_contain table, by chain.",
            "# TYPE axrange_contain_drops_total counter",
        ]
        for ch in ("input", "forward"):
            o.append(f'axrange_contain_drops_total{{chain="{ch}"}} '
                     f'{st.drops.get(ch, {}).get("packets", 0)}')
        o += [
            "# HELP axrange_contain_violations Containment violations found, by kind.",
            "# TYPE axrange_contain_violations gauge",
        ]
        for k in VIOLATION_KINDS:
            o.append(f'axrange_contain_violations{{kind="{k}"}} {st.count(k)}')
        o += [
            "# HELP axrange_contain_table_present 1 if the axr_contain nft table is installed.",
            "# TYPE axrange_contain_table_present gauge",
            f"axrange_contain_table_present {1 if st.table_present else 0}",
        ]
    return "\n".join(o) + "\n"
