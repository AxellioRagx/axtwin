"""The traffic-app registry (`engine/src/axrange/trafficgen/SPEC.md`, "Config").

Lists every `catalog/traffic/apps/<id>/app.yaml` that is installed
(`axrange.paths.TRAFFIC_APPS_DIR`, plus the colon-separated
`AXRANGE_TRAFFIC_APPS_DIR` extras on top). There is no hard-coded table: a
directory with an `app.yaml` is an app. Loading is lazy and never raises for a
bad file -- a file that does not parse, or breaks a shape rule, becomes a
warning (the API serves it, the validator turns it into a finding), and the
other apps still load.

Shape rules checked here (the loader's half; cross-references such as "a mix
names an installed app" are validator checks):

* `app.id` equals the directory name;
* `label`, `proto`, `transport` (`tcp` | `udp`), `port` (1-65535) present;
* exactly one of `source.program` / `source.pcap` / `source.forms`; a pcap
  file exists beside `app.yaml` and stays inside the app's directory;
* `forms` (several variants of one conversation, each played as its own
  template with a share of the app's rate): a non-empty list of `{name,
  weight, program | pcap}`, names unique, weights > 0; with two or more forms
  each must open with a client message and the forms must differ in its
  first bytes (the server tells them apart by those bytes, `trafficgen.l7`);
* every program step has exactly one action key (`send`, `reply`,
  `send_text`, `reply_text`, `send_bytes`, `reply_bytes`, `recv`,
  `delay_ms`), hex is hex, `size` / `fill` only on send/reply steps, `fill`
  given whenever `size` is; a byte template's parts pass `parts.check_parts`,
  a tunable filling a fixed-width integer part is bounded inside the width,
  and every program renders at its defaults (T17a);
* `variants` (T17a) is 1..32, and 1 for an app that opens with a server
  message; a tunable's `draw` passes `draws.check_draw`;
* a UDP program has no `recv` steps (UDP carries whole messages);
* tunables are `{default, min, max}` or `{default, choices}`; a numeric
  default lies inside its bounds; a default is one of its choices; optional
  `label` (1..40 characters) and `unit` (`bytes` | `ms` | `s` | `count`, numeric
  only); a list tunable (`list: text | int`, design §14.3 T15) has a non-empty
  default of scalars or `{value, weight}`, at most `max_items` (1..32, default
  16) long, every element inside `min` / `max` / `choices`; at most one list
  per app is weighted, and an app that opens with a server message declares no
  list (its variants could not share a port, PSN-150);
* every `{placeholder}` a step uses is a tunable or a peer placeholder.
"""
from __future__ import annotations

import os
import re
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ruamel.yaml import YAML

from axrange.paths import TRAFFIC_APPS_DIR
from axrange.trafficgen.draws import check_draw, draw_value
from axrange.trafficgen.parts import PartError, check_parts, int_part_tunables, render_parts, width_bounds

_EXTRA_DIRS_ENV = "AXRANGE_TRAFFIC_APPS_DIR"
APP_FILE = "app.yaml"
TRANSPORTS = ("tcp", "udp")
#: Placeholders the planner fills from the line's peer, not from tunables.
PEER_PLACEHOLDERS = frozenset({"server_name", "server_ip", "client_ip"})
_ACTIONS = ("send", "reply", "send_text", "reply_text", "send_bytes", "reply_bytes", "recv", "delay_ms",
            "repeat")
#: T16: a `repeat` body's passes.
MAX_REPEAT = 10000
_PADDABLE = ("send", "reply", "send_text", "reply_text", "send_bytes", "reply_bytes")
_APP_KEYS = {"id", "label", "blurb", "proto", "transport", "port", "real_server_ok",
             "source", "tunables", "provenance", "variants"}
#: T17a: the most variants one app form may play on a line (T15's `max_items` too).
MAX_VARIANTS = 32
#: T17a: re-draws of a variant whose first message collides with an earlier one.
MAX_DRAW_ATTEMPTS = 16
_HEX = re.compile(r"^(?:[0-9a-fA-F]{2})*$")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_FORM = re.compile(r"^[a-z0-9][a-z0-9.-]*$")


class AppSchemaError(ValueError):
    """One app file breaks a shape rule; the message names the file."""


@dataclass(frozen=True)
class Form:
    """One variant of an app's conversation: a program or a one-flow capture.
    A single-source app (`source.program` / `source.pcap`) has one form named
    after the app."""
    name: str
    weight: float
    kind: str                                # "program" | "pcap"
    program: tuple[dict[str, Any], ...] = ()
    pcap: Optional[Path] = None


@dataclass(frozen=True)
class ListValue:
    """A list tunable's value (T15): its elements and, when weighted, one
    weight per element (`()`: unweighted, every element weighs 1)."""
    items: tuple[Any, ...]
    weights: tuple[float, ...] = ()


