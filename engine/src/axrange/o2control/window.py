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
    #: One entry per OPEN leg (`host`/`leg_iface`/`since`/`expires_at`) -- a
    #: multi-router twin holds one leg per fronting router.
    legs: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "twin": self.twin, "open": self.open, "since": self.since,
            "leg_iface": self.leg_iface, "expires_at": self.expires_at,
            "legs": [dict(l) for l in self.legs], "leg_count": len(self.legs),
        }


def _configure_router_rows(store: Any, twin: str) -> list[tuple[str, Any]]:
    """Every `configure-router` op row of the twin as `(router host id, row)`."""
    from axrange.planner.opview import op_fields

    out: list[tuple[str, Any]] = []
    for op in store.ops_for_deploy(twin):
        name, scope, _inp, _out = op_fields(op)
        if name == "configure-router" and scope.get("host"):
            out.append((str(scope["host"]), op))
    return out


def _window_markers(store: Any, twin: str) -> list[tuple[str, dict[str, Any]]]:
    """Every `window` marker recorded on the twin's `configure-router` rows, as
    `(router host id, marker)`. Under D1 a twin has PARALLEL edge routers and a
    window leg lives on each router that fronts a provisioned host, so the
    marker is per router; the read spans ALL `configure-router` rows (not the
    provision host set, and not one 'edge' router) so any live leg anywhere
    reads as an open window -- fail-safe for the XOR. Read straight off the op
    rows (no inventory/vmid gate a marker read does not need); a twin with no
    router rows simply holds no window."""
    from axrange.planner.opview import op_fields

    out: list[tuple[str, dict[str, Any]]] = []
    for host, op in _configure_router_rows(store, twin):
        win = (op_fields(op)[3] or {}).get("window")
        if isinstance(win, dict):
            out.append((host, win))
    return out


def window_open_ground_truth(store: Any, twin: str) -> WindowState:
    """Read the recorded `window` markers. Absent/unreadable -> closed (a twin
    with no router cannot hold a window). OPEN if ANY router's marker is
    `open: true` (any live leg = window open); `legs` lists each open one."""
    markers = _window_markers(store, twin)
    open_legs = [
        {"host": host, "leg_iface": w.get("leg_iface"), "since": w.get("since"),
         "expires_at": w.get("expires_at")}
        for host, w in markers if w.get("open")
    ]
    if not open_legs:
        return WindowState(twin=twin, open=False)
    first = open_legs[0]
    sinces = sorted(l["since"] for l in open_legs if l.get("since"))
    expiries = sorted(l["expires_at"] for l in open_legs if l.get("expires_at"))
    raw = next(dict(w) for _h, w in markers if w.get("open"))
    return WindowState(
        twin=twin, open=True, since=sinces[0] if sinces else first.get("since"),
        leg_iface=first.get("leg_iface"), expires_at=expiries[0] if expiries else None,
        raw=raw, legs=open_legs,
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
                  expires_at: Optional[str] = None, now: Optional[str] = None,
                  router_vmid: Optional[int] = None, twin_token: Optional[str] = None,
                  win_ip: Optional[str] = None) -> dict[str, Any]:
    """The `window` dict the orchestrator merges onto the twin's
    `configure-router` row (via `StateStore.merge_op_outputs`) when it
    attaches/detaches the leg -- the operator-facing record `te info` reads.
    Closing writes `open: false` (not a delete), so the row always carries the
    last known state rather than reverting to 'never had a window'. An OPEN
    marker also records the leg's identity (`router_vmid`/`twin_token`/`win_ip`)
    so a close can detach it from recorded state alone, without the inventory."""
    stamp = now or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out: dict[str, Any] = {
        "open": bool(open),
        "since": stamp if open else None,
        "closed_at": None if open else stamp,
        "leg_iface": leg_iface,
        "expires_at": expires_at,
    }
    if open:
        out.update({"router_vmid": router_vmid, "twin_token": twin_token, "win_ip": win_ip})
    return out


# ---------------------------------------------------------------------------
# Live open/close orchestration -- the XOR gate + lock around the adapter's
# `attach_window_leg`/`detach_window_leg`. Operator-driven (like `te egress`),
# not a plan op; works through an injected `backend` seam so it is testable
# with a fake (same posture as `containment.egress_live`'s injected `ga`).
# ---------------------------------------------------------------------------
def twin_leg_token(twin: str, router_vmid: Optional[int] = None) -> str:
    """A short, stable iface token for a twin's window leg (`wp<token>`,
    <= 15 chars). A hash of the deploy id -- independent of any vnet, since the
    leg lives on `axprov0`, not a twin vnet. With `router_vmid` the token is
    per `(twin, router)`, so parallel routers on one node get distinct
    node-side expiry timer ids (keyed `(node, twin_token)`); `None` keeps the
    legacy single-router value."""
    seed = twin if router_vmid is None else f"{twin}:{int(router_vmid)}"
    return hashlib.sha1(seed.encode()).hexdigest()[:8]


