"""The D13 provisioning-window XOR interlock (docs/design/twin-egress-containment.md §8.6).

The window (a transient egress leg to the pinned mirror) and the adversary
(a planted Sandcat agent) must NEVER coexist on a twin. This module is the
decision core of that mutual exclusion -- pure, state-derived, fail-closed --
beside `o2control/containment.py`'s `egress_live` (its sibling read-back of the
other half of the posture). It knows nothing of Proxmox or the guest; the live
`qm set` leg attach/detach and the exr arm wiring consume these verdicts.

TWO GATES, each reading the OTHER half's GROUND TRUTH from `state.db`
(§8.6 "the XOR is the actual NIC set, not a flag" -- the recorded flag is the
operator-facing convenience; the authoritative readings are the live NIC and
the planted agent, which the orchestrator probes and records here):

  * **`window_open_gate`** -- may a window OPEN on this twin? Refuses if the
    twin is armed now, AND (the lifecycle rule, §8.6) if it was EVER armed:
    "a window may open only on a twin that has never been armed." You cannot
    prove absence of a dormant implant on a once-compromised host, so the
    answer is structural -- once armed, a twin is finished and destroyed, never
    re-provisioned. `armed_ground_truth` reads both `armed_now` and
    `ever_armed` for exactly this.
  * **`arm_gate`** -- may an adversary PLANT on this twin? Refuses if a window
    is open, and if the router's live egress does not read verified `measure`
    (the caller passes that read-back from `containment.egress_live`). Both
    halves must be contained before an agent is allowed to run.

Both fail CLOSED: any uncertainty -- an unreadable state, a window whose status
cannot be determined -- denies the transition, landing in the safe corner
(measure + disarmed), never "open and armed."

`xor_lock` is the per-twin serialization (§8.6 "one per-twin lock, no TOCTOU"):
a `StateStore` lease keyed on the twin, held across a transition so a window
open and an arm cannot interleave their check-then-act. Both paths take it.

GROUND TRUTH, not new schema (LES-037 -- reuse the state the engine already
writes):
  * armed  = a non-destroyed `exr` deploy of this twin with a completed/pending
    `install-agent` (`agent_kind="adversary"`) op -- the SAME scan
    `exercise._check_no_live_host_overlap` already does; `ever_armed` is that
    scan WITHOUT `exclude_destroyed` (a destroyed exr run still means the twin
    was once armed).
  * window = a `window` marker merged onto the twin's `configure-router` op row
    outputs (co-located with `egress_live`'s `egress_phase`), written by the
    orchestrator when it attaches/detaches the leg.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import ipaddress
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

#: The op + discriminator that mean "this twin has an adversary planted".
_INSTALL_AGENT_OP = "install-agent"
_ADVERSARY_KIND = "adversary"

#: Scenario key of the per-twin XOR lease. Distinct from any deploy's own
#: scenario_id, so taking it never collides with a te/tfc/tap/exr lease -- it
#: serializes ONLY window-vs-arm transitions for one twin.
def xor_scenario_id(twin: str) -> str:
    return f"d13-xor-{twin}"


class WindowError(Exception):
    """A window/arm transition that cannot or must not run. The message names
    the twin and the fix (fail-loud, LES-001/LES-098)."""

    def __init__(self, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------
# Armed ground truth -- derived purely from state.db exr rows.
# ---------------------------------------------------------------------------
@dataclass
class ArmedState:
    twin: str
    armed_now: bool               # a NON-destroyed exr adversary plant exists
    ever_armed: bool              # ANY exr adversary plant ever existed (incl destroyed)
    live_plants: list[str] = field(default_factory=list)   # non-destroyed exr deploy ids
    past_plants: list[str] = field(default_factory=list)   # destroyed exr deploy ids

    def to_dict(self) -> dict[str, Any]:
        return {
            "twin": self.twin, "armed_now": self.armed_now,
            "ever_armed": self.ever_armed,
            "live_plants": list(self.live_plants),
            "past_plants": list(self.past_plants),
        }


def _deploy_has_adversary_plant(store: Any, deploy_id: str) -> bool:
    """True if this exr deploy composed an adversary `install-agent` op. Reads
    the persisted op rows (written `pending` before execution), so a run that
    has not finished executing still counts as armed -- the safe reading."""
    from axrange.planner.opview import op_fields

    for op in store.ops_for_deploy(deploy_id):
        if op.op_name != _INSTALL_AGENT_OP:
            continue
        _name, _scope, inp, _out = op_fields(op)
        if inp.get("agent_kind") == _ADVERSARY_KIND:
            return True
    return False


def armed_ground_truth(store: Any, twin: str) -> ArmedState:
    """Scan the twin's `exr` deploys for an adversary plant, now and ever. The
    plan_id prefix (`exr-<twin>-`) is the same cascade key `exercise.py` uses."""
    prefix = f"exr-{twin}-"
    live: list[str] = []
    past: list[str] = []
    for d in store.deploys_matching(tier="exr", plan_id_prefix=prefix, exclude_destroyed=False):
        if not _deploy_has_adversary_plant(store, d.deploy_id):
            continue
        status = str(getattr(getattr(d, "status", None), "value", getattr(d, "status", ""))).lower()
        (past if status == "destroyed" else live).append(d.deploy_id)
    return ArmedState(
        twin=twin, armed_now=bool(live), ever_armed=bool(live or past),
        live_plants=live, past_plants=past,
    )


# ---------------------------------------------------------------------------
# Window ground truth -- the `window` marker on the twin's configure-router row.
# ---------------------------------------------------------------------------
@dataclass
class WindowState:
    twin: str
    open: bool
    since: Optional[str] = None
    leg_iface: Optional[str] = None
    expires_at: Optional[str] = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "twin": self.twin, "open": self.open, "since": self.since,
            "leg_iface": self.leg_iface, "expires_at": self.expires_at,
        }


def _configure_router_outputs(store: Any, twin: str) -> Optional[dict[str, Any]]:
    """The edge `configure-router` op outputs (where the `window` marker lives),
    or None if the twin has no resolvable router (then it can hold no window).

    Selects the SAME op row `open_window`/`close_window` write through, by the
    same precedence as `containment._router_op_and_vmid`: a `configure-router`
    with a DECLARED `egress` input first (pre-D1), else the D1 TOPOLOGICAL edge
    router (`_topology`). Keying this read on the `egress` input alone made the
    marker unfindable on any post-D1 twin -- the write landed on the
    topological router, this read looked only for an egress-bearing one -- so
    `status` read `closed` and the XOR let arming through while a window was up.
    Read directly off the op rows (no vmid/completed gate a marker read does
    not need), not via a raising helper -- a twin with no router is a
    legitimate 'no window', not an error."""
    from axrange.planner.opview import op_fields

    crs = [
        (scope.get("host"), out or {}, inp or {})
        for name, scope, inp, out in (op_fields(op) for op in store.ops_for_deploy(twin))
        if name == "configure-router" and scope.get("host")
    ]
    if not crs:
        return None
    # (1) DECLARED egress input -- first router wins (the block is twin-level).
    for _host, out, inp in crs:
        if isinstance(inp.get("egress"), dict):
            return out
    # (2) D1 TOPOLOGICAL edge router -- the same one the write path resolved.
    try:
        from axrange.o2control.containment import _topology

        edge, _contained, _any = _topology(store, twin)
    except Exception:  # noqa: BLE001 -- inventory unreadable: no readable window
        edge = None
    if edge is not None:
        for host, out, _inp in crs:
            if host == edge.host_id:
                return out
    return None


def window_open_ground_truth(store: Any, twin: str) -> WindowState:
    """Read the recorded `window` marker. Absent/unreadable -> closed (a twin
    with no router cannot hold a window). A marker with `open: true` is open."""
    out = _configure_router_outputs(store, twin)
    if not out:
        return WindowState(twin=twin, open=False)
    win = out.get("window")
    if not isinstance(win, dict):
        return WindowState(twin=twin, open=False)
    return WindowState(
        twin=twin, open=bool(win.get("open")), since=win.get("since"),
        leg_iface=win.get("leg_iface"), expires_at=win.get("expires_at"),
        raw=dict(win),
    )


# ---------------------------------------------------------------------------
# The two gates. Both fail CLOSED.
# ---------------------------------------------------------------------------
@dataclass
class GateVerdict:
    allowed: bool
    why: str = ""
    armed: Optional[ArmedState] = None
    window: Optional[WindowState] = None


def window_open_gate(store: Any, twin: str) -> GateVerdict:
    """May a provisioning window OPEN on `twin`? Refuses a twin that is armed
    now, or was EVER armed (the fresh-twin-only lifecycle rule, §8.6). The
    second clause is the one a naive XOR misses: a dormant implant survives an
    armed phase to fire during a later window, and absence of an implant on a
    once-compromised host cannot be proven -- so an ever-armed twin is refused
    structurally and must be destroyed and redeployed fresh."""
    try:
        armed = armed_ground_truth(store, twin)
    except Exception as e:  # noqa: BLE001 -- unreadable armed state fails CLOSED
        return GateVerdict(
            allowed=False,
            why=f"could not read {twin}'s adversary history ({e}); refusing to open a window",
        )
    if armed.armed_now:
        return GateVerdict(
            allowed=False, armed=armed,
            why=(f"{twin} is ARMED now (adversary plant{'s' if len(armed.live_plants) > 1 else ''} "
                 f"{armed.live_plants}); destroy the exercise run before opening a window"),
        )
    if armed.ever_armed:
        return GateVerdict(
            allowed=False, armed=armed,
            why=(f"{twin} has been armed before ({armed.past_plants}); D13 opens a window only on a "
                 "never-armed twin -- a once-armed twin is contaminated and must be destroyed and "
                 "redeployed fresh, never re-provisioned"),
        )
    return GateVerdict(allowed=True, armed=armed)


def arm_gate(store: Any, twin: str, *, egress_contained: bool) -> GateVerdict:
    """May an adversary PLANT (arm) on `twin`? Refuses if a window is open, and
    if the router's live egress is not verified `measure` (the caller passes
    `egress_contained` from `containment.egress_live(...).contained`). Both
    halves must be contained before an agent runs -- there must be no instant
    when 'agent running' and 'egress reachable' coexist (§8.6)."""
    try:
        window = window_open_ground_truth(store, twin)
    except Exception as e:  # noqa: BLE001 -- unreadable window state fails CLOSED
        return GateVerdict(
            allowed=False,
            why=f"could not read {twin}'s window state ({e}); refusing to arm",
        )
    if window.open:
        return GateVerdict(
            allowed=False, window=window,
            why=(f"a provisioning window is OPEN on {twin} "
                 f"(leg {window.leg_iface or '?'}, since {window.since or '?'}); "
                 "close it before arming"),
        )
    if not egress_contained:
        return GateVerdict(
            allowed=False, window=window,
            why=(f"{twin}'s router egress does not read back as verified 'measure'; "
                 "arming is refused until it is contained"),
        )
    return GateVerdict(allowed=True, window=window)


# ---------------------------------------------------------------------------
# The per-twin XOR lock (no TOCTOU). Both transitions take it.
# ---------------------------------------------------------------------------
@contextmanager
def xor_lock(store: Any, twin: str, holder: str, *, ttl_s: float = 300.0) -> Iterator[None]:
    """Hold the per-twin XOR lease across a window-open or arm transition, so
    the gate check and the act cannot interleave with the other transition.
    `holder` is the acquiring deploy/op id (for the diagnostic when it is held).
    Raises `WindowError` if another transition holds it. Released on exit even
    if the body raises."""
    sid = xor_scenario_id(twin)
    lease = store.acquire_lease(sid, holder, ttl_s=ttl_s)
    if not lease.acquired:
        raise WindowError(
            f"another window/arm transition is in progress for {twin} "
            f"(held by {lease.held_by_deploy_id!r}); retry once it releases",
            status=409,
        )
    try:
        yield
    finally:
        try:
            store.release_lease(sid, holder)
        except Exception:  # noqa: BLE001 -- best-effort release; the TTL reclaims it anyway
            pass


def window_marker(*, open: bool, leg_iface: Optional[str] = None,
                  expires_at: Optional[str] = None, now: Optional[str] = None) -> dict[str, Any]:
    """The `window` dict the orchestrator merges onto the twin's
    `configure-router` row (via `StateStore.merge_op_outputs`) when it
    attaches/detaches the leg -- the operator-facing record `te info` reads.
    Closing writes `open: false` (not a delete), so the row always carries the
    last known state rather than reverting to 'never had a window'."""
    stamp = now or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "open": bool(open),
        "since": stamp if open else None,
        "closed_at": None if open else stamp,
        "leg_iface": leg_iface,
        "expires_at": expires_at,
    }


# ---------------------------------------------------------------------------
# Live open/close orchestration -- the XOR gate + lock around the adapter's
# `attach_window_leg`/`detach_window_leg`. Operator-driven (like `te egress`),
# not a plan op; works through an injected `backend` seam so it is testable
# with a fake (same posture as `containment.egress_live`'s injected `ga`).
# ---------------------------------------------------------------------------
def twin_leg_token(twin: str) -> str:
    """A short, stable iface token for a twin's window leg (`wp<token>`,
    <= 15 chars). A hash of the deploy id -- independent of any vnet, since the
    leg lives on `axprov0`, not a twin vnet."""
    return hashlib.sha1(twin.encode()).hexdigest()[:8]


def default_window_ip(twin: str) -> str:
    """A deterministic router-side address on the provisioning subnet
    (`10.255.244.0/24`), avoiding `.0/.1/.10` (mirror) and the broadcast. One
    leg per subnet is enforced by the leg script's own conflict probe."""
    net = ipaddress.ip_network("10.255.244.0/24")
    octet = 20 + (int(hashlib.sha1(twin.encode()).hexdigest(), 16) % 220)  # 20..239
    return str(net.network_address + octet)


