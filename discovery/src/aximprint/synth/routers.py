"""Rebuild a tree of routers from routed-topology evidence (`ir_route`, `ir_l2`; IR `1.7`).

The cast used to emit ONE synthetic router legged onto every segment, because the vantage gave
no gateway evidence (`compiler.GATEWAY_NAME`'s note: "no `orig_l2_addr`, no TTL"). axquery now
gives both, and they carry the routed shape of the network:

* **TTL** -- a sender's packets arrive with its initial TTL minus the routers they crossed, so
  every captured flow says how many routers separate each endpoint's /24 from the capture point,
  and `src_hops + dst_hops` routers separate the two /24s.
* **MAC** -- a routed sender's frames arrive from the ROUTER's leg on the captured segment. A
  flow captured mid-path (both sides routed) names the two routers on that transit link, which
  identifies the link itself.

**The model.** A tree whose vertices are segments and routers, alternating: a segment touches
only routers, a router only segments. Two segments `k` routers apart are `2k` edges apart, so the
observations are a tree metric on the segment vertices and the tree is rebuilt by additive-tree
insertion: each segment is hung off the deepest branch point its known distances FORCE (the
Gromov product against two placed segments). Where nothing forces a branch, a segment shares only
its anchor's gateway router -- **minimal sharing**: two user LANs both two routers from the
servers are NOT assumed to sit behind one distribution router, because nothing said so, and the
cost of being wrong that way (one router too few) silently merges two broadcast domains' paths.
Links nobody captured become invented transit segments.

**External peers** are not segments of the twin -- the cast's internet sink stands in for them --
but where they are reached through FEW routers (`MAX_SITE_HOPS`) they are inside the routed site
(an emulated internet behind the edge router) and they say where the sink belongs: one `EXT`
vertex for all of them. A peer reached through more is beyond the WAN uplink every twin router
has anyway, and says nothing about the site's shape.

Pure and deterministic: inputs are rows, ties break on sorted names, no I/O.
"""
from __future__ import annotations

import ipaddress
from collections import Counter, defaultdict, deque
from typing import Iterable, Optional

#: An external peer this many routers or fewer from a captured segment is part of the routed site
#: (it hangs off one of its routers); farther is the internet beyond a WAN uplink.
MAX_SITE_HOPS = 3
#: A segment pair needs at least this many flows, and this share of all routed flows, before its
#: distance constrains the tree (`_observations`' support floor).
MIN_PAIR_FLOWS = 20
MIN_PAIR_SHARE = 0.002
#: The pseudo-segment every near external peer is folded into; where it lands is where the sink goes.
EXT = "EXT"
#: Address space for transit links the evidence implies but never captured. Fixed content (like
#: `compiler.SINK_CIDR`), excluded from relocation, carved into /29s.
INVENTED_TRANSIT_SPACE = "10.254.0.0/16"


class RouterTree:
    """The rebuilt tree. `routers`: router id -> sorted segment ids it has a leg on. `transits`:
    invented transit id -> CIDR. `mismatches`: observations the tree does not reproduce."""

    def __init__(self) -> None:
        self.adj: dict[str, set[str]] = defaultdict(set)
        self.kind: dict[str, str] = {}
        self._routers = 0
        self._transits = 0
        self.mismatches: list[tuple[str, str, int, int]] = []

    # -- construction --------------------------------------------------------------------
    def add(self, vid: str, kind: str) -> str:
        self.kind[vid] = kind
        self.adj.setdefault(vid, set())
        return vid

    def link(self, a: str, b: str) -> None:
        self.adj[a].add(b)
        self.adj[b].add(a)

    def new_router(self) -> str:
        self._routers += 1
        return self.add(f"R{self._routers}", "router")

    def new_transit(self) -> str:
        self._transits += 1
        return self.add(f"T{self._transits}", "seg")

    def rename(self, old: str, new: str) -> None:
        """An invented transit turns out to be an observed one: give it the observed id."""
        self.kind[new] = self.kind.pop(old)
        self.adj[new] = self.adj.pop(old)
        for n in self.adj[new]:
            self.adj[n].discard(old)
            self.adj[n].add(new)

    # -- reads -----------------------------------------------------------------------------
    def path(self, a: str, b: str) -> list[str]:
        prev = {a: None}
        q = deque([a])
        while q:
            cur = q.popleft()
            if cur == b:
                break
            for n in sorted(self.adj[cur]):
                if n not in prev:
                    prev[n] = cur
                    q.append(n)
        if b not in prev:
            return []
        out = [b]
        while prev[out[-1]] is not None:
            out.append(prev[out[-1]])
        return out[::-1]

    def dist(self, a: str, b: str) -> Optional[int]:
        p = self.path(a, b)
        return len(p) - 1 if p else None

    @property
    def routers(self) -> dict[str, list[str]]:
        return {v: sorted(self.adj[v]) for v in sorted(self.kind, key=_vkey)
                if self.kind[v] == "router"}

    def invented_transits(self) -> list[str]:
        return sorted((v for v in self.kind if self.kind[v] == "seg" and v.startswith("T")
                       and _is_invented(v)), key=_vkey)


