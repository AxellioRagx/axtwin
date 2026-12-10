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
    """The twin's `configure-router` op outputs, or None if the twin declares
    no router/egress posture (then it can hold no window). Read directly off
    the op rows, not via a raising helper -- a twin with no posture is a
    legitimate 'no window' answer, not an error."""
    from axrange.planner.opview import op_fields

    for op in store.ops_for_deploy(twin):
        name, _scope, inp, out = op_fields(op)
        if name == "configure-router" and isinstance(inp.get("egress"), dict):
            return out or {}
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