@dataclass
class WindowOpenResult:
    twin: str
    leg_iface: str
    win_ip: str
    win_nic: str
    expires_at: Optional[str] = None


def _resolve_router(store: Any, twin: str) -> tuple[Any, int, str]:
    """`(configure-router op row, router vmid, twin plan_id)` -- reuses
    `containment._router_op_and_vmid` (the same resolve `egress_live` uses, so
    a twin with no router/egress posture fails the same way) and adapts its
    error type. LES-037: do not re-walk the ops here."""
    from axrange.o2control.containment import ContainmentError, _router_op_and_vmid

    try:
        cr_row, _host, vmid = _router_op_and_vmid(store, twin)
    except ContainmentError as e:
        raise WindowError(str(e), status=400) from e
    deploy = store.get_deploy(twin)
    plan_id = getattr(deploy, "plan_id", None) or twin
    return cr_row, int(vmid), str(plan_id)


def _expiry_stamp(seconds: int, now: Optional[str]) -> str:
    """ISO deadline `seconds` from `now` (or wall-clock now) -- the marker's
    operator-facing `expires_at`, parallel to the node-side timer's fire time."""
    base = (
        _dt.datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)
        if now else _dt.datetime.now(_dt.timezone.utc)
    )
    return (base + _dt.timedelta(seconds=int(seconds))).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_window(
    store: Any, twin: str, *, backend: Any, node: str,
    win_ip: Optional[str] = None, prefix: int = 24,
    mirror_ip: Optional[str] = None, expire_seconds: Optional[int] = None,
    expires_at: Optional[str] = None, now: Optional[str] = None, timeout_s: int = 180,
) -> WindowOpenResult:
    """Open a provisioning window on `twin`: under the per-twin XOR lock, pass
    the window-open gate (never-armed), attach the `axprov0` leg to the router
    (`backend.attach_window_leg`), arm the hypervisor-side expiry timer (when
    `expire_seconds` is given), and record the open `window` marker. Fail loud
    (`WindowError`) if the gate refuses or the attach fails -- and on failure
    the marker is NOT written, so the record never claims a window that did not
    actually open. The expiry is armed BEFORE the marker is written, so a window
    recorded open always has its deadline already set on the node (a crash after
    attach but before arming expiry fails closed: the leg is up but unrecorded,
    which no reader treats as a clean window)."""
    cr_row, vmid, plan_id = _resolve_router(store, twin)
    token = twin_leg_token(twin)
    ip = win_ip or default_window_ip(twin)
    deadline = expires_at
    if expire_seconds is not None and deadline is None:
        deadline = _expiry_stamp(expire_seconds, now)
    with xor_lock(store, twin, f"window-open:{twin}"):
        gate = window_open_gate(store, twin)
        if not gate.allowed:
            raise WindowError(f"refusing to open a window on {twin}: {gate.why}", status=409)
        kwargs: dict[str, Any] = dict(
            node=node, vmid=vmid, twin_token=token, win_ip=ip, prefix=prefix,
            plan_id=plan_id, timeout_s=timeout_s,
        )
        if mirror_ip is not None:
            kwargs["mirror_ip"] = mirror_ip
        res = backend.attach_window_leg(**kwargs)
        if expire_seconds is not None:
            backend.schedule_window_expiry(
                node=node, vmid=vmid, nic=res.get("win_nic"), twin_token=token,
                seconds=int(expire_seconds),
            )
        marker = window_marker(
            open=True, leg_iface=res.get("win_iface"), expires_at=deadline, now=now,
        )
        store.merge_op_outputs(twin, cr_row.op_id, {"window": marker})
    return WindowOpenResult(
        twin=twin, leg_iface=res.get("win_iface") or "", win_ip=res.get("win_ip") or ip,
        win_nic=res.get("win_nic") or "", expires_at=deadline,
    )