def _is_invented(v: str) -> bool:
    return v[0] == "T" and v[1:].isdigit()


def _vkey(v: str):
    return (v[0], int(v[1:])) if v[:1] in "RT" and v[1:].isdigit() else ("~", v)


# --------------------------------------------------------------------------------------------
# observations
# --------------------------------------------------------------------------------------------

def _observations(routes: Iterable[dict], segments: set[str],
                  onlink: frozenset = frozenset()):
    """`(distances, transit_of)` from `ir_route` rows.

    `distances[(a, b)]` (a < b) is a Counter of edge-distances weighted by flows; `transit_of`
    maps an observed transit key (the router-MAC pair it was captured between) to its two MACs.
    A segment id is its CIDR; near external /24s collapse to `EXT`; far ones are skipped.
    """
    dist: dict[tuple[str, str], Counter] = defaultdict(Counter)
    transits: dict[str, tuple[str, str]] = {}

    def leaf(seg: str, hops: int) -> Optional[str]:
        if seg in segments:
            return seg
        return EXT if hops <= MAX_SITE_HOPS else None

    def note(a: str, b: str, d: int, w: int) -> None:
        if a != b:
            dist[tuple(sorted((a, b)))][d] += w

    for r in routes:
        hs, hd, w = r.get("src_hops"), r.get("dst_hops"), int(r.get("flows") or 0)
        if hs is None or hd is None:
            continue
        # BOTH SIDES CAPTURED (2026-11-25). When the vantage sees both segments on-link, one
        # routed flow is captured twice -- on the sender's segment before the routers, on the
        # receiver's after them -- and the sensor merges the copies into one record whose two
        # TTLs each come from EITHER copy. Each side then reads 0 (its near copy) or k (its far
        # copy: it crossed all k routers to reach the other segment), so the sum reads 0, k or
        # 2k and is the wrong statistic. Measured on the `new-corp` round trip (every segment
        # tapped): of 4,787 flows between segments one router apart, 3,807 summed 0, 876 summed
        # 2 and 104 summed 1. The distance is the side that read its far copy; a record where
        # both read their near copy says nothing; and two far copies are not a transit capture.
        both = r["src_segment"] in onlink and r["dst_segment"] in onlink
        if both:
            k = max(hs, hd)
            if k == 0:
                continue
            a, b = leaf(r["src_segment"], k), leaf(r["dst_segment"], k)
            if a is not None and b is not None and a != b:
                note(a, b, 2 * k, w)
            continue
        key = None
        if hs > 0 and hd > 0:
            macs = tuple(sorted((r.get("src_mac") or "?", r.get("dst_mac") or "?")))
            key = "X:" + "|".join(macs)
            transits[key] = macs
        a, b = leaf(r["src_segment"], hs), leaf(r["dst_segment"], hd)
        if a is None or b is None or a == b:
            continue
        if key is not None:
            note(a, key, 2 * hs, w)
            note(b, key, 2 * hd, w)
        note(a, b, 2 * (hs + hd), w)
    # SUPPORT FLOOR. A pair carried by a handful of flows does not constrain the tree: every
    # twin router has its own WAN uplink, so a host's background internet traffic (a resolver,
    # apt, NTP) leaves through whatever router it sits behind -- measured on `tier-test`
    # (2026-11-20): lab-web's 7 flows to 1.1.1.1 read as an external peer 2 routers from the lab
    # and pulled the lab's router onto the edge, against ~2,000-flow pairs saying otherwise.
    total = sum(sum(c.values()) for c in dist.values())
    floor = max(MIN_PAIR_FLOWS, MIN_PAIR_SHARE * total)
    kept = {k: c for k, c in dist.items() if sum(c.values()) >= floor}
    # One distance per pair: the one most flows agree on (a stray mis-read TTL must not split it).
    return ({k: c.most_common(1)[0][0] for k, c in kept.items()}, transits)


# --------------------------------------------------------------------------------------------
# insertion
# --------------------------------------------------------------------------------------------

def _gateway(tree: RouterTree, seg: str) -> str:
    """The router a segment hangs off (creating one if it has none yet)."""
    routers = sorted((n for n in tree.adj[seg] if tree.kind[n] == "router"), key=_vkey)
    if routers:
        return routers[0]
    r = tree.new_router()
    tree.link(seg, r)
    return r


def _hang(tree: RouterTree, at: str, x: str, edges: int, x_kind: str) -> None:
    """Attach `x` `edges` away from vertex `at`, inventing the alternating chain between."""
    if edges == 0:
        if tree.kind.get(at) == "seg" and _is_invented(at) and x_kind == "seg":
            tree.rename(at, x)
        return
    cur = at
    for step in range(edges - 1):
        nxt = tree.new_router() if tree.kind[cur] == "seg" else tree.new_transit()
        tree.link(cur, nxt)
        cur = nxt
    tree.add(x, x_kind)
    tree.link(cur, x)