_WIN_OCTET_LO, _WIN_OCTET_SPAN = 20, 220   # .20 .. .239


def default_window_ip(twin: str, router_vmid: Optional[int] = None) -> str:
    """A deterministic router-side address on the provisioning subnet
    (`10.255.244.0/24`), avoiding `.0/.1/.10` (mirror) and the broadcast. One
    leg per subnet is enforced by the leg script's own conflict probe. With
    `router_vmid` the address is per `(twin, router)` so parallel routers'
    `axprov0` legs differ; `None` keeps the legacy single-router value."""
    net = ipaddress.ip_network("10.255.244.0/24")
    seed = twin if router_vmid is None else f"{twin}:{int(router_vmid)}"
    octet = _WIN_OCTET_LO + (int(hashlib.sha1(seed.encode()).hexdigest(), 16) % _WIN_OCTET_SPAN)
    return str(net.network_address + octet)


@dataclass
class WindowLeg:
    """One router's leg of a window (what `open_window` attached)."""
    router_vmid: int
    host: str
    leg_iface: str
    win_ip: str
    win_nic: str
    twin_token: str


@dataclass
class WindowOpenResult:
    twin: str
    leg_iface: str
    win_ip: str
    win_nic: str
    expires_at: Optional[str] = None
    legs: list[WindowLeg] = field(default_factory=list)


@dataclass
class WindowRouter:
    """A contained router a window leg is attached to: its `configure-router`
    op row (where the marker is written), vmid, the twin's plan id, and the
    PER-ROUTER leg identity (`token` -> iface/expiry timer id, `win_ip`)."""
    cr_row: Any
    vmid: int
    plan_id: str
    token: str
    win_ip: str
    host: str = ""


def _resolve_router(store: Any, twin: str) -> tuple[Any, int, str]:
    """`(configure-router op row, router vmid, twin plan_id)` -- reuses
    `containment._router_op_and_vmid` (the same resolve `egress_live` uses, so
    a twin with no router/egress posture fails the same way) and adapts its
    error type. LES-037: do not re-walk the ops here. SINGLE router only; the
    window paths use `_resolve_window_routers`."""
    from axrange.o2control.containment import ContainmentError, _router_op_and_vmid

    try:
        cr_row, _host, vmid = _router_op_and_vmid(store, twin)
    except ContainmentError as e:
        raise WindowError(str(e), status=400) from e
    deploy = store.get_deploy(twin)
    plan_id = getattr(deploy, "plan_id", None) or twin
    return cr_row, int(vmid), str(plan_id)


def _twin_routers(store: Any, twin: str) -> tuple[list[WindowRouter], Any]:
    """`(contained routers with leg identity, inventory or None)` for the twin.

    Contained = a `kind: router` host with no `__wan__` leg (D1: every router
    is a parallel edge, default-routing to the sink). Leg identity is per
    router when the twin has more than one, and the legacy single-router
    identity otherwise (so a single-router twin is unchanged). A twin whose
    inventory shows no router falls back to the singular resolve (a pre-D1
    declared-`egress` twin)."""
    from axrange.planner.inventory import build_twin_inventory
    from axrange.planner.opview import op_fields

    try:
        inv = build_twin_inventory(store, twin)
    except Exception as e:  # noqa: BLE001 -- unreadable inventory: only the singular resolve is possible
        inv = None
        n_rows = len(_configure_router_rows(store, twin))
        if n_rows > 1:
            raise WindowError(
                f"cannot read the inventory of {twin} and it has {n_rows} configure-router rows "
                f"({e}); refusing to guess a single-router window -- other routers' hosts would "
                "be stranded. Retry once the inventory is readable",
                status=503,
            ) from e
    routers = [h for h in inv.hosts if str(h.kind or "").lower() == "router"] if inv else []
    contained = [h for h in routers if not any(n.external for n in h.nets)]
    if not contained:
        cr_row, vmid, plan_id = _resolve_router(store, twin)
        host = str(op_fields(cr_row)[1].get("host") or "")
        return [WindowRouter(cr_row, vmid, plan_id, twin_leg_token(twin),
                             default_window_ip(twin), host)], inv
    deploy = store.get_deploy(twin)
    plan_id = str(getattr(deploy, "plan_id", None) or twin)
    cr_by_host: dict[str, Any] = {}
    for host_id, op in _configure_router_rows(store, twin):
        cr_by_host.setdefault(host_id, op)
    multi = len(contained) > 1
    out: list[WindowRouter] = []
    used_ips: set[str] = set()
    for h in sorted(contained, key=lambda r: (r.vmid is None, r.vmid or 0, r.host_id)):
        if h.vmid is None or h.host_id not in cr_by_host:
            raise WindowError(
                f"router {h.host_id} of {twin} has no recorded "
                f"{'vmid' if h.vmid is None else 'configure-router op'}; cannot open a window leg on it",
                status=400,
            )
        vmid = int(h.vmid)
        if multi:
            token = twin_leg_token(twin, vmid)
            ip = default_window_ip(twin, vmid)
            while ip in used_ips:     # deterministic probe over the sorted full set
                last = int(ip.rsplit(".", 1)[1])
                ip = f"10.255.244.{_WIN_OCTET_LO + (last - _WIN_OCTET_LO + 1) % _WIN_OCTET_SPAN}"
        else:
            token, ip = twin_leg_token(twin), default_window_ip(twin)
        used_ips.add(ip)
        out.append(WindowRouter(cr_by_host[h.host_id], vmid, plan_id, token, ip, h.host_id))
    return out, inv


