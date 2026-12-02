"""The trafficgen planner (`SPEC.md`; T3 signed off): a tfc profile's emulated
instances and traffic lines -> addresses, generator VMs, their legs, and one
profile document per generator. Pure and deterministic: the same profile and
twin give byte-identical output (`TrafficGenPlan.to_json`).

Grouping (T3 §3): one generator per distinct (client segment, server segment)
of the lines; lines sharing that pair share the generator. Each generator runs
one TRex process with one port pair: port 0 = the client leg on the `from`
segment, port 1 = the server leg on the `to` segment. In a single-pair process
every pool size works (spikes A1, A5); a multi-pair process needs every pool
larger than its pair count (A3).

Addresses (T6 proposal, A2): in-segment. Emulated groups take contiguous
blocks (`addresses.allocate`), then each generator leg takes one address. A
same-segment generator's client leg routes to its server leg directly
(`default_gw` = the server leg's IP), so the flow stays on L2.

No router routes: in-segment addresses are answered on L2 by the generator's
port namespace (`routes` is always empty, kept so a caller need not guess).
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from axrange.trafficgen.addresses import Allocator, Instance, allocate, group_segment
from axrange.trafficgen.apps import (MAX_DRAW_ATTEMPTS, ListValue, drawn_tunables, expand_variants,
                                     form_placeholders, render_steps, resolve_values, resolve_variants,
                                     variant_values)
from axrange.trafficgen.parts import PartError
from axrange.trafficgen.l7 import first_client_message, l7_offsets, pcap_first_client_payload
from axrange.trafficgen.twin import TwinView
from axrange.trafficgen.validate import mix_shares

PLAN_VERSION = 1
#: TRex leg name in the generated documents; the in-VM wrapper maps it to the
#: interface carrying that leg's MAC (spike A3: names are not predictable).
CLIENT_PORT, SERVER_PORT = 0, 1


class TrafficGenPlanError(ValueError):
    """The profile cannot be planned (a reason the validator does not cover)."""


@dataclass(frozen=True)
class Leg:
    index: int                 # NIC index on the generator VM == TRex port
    role: str                  # client | server
    segment: str
    ip: str
    prefix: int
    default_gw: str
    addresses: tuple[str, ...]  # emulated addresses this leg answers ARP for


@dataclass(frozen=True)
class Generator:
    host_id: str               # the planned host id (VM name: tfc-<6hex>-<host_id>)
    client_segment: str
    server_segment: str
    cores: int
    memory_mib: int
    legs: tuple[Leg, ...]
    lines: tuple[str, ...]
    document: dict[str, Any]   # pushed to the VM; the generic ASTF profile reads it

    def document_json(self) -> str:
        return json.dumps(self.document, sort_keys=True, indent=1)

    def document_sha256(self) -> str:
        return hashlib.sha256(self.document_json().encode()).hexdigest()


@dataclass
class TrafficGenPlan:
    instances: dict[str, list[Instance]] = field(default_factory=dict)
    generators: list[Generator] = field(default_factory=list)
    routes: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps({
            "version": PLAN_VERSION,
            "instances": {g: [asdict(i) for i in v] for g, v in self.instances.items()},
            "generators": [{**{k: v for k, v in asdict(g).items() if k != "document"},
                            "document": g.document} for g in self.generators],
            "routes": self.routes,
        }, sort_keys=True, indent=1)


def generator_host_id(client_segment: str, server_segment: str) -> str:
    return f"gen-{client_segment}--{server_segment}"


def sizing(pairs: int, legs: int) -> tuple[int, int]:
    """T5: `cores = 1 + ceil(pairs / 4)`, `memory = 2 GiB + 0.1 GiB x legs`."""
    return 1 + math.ceil(pairs / 4), math.ceil((2 + 0.1 * legs) * 1024)


#: The smallest template rate TRex v3.08's ASTF profile schema accepts
#: ("Expected number greater than or equal to 0.500000", astf-sim 2026-12-01).
TREX_MIN_TEMPLATE_CPS = 0.5


def cps_scale(templates: list[dict[str, Any]]) -> int:
    """The power of two that lifts a line's smallest template to at least
    `TREX_MIN_TEMPLATE_CPS`; 1 when none is below it. The generic profile runs
    templates at `cps x scale` and the controller divides TRex's multiplier by
    it, so the line's rate is unchanged."""
    low = min((t["cps"] for t in templates if t["cps"] > 0), default=TREX_MIN_TEMPLATE_CPS)
    return 1 if low >= TREX_MIN_TEMPLATE_CPS else 2 ** math.ceil(math.log2(TREX_MIN_TEMPLATE_CPS / low))