@dataclass(frozen=True)
class Tunable:
    name: str
    default: Any                          # a list tunable: the elements (a tuple)
    min: Optional[float] = None
    max: Optional[float] = None
    choices: tuple[Any, ...] = ()
    label: str = ""                       # for a form; "" -> derived from the name
    unit: Optional[str] = None            # bytes | ms | s | count
    item_type: Optional[str] = None       # set for a list: text | int
    weights: tuple[float, ...] = ()       # a list's per-element weights (all 1 when not given)
    max_items: int = 0                    # a list's longest allowed value
    draw: Optional[dict[str, Any]] = None  # T17a: a per-variant value; variant 0 keeps `default`

    @property
    def is_list(self) -> bool:
        return self.item_type is not None

    def value(self) -> Any:
        """The declared default as a value: a `ListValue` for a list."""
        return ListValue(tuple(self.default), self.weights) if self.is_list else self.default

    def kind(self) -> str:
        """T15's API type: `list`, `choice`, else from the default (`bool`,
        `int`, `number`, `text`)."""
        if self.is_list:
            return "list"
        if self.choices:
            return "choice"
        return value_kind(self.default)

    def display_label(self) -> str:
        return self.label or self.name.replace("_", " ").capitalize()


#: T15: a list's longest allowed value, and its default `max_items`.
MAX_LIST_ITEMS, DEFAULT_MAX_ITEMS = 32, 16
UNITS = ("bytes", "ms", "s", "count")
LIST_TYPES = ("text", "int")
#: T14: the longest text value any layer may set (design §14.3).
MAX_TEXT = 256


def value_kind(v: Any) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "number"
    return "text"


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else str(x)


def _scalar_why(t: Tunable, v: Any, kind: str) -> Optional[str]:
    """Why `v` is not a valid scalar of `kind` for `t` (bounds, choices), or None."""
    if kind == "bool":
        return None if isinstance(v, bool) else "is not true or false"
    if kind == "int":
        if isinstance(v, bool) or not isinstance(v, int):
            return "is not an integer"
    elif kind == "number":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return "is not a number"
    elif kind == "text":
        if not isinstance(v, str):
            return "is not text"
        bad = next((i for i, ch in enumerate(v) if ord(ch) < 32 or ord(ch) == 127), None)
        if bad is not None:
            return f"has a control character ({v[bad]!r} at {bad})"
        if len(v) > MAX_TEXT:
            return f"is {len(v)} characters (at most {MAX_TEXT})"
    if kind in ("int", "number"):
        if t.min is not None and v < t.min:
            return f"is below min {_num(t.min)}"
        if t.max is not None and v > t.max:
            return f"is above max {_num(t.max)}"
    if t.choices and v not in t.choices:
        return f"is not one of {list(t.choices)}"
    return None


def parse_list(t: Tunable, raw: Any) -> tuple[Optional[ListValue], Optional[str]]:
    """A raw list value (scalars or `{value, weight}`) for list tunable `t`
    -> (`ListValue`, None), or (None, why it is refused)."""
    if not isinstance(raw, (list, tuple)):
        return None, f"is one value; this tunable is a list of {t.item_type}"
    if not raw:
        return None, "is an empty list"
    cap = t.max_items or DEFAULT_MAX_ITEMS
    if len(raw) > cap:
        return None, f"has {len(raw)} items (max_items {cap})"
    items, weights, weighted = [], [], False
    for i, e in enumerate(raw):
        w: Any = 1.0
        if isinstance(e, dict):
            if set(e) - {"value", "weight"} or "value" not in e:
                return None, f"item {i} must be a scalar or {{value, weight}}"
            weighted = True
            e, w = e["value"], e.get("weight", 1)
            if isinstance(w, bool) or not isinstance(w, (int, float)) or w <= 0:
                return None, f"item {i}: weight {w!r} is not > 0"
        why = _scalar_why(t, e, "int" if t.item_type == "int" else "text")
        if why:
            return None, f"item {i} {why}"
        items.append(e)
        weights.append(float(w))
    return ListValue(tuple(items), tuple(weights) if weighted else ()), None


def check_value(t: Tunable, v: Any) -> Optional[str]:
    """Why `v` is not a value tunable `t` accepts (design §14.3 T14's table),
    or None. One rule set for a declared default, a mix's value and a line's."""
    if t.is_list:
        return parse_list(t, v)[1]
    if isinstance(v, (list, tuple, ListValue)):
        return "is a list; this tunable takes one value"
    if t.choices:
        return None if v in t.choices else f"is not one of {list(t.choices)}"
    return _scalar_why(t, v, value_kind(t.default))