def _resolve_window_routers(
    store: Any, twin: str, host_vmids: Optional[list[int]] = None,
) -> list[WindowRouter]:
    """The DISTINCT contained routers fronting `host_vmids` (default: every
    data-plane host). A host's gateway router is the contained router sharing a
    twin segment with it (lowest vmid if several). FAILS LOUD if a host has no
    contained gateway router -- never a silent skip: a host left behind an
    un-legged router cannot reach the mirror, and that quiet omission is the
    bug this resolver exists to prevent. A twin with a single router has an
    unambiguous gateway for every host (no segment check)."""
    routers, inv = _twin_routers(store, twin)
    if inv is None:       # no inventory (singular fallback): the lone router it is
        return routers
    hosts = [int(v) for v in (host_vmids if host_vmids is not None else _data_plane_from(inv))]
    all_routers = [h for h in inv.hosts if str(h.kind or "").lower() == "router"]
    if len(all_routers) <= 1:
        return routers
    if not hosts:
        raise WindowError(f"no data-plane hosts to open a window for on {twin}", status=400)
    by_vmid = {r.vmid: r for r in routers}
    segs_of = {
        int(h.vmid): {n.net_id for n in h.nets if n.net_id and not n.external}
        for h in inv.hosts if h.vmid is not None
    }
    router_segs = {
        int(h.vmid): {n.net_id for n in h.nets if n.net_id and not n.external}
        for h in all_routers if h.vmid is not None
    }
    chosen: dict[int, WindowRouter] = {}
    for hv in hosts:
        mine = segs_of.get(hv)
        cands = sorted(
            rv for rv, rs in router_segs.items() if rv in by_vmid and mine and (rs & mine)
        )
        if not cands:
            raise WindowError(
                f"host vmid {hv} of {twin} has no contained gateway router (no shared "
                "segment with a router that lacks a WAN leg); refusing to open a window "
                "that cannot reach it",
                status=400,
            )
        chosen.setdefault(cands[0], by_vmid[cands[0]])
    return [chosen[k] for k in sorted(chosen)]