def _template(app: Any, form: Any, share: float, line: Any, values: dict[str, Any]) -> dict[str, Any]:
    t: dict[str, Any] = {
        "app": app.id, "proto": app.proto, "transport": app.transport, "port": app.port,
        "share": round(share, 6), "cps": round(line.rate_cps * share, 6),
    }
    if app.source_kind == "forms":
        t["form"] = form.name
    if form.kind == "pcap":
        data = form.pcap.read_bytes()
        name = f"{app.id}--{form.name}.pcap" if app.source_kind == "forms" else f"{app.id}--{form.pcap.name}"
        t["pcap"] = {"name": name, "sha256": hashlib.sha256(data).hexdigest()}
    else:
        try:
            t["program"] = render_steps(form.program, values)
        except PartError as e:
            raise TrafficGenPlanError(f"line {line.id!r}: {app.id}/{form.name}: {e}") from e
    return t


def _associate_by_content(line_id: str, templates: list[dict[str, Any]], apps: dict[str, Any]) -> None:
    """Templates of one line sharing a (transport, port) get `l7_offsets`: the
    server associates each by the client's first bytes there (`trafficgen.l7`;
    TRex refuses two templates on one port and address range otherwise)."""
    by_port: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for t in templates:
        by_port.setdefault((t["transport"], t["port"]), []).append(t)
    for (transport, port), group in by_port.items():
        if len(group) < 2:
            continue
        firsts = []
        for t in group:
            if "pcap" in t:
                app = apps[t["app"]]
                form = app.form(t["form"]) if "form" in t else app.forms[0]
                firsts.append(pcap_first_client_payload(form.pcap))
            else:
                firsts.append(first_client_message(t["program"]))
        names = [t["app"] + (f"/{t['form']}" if "form" in t else "") for t in group]
        late = [n for n, m in zip(names, firsts) if m is None]
        if late:
            raise TrafficGenPlanError(
                f"line {line_id!r}: {len(group)} templates share {transport}/{port} but {late} open with a "
                "server message; the server can only tell templates on one port apart by the client's first "
                "bytes (PSN-150)")
        offs = l7_offsets(firsts)
        if offs is None:
            raise TrafficGenPlanError(
                f"line {line_id!r}: templates {names} on {transport}/{port} open with the same bytes (PSN-150)")
        for t in group:
            t["l7_offsets"] = offs


def _first(line_id: str, app: Any, form: Any, vals: dict[str, Any]) -> Optional[bytes]:
    try:
        return first_client_message(render_steps(form.program, vals))
    except PartError as e:
        raise TrafficGenPlanError(f"line {line_id!r}: {app.id}/{form.name}: {e}") from e


def _distinct_variants(line_id: str, app: Any, form: Any, values: dict[str, Any],
                       expanded: list[tuple[dict[str, Any], float]],
                       pinned: frozenset[str] = frozenset()) -> list[tuple[dict[str, Any], float]]:
    """A form's variants share its port and server range, so the server tells
    them apart only by the client's first message (PSN-150). A variant that
    opens like an earlier one is re-drawn (T17a: attempt + 1, up to 16); when
    it still collides, or nothing in the first message is drawn or listed,
    the plan fails naming the lists and draws the first message lacks."""
    if len(expanded) < 2:
        return expanded
    drawn = drawn_tunables(app, form, pinned)
    seen: list[Optional[bytes]] = []
    out = []
    for i, (v, frac) in enumerate(expanded):
        m = _first(line_id, app, form, v)
        attempt = 0
        while m in seen and drawn and attempt < MAX_DRAW_ATTEMPTS:
            attempt += 1
            v = variant_values(app, form, values, i, line_id=line_id, attempt=attempt, pinned=pinned)
            m = _first(line_id, app, form, v)
        if m in seen:
            v0 = expanded[0][0]
            used = form_placeholders(form)
            varying = [k for k in sorted(used) if isinstance(values.get(k), ListValue)] + drawn
            late = [k for k in varying
                    if _first(line_id, app, form, {**v0, k: _other(values.get(k), v0[k])}) == seen[0]]
            name = app.id + (f"/{form.name}" if app.source_kind == "forms" else "")
            what = (f"list(s)/draw(s) {late} are not in the client's first message" if late else
                    "its first message holds no list or drawn value")
            raise TrafficGenPlanError(
                f"line {line_id!r}: {name} plays {len(expanded)} variants on one port but {what}, so variants "
                "open alike and the server could not tell them apart (PSN-150)")
        seen.append(m)
        out.append((v, frac))
    return out