def data_plane_vmids(store: Any, twin: str) -> list[int]:
    """The twin's DATA-PLANE VM ids -- every host that is neither a router nor a
    sink (the hosts a provisioning run installs real packages on). Read from the
    twin inventory (`build_twin_inventory`, LES-037), the same op rows the
    topology resolver uses. A host with no recorded vmid is skipped."""
    from axrange.o2control.containment import _is_sink_role
    from axrange.planner.inventory import build_twin_inventory

    inv = build_twin_inventory(store, twin)
    out: list[int] = []
    for h in inv.hosts:
        if str(h.kind or "").lower() == "router":
            continue
        if _is_sink_role(h.role) or _is_sink_role(h.role_baseline):
            continue
        if h.vmid is not None:
            out.append(int(h.vmid))
    return out


@dataclass
class HostProvisionSpec:
    """What the provisioning window does on ONE data-plane host: install
    `packages` from the pinned mirror, THEN run each of `scripts` (a
    `{"name": str, "content": str}` dict -- a twin's `serve-*.sh`) offline over
    QGA. An empty `packages` pins apt but installs nothing."""

    packages: list[str] = field(default_factory=list)
    scripts: list[dict[str, str]] = field(default_factory=list)


def _as_spec(value: Any) -> HostProvisionSpec:
    """Normalize a `host_packages` value: a `HostProvisionSpec` as-is, anything
    else (the legacy bare package list, or None) = packages-only, no scripts."""
    if isinstance(value, HostProvisionSpec):
        return value
    return HostProvisionSpec(packages=[str(p) for p in (value or [])])


