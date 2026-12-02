"""Per-variant draws (design doc §14.3 T17a): a tunable may declare a `draw`,
and each variant after the first of an app's form on a line takes a drawn
value instead of the default (variant 0 always keeps the defaults).

Draws are deterministic: bytes come from SHA-256 over (line id, app, form,
variant, tunable, attempt) in counter mode and only integer arithmetic turns
them into values, so a profile plans the same bytes on any host and Python
version (the golden plans, and "the same imprint cast twice gives the same
profile").

    {int: [lo, hi]}                 uniform integer in [lo, hi]
    {int: [lo, hi], dist: log}      log-uniform by octave: a bit length uniform
                                    over [lo, hi]'s, then uniform inside it (sizes)
    {text: n, chars: hex|alnum|digits|upper}   n characters from the set
    {hex: n}                        n random bytes as hex (for a `{hex: "{t}"}` part)
"""
from __future__ import annotations

import hashlib
import string
from typing import Any, Iterator, Optional

CHARS = {"hex": "0123456789abcdef", "alnum": string.ascii_letters + string.digits,
         "digits": string.digits, "upper": string.ascii_uppercase}
MAX_DRAW_LEN = 256


def check_draw(draw: Any, *, default: Any, lo: Optional[float], hi: Optional[float],
               choices: tuple[Any, ...], is_list: bool) -> Optional[str]:
    """Why `draw` is not valid for a tunable with this declaration, or None."""
    if is_list:
        return "a list tunable cannot also have a draw"
    if choices:
        return "a choices tunable cannot have a draw"
    if not isinstance(draw, dict):
        return "draw must be a mapping: {int: [lo, hi]}, {text: n, chars}, or {hex: n}"
    kinds = [k for k in ("int", "text", "hex") if k in draw]
    if len(kinds) != 1:
        return "draw needs exactly one of int / text / hex"
    k = kinds[0]
    extra = sorted(set(draw) - {k, "dist" if k == "int" else k, "chars" if k == "text" else k})
    if extra:
        return f"draw ({k}) has unknown key(s) {extra}"
    if k == "int":
        r = draw["int"]
        if (not isinstance(r, list) or len(r) != 2
                or any(isinstance(x, bool) or not isinstance(x, int) for x in r) or r[0] > r[1]):
            return "draw.int must be [lo, hi], integers, lo <= hi"
        if isinstance(default, bool) or not isinstance(default, int):
            return "an int draw needs an integer default"
        if (lo is not None and r[0] < lo) or (hi is not None and r[1] > hi):
            return f"draw.int {r} must lie inside the tunable's [{lo}, {hi}]"
        dist = draw.get("dist", "uniform")
        if dist not in ("uniform", "log"):
            return f"draw.dist must be uniform or log, got {dist!r}"
        if dist == "log" and r[0] < 1:
            return "a log draw needs lo >= 1"
        return None
    n = draw[k]
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_DRAW_LEN:
        return f"draw.{k} must be a length 1..{MAX_DRAW_LEN}"
    if not isinstance(default, str):
        return f"a {k} draw needs a text default"
    if k == "text" and draw.get("chars") not in CHARS:
        return f"draw.chars must be one of {list(CHARS)}"
    return None


def _stream(key: tuple[Any, ...]) -> Iterator[int]:
    seed = "\x1f".join(str(x) for x in key).encode()
    c = 0
    while True:
        yield from hashlib.sha256(seed + b"\x1f" + c.to_bytes(4, "big")).digest()
        c += 1


def _below(s: Iterator[int], n: int) -> int:
    """Uniform in [0, n) from 8-byte words, by rejection (no modulo bias)."""
    limit = (1 << 64) - ((1 << 64) % n)
    while True:
        r = int.from_bytes(bytes(next(s) for _ in range(8)), "big")
        if r < limit:
            return r % n


def draw_value(draw: dict[str, Any], key: tuple[Any, ...]) -> Any:
    """The value `draw` gives for `key` (line id, app, form, variant, tunable, attempt)."""
    s = _stream(key)
    if "int" in draw:
        lo, hi = draw["int"]
        if draw.get("dist") == "log":
            kmin, kmax = max(1, lo.bit_length()), hi.bit_length()
            k = kmin + _below(s, kmax - kmin + 1)
            lo, hi = max(lo, 1 << (k - 1)), min(hi, (1 << k) - 1)
        return lo + _below(s, hi - lo + 1)
    if "text" in draw:
        cs = CHARS[draw["chars"]]
        return "".join(cs[_below(s, len(cs))] for _ in range(draw["text"]))
    return bytes(next(s) for _ in range(draw["hex"])).hex()