def _all_window_routers(store: Any, twin: str) -> list[WindowRouter]:
    """EVERY contained router of the twin -- what close/cleanup act on, so a
    close never depends on which hosts the open was scoped to."""
    return _twin_routers(store, twin)[0]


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
    host_vmids: Optional[list[int]] = None,
) -> WindowOpenResult:
    """Open a provisioning window on `twin`: under the per-twin XOR lock, pass
    the window-open gate (never-armed), then for EACH contained router fronting
    `host_vmids` (default: all data-plane hosts) attach its `axprov0` leg +
    scoped SNAT (`backend.attach_window_leg`), arm its hypervisor-side expiry
    timer (when `expire_seconds` is given), and record its open `window`
    marker. Fail loud (`WindowError`) if the gate refuses or an attach fails.

    ALL-OR-NOTHING: if any router's attach/expiry/marker fails, every leg
    already attached is rolled back (expiry cancelled, leg detached, marker
    closed) before the error propagates -- never a partial window. The expiry
    is armed BEFORE a router's marker is written, so a window recorded open
    always has its deadline already set on the node. `win_ip` pins the leg
    address and is only valid for a single leg (parallel legs need distinct
    addresses)."""
    routers = _resolve_window_routers(store, twin, host_vmids)
    if win_ip is not None and len(routers) > 1:
        raise WindowError(
            f"--win-ip pins one address but {twin} needs {len(routers)} window legs "
            "(one per parallel router); omit it to use the per-router defaults",
            status=400,
        )
    deadline = expires_at
    if expire_seconds is not None and deadline is None:
        deadline = _expiry_stamp(expire_seconds, now)
    legs: list[WindowLeg] = []
    with xor_lock(store, twin, f"window-open:{twin}"):
        gate = window_open_gate(store, twin)
        if not gate.allowed:
            raise WindowError(f"refusing to open a window on {twin}: {gate.why}", status=409)
        done: list[tuple[WindowRouter, bool]] = []   # (router, marker written)
        try:
            for r in routers:
                ip = win_ip or r.win_ip
                kwargs: dict[str, Any] = dict(
                    node=node, vmid=r.vmid, twin_token=r.token, win_ip=ip, prefix=prefix,
                    plan_id=r.plan_id, timeout_s=timeout_s,
                )
                if mirror_ip is not None:
                    kwargs["mirror_ip"] = mirror_ip
                res = backend.attach_window_leg(**kwargs)
                done.append((r, False))
                if expire_seconds is not None:
                    backend.schedule_window_expiry(
                        node=node, vmid=r.vmid, nic=res.get("win_nic"), twin_token=r.token,
                        seconds=int(expire_seconds),
                    )
                marker = window_marker(
                    open=True, leg_iface=res.get("win_iface"), expires_at=deadline, now=now,
                    router_vmid=r.vmid, twin_token=r.token, win_ip=res.get("win_ip") or ip,
                )
                store.merge_op_outputs(twin, r.cr_row.op_id, {"window": marker})
                done[-1] = (r, True)
                legs.append(WindowLeg(
                    router_vmid=r.vmid, host=r.host, leg_iface=res.get("win_iface") or "",
                    win_ip=res.get("win_ip") or ip, win_nic=res.get("win_nic") or "",
                    twin_token=r.token,
                ))
        except BaseException as e:
            stuck = _rollback_legs(store, twin, done, backend=backend, node=node, now=now)
            if stuck:
                raise WindowError(
                    f"opening the window on {twin} failed ({e}) AND rolling back "
                    f"leg(s) on router vmid(s) {stuck} failed -- those legs may still be up; "
                    f"run `te window close {twin}`",
                    status=500,
                ) from e
            if done and isinstance(e, Exception) and not isinstance(e, WindowError):
                raise WindowError(
                    f"opening the window on {twin} failed ({e}); "
                    f"{len(done)} already-attached leg(s) were rolled back",
                    status=500,
                ) from e
            raise
    first = legs[0]
    return WindowOpenResult(
        twin=twin, leg_iface=first.leg_iface, win_ip=first.win_ip, win_nic=first.win_nic,
        expires_at=deadline, legs=legs,
    )


def _rollback_legs(
    store: Any, twin: str, done: list[tuple[WindowRouter, bool]], *,
    backend: Any, node: str, now: Optional[str], timeout_s: int = 60,
) -> list[int]:
    """Undo the legs `open_window` attached before a failure: cancel expiry,
    detach (idempotent), close any marker already written. Best effort per leg
    -- every one is attempted. Returns the vmids whose detach FAILED (their leg
    may still be up)."""
    stuck: list[int] = []
    cancel = getattr(backend, "cancel_window_expiry", None)
    for r, marked in reversed(done):
        try:
            if cancel is not None:
                cancel(node=node, twin_token=r.token)
        except Exception:  # noqa: BLE001 -- the detach below is the real cut
            pass
        try:
            backend.detach_window_leg(node=node, vmid=r.vmid, twin_token=r.token, timeout_s=timeout_s)
        except Exception:  # noqa: BLE001
            stuck.append(r.vmid)
            continue
        if marked:
            try:
                store.merge_op_outputs(twin, r.cr_row.op_id, {"window": window_marker(open=False, now=now)})
            except Exception:  # noqa: BLE001
                stuck.append(r.vmid)
    return stuck


def data_plane_vmids(store: Any, twin: str) -> list[int]:
    """The twin's DATA-PLANE VM ids -- every host that is neither a router nor a
    sink (the hosts a provisioning run installs real packages on). Read from the
    twin inventory (`build_twin_inventory`, LES-037), the same op rows the
    topology resolver uses. A host with no recorded vmid is skipped."""
    from axrange.planner.inventory import build_twin_inventory

    return _data_plane_from(build_twin_inventory(store, twin))


