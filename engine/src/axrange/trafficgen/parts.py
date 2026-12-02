"""Byte templates (design doc §14.3 T17a; `SPEC.md` "Byte templates"): the
parts of a `send_bytes` / `reply_bytes` program step, checked when an app
loads (`check_parts`) and rendered to bytes at plan time (`render_parts`).

The generator never sees parts: a rendered step is the plain `send` / `reply`
hex the generic profile already plays, so nothing changes in the generator
VM, the profile or the server association.

    {hex: "<hex or {t}>"}                    the bytes
    {text: "<string with {t}>"}             UTF-8 after placeholder substitution
    {u8|u16|u32: <n or "{t}">}              unsigned, big-endian
    {u16le|u24le|u32le: <n or "{t}">}       unsigned, little-endian
    {ipv4|ipv6: "<address or {t}>"}         packed address
    {dns_name: "<name with {t}>"}           DNS labels, uncompressed, root-terminated
    {ber: "<tag hex>", parts: [...]}        tag, BER definite length, the parts
    {group: <name>, parts: [...]}           the parts, with a name (unique in the step)
    {len: <group>, as: u8|u16|u24le|u32|lenenc|ber|dec}
                                            the named group's length in that encoding
"""
from __future__ import annotations

import ipaddress
import re
import string
from typing import Any

WIDTHS = {"u8": (1, "big"), "u16": (2, "big"), "u32": (4, "big"),
          "u16le": (2, "little"), "u24le": (3, "little"), "u32le": (4, "little")}
LEN_AS = ("u8", "u16", "u24le", "u32", "lenenc", "ber", "dec")
_SCALAR_KINDS = ("hex", "text", *WIDTHS, "ipv4", "ipv6", "dns_name")
KINDS = (*_SCALAR_KINDS, "ber", "group", "len")
_HEX = re.compile(r"^(?:[0-9a-fA-F]{2})*$")
_ONE = re.compile(r"^\{([a-z_][a-z0-9_]*)\}$")
#: BER definite lengths up to this many bytes (two length octets).
MAX_BER = 65535


class PartError(ValueError):
    """A part is malformed, or renders to no valid bytes with the values given."""


def _fields(text: str) -> set[str]:
    try:
        return {f for _, f, _, _ in string.Formatter().parse(text) if f}
    except ValueError as e:
        raise PartError(f"malformed placeholder in {text[:40]!r}: {e}") from e


def _kind(p: Any, where: str) -> str:
    if not isinstance(p, dict):
        raise PartError(f"{where} must be a mapping (one of {list(KINDS)}), got {p!r}")
    kinds = [k for k in KINDS if k in p]
    if len(kinds) != 1:
        raise PartError(f"{where} needs exactly one of {list(KINDS)}, got {sorted(p)}")
    k = kinds[0]
    allowed = {k, "parts"} if k in ("ber", "group") else ({k, "as"} if k == "len" else {k})
    extra = sorted(set(p) - allowed)
    if extra:
        raise PartError(f"{where} ({k}) has unknown key(s) {extra}")
    return k


def width_bounds(kind: str) -> tuple[int, int]:
    return 0, (1 << (8 * WIDTHS[kind][0])) - 1


def int_part_tunables(parts: list[Any]) -> dict[str, str]:
    """`{tunable: part kind}` for every fixed-width integer part filled from a
    tunable (the loader checks the tunable's bounds fit the width)."""
    out: dict[str, str] = {}

    def walk(ps: list[Any]) -> None:
        for p in ps:
            k = next((k for k in KINDS if isinstance(p, dict) and k in p), None)
            if k in WIDTHS and isinstance(p[k], str) and _ONE.match(p[k]):
                out[_ONE.match(p[k]).group(1)] = k
            elif k in ("ber", "group"):
                walk(p.get("parts") or [])
    walk(parts)
    return out


def check_parts(parts: Any, where: str) -> set[str]:
    """Shape-check one step's parts; return the placeholders they use. Literal
    values are checked here (hex, widths, addresses, names); placeholder values
    when rendered."""
    if not isinstance(parts, list) or not parts:
        raise PartError(f"{where} must be a non-empty list of parts")
    groups: dict[str, int] = {}
    lens: list[tuple[str, str]] = []
    used: set[str] = set()

    def walk(ps: list[Any], w: str) -> None:
        for i, p in enumerate(ps):
            pw = f"{w}[{i}]"
            k = _kind(p, pw)
            v = p[k]
            if k in ("ber", "group"):
                sub = p.get("parts")
                if not isinstance(sub, list) or not sub:
                    raise PartError(f"{pw} ({k}) needs a non-empty parts list")
                if k == "ber":
                    if not isinstance(v, str) or not v or not _HEX.match(v) or len(v) > 4:
                        raise PartError(f"{pw}.ber must be a 1- or 2-byte hex tag, got {v!r}")
                else:
                    if not isinstance(v, str) or not re.fullmatch(r"[a-z_][a-z0-9_]*", v):
                        raise PartError(f"{pw}.group must be a name (lowercase, digits, _), got {v!r}")
                    if v in groups:
                        raise PartError(f"{pw}: group {v!r} appears twice in one step")
                    groups[v] = i
                walk(sub, f"{pw}.parts")
            elif k == "len":
                if p.get("as") not in LEN_AS:
                    raise PartError(f"{pw}.as must be one of {list(LEN_AS)}, got {p.get('as')!r}")
                lens.append((str(v), pw))
            elif k in WIDTHS:
                if isinstance(v, str) and _ONE.match(v):
                    used.add(_ONE.match(v).group(1))
                elif isinstance(v, bool) or not isinstance(v, int):
                    raise PartError(f"{pw}.{k} must be an integer or a '{{tunable}}', got {v!r}")
                else:
                    _int_bytes(k, v, pw)
            elif k == "hex":
                if isinstance(v, str) and _ONE.match(v):
                    used.add(_ONE.match(v).group(1))
                elif not isinstance(v, str) or not v or not _HEX.match(v):
                    raise PartError(f"{pw}.hex must be non-empty hex or a '{{tunable}}', got {v!r}")
            elif k in ("ipv4", "ipv6"):
                if isinstance(v, str) and _ONE.match(v):
                    used.add(_ONE.match(v).group(1))
                else:
                    _addr(k, v, pw)
            else:  # text, dns_name
                if not isinstance(v, str) or (k == "text" and not v):
                    raise PartError(f"{pw}.{k} must be a{' non-empty' if k == 'text' else ''} string")
                f = _fields(v)
                used.update(f)
                if k == "dns_name" and not f:
                    _dns(v, pw)

    walk(parts, where)
    for name, pw in lens:
        if name not in groups:
            raise PartError(f"{pw}: len names group {name!r}, which is not in this step")
    return used