def _insert(tree: RouterTree, x: str, known: dict[str, int]) -> None:
    anchors = sorted(known.items(), key=lambda kv: (kv[1], kv[0]))
    y1, d1 = anchors[0]
    best_g, best_v = None, None
    for y2, d2 in anchors[1:]:
        p = tree.path(y1, y2)
        if not p:
            continue
        g2 = d1 + (len(p) - 1) - d2
        if g2 % 2 or g2 <= 0:
            continue
        g = g2 // 2
        if g <= min(d1, len(p) - 1) and (best_g is None or g > best_g):
            best_g, best_v = g, p[g]
    if best_v is None:
        # Nothing forces a deeper branch: share only y1's gateway router (minimal sharing).
        best_g, best_v = 1, _gateway(tree, y1)
    _hang(tree, best_v, x, d1 - best_g, "seg")


def build_router_tree(routes: Iterable[dict], segments: Iterable[str],
                      onlink: Iterable[str] = ()) -> Optional[RouterTree]:
    """The tree, or `None` when the evidence shows no more than one router (the cast keeps its
    single `gw` then, exactly as before -- including for a source with no TTL at all)."""
    segments = set(segments)
    dist, _transits = _observations(routes, segments, frozenset(onlink))
    if not dist or max(dist.values()) <= 2:
        return None
    known: dict[str, dict[str, int]] = defaultdict(dict)
    for (a, b), d in dist.items():
        known[a][b] = d
        known[b][a] = d
    leaves = sorted(known, key=lambda v: (-len(known[v]), v.startswith("X:"), v == EXT, v))
    tree = RouterTree()
    root = leaves[0]
    tree.add(root, "seg")
    placed = {root}
    pending = set(leaves[1:])
    while pending:
        # The pending leaf with the most distances to placed ones: best constrained first.
        x = max(sorted(pending), key=lambda v: sum(1 for y in known[v] if y in placed))
        anchors = {y: d for y, d in known[x].items() if y in placed}
        if not anchors:
            break                          # disconnected evidence: leave the rest unplaced
        _insert(tree, x, anchors)
        placed.add(x)
        pending.discard(x)
    for (a, b), d in sorted(dist.items()):
        got = tree.dist(a, b) if a in tree.kind and b in tree.kind else None
        if got != d:
            tree.mismatches.append((a, b, d, got if got is not None else -1))
    return tree


def invented_transit_cidrs(n: int, avoid: Iterable[str]) -> list[str]:
    """`n` /29s from `INVENTED_TRANSIT_SPACE` that overlap nothing in `avoid`."""
    taken = [ipaddress.ip_network(c, strict=False) for c in avoid]
    out = []
    for sub in ipaddress.ip_network(INVENTED_TRANSIT_SPACE).subnets(new_prefix=29):
        if len(out) == n:
            break
        if not any(sub.overlaps(t) for t in taken):
            out.append(str(sub))
    return out


def router_leg_addresses(routes: Iterable[dict], l2: Iterable[dict]) -> set[str]:
    """Addresses whose MAC is a router leg's: one routed sides arrive with AND that fronts more
    addresses than a host's own MAC does (`ir.locality.OWN_MAC_MAX_ADDRESSES`).

    A routed row alone is not enough (2026-11-25). A capture taken on both sides of a router sees
    one routed flow twice -- before the hop with the sender's own MAC, after it with the router's
    -- and the sensor merges the copies into one record whose TTL and MAC can come from different
    copies. Measured on the `new-corp` round trip through XPress-SW-A: 48 addresses in one hour
    had their OWN MAC on some `hops > 0` row, and every one of them that was not a `.1` was a
    workstation or endpoint, folded into the gateway. What a host's MAC never does is front other
    senders: on the source capture the edge router's MAC carried 109 addresses, each host's one.
    A leg that fronts nobody else is still caught at network+1 by the compiler's own rule."""
    from aximprint.ir.locality import OWN_MAC_MAX_ADDRESSES

    l2 = list(l2)
    routed_macs = set()
    for r in routes:
        if (r.get("src_hops") or 0) > 0 and r.get("src_mac"):
            routed_macs.add(r["src_mac"])
        if (r.get("dst_hops") or 0) > 0 and r.get("dst_mac"):
            routed_macs.add(r["dst_mac"])
    fan: dict[str, set] = defaultdict(set)
    for b in l2:
        if b.get("mac") and b.get("address"):
            fan[b["mac"]].add(b["address"])
    return {b["address"] for b in l2 if b.get("mac") in routed_macs
            and len(fan[b["mac"]]) > OWN_MAC_MAX_ADDRESSES}


def transit_cidr(key: str, transits_macs: tuple, l2: Iterable[dict]) -> Optional[str]:
    """The /24 of an observed transit link, from the addresses its two router MACs bind to."""
    from aximprint.windowing.segments import segment_of

    segs = Counter()
    for b in l2:
        if b.get("mac") in transits_macs:
            seg = segment_of(b["address"])
            if seg:
                segs[seg] += int(b.get("flows") or 0)
    return segs.most_common(1)[0][0] if segs else None