@dataclass
class HostProvisionResult:
    vmid: int
    sources: str = ""
    installed: Optional[str] = None
    scripts_run: list[str] = field(default_factory=list)


@dataclass
class ProvisionWindowResult:
    twin: str
    leg_iface: str
    hosts: list[HostProvisionResult]
    closed: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "twin": self.twin, "leg_iface": self.leg_iface, "closed": self.closed,
            "hosts": [
                {"vmid": h.vmid, "sources": h.sources, "installed": h.installed,
                 "scripts_run": list(h.scripts_run)}
                for h in self.hosts
            ],
        }


def run_provisioning_window(
    store: Any, twin: str, *, backend: Any, node: str,
    host_packages: dict[int, Any], expire_seconds: Optional[int] = 1800,
    key_asc_path: Optional[str] = None, now: Optional[str] = None,
    timeout_s: int = 600,
) -> ProvisionWindowResult:
    """The full XOR-safe provisioning cycle (§8.6 part C, brick 3): open a
    window, then for each data-plane VM pin apt at the mirror, install its
    packages and run its serve scripts, then remove every pin and CLOSE the
    window.

    `host_packages` maps a data-plane vmid to either a bare list of package
    atoms (packages-only; an empty list pins apt but installs nothing) or a
    `HostProvisionSpec` (packages THEN scripts). Scripts run offline over QGA
    after the packages, never through apt/ansible. `data_plane_vmids` builds
    the key set; the caller supplies the content, so this driver stays
    independent of where it comes from.

    Hosts run sequentially in mapping order, each its packages then its
    scripts. There is NO cross-host ordering or barrier: a script that needs
    another host's service up is the operator's to re-run.

    THE SAFETY INVARIANT: the window ALWAYS closes. The install loop runs inside
    a `try` whose `finally` removes the mirror pin from every VM it touched and
    calls `close_window` -- so a failed install or script (or any exception)
    can never leave a twin sitting with an open egress leg. A failure is
    fail-fast (it aborts the run and propagates after the window is closed): a
    half-provisioned twin is the operator's to re-run, not something to paper
    over. The signing key is read and dearmored BEFORE the window opens, so a
    missing key fails with the twin still fully contained."""
    from axrange.adapter_proxmox.window import DEFAULT_MIRROR_KEY_ASC, load_mirror_keyring_b64

    if not host_packages:
        raise WindowError(f"no data-plane hosts to provision on {twin}", status=400)
    keyring_b64 = load_mirror_keyring_b64(key_asc_path or DEFAULT_MIRROR_KEY_ASC)

    win = open_window(
        store, twin, backend=backend, node=node,
        expire_seconds=expire_seconds, now=now, timeout_s=timeout_s,
    )
    hosts: list[HostProvisionResult] = []
    touched: list[int] = []
    try:
        for vmid, raw_spec in host_packages.items():
            vmid = int(vmid)
            spec = _as_spec(raw_spec)
            hr = HostProvisionResult(vmid=vmid)
            hosts.append(hr)
            hr.sources = backend.install_mirror_sources(
                node=node, vmid=vmid, keyring_b64=keyring_b64, timeout_s=timeout_s,
            )
            touched.append(vmid)
            atoms = [str(p) for p in spec.packages]
            if atoms:
                hr.installed = backend.install_packages(
                    node=node, vmid=vmid, packages=atoms, timeout_s=timeout_s,
                )
            for sc in spec.scripts:
                backend.run_guest_script(
                    node=node, vmid=vmid, name=str(sc["name"]),
                    content=str(sc["content"]), timeout_s=timeout_s,
                )
                hr.scripts_run.append(str(sc["name"]))
    finally:
        for vmid in touched:
            try:
                backend.remove_mirror_sources(node=node, vmid=int(vmid), timeout_s=60)
            except Exception:  # noqa: BLE001 -- pin removal is best effort; close is the real cut
                pass
        closed = close_window(store, twin, backend=backend, node=node, now=now)
    return ProvisionWindowResult(
        twin=twin, leg_iface=win.leg_iface, hosts=hosts, closed=closed,
    )


def close_window(
    store: Any, twin: str, *, backend: Any, node: str, now: Optional[str] = None,
    timeout_s: int = 60,
) -> str:
    """Close the window on `twin`: under the XOR lock, cancel any pending
    node-side expiry timer, detach the leg (`backend.detach_window_leg`,
    idempotent) and record the closed marker. Always allowed -- closing can only
    move toward the safe corner. The marker is written AFTER the detach, so a
    crash mid-close leaves the record saying 'open' (fail closed: a reader then
    still treats the twin as not-safe-to-arm until a clean close lands)."""
    cr_row, vmid, _plan_id = _resolve_router(store, twin)
    token = twin_leg_token(twin)
    with xor_lock(store, twin, f"window-close:{twin}"):
        cancel = getattr(backend, "cancel_window_expiry", None)
        if cancel is not None:
            cancel(node=node, twin_token=token)
        status = backend.detach_window_leg(
            node=node, vmid=vmid, twin_token=token, timeout_s=timeout_s,
        )
        store.merge_op_outputs(twin, cr_row.op_id, {"window": window_marker(open=False, now=now)})
    return status