@dataclass(frozen=True)
class TrafficApp:
    id: str
    label: str
    blurb: str
    proto: str
    transport: str
    port: int
    real_server_ok: bool
    source_kind: str                         # "program" | "pcap" | "forms"
    program: tuple[dict[str, Any], ...] = ()  # single-source program apps only
    pcap: Optional[Path] = None              # single-source pcap apps only
    tunables: dict[str, Tunable] = field(default_factory=dict)
    provenance: str = ""
    path: Optional[Path] = None              # the app.yaml
    forms: tuple[Form, ...] = ()             # always >= 1 (a single source is one form)
    variants: int = 1                        # T17a: variants per form on a line (a line may set its own, T14)

    def placeholders(self) -> set[str]:
        """Every `{name}` the programs' text steps, sizes and delays use."""
        out: set[str] = set()
        for f in self.forms:
            out |= form_placeholders(f)
        return out

    def form(self, name: str) -> Optional[Form]:
        return next((f for f in self.forms if f.name == name), None)

    def default_values(self, peer: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Tunable defaults plus the peer placeholders (`peer`, or stand-ins);
        a list tunable gives its first element (variant 0)."""
        vals: dict[str, Any] = {k: (t.default[0] if t.is_list else t.default) for k, t in self.tunables.items()}
        vals.update(peer or {"server_name": "server", "server_ip": "192.0.2.2", "client_ip": "192.0.2.1"})
        return vals

    def values(self, peer: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Like `default_values`, with each list as its whole `ListValue`
        (what `expand_variants` takes)."""
        vals: dict[str, Any] = {k: t.value() for k, t in self.tunables.items()}
        vals.update(peer or {"server_name": "server", "server_ip": "192.0.2.2", "client_ip": "192.0.2.1"})
        return vals


def layer_value(t: Tunable, raw: Any) -> Any:
    """A mix's or line's raw value for `t` as a planning value: a list as a
    `ListValue`, anything else as is (the validator has checked it)."""
    if t.is_list:
        lv, _ = parse_list(t, raw)
        return lv if lv is not None else raw
    return raw


def resolve_values(app: TrafficApp, entry: Any = None, line: Any = None,
                   peer: Optional[dict[str, Any]] = None) -> tuple[dict[str, Any], frozenset[str]]:
    """T14: the app's defaults, then the mix entry's `tunables`, then the
    line's `tunables[app.id]`; the peer placeholders come from the line's ends
    and no layer can set them. A layer replaces a value whole (a list's
    elements and weights alike). Also returns the names set above the
    default: pinned, so T17a's draws skip them."""
    vals = app.values(peer)
    pinned: set[str] = set()
    layers = (getattr(entry, "tunables", None) or {}, (getattr(line, "tunables", None) or {}).get(app.id) or {})
    for layer in layers:
        for name, raw in layer.items():
            t = app.tunables.get(name)
            if t is not None:
                vals[name] = layer_value(t, raw)
                pinned.add(name)
    return vals, frozenset(pinned)


def resolve_variants(app: TrafficApp, entry: Any = None, line: Any = None) -> int:
    """T14 / T17a: the line's `variants[app.id]`, else the mix entry's, else the app's."""
    lv = (getattr(line, "variants", None) or {}).get(app.id)
    if lv is not None:
        return lv
    return getattr(entry, "variants", None) or app.variants


def show_value(v: Any) -> str:
    """A value as a finding shows it (YAML-like: numbers bare, text quoted)."""
    import json

    return json.dumps(v, ensure_ascii=False)


def undeclared_why(app: TrafficApp, name: str) -> str:
    """TGN-120 / PSN-160's reason for a name `app` does not declare."""
    if name in PEER_PLACEHOLDERS:
        return f"'{name}' is filled from the line's peer"
    return f"it declares: {', '.join(sorted(app.tunables))}" if app.tunables else "it declares none"


def layered_problems(app: TrafficApp, entry: Any = None, line: Any = None) -> list[str]:
    """What only shows once the layers are combined (T14): two weighted lists,
    or a value that renders no valid message (a byte template's address,
    name or width; every list element is tried)."""
    vals, _ = resolve_values(app, entry, line)
    out: list[str] = []
    weighted = sorted(k for k, v in vals.items() if isinstance(v, ListValue) and v.weights)
    if len(weighted) > 1:
        out.append(f"two lists carry weights ({', '.join(weighted)}); one may")
    for f in app.forms:
        if f.kind != "program":
            continue
        try:
            for i in range(variant_count(app, f, vals, 1)):
                render_steps(f.program, variant_values(app, f, vals, i))
        except PartError as e:
            out.append(f"these values render no valid message ({f.name}: {e})")
            break
    return out


def check_variants(app: TrafficApp, n: Any, entry: Any = None, line: Any = None) -> Optional[str]:
    """Why `n` is not a variants count `app` accepts with these layers, or
    None. More than one variant needs every form to vary its client's first
    message (a list or an unpinned draw in it), the planner's own condition."""
    if isinstance(n, bool) or not isinstance(n, int):
        return "is not an integer"
    if not 1 <= n <= MAX_VARIANTS:
        return f"is outside 1..{MAX_VARIANTS}"
    if n > 1 and server_first(app):
        return f"asks for variants, but {app.id} opens with a server message (PSN-150)"
    if n > 1 and any(f.kind == "pcap" for f in app.forms):
        return f"asks for variants, but {app.id} replays captures, which cannot vary"
    if n > 1:
        vals, pinned = resolve_values(app, entry, line)
        flat = [f for f in app.forms if not first_message_varies(app, f, vals, pinned)]
        if flat:
            return (f"asks for variants, but nothing in {app.id}/{flat[0].name}'s first client message is "
                    "drawn or listed, so its variants would open alike (PSN-150)")
    return None


def other_value(value: Any, current: Any) -> Any:
    """A value different from `current` for probing a message: another list
    element, else a perturbed scalar."""
    if isinstance(value, ListValue):
        return next((x for x in value.items if x != current), current)
    if isinstance(current, bool):
        return not current
    if isinstance(current, int):
        return current + 1 if current < 1 else current - 1
    if isinstance(current, str) and current:
        return current[:-1] + ("0" if current[-1] != "0" else "1")
    return current


def first_message_varies(app: TrafficApp, form: Form, values: dict[str, Any],
                         pinned: frozenset[str] = frozenset()) -> bool:
    """True when a list or an unpinned draw `form` uses reaches its client's
    first message, so its variants can open differently (T15, T17a)."""
    from axrange.trafficgen.l7 import first_client_message

    used = form_placeholders(form)
    cands = [k for k in sorted(used) if isinstance(values.get(k), ListValue) and len(values[k].items) > 1]
    cands += drawn_tunables(app, form, pinned)
    if not cands:
        return False
    v0 = variant_values(app, form, values, 0)
    try:
        m0 = first_client_message(render_steps(form.program, v0))
        return any(first_client_message(render_steps(form.program, {**v0, k: other_value(values.get(k), v0[k])})) != m0
                   for k in cands)
    except PartError:
        return True                       # a render problem is reported on its own


def form_placeholders(form: Form) -> set[str]:
    """Every `{name}` one form's program uses."""
    return _steps_placeholders(form.program)


def _steps_placeholders(steps: Any) -> set[str]:
    out: set[str] = set()
    for st in steps:
        for k in ("send_text", "reply_text", "size", "recv", "delay_ms"):
            v = st.get(k)
            if isinstance(v, str):
                out |= _fields(v)
            elif k == "delay_ms" and isinstance(v, dict):          # T16: {ms, jitter}
                out |= {f for x in v.values() if isinstance(x, str) for f in _fields(x)}
        for k in ("send_bytes", "reply_bytes"):
            if k in st:
                out |= check_parts(st[k], k)
        if "repeat" in st:                                          # T16: {times, steps}
            t = st["repeat"].get("times")
            if isinstance(t, str):
                out |= _fields(t)
            out |= _steps_placeholders(st["repeat"].get("steps") or [])
    return out


def drawn_tunables(app: TrafficApp, form: Form, pinned: frozenset[str] = frozenset()) -> list[str]:
    """T17a: the tunables `form` uses that are drawn per variant (declare a
    `draw` and are not pinned by a layer above the default, T14)."""
    used = form_placeholders(form)
    return sorted(n for n, t in app.tunables.items() if t.draw and n in used and n not in pinned)


def variant_values(app: TrafficApp, form: Form, values: dict[str, Any], i: int, *,
                   line_id: str = "", attempt: int = 0, pinned: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Variant i's scalar values: every list the form uses at element i mod
    its length (T15) and, for i > 0, every drawn tunable drawn for (line,
    app, form, i, tunable, attempt) (T17a). Variant 0 is the defaults and the
    lists' first elements."""
    used = form_placeholders(form)
    vals = {k: ((v.items[i % len(v.items)] if k in used else v.items[0]) if isinstance(v, ListValue) else v)
            for k, v in values.items()}
    if i > 0:
        for name in drawn_tunables(app, form, pinned):
            vals[name] = draw_value(app.tunables[name].draw, (line_id, app.id, form.name, i, name, attempt))
    return vals


def variant_count(app: TrafficApp, form: Form, values: dict[str, Any], variants: Optional[int] = None) -> int:
    """V = max(the longest list the form uses, `variants` (default the app's), 1)."""
    used = form_placeholders(form)
    lens = [len(v.items) for k, v in values.items() if isinstance(v, ListValue) and k in used]
    return max(lens + [app.variants if variants is None else variants, 1])


def expand_variants(app: TrafficApp, form: Form, values: dict[str, Any], variants: Optional[int] = None, *,
                    line_id: str = "", pinned: frozenset[str] = frozenset()) -> list[tuple[dict[str, Any], float]]:
    """One form of `app` on a line as V variants (`variant_count`), each
    `(scalar values, fraction of the form's share)`; the fractions sum to 1.

    Lists (T15) pair round robin, so every element is played. When a list is
    weighted, variant i's weight is its element's weight divided by the
    number of variants carrying that element, so an element's share of the
    form is its weight's share whatever V is; otherwise the variants split
    the form evenly. Draws (T17a) fill variants 1..V-1 (`variant_values`)."""
    n = variant_count(app, form, values, variants)
    used = form_placeholders(form)
    weighted = next((v for k, v in values.items() if isinstance(v, ListValue) and k in used and v.weights), None)
    out: list[tuple[dict[str, Any], float]] = []
    for i in range(n):
        w = 1.0
        if weighted is not None:
            j = i % len(weighted.items)
            w = weighted.weights[j] / len(range(j, n, len(weighted.items)))
        out.append((variant_values(app, form, values, i, line_id=line_id, pinned=pinned), w))
    total = sum(w for _, w in out)
    return [(v, w / total) for v, w in out]


def render_steps(program: tuple[dict[str, Any], ...] | list[dict[str, Any]],
                 values: dict[str, Any]) -> list[dict[str, Any]]:
    """A program with every placeholder filled: text steps and byte templates
    (T17a) become hex, sizes, receives and delays become integers. The generic
    profile sees only `send` / `reply` (hex, optional `size` + `fill`), `recv`
    and `delay_ms`. Raises `parts.PartError` when a value renders no valid
    bytes."""
    out = []
    for i, st in enumerate(program):
        st = dict(st)
        r: dict[str, Any] = {}
        if "repeat" in st:                                          # T16: a bounded loop
            rep = st.pop("repeat")
            n = _render_int(rep["times"], values, f"program[{i}].repeat.times")
            if not 1 <= n <= MAX_REPEAT:
                raise PartError(f"program[{i}].repeat.times {n} is outside 1..{MAX_REPEAT}")
            body = render_steps(rep["steps"], values)
            if n == 1:
                out.extend(body)                                    # renders inline: today's bytes
            else:
                out.append({"repeat": n, "steps": body})
            continue
        if isinstance(st.get("delay_ms"), dict):                    # T16: a uniform random delay
            d = st.pop("delay_ms")
            lo = _render_int(d["ms"], values, f"program[{i}].delay_ms.ms")
            jit = _render_int(d.get("jitter", 0), values, f"program[{i}].delay_ms.jitter")
            out.append({"delay_ms": lo if jit == 0 else [lo, lo + jit]})
            continue
        for k in ("send_text", "reply_text"):
            if k in st:
                r[k.split("_")[0]] = st.pop(k).format(**values).encode().hex()
        for k in ("send_bytes", "reply_bytes"):
            if k in st:
                r[k.split("_")[0]] = render_parts(st.pop(k), values, f"program[{i}].{k}").hex()
        for k in ("send", "reply"):
            if k in st:
                r[k] = st.pop(k)
        for k in ("size", "recv", "delay_ms"):
            if k in st:
                raw = str(st.pop(k)).format(**values)
                try:
                    r[k] = int(raw)
                except ValueError as e:
                    raise PartError(f"program[{i}].{k}: {raw!r} is not an integer") from e
        if "fill" in st:
            r["fill"] = st.pop("fill")
        out.append(r)
    return out


def _render_int(v: Any, values: dict[str, Any], where: str) -> int:
    raw = str(v).format(**values)
    try:
        n = int(raw)
    except ValueError as e:
        raise PartError(f"{where}: {raw!r} is not an integer") from e
    if n < 0:
        raise PartError(f"{where}: {n} must be >= 0")
    return n


def form_first_message(app: TrafficApp, form: Form, values: Optional[dict[str, Any]] = None) -> Optional[bytes]:
    """The client's first message in `form` (rendered with `values`, default
    the app's defaults); None when the server speaks first."""
    from axrange.trafficgen.l7 import first_client_message, pcap_first_client_payload

    if form.kind == "pcap":
        return pcap_first_client_payload(form.pcap) if form.pcap else None
    return first_client_message(render_steps(form.program, values or app.default_values()))


def _fields(text: str) -> set[str]:
    try:
        return {f for _, f, _, _ in string.Formatter().parse(text) if f}
    except ValueError as e:
        raise AppSchemaError(f"malformed placeholder in {text[:40]!r}: {e}") from e


def _num_or_placeholder(v: Any, what: str) -> None:
    if isinstance(v, bool):
        raise AppSchemaError(f"{what} must be a number or a '{{tunable}}', got {v!r}")
    if isinstance(v, (int, float)):
        if v < 0:
            raise AppSchemaError(f"{what} must be >= 0, got {v!r}")
        return
    if isinstance(v, str) and re.fullmatch(r"\{[a-z_][a-z0-9_]*\}", v):
        return
    raise AppSchemaError(f"{what} must be a number or a '{{tunable}}', got {v!r}")


def _load_step(i: int, st: Any, transport: str, *, in_repeat: bool = False) -> dict[str, Any]:
    if not isinstance(st, dict):
        raise AppSchemaError(f"source.program[{i}] is not a mapping: {st!r}")
    if "repeat" in st:                                              # T16: {times, steps}, one level
        if in_repeat:
            raise AppSchemaError(f"source.program[{i}]: a repeat cannot hold another repeat")
        if set(st) != {"repeat"}:
            raise AppSchemaError(f"source.program[{i}]: repeat takes no other key, got {sorted(st)}")
        rep = st["repeat"]
        if not isinstance(rep, dict) or set(rep) - {"times", "steps"} or "times" not in rep:
            raise AppSchemaError(f"source.program[{i}].repeat must be {{times, steps}}")
        _num_or_placeholder(rep["times"], f"source.program[{i}].repeat.times")
        if isinstance(rep["times"], (int, float)) and not 1 <= rep["times"] <= MAX_REPEAT:
            raise AppSchemaError(f"source.program[{i}].repeat.times must be 1..{MAX_REPEAT}")
        body = rep.get("steps")
        if not isinstance(body, list) or not body:
            raise AppSchemaError(f"source.program[{i}].repeat.steps must be a non-empty list of steps")
        return {"repeat": {"times": rep["times"],
                           "steps": tuple(_load_step(j, s, transport, in_repeat=True) for j, s in enumerate(body))}}
    actions = [k for k in _ACTIONS if k in st]
    if len(actions) != 1:
        raise AppSchemaError(f"source.program[{i}] needs exactly one of {list(_ACTIONS)}, got {sorted(st)}")
    act = actions[0]
    unknown = sorted(set(st) - {act, "size", "fill"})
    if unknown:
        raise AppSchemaError(f"source.program[{i}] has unknown key(s) {unknown}")
    if ("size" in st or "fill" in st) and act not in _PADDABLE:
        raise AppSchemaError(f"source.program[{i}]: size/fill only apply to {list(_PADDABLE)}")
    if "size" in st:
        _num_or_placeholder(st["size"], f"source.program[{i}].size")
        if "fill" not in st:
            raise AppSchemaError(f"source.program[{i}]: size needs a fill (hex)")
    if "fill" in st and (not isinstance(st["fill"], str) or not st["fill"] or not _HEX.match(st["fill"])):
        raise AppSchemaError(f"source.program[{i}].fill must be non-empty hex")
    v = st[act]
    if act in ("send", "reply") and (not isinstance(v, str) or not v or not _HEX.match(v)):
        raise AppSchemaError(f"source.program[{i}].{act} must be non-empty hex")
    if act in ("send_text", "reply_text") and (not isinstance(v, str) or not v):
        raise AppSchemaError(f"source.program[{i}].{act} must be a non-empty string")
    if act in ("send_bytes", "reply_bytes"):
        try:
            check_parts(v, f"source.program[{i}].{act}")
        except PartError as e:
            raise AppSchemaError(str(e)) from e
    if act == "recv":
        if transport == "udp":
            raise AppSchemaError(f"source.program[{i}]: a UDP program has no recv steps (whole messages only)")
        _num_or_placeholder(v, f"source.program[{i}].recv")
    if act == "delay_ms":
        if isinstance(v, dict):                                     # T16: {ms, jitter}
            if set(v) - {"ms", "jitter"} or "ms" not in v:
                raise AppSchemaError(f"source.program[{i}].delay_ms must be a number, a '{{tunable}}' or {{ms, jitter}}")
            for k2, x in v.items():
                _num_or_placeholder(x, f"source.program[{i}].delay_ms.{k2}")
        else:
            _num_or_placeholder(v, f"source.program[{i}].delay_ms")
    return dict(st)


def _load_tunable(name: str, raw: Any) -> Tunable:
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise AppSchemaError(f"tunables: {name!r} is not a valid name (lowercase, digits, _)")
    if not isinstance(raw, dict) or "default" not in raw:
        raise AppSchemaError(f"tunables.{name} must be a mapping with a default")
    unknown = sorted(set(raw) - {"default", "min", "max", "choices", "label", "unit", "list", "max_items", "draw"})
    if unknown:
        raise AppSchemaError(f"tunables.{name} has unknown key(s) {unknown}")
    label = raw.get("label", "")
    if "label" in raw and (not isinstance(label, str) or not 1 <= len(label.strip()) <= 40):
        raise AppSchemaError(f"tunables.{name}.label must be text of 1..40 characters")
    unit = raw.get("unit")
    if unit is not None and unit not in UNITS:
        raise AppSchemaError(f"tunables.{name}.unit must be one of {list(UNITS)}, got {unit!r}")
    if "list" in raw:
        if "draw" in raw:
            raise AppSchemaError(f"tunables.{name}: a list tunable cannot also have a draw")
        return _load_list_tunable(name, raw, label.strip(), unit)
    if "max_items" in raw:
        raise AppSchemaError(f"tunables.{name}: max_items is for a list tunable (list: text | int)")
    d = raw["default"]
    if unit is not None and value_kind(d) not in ("int", "number"):
        raise AppSchemaError(f"tunables.{name}: unit is for a numeric tunable")
    t = _load_scalar_tunable(name, raw, d)
    draw = raw.get("draw")
    if draw is not None:
        why = check_draw(draw, default=d, lo=t.min, hi=t.max, choices=t.choices, is_list=False)
        if why:
            raise AppSchemaError(f"tunables.{name}: {why}")
    t = Tunable(name=name, default=t.default, min=t.min, max=t.max, choices=t.choices,
                label=label.strip(), unit=unit, draw=dict(draw) if draw is not None else None)
    why = check_value(t, t.default)
    if why:
        raise AppSchemaError(f"tunables.{name}: default {d!r} {why}")
    return t


def _load_list_tunable(name: str, raw: dict[str, Any], label: str, unit: Optional[str]) -> Tunable:
    item_type = raw["list"]
    if item_type not in LIST_TYPES:
        raise AppSchemaError(f"tunables.{name}.list must be one of {list(LIST_TYPES)}, got {item_type!r}")
    if unit is not None and item_type != "int":
        raise AppSchemaError(f"tunables.{name}: unit is for a numeric tunable or an int list")
    mi = raw.get("max_items", DEFAULT_MAX_ITEMS)
    if isinstance(mi, bool) or not isinstance(mi, int) or not 1 <= mi <= MAX_LIST_ITEMS:
        raise AppSchemaError(f"tunables.{name}.max_items must be an integer 1..{MAX_LIST_ITEMS}, got {mi!r}")
    lo, hi = raw.get("min"), raw.get("max")
    choices = raw.get("choices")
    if (lo is not None or hi is not None) and item_type != "int":
        raise AppSchemaError(f"tunables.{name}: min/max bound an int list's elements")
    if choices is not None and (item_type != "text" or not isinstance(choices, list) or not choices):
        raise AppSchemaError(f"tunables.{name}.choices: a text list's allowed elements (a non-empty list)")
    for what, b in (("min", lo), ("max", hi)):
        if b is not None and (isinstance(b, bool) or not isinstance(b, (int, float))):
            raise AppSchemaError(f"tunables.{name}.{what} must be a number")
    if lo is not None and hi is not None and lo > hi:
        raise AppSchemaError(f"tunables.{name}: min {lo} > max {hi}")
    t = Tunable(name=name, default=(), min=lo, max=hi, choices=tuple(choices or ()), label=label,
                unit=unit, item_type=item_type, max_items=mi)
    lv, why = parse_list(t, raw["default"])
    if why:
        raise AppSchemaError(f"tunables.{name}: default {why}")
    return Tunable(name=name, default=lv.items, min=lo, max=hi, choices=t.choices, label=label,
                   unit=unit, item_type=item_type, weights=lv.weights, max_items=mi)


def _load_scalar_tunable(name: str, raw: dict[str, Any], d: Any) -> Tunable:
    choices = raw.get("choices")
    if choices is not None:
        if "min" in raw or "max" in raw:
            raise AppSchemaError(f"tunables.{name}: choices excludes min/max")
        if not isinstance(choices, list) or not choices:
            raise AppSchemaError(f"tunables.{name}.choices must be a non-empty list")
        if d not in choices:
            raise AppSchemaError(f"tunables.{name}: default {d!r} is not one of {choices}")
        return Tunable(name=name, default=d, choices=tuple(choices))
    lo, hi = raw.get("min"), raw.get("max")
    for what, b in (("min", lo), ("max", hi)):
        if b is not None and (isinstance(b, bool) or not isinstance(b, (int, float))):
            raise AppSchemaError(f"tunables.{name}.{what} must be a number")
    if lo is not None or hi is not None:
        if isinstance(d, bool) or not isinstance(d, (int, float)):
            raise AppSchemaError(f"tunables.{name}: a bounded tunable needs a numeric default")
        if lo is not None and hi is not None and lo > hi:
            raise AppSchemaError(f"tunables.{name}: min {lo} > max {hi}")
        if (lo is not None and d < lo) or (hi is not None and d > hi):
            raise AppSchemaError(f"tunables.{name}: default {d} outside [{lo}, {hi}]")
    return Tunable(name=name, default=d, min=lo, max=hi)


def load_app(path: str | Path) -> TrafficApp:
    """Parse one `<id>/app.yaml`. Raises `AppSchemaError` (message without the
    path; `list_apps` adds it)."""
    path = Path(path)
    try:
        raw = YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 -- any YAML/IO error is this file's fault
        raise AppSchemaError(f"unreadable: {e}") from e
    body = raw.get("app") if isinstance(raw, dict) else None
    if not isinstance(body, dict):
        raise AppSchemaError("file must have a top-level 'app:' mapping")
    unknown = sorted(set(body) - _APP_KEYS)
    if unknown:
        raise AppSchemaError(f"unknown key(s) {unknown}")
    aid = body.get("id")
    if aid != path.parent.name:
        raise AppSchemaError(f"app.id {aid!r} must equal its directory name {path.parent.name!r}")
    if not isinstance(aid, str) or not _ID.match(aid):
        raise AppSchemaError(f"app.id {aid!r} must be lowercase letters, digits and '-'")
    for k in ("label", "proto"):
        if not isinstance(body.get(k), str) or not body[k].strip():
            raise AppSchemaError(f"app.{k} is required (a non-empty string)")
    transport = body.get("transport")
    if transport not in TRANSPORTS:
        raise AppSchemaError(f"app.transport must be one of {TRANSPORTS}, got {transport!r}")
    port = body.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise AppSchemaError(f"app.port must be an integer 1-65535, got {port!r}")
    rso = body.get("real_server_ok", False)
    if not isinstance(rso, bool):
        raise AppSchemaError(f"app.real_server_ok must be true or false, got {rso!r}")
    variants = body.get("variants", 1)
    if isinstance(variants, bool) or not isinstance(variants, int) or not 1 <= variants <= MAX_VARIANTS:
        raise AppSchemaError(f"app.variants must be an integer 1..{MAX_VARIANTS}, got {variants!r}")
    tun_raw = body.get("tunables") or {}
    if not isinstance(tun_raw, dict):
        raise AppSchemaError("app.tunables must be a mapping")
    tunables = {n: _load_tunable(str(n), v) for n, v in tun_raw.items()}
    clash = sorted(set(tunables) & PEER_PLACEHOLDERS)
    if clash:
        raise AppSchemaError(f"tunables {clash} shadow peer placeholders {sorted(PEER_PLACEHOLDERS)}")
    weighted = sorted(n for n, t in tunables.items() if t.weights)
    if len(weighted) > 1:
        raise AppSchemaError(f"tunables {weighted}: at most one list per app carries weights")
    src = body.get("source")
    if not isinstance(src, dict):
        raise AppSchemaError("app.source is required (a mapping with program, pcap or forms)")
    kinds = [k for k in ("program", "pcap", "forms") if k in src]
    if len(kinds) != 1 or set(src) - {"program", "pcap", "forms"}:
        raise AppSchemaError(f"app.source needs exactly one of program / pcap / forms, got {sorted(src)}")
    if kinds[0] == "forms":
        raw_forms = src["forms"]
        if not isinstance(raw_forms, list) or not raw_forms:
            raise AppSchemaError("app.source.forms must be a non-empty list of {name, weight, program | pcap}")
        forms = tuple(_load_form(i, f, path, transport) for i, f in enumerate(raw_forms))
        dup = sorted({f.name for f in forms if sum(g.name == f.name for g in forms) > 1})
        if dup:
            raise AppSchemaError(f"app.source.forms: name(s) {dup} appear more than once")
    else:
        forms = (_load_source(f"app.source.{kinds[0]}", kinds[0], src[kinds[0]], aid, 1.0, path, transport),)
    single = forms[0] if kinds[0] != "forms" else None
    app = TrafficApp(
        id=aid, label=body["label"].strip(), blurb=str(body.get("blurb") or "").strip(),
        proto=body["proto"].strip(), transport=transport, port=port, real_server_ok=rso,
        source_kind=kinds[0], program=single.program if single else (),
        pcap=single.pcap if single else None, tunables=tunables,
        provenance=str(body.get("provenance") or "").strip(), path=path, forms=forms, variants=variants,
    )
    missing = sorted(app.placeholders() - set(tunables) - PEER_PLACEHOLDERS)
    if missing:
        raise AppSchemaError(f"placeholder(s) {missing} are neither tunables nor peer placeholders")
    if variants > 1:
        why = check_variants(app, variants)
        if why and not server_first(app):
            raise AppSchemaError(f"variants {variants} {why}")
    lists = sorted(n for n, t in tunables.items() if t.is_list)
    if (lists or variants > 1) and server_first(app):
        what = f"tunables {lists}" if lists else f"variants {variants}"
        raise AppSchemaError(f"{what}: an app that opens with a server message declares no list and one "
                             "variant (its variants could not share a port, PSN-150)")
    for f in forms:
        flat = [s for st in f.program for s in (st["repeat"]["steps"] if "repeat" in st else (st,))]
        for st in flat:
            for k in ("send_bytes", "reply_bytes"):
                for tname, kind in int_part_tunables(st.get(k) or []).items():
                    t = tunables.get(tname)
                    lo, hi = width_bounds(kind)
                    if t is not None and (t.is_list or t.min is None or t.max is None or t.min < lo or t.max > hi):
                        raise AppSchemaError(f"tunables.{tname} fills a {kind} part, so it needs min/max "
                                             f"inside 0..{hi}")
        if f.kind == "program":
            try:
                render_steps(f.program, app.default_values())
            except PartError as e:
                raise AppSchemaError(f"form {f.name!r} does not render at its defaults: {e}") from e
    if len(forms) > 1:
        from axrange.trafficgen.l7 import l7_offsets

        firsts = [form_first_message(app, f) for f in forms]
        late = [f.name for f, m in zip(forms, firsts) if m is None]
        if late:
            raise AppSchemaError(f"app.source.forms {late}: with several forms every form must open with a "
                                 "client message (the server tells forms apart by its first bytes)")
        if l7_offsets(firsts) is None:
            raise AppSchemaError("app.source.forms: two forms open with the same bytes; the server could not "
                                 "tell them apart")
    return app


def server_first(app: TrafficApp) -> bool:
    """True when a program form opens with a server message: such an app's
    templates cannot share a port with another of its own (PSN-150)."""
    return any(f.kind == "program" and form_first_message(app, f) is None for f in app.forms)


def _load_source(what: str, kind: str, raw: Any, name: str, weight: float, path: Path, transport: str) -> Form:
    if kind == "program":
        if not isinstance(raw, list) or not raw:
            raise AppSchemaError(f"{what} must be a non-empty list of steps")
        program = tuple(_load_step(i, st, transport) for i, st in enumerate(raw))
        if sum("repeat" in st for st in program) > 1:
            raise AppSchemaError(f"{what}: one repeat per program (TRex flow variables are few)")
        return Form(name=name, weight=weight, kind="program", program=program)
    if not isinstance(raw, str) or not raw:
        raise AppSchemaError(f"{what} must be a file name")
    pcap = (path.parent / raw).resolve()
    if path.parent.resolve() not in pcap.parents:
        raise AppSchemaError(f"{what} {raw!r} must stay inside the app's directory")
    if not pcap.is_file():
        raise AppSchemaError(f"{what} {raw!r} does not exist beside app.yaml")
    return Form(name=name, weight=weight, kind="pcap", pcap=pcap)


def _load_form(i: int, raw: Any, path: Path, transport: str) -> Form:
    w = f"app.source.forms[{i}]"
    if not isinstance(raw, dict):
        raise AppSchemaError(f"{w} must be a mapping {{name, weight, program | pcap}}")
    unknown = sorted(set(raw) - {"name", "weight", "program", "pcap"})
    if unknown:
        raise AppSchemaError(f"{w} has unknown key(s) {unknown}")
    name = raw.get("name")
    if not isinstance(name, str) or not _FORM.match(name):
        raise AppSchemaError(f"{w}.name {name!r} must be lowercase letters, digits, '.' and '-'")
    weight = raw.get("weight", 1)
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight <= 0:
        raise AppSchemaError(f"{w}.weight must be a number > 0, got {weight!r}")
    kinds = [k for k in ("program", "pcap") if k in raw]
    if len(kinds) != 1:
        raise AppSchemaError(f"{w} needs exactly one of program / pcap")
    return _load_source(f"{w}.{kinds[0]}", kinds[0], raw[kinds[0]], name, float(weight), path, transport)


def app_dirs() -> list[Path]:
    extra = [Path(p).expanduser() for p in os.environ.get(_EXTRA_DIRS_ENV, "").split(":") if p.strip()]
    return [TRAFFIC_APPS_DIR, *extra]


def list_apps(dirs: Optional[list[Path]] = None) -> tuple[dict[str, TrafficApp], list[str]]:
    """Every installed app, by id, and one warning per file that did not load.
    Later directories win on an id collision (the extras override the
    catalog), with a warning."""
    apps: dict[str, TrafficApp] = {}
    warnings: list[str] = []
    for d in (dirs if dirs is not None else app_dirs()):
        if not d.is_dir():
            continue
        for f in sorted(d.glob(f"*/{APP_FILE}")):
            try:
                app = load_app(f)
            except AppSchemaError as e:
                warnings.append(f"{f}: {e}")
                continue
            if app.id in apps:
                warnings.append(f"{f}: app {app.id!r} overrides {apps[app.id].path}")
            apps[app.id] = app
    return apps, warnings


def get_app(app_id: str, dirs: Optional[list[Path]] = None) -> Optional[TrafficApp]:
    return list_apps(dirs)[0].get(app_id)