def _other(value: Any, current: Any) -> Any:
    """A value different from `current` for probing the first message: another
    list element, else a perturbed scalar."""
    if isinstance(value, ListValue):
        return next((x for x in value.items if x != current), current)
    if isinstance(current, bool):
        return not current
    if isinstance(current, int):
        return current + 1 if current < 1 else current - 1
    if isinstance(current, str) and current:
        return current[:-1] + ("0" if current[-1] != "0" else "1")
    return current


def program_seconds(steps: list[dict[str, Any]]) -> float:
    """T16: how long one flow of a rendered program waits on its own delays
    (a jittered delay at its longest, a repeat's body times its count)."""
    total = 0.0
    for st in steps:
        if "delay_ms" in st:
            d = st["delay_ms"]
            total += (d[1] if isinstance(d, list) else d) / 1000.0
        elif "repeat" in st:
            total += int(st["repeat"]) * program_seconds(st["steps"])
    return total


def default_max_concurrent(rate_cps: float, templates: list[dict[str, Any]]) -> int:
    """T16: `max(1, round(rate_cps x max(10, 2 x D)))`, D the line's longest
    planned flow time in seconds; rate x 10 for every app shipped today."""
    d = max((program_seconds(t["program"]) for t in templates if "program" in t), default=0.0)
    return max(1, int(round(rate_cps * max(10, 2 * d))))


def _ip_range(insts: list[Instance]) -> list[str]:
    return [insts[0].ip, insts[-1].ip]


