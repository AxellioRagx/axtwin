"""The tfc profile's trafficgen blocks: `budget`, `emulated`, `lines`
(`SPEC.md` "tfc profile additions", signed off as T2).

Shape only, fail loud: every unknown key inside these blocks is refused (the
tfc parser itself ignores unknown top-level keys). Whether a group resolves, a
mix exists, the rate fits the budget and the addresses fit the segment are
validator checks (`trafficgen.validate`, rules TGN-0xx).
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional


@dataclass(frozen=True)
class Budget:
    cps: float
    mbps: float


@dataclass(frozen=True)
class EmulatedSpec:
    group: str
    count: int
    external: bool = False
    segment: Optional[str] = None      # required iff external
    role: Optional[str] = None         # required iff external
    start: Optional[str] = None


@dataclass(frozen=True)
class LineSpec:
    id: str
    from_group: str
    to_group: str
    mix: str
    rate_cps: float                            # given, or the emulated count of `from` / per_host_every (T16)
    max_concurrent: Optional[int]              # None -> the planner's default (T16)
    tunables: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # T14: {app id: {tunable: value}}
    variants: Mapping[str, int] = field(default_factory=dict)                # T14 / T17a: {app id: V}
    per_host_every_s: Optional[float] = None   # T16: as written, for the status and the canvas
    schedule: tuple[dict[str, Any], ...] = ()  # T16: trex_astf.normalize_schedule(raw), canonical steps


_EMULATED_KEYS = {"group", "count", "external", "segment", "role", "start"}
_LINE_KEYS = {"id", "from", "to", "mix", "rate_cps", "per_host_every", "max_concurrent", "schedule",
              "tunables", "variants"}


def schedule_factors(steps: Any) -> set[float]:
    """T16: every factor a line's schedule can put in force, read
    conservatively: 1 (no step applies) plus every step's `mult`. The peak
    is the largest, the lowest the smallest non-zero one."""
    out = {1.0}
    for s in steps or ():
        out |= {float(m) for m in s.get("mults", ())} if s.get("kind") == "cycle" else {float(s["mult"])}
    return out


def peak_factor(steps: Any) -> float:
    return max(schedule_factors(steps))


def value_shape_error(v: Any) -> Optional[str]:
    """T14: why `v` is not shaped like a tunable value (a scalar, or a list of
    scalars and `{value, weight}`), or None. Whether it suits the tunable is
    the validator's (TGN-130, PSN-160)."""
    scalar = (str, int, float, bool)
    if isinstance(v, scalar):
        return None
    if isinstance(v, list):
        for i, e in enumerate(v):
            if isinstance(e, scalar):
                continue
            if isinstance(e, dict) and "value" in e and not set(e) - {"value", "weight"} \
                    and isinstance(e["value"], scalar):
                continue
            return f"item {i} must be a scalar or {{value, weight}}"
        return None
    return "must be a scalar or a list (a mapping only as a list item {value, weight})"


def _app_values(raw: Any, w: str, err: Callable[[str], Exception]) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise err(f"{w} must be a mapping {{app id: {{tunable: value}}}}")
    out: dict[str, dict[str, Any]] = {}
    for app_id, vals in raw.items():
        if not isinstance(vals, dict):
            raise err(f"{w}.{app_id} must be a mapping {{tunable: value}}")
        for name, v in vals.items():
            why = value_shape_error(v)
            if why:
                raise err(f"{w}.{app_id}.{name} {why}")
        if vals:
            out[str(app_id)] = {str(k): v for k, v in vals.items()}
    return out


def _app_variants(raw: Any, w: str, err: Callable[[str], Exception]) -> dict[str, int]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise err(f"{w} must be a mapping {{app id: variants}}")
    for app_id, n in raw.items():
        if isinstance(n, bool) or not isinstance(n, int):
            raise err(f"{w}.{app_id} must be an integer, got {n!r}")
    return {str(k): v for k, v in raw.items()}
_BUDGET_KEYS = {"cps", "mbps"}


def _num(v: Any, what: str, err: Callable[[str], Exception], *, integer: bool = False) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (integer and not isinstance(v, int)):
        raise err(f"{what} must be {'an integer' if integer else 'a number'}, got {v!r}")
    if v <= 0:
        raise err(f"{what} must be > 0, got {v!r}")
    return v


def _name(v: Any, what: str, err: Callable[[str], Exception]) -> str:
    if not isinstance(v, str) or not v.strip():
        raise err(f"{what} is required (a non-empty string)")
    return v.strip()


def _line_rate(ln: dict[str, Any], w: str, frm: str, emulated: dict[str, EmulatedSpec],
               err: Callable[[str], Exception]) -> tuple[float, Optional[float]]:
    """T16: exactly one of `rate_cps` / `per_host_every`; the latter is the
    `emulated[]` count of `from` divided by the interval, computed here."""
    has_rate, has_every = ln.get("rate_cps") is not None, ln.get("per_host_every") is not None
    if has_rate == has_every:
        raise err(f"{w}: give exactly one of rate_cps or per_host_every")
    if has_rate:
        return float(_num(ln.get("rate_cps"), f"{w}.rate_cps", err)), None
    from axrange.personas.drivers.base import PersonaDriverError  # noqa: PLC0415 -- the per-VM driver's forms
    from axrange.personas.drivers.trex_astf import _seconds  # noqa: PLC0415

    try:
        secs = float(_seconds(ln["per_host_every"], context=f"{w}.per_host_every"))
    except PersonaDriverError as e:
        raise err(str(e)) from e
    if secs <= 0:
        raise err(f"{w}.per_host_every must be > 0")
    e = emulated.get(frm)
    if e is None:
        raise err(f"{w}.per_host_every needs '{frm}' in emulated[] (TRex sends only from emulated addresses; "
                  "the rate is their count / the interval)")
    return e.count / secs, secs