def _data_plane_from(inv: Any) -> list[int]:
    from axrange.o2control.containment import _is_sink_role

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
    legs: list[WindowLeg] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "twin": self.twin, "leg_iface": self.leg_iface, "closed": self.closed,
            "legs": [
                {"router_vmid": l.router_vmid, "leg_iface": l.leg_iface, "win_ip": l.win_ip}
                for l in self.legs
            ],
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
        host_vmids=[int(v) for v in host_packages],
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
        twin=twin, leg_iface=win.leg_iface, hosts=hosts, closed=closed, legs=win.legs,
    )


def _union_with_open_markers(
    store: Any, twin: str, routers: list[WindowRouter],
) -> tuple[list[WindowRouter], list[str]]:
    """`routers` (inventory-derived) UNIONed with every router carrying an OPEN
    `window` marker, keyed by `router_vmid`. A router known only from its marker
    is rebuilt from the recorded identity, so a drifted or unreadable inventory
    can never prevent closing a leg that state says is open. Where both exist
    the marker's token/ip win (they are what was actually attached). Returns
    `(routers, hosts whose open marker has no usable identity)`."""
    by_vmid = {r.vmid: r for r in routers}
    by_host = {r.host: r for r in routers if r.host}
    rows = dict(_configure_router_rows(store, twin))
    unrecoverable: list[str] = []
    for host, w in _window_markers(store, twin):
        if not w.get("open"):
            continue
        vmid, token = w.get("router_vmid"), w.get("twin_token")
        if vmid is None or not token:
            if host not in by_host:     # legacy marker: only the inventory can name the leg
                unrecoverable.append(host)
            continue
        vmid = int(vmid)
        cur = by_vmid.get(vmid)
        plan_id = cur.plan_id if cur else str(
            getattr(store.get_deploy(twin), "plan_id", None) or twin)
        by_vmid[vmid] = WindowRouter(
            cur.cr_row if cur else rows[host],
            vmid, plan_id, str(token), str(w.get("win_ip") or (cur.win_ip if cur else "")),
            host,
        )
    return [by_vmid[k] for k in sorted(by_vmid)], unrecoverable


def close_window(
    store: Any, twin: str, *, backend: Any, node: str, now: Optional[str] = None,
    timeout_s: int = 60,
) -> str:
    """Close the window on `twin`: under the XOR lock, for EVERY contained
    router cancel any pending node-side expiry timer, detach its leg
    (`backend.detach_window_leg`, idempotent) and record its closed marker.
    Always allowed -- closing can only move toward the safe corner. A router's
    marker is written AFTER its detach, so a crash/failure mid-close leaves the
    record saying 'open' (fail closed). BEST-EFFORT-COMPLETE: every router is
    attempted even if an earlier one raises; the first error is re-raised only
    after all were tried, so a close is never left half-done."""
    derive_err: Optional[BaseException] = None
    try:
        routers = _all_window_routers(store, twin)
    except Exception as e:  # noqa: BLE001 -- recorded open markers can still be closed
        routers, derive_err = [], e
    routers, unrecoverable = _union_with_open_markers(store, twin, routers)
    if derive_err is not None and not routers and not unrecoverable:
        raise derive_err
    statuses: list[str] = []
    err: Optional[BaseException] = None         # a detach/marker failure: a leg may still be up
    cancel_err: Optional[BaseException] = None  # cosmetic: the node timer stays, detach still ran
    if unrecoverable:
        err = WindowError(
            f"open window marker(s) on {unrecoverable} of {twin} record no leg identity and the "
            "inventory does not cover them; their legs cannot be detached from state",
            status=500,
        )
    with xor_lock(store, twin, f"window-close:{twin}"):
        cancel = getattr(backend, "cancel_window_expiry", None)
        for r in routers:
            try:
                if cancel is not None:
                    try:
                        cancel(node=node, twin_token=r.token)
                    except Exception as e:  # noqa: BLE001 -- still detach; surface after
                        if cancel_err is None:
                            cancel_err = e
                statuses.append(str(backend.detach_window_leg(
                    node=node, vmid=r.vmid, twin_token=r.token, timeout_s=timeout_s,
                )))
                store.merge_op_outputs(twin, r.cr_row.op_id, {"window": window_marker(open=False, now=now)})
            except Exception as e:  # noqa: BLE001 -- attempt every router, then raise the first
                if err is None:
                    err = e
        if err is not None:
            raise err
        if cancel_err is not None:
            raise cancel_err
    return statuses[0] if len(set(statuses)) == 1 else ",".join(statuses)
