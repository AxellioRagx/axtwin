"""Server association by L7 content (`SPEC.md`, "Several templates on one port").

TRex v3.08 refuses two server templates on one port and one address range
("Server for UDP port 53: new IP range ... overlaps"). When a line carries
several templates on one (transport, port) -- an app's forms, or two apps of a
mix on one port -- the generic profile associates each by the bytes of the
client's first message at a few offsets (`ASTFAssociationRule(l7_map=
{"offset": [...]})`, read out of the release's `trex_astf_profile.py` and its
`astf/shared_port.py` example). That only works when the client speaks first,
and the values at the chosen offsets must differ per template (the release
refuses a collision: "Server for TCP port 443: already registered").

This module finds the first client message of a rendered program or of a
one-flow capture, and picks the offsets. Pure; no TRex import.
"""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, Optional, Sequence

#: The most offsets one association uses. v3.08 accepted 12 (astf-sim,
#: 2026-12-01); the greedy pick below needs 1-3 for the shipped apps.
MAX_L7_OFFSETS = 8


def first_client_message(steps: Sequence[dict[str, Any]]) -> Optional[bytes]:
    """The client's first message of a rendered program (`send` / `reply` hex,
    optional `size` + `fill`, `recv`, `delay_ms`), padded as TRex sends it;
    None when the server speaks first (a `reply` or `recv` comes before any
    `send`)."""
    for st in steps:
        if "delay_ms" in st:
            continue
        if "repeat" in st:                     # T16: the loop's first pass opens the flow
            if all("delay_ms" in b for b in st["steps"]):
                continue                       # a body of delays only: the next step opens it
            return first_client_message(st["steps"])
        if "send" not in st:
            return None
        data = bytes.fromhex(st["send"])
        size = int(st.get("size") or 0)
        if size > len(data):
            fill = bytes.fromhex(st["fill"])
            data = (data + fill * (size // max(1, len(fill)) + 1))[:size]
        return data
    return None


def _ipv4_l4(frame: bytes, linktype: int) -> Optional[bytes]:
    if linktype == 1:                       # Ethernet, maybe one 802.1Q tag
        off, et = 14, struct.unpack("!H", frame[12:14])[0] if len(frame) >= 14 else 0
        if et == 0x8100 and len(frame) >= 18:
            off, et = 18, struct.unpack("!H", frame[16:18])[0]
        return frame[off:] if et == 0x0800 else None
    if linktype == 113:                     # Linux cooked (SLL)
        return frame[16:] if len(frame) >= 16 and struct.unpack("!H", frame[14:16])[0] == 0x0800 else None
    if linktype in (101, 228):              # raw IPv4
        return frame
    return None


def pcap_first_client_payload(path: str | Path) -> Optional[bytes]:
    """The first payload the client sends in a one-flow classic pcap
    (Ethernet, SLL or raw IPv4; TCP or UDP). The client is the side that sends
    the SYN (TCP) or the first datagram (UDP). None when the server sends
    payload first or the file holds no IPv4 TCP/UDP payload."""
    raw = Path(path).read_bytes()
    if len(raw) < 24:
        return None
    magic = raw[:4]
    if magic in (b"\xd4\xc3\xb2\xa1", b"\x4d\x3c\xb2\xa1"):
        end = "<"
    elif magic in (b"\xa1\xb2\xc3\xd4", b"\xa1\xb2\x3c\x4d"):
        end = ">"
    else:
        return None                         # pcapng and others: not read here
    linktype = struct.unpack(end + "I", raw[20:24])[0]
    pos, client = 24, None
    while pos + 16 <= len(raw):
        incl = struct.unpack(end + "I", raw[pos + 8:pos + 12])[0]
        frame = raw[pos + 16:pos + 16 + incl]
        pos += 16 + incl
        ip = _ipv4_l4(frame, linktype)
        if ip is None or len(ip) < 20 or ip[0] >> 4 != 4:
            continue
        ihl, total, proto = (ip[0] & 0x0F) * 4, struct.unpack("!H", ip[2:4])[0], ip[9]
        src = ip[12:16]
        l4 = ip[ihl:total]
        if proto == 6 and len(l4) >= 20:
            flags = l4[13]
            if client is None and flags & 0x02 and not flags & 0x10:
                client = src                # the SYN sender
            payload = l4[(l4[12] >> 4) * 4:]
        elif proto == 17 and len(l4) >= 8:
            if client is None:
                client = src
            payload = l4[8:]
        else:
            continue
        if payload:
            return payload if src == client else None
    return None


def l7_offsets(messages: Sequence[bytes]) -> Optional[list[int]]:
    """The fewest byte offsets (greedy, at most `MAX_L7_OFFSETS`, lowest offset
    on a tie) at which every message differs from every other; [] for one
    message; None when no such set exists within the shortest message."""
    if len(messages) < 2:
        return []
    n, length = len(messages), min(len(m) for m in messages)

    def groups(offs: list[int]) -> int:
        return len({tuple(m[o] for o in offs) for m in messages})

    chosen: list[int] = []
    have = 1
    while have < n and len(chosen) < MAX_L7_OFFSETS:
        best, best_n = None, have
        for o in range(length):
            if o in chosen:
                continue
            g = groups(chosen + [o])
            if g > best_n:
                best, best_n = o, g
                if g == n:
                    break
        if best is None:
            return None
        chosen.append(best)
        have = best_n
    return sorted(chosen) if have == n else None