def _schedule(raw: Any, w: str, err: Callable[[str], Exception]) -> tuple[dict[str, Any], ...]:
    """T16: the per-VM driver's schedule forms, canonical (`trex_astf.normalize_schedule`)."""
    if raw is None:
        return ()
    from axrange.personas.drivers.base import PersonaDriverError  # noqa: PLC0415
    from axrange.personas.drivers.trex_astf import normalize_schedule  # noqa: PLC0415

    try:
        return tuple(normalize_schedule(raw))
    except PersonaDriverError as e:
        raise err(f"{w}.{e}") from e


def parse_trafficgen_blocks(
    body: dict[str, Any], err: Callable[[str], Exception],
) -> tuple[Optional[Budget], list[EmulatedSpec], list[LineSpec]]:
    """Parse `budget` / `emulated` / `lines` out of a `traffic-profile:` body.
    `err(message)` builds the exception the caller raises (the tfc parser's
    `TrafficPlanError`)."""
    budget: Optional[Budget] = None
    raw_b = body.get("budget")
    if raw_b is not None:
        if not isinstance(raw_b, dict):
            raise err("traffic-profile.budget must be a mapping {cps, mbps}")
        unknown = sorted(set(raw_b) - _BUDGET_KEYS)
        missing = sorted(_BUDGET_KEYS - set(raw_b))
        if unknown or missing:
            raise err(f"traffic-profile.budget: unknown {unknown}, missing {missing} (expected cps, mbps)")
        budget = Budget(cps=_num(raw_b["cps"], "budget.cps", err), mbps=_num(raw_b["mbps"], "budget.mbps", err))

    raw_e = body.get("emulated") or []
    if not isinstance(raw_e, list):
        raise err("traffic-profile.emulated must be a list")
    emulated: list[EmulatedSpec] = []
    seen: set[str] = set()
    for i, e in enumerate(raw_e):
        w = f"emulated[{i}]"
        if not isinstance(e, dict):
            raise err(f"{w} must be a mapping")
        unknown = sorted(set(e) - _EMULATED_KEYS)
        if unknown:
            raise err(f"{w}: unknown key(s) {unknown} (expected any of {sorted(_EMULATED_KEYS)})")
        group = _name(e.get("group"), f"{w}.group", err)
        if group in seen:
            raise err(f"{w}: group {group!r} appears twice in emulated[]")
        seen.add(group)
        count = int(_num(e.get("count"), f"{w}.count", err, integer=True))
        external = e.get("external", False)
        if not isinstance(external, bool):
            raise err(f"{w}.external must be true or false")
        segment, role = e.get("segment"), e.get("role")
        if external:
            segment = _name(segment, f"{w}.segment (required for an external group)", err)
            role = _name(role, f"{w}.role (required for an external group)", err)
        elif segment is not None or role is not None:
            raise err(f"{w}: segment/role are only for an external group (a te group brings its own)")
        start = e.get("start")
        if start is not None:
            try:
                start = str(ipaddress.IPv4Address(start))
            except (ValueError, TypeError) as ex:
                raise err(f"{w}.start {start!r} is not an IPv4 address") from ex
        emulated.append(EmulatedSpec(group=group, count=count, external=external,
                                     segment=segment, role=role, start=start))

    raw_l = body.get("lines") or []
    if not isinstance(raw_l, list):
        raise err("traffic-profile.lines must be a list")
    lines: list[LineSpec] = []
    ids: set[str] = set()
    for i, ln in enumerate(raw_l):
        w = f"lines[{i}]"
        if not isinstance(ln, dict):
            raise err(f"{w} must be a mapping")
        unknown = sorted(set(ln) - _LINE_KEYS)
        if unknown:
            raise err(f"{w}: unknown key(s) {unknown} (expected any of {sorted(_LINE_KEYS)})")
        frm = _name(ln.get("from"), f"{w}.from", err)
        to = _name(ln.get("to"), f"{w}.to", err)
        mix = _name(ln.get("mix"), f"{w}.mix", err)
        rate, every = _line_rate(ln, w, frm, {e.group: e for e in emulated}, err)
        mc = ln.get("max_concurrent")
        max_conc = int(_num(mc, f"{w}.max_concurrent", err, integer=True)) if mc is not None else None
        lid = ln.get("id")
        lid = _name(lid, f"{w}.id", err) if lid is not None else f"{frm}--{to}--{mix}"
        if lid in ids:
            raise err(f"{w}: line id {lid!r} is not unique (give one an explicit id:)")
        ids.add(lid)
        lines.append(LineSpec(id=lid, from_group=frm, to_group=to, mix=mix, rate_cps=rate, max_concurrent=max_conc,
                              tunables=_app_values(ln.get("tunables"), f"{w}.tunables", err),
                              variants=_app_variants(ln.get("variants"), f"{w}.variants", err),
                              per_host_every_s=every, schedule=_schedule(ln.get("schedule"), w, err)))

    if lines and budget is None:
        raise err("traffic-profile.budget {cps, mbps} is required when lines[] is present")
    return budget, emulated, lines