def _int_bytes(kind: str, v: Any, where: str) -> bytes:
    if isinstance(v, bool) or not isinstance(v, int):
        raise PartError(f"{where}: {kind} needs an integer, got {v!r}")
    lo, hi = width_bounds(kind)
    if not lo <= v <= hi:
        raise PartError(f"{where}: {v} does not fit {kind} (0..{hi})")
    n, order = WIDTHS[kind]
    return v.to_bytes(n, order)


def _addr(kind: str, v: Any, where: str) -> bytes:
    try:
        return (ipaddress.IPv4Address(v) if kind == "ipv4" else ipaddress.IPv6Address(v)).packed
    except (ipaddress.AddressValueError, ValueError, TypeError) as e:
        raise PartError(f"{where}: {v!r} is not an {kind} address") from e


def _dns(name: str, where: str) -> bytes:
    name = name.rstrip(".")
    out = b""
    if name:
        for label in name.split("."):
            b = label.encode()
            if not 1 <= len(b) <= 63:
                raise PartError(f"{where}: DNS label {label!r} must be 1..63 bytes")
            out += bytes([len(b)]) + b
    out += b"\x00"
    if len(out) > 255:
        raise PartError(f"{where}: DNS name {name[:40]!r}... is {len(out)} bytes (at most 255)")
    return out


def ber_length(n: int, where: str = "ber") -> bytes:
    if n < 0x80:
        return bytes([n])
    if n < 0x100:
        return b"\x81" + bytes([n])
    if n <= MAX_BER:
        return b"\x82" + n.to_bytes(2, "big")
    raise PartError(f"{where}: length {n} is over {MAX_BER}")


def _lenenc(n: int) -> bytes:
    if n < 251:
        return bytes([n])
    if n < 1 << 16:
        return b"\xfc" + n.to_bytes(2, "little")
    if n < 1 << 24:
        return b"\xfd" + n.to_bytes(3, "little")
    return b"\xfe" + n.to_bytes(8, "little")


def _encode_len(n: int, how: str, where: str) -> bytes:
    if how == "lenenc":
        return _lenenc(n)
    if how == "ber":
        return ber_length(n, where)
    if how == "dec":
        return str(n).encode()
    return _int_bytes(how, n, where)


def _value(v: Any, values: dict[str, Any], where: str) -> Any:
    m = _ONE.match(v) if isinstance(v, str) else None
    if not m:
        return v
    if m.group(1) not in values:
        raise PartError(f"{where}: no value for {{{m.group(1)}}}")
    return values[m.group(1)]


def render_parts(parts: list[Any], values: dict[str, Any], where: str = "parts") -> bytes:
    """One step's parts as bytes, placeholders filled from `values`."""
    groups: dict[str, list[Any]] = {}

    def collect(ps: list[Any]) -> None:
        for p in ps:
            if "group" in p:
                groups[p["group"]] = p["parts"]
            if "parts" in p:
                collect(p["parts"])
    collect(parts)
    cache: dict[str, bytes] = {}
    busy: set[str] = set()

    def group_bytes(name: str, w: str) -> bytes:
        if name not in cache:
            if name in busy:
                raise PartError(f"{w}: group {name!r} would contain its own length")
            busy.add(name)
            cache[name] = seq(groups[name], f"{w}.{name}")
            busy.discard(name)
        return cache[name]

    def seq(ps: list[Any], w: str) -> bytes:
        return b"".join(one(p, f"{w}[{i}]") for i, p in enumerate(ps))

    def one(p: dict[str, Any], w: str) -> bytes:
        k = next(k for k in KINDS if k in p)
        v = p[k]
        if k == "group":
            return group_bytes(v, w)
        if k == "len":
            return _encode_len(len(group_bytes(v, w)), p["as"], w)
        if k == "ber":
            body = seq(p["parts"], w)
            return bytes.fromhex(v) + ber_length(len(body), w) + body
        if k in WIDTHS:
            return _int_bytes(k, _value(v, values, w), w)
        if k == "hex":
            h = _value(v, values, w)
            if not isinstance(h, str) or not _HEX.match(h):
                raise PartError(f"{w}: {h!r} is not hex")
            return bytes.fromhex(h)
        if k in ("ipv4", "ipv6"):
            return _addr(k, _value(v, values, w), w)
        try:
            s = v.format(**values)
        except (KeyError, IndexError, ValueError) as e:
            raise PartError(f"{w}: {e}") from e
        return _dns(s, w) if k == "dns_name" else s.encode()

    return seq(parts, where)


def parts_placeholders(parts: list[Any]) -> set[str]:
    """The placeholders a (checked) parts list uses."""
    return check_parts(parts, "parts")