def plan_lines(spec: Any, twin: TwinView, personas: dict[str, Any], apps: dict[str, Any]) -> TrafficGenPlan:
    """Plan `spec.emulated` / `spec.lines` against `twin`. Assumes the profile
    passed `trafficgen.validate.check_lines` (no TGN error); raises
    `TrafficGenPlanError` for what only planning can see."""
    plan = TrafficGenPlan()
    if not spec.lines:
        return plan
    alloc = Allocator(twin)
    plan.instances = allocate(twin, spec.emulated, alloc)
    emulated = {e.group: e for e in spec.emulated}

    # Group lines by (client segment, server segment), in first-seen order.
    combos: dict[tuple[str, str], list[Any]] = {}
    for ln in spec.lines:
        cs = group_segment(twin, emulated[ln.from_group])
        ss = group_segment(twin, emulated[ln.to_group])
        combos.setdefault((cs, ss), []).append(ln)

    # An emulated group's addresses are answered by exactly one leg (one MAC
    # per address), so a group may sit on one generator only.
    owner: dict[str, tuple[str, str]] = {}
    for (cs, ss), lines in combos.items():
        gid = generator_host_id(cs, ss)
        for ln in lines:
            for g in (ln.from_group, ln.to_group):
                first_gid, first_line = owner.setdefault(g, (gid, ln.id))
                if first_gid != gid:
                    raise TrafficGenPlanError(
                        f"emulated group {g!r} would need two generators: line {first_line!r} puts it on "
                        f"{first_gid}, line {ln.id!r} on {gid}; its lines must share one "
                        "(from segment, to segment) pair in this phase")

    for (cs, ss), lines in combos.items():
        gid = generator_host_id(cs, ss)
        same = cs == ss
        cseg, sseg = twin.segments[cs], twin.segments[ss]
        c_ip = alloc.take(cs, who=f"{gid} client leg")
        s_ip = alloc.take(ss, who=f"{gid} server leg")
        if not same and (cseg.gateway is None or sseg.gateway is None):
            raise TrafficGenPlanError(f"{gid}: segment {cs if cseg.gateway is None else ss} has no gateway to route through")
        clients = sorted({i.ip for ln in lines for i in plan.instances[ln.from_group]},
                         key=lambda x: tuple(int(o) for o in x.split(".")))
        servers = sorted({i.ip for ln in lines for i in plan.instances[ln.to_group]},
                         key=lambda x: tuple(int(o) for o in x.split(".")))
        legs = (
            Leg(index=CLIENT_PORT, role="client", segment=cs, ip=c_ip, prefix=cseg.cidr.prefixlen,
                default_gw=s_ip if same else cseg.gateway, addresses=tuple(clients)),
            Leg(index=SERVER_PORT, role="server", segment=ss, ip=s_ip, prefix=sseg.cidr.prefixlen,
                default_gw=c_ip if same else sseg.gateway, addresses=tuple(servers)),
        )
        cores, mem = sizing(pairs=1, legs=len(legs))
        doc_lines = []
        for ln in lines:
            p = personas[ln.mix]
            cl, sv = plan.instances[ln.from_group], plan.instances[ln.to_group]
            values_base = {"server_name": ln.to_group, "server_ip": sv[0].ip, "client_ip": cl[0].ip}
            templates = []
            for app_id, share in mix_shares(p):
                app = apps[app_id]
                entry = p.entry(app_id) if hasattr(p, "entry") else None
                vals, pinned = resolve_values(app, entry, ln, values_base)     # T14: default, mix, line
                nvar = resolve_variants(app, entry, ln)
                total_w = sum(f.weight for f in app.forms)
                for form in app.forms:
                    fshare = share * form.weight / total_w
                    expanded = _distinct_variants(
                        ln.id, app, form, vals,
                        expand_variants(app, form, vals, nvar, line_id=ln.id, pinned=pinned), pinned)
                    for i, (v, frac) in enumerate(expanded):
                        t = _template(app, form, fshare * frac, ln, v)
                        if len(expanded) > 1:
                            t["variant"] = i
                        templates.append(t)
            _associate_by_content(ln.id, templates, apps)
            mc = ln.max_concurrent if ln.max_concurrent is not None else default_max_concurrent(ln.rate_cps, templates)
            doc_line = {
                "id": ln.id, "from": ln.from_group, "to": ln.to_group, "mix": ln.mix,
                "rate_cps": ln.rate_cps, "max_concurrent": mc,
                "client_port": CLIENT_PORT, "clients": _ip_range(cl), "servers": _ip_range(sv),
                "templates": templates,
            }
            if ln.schedule:
                doc_line["schedule"] = [dict(s) for s in ln.schedule]      # T16: the controller applies it
            scale = cps_scale(templates)
            if scale > 1:
                doc_line["cps_scale"] = scale
            doc_lines.append(doc_line)
        document = {
            "version": PLAN_VERSION,
            "generator": gid,
            "trex": {
                "low_end": True, "stack": "linux_based",
                "ports": [{"leg": leg.index, "ip": leg.ip, "default_gw": leg.default_gw} for leg in legs],
                "hugepages": 20 + 40 * len(legs) + 64,
            },
            "namespaces": {str(leg.index): list(leg.addresses) for leg in legs},
            "budget": {"cps": spec.budget.cps, "mbps": spec.budget.mbps} if spec.budget else None,
            "lines": doc_lines,
        }
        plan.generators.append(Generator(
            host_id=gid, client_segment=cs, server_segment=ss, cores=cores, memory_mib=mem,
            legs=legs, lines=tuple(ln.id for ln in lines), document=document,
        ))
    return plan


def plan_profile(spec: Any, twin: TwinView, personas: Optional[dict[str, Any]] = None,
                 apps: Optional[dict[str, Any]] = None) -> TrafficGenPlan:
    """`plan_lines` with the installed personas and apps as defaults."""
    if personas is None:
        from axrange.personas.registry import PERSONAS as personas  # noqa: N811
    if apps is None:
        from axrange.trafficgen.apps import list_apps
        apps = list_apps()[0]
    return plan_lines(spec, twin, personas, apps)


def plan_for_file(spec: Any, spec_path: Any) -> TrafficGenPlan:
    """`plan_profile` for a profile file inside a twin folder: the twin's te
    file (read-only) and the catalog personas plus the twin's own."""
    from axrange.personas.registry import PERSONAS, twin_overlay
    from axrange.twinconfig.manifest import load_twin_manifest, twin_dir_for_file

    twin_dir = twin_dir_for_file(spec_path)
    if twin_dir is None:
        raise TrafficGenPlanError(f"{spec_path}: lines need the profile inside a twin folder (twins/<id>/tfc/)")
    personas = {**PERSONAS, **twin_overlay(twin_dir / "personas")}
    return plan_profile(spec, TwinView.from_te_path(load_twin_manifest(twin_dir).te_path), personas)
