#!/usr/bin/env python3
"""Compare a cast twin bundle against the ground-truth twin it was discovered from.

    compare_cast_to_twin.py <original bundle dir> <cast bundle dir> [--json]

Axes (each scored separately, never averaged):
  segments   CIDRs present in both / only in one
  hosts      per segment: expanded host count (router excluded)
  services   per segment: the multiset of listen sets (what each server serves)
  recipes    per served port: real daemon vs echo responder in the cast's serve script
  router     a router joining every segment
  conduits   segment pairs allowed to talk
  traffic    per client group: (proto, port, peer segment) emits, cadence, volume, drive
"""
import ipaddress
import json
import re
import sys
from collections import Counter
from pathlib import Path

import yaml


REPO = Path(__file__).resolve().parents[2]
VOL = {"low": (2, 0.5), "med": (8, 0.2), "high": (24, 0.05), "bulk": (64, 0.0)}


def load(bundle: Path):
    te = yaml.safe_load((bundle / "te.yaml").read_text())["twin_config"]
    tfc = {}
    p = bundle / "tfc" / "default.yaml"
    if p.exists():
        tfc = yaml.safe_load(p.read_text())["traffic-profile"]
    return te, tfc


def persona(bundle: Path, pid: str):
    for d in (bundle / "personas", REPO / "catalog" / "personas"):
        for f in d.glob("*.yaml"):
            doc = yaml.safe_load(f.read_text()).get("persona", {})
            if doc.get("id") == pid:
                return doc
    return None


def legs(node):
    if node.get("nets"):
        return [n["segment"] for n in node["nets"]]
    return [node["net"]] if node.get("net") else []


def listen_set(node):
    return tuple(sorted(f"{l['port']}/{l.get('proto','tcp')}" for l in node.get("listen") or []))


def cadence_s(c):
    m = re.match(r"(?:cyclic|burst):(\d+(?:\.\d+)?)(ms|s|m|h)", str(c or ""))
    if not m:
        return None
    v, u = float(m.group(1)), m.group(2)
    return v * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[u]


def summarize(bundle: Path):
    te, tfc = load(bundle)
    segs = {s["name"]: s["cidr"] for s in te.get("segments", [])}
    hosts, services, roles_seg, recipes = Counter(), {}, {}, {}
    routers = []
    for n in te.get("nodes", []):
        cnt = int(n.get("count", 1))
        if n.get("kind") == "router":
            routers.append(sorted(segs[s] for s in legs(n)))
            continue
        for s in legs(n):
            cidr = segs[s]
            hosts[cidr] += cnt
            roles_seg[n["role"]] = cidr
            ls = listen_set(n)
            if ls:
                services.setdefault(cidr, Counter())[ls] += cnt
        for inst in n.get("install") or []:
            sc = inst.get("script")
            if sc and (bundle / sc).exists():
                body = (bundle / sc).read_text()
                for port in listen_set(n):
                    kind = "echo" if re.search(rf"echo responder[^\n]*\n# serves:[^\n]*{port}", body) else "real"
                    recipes[f"{n['role']}@{segs[legs(n)[0]]}:{port}"] = kind
    conduits = sorted(tuple(sorted((segs[c["from"]], segs[c["to"]]))) for c in te.get("conduits", []))
    traffic = {}
    for a in tfc.get("assignments", []):
        if not a.get("role"):
            # a node-targeted assignment: read it as that node's role (instances share the group)
            node = next((n for n in te["nodes"]
                         if a.get("node") == n["name"] or str(a.get("node", "")).startswith(n["name"])),
                        None)
            a = dict(a, role=(node or {}).get("role", a.get("node")))
        p = persona(bundle, a["persona"])
        if not p:
            traffic[a["role"]] = {"error": f"persona {a['persona']} not found"}
            continue
        emits = []
        for e in p.get("emits", []):
            n, gap = VOL.get(e.get("volume", "low"), VOL["low"])
            iv = cadence_s(e.get("cadence"))
            emits.append({
                "proto": e.get("proto"), "ports": e.get("ports"),
                "peer_seg": roles_seg.get(e.get("peer_role"), e.get("peer_role")),
                "interval_s": iv, "msgs": n,
                "rate_per_min": round(60 * n / iv, 1) if iv else None,
            })
        traffic[roles_seg.get(a["role"], a["role"])] = {
            "drive": p.get("drive"), "persona": p["id"],
            "intensity": a.get("intensity"), "emits": emits,
            "hosts": sum(int(n.get("count", 1)) for n in te["nodes"] if n.get("role") == a["role"]),
        }
    return {"segments": sorted(segs.values(), key=lambda c: ipaddress.ip_network(c)),
            "hosts": dict(hosts), "services": {k: dict(v) for k, v in services.items()},
            "routers": routers, "conduits": conduits, "recipes": recipes, "traffic": traffic}


SINK_CIDR = "10.200.254.0/24"


def _seg_label(cidr):
    """External segments (non-private, or the cast's sink) all read as EXT."""
    if cidr == SINK_CIDR or not ipaddress.ip_network(cidr).is_private:
        return "EXT"
    return cidr


def router_shape(bundle: Path):
    """`(routers, hops)`: each router's segments (router-only segments read `transit`, external
    ones `EXT`), and routers-on-path between every pair of host segments."""
    te, _ = load(bundle)
    segs = {s["name"]: s["cidr"] for s in te.get("segments", [])}
    occupied = {x for n in te.get("nodes", []) if n.get("kind") != "router" for x in legs(n)}

    def label(name):
        if segs[name] == SINK_CIDR or not ipaddress.ip_network(segs[name]).is_private:
            return "EXT"
        return segs[name] if name in occupied else "transit"

    routers = {n["name"]: sorted(label(x) for x in legs(n))
               for n in te.get("nodes", []) if n.get("kind") == "router"}
    adj = {}
    for n in te.get("nodes", []):
        if n.get("kind") != "router":
            continue
        for x in legs(n):
            adj.setdefault(("s", x), set()).add(("r", n["name"]))
            adj.setdefault(("r", n["name"]), set()).add(("s", x))
    host_names = sorted(x for x in segs if x in occupied or label(x) == "EXT")
    hops = {}
    for a in host_names:
        seen, frontier = {("s", a): 0}, [("s", a)]
        while frontier:
            nxt = []
            for v in frontier:
                for w in adj.get(v, ()):
                    if w not in seen:
                        seen[w] = seen[v] + 1
                        nxt.append(w)
            frontier = nxt
        for b in host_names:
            la, lb = label(a), label(b)
            if lb > la and ("s", b) in seen:
                hops[f"{la} <-> {lb}"] = seen[("s", b)] // 2
    return routers, hops


def compare(a, b):
    out = {}
    sa, sb = set(a["segments"]), set(b["segments"])
    out["segments"] = {"both": sorted(sa & sb), "only_original": sorted(sa - sb), "only_cast": sorted(sb - sa)}
    out["hosts"] = {c: [a["hosts"].get(c, 0), b["hosts"].get(c, 0)] for c in sorted(sa | sb)}
    out["services"] = {c: {"original": {",".join(k): v for k, v in a["services"].get(c, {}).items()},
                           "cast": {",".join(k): v for k, v in b["services"].get(c, {}).items()}}
                       for c in sorted(set(a["services"]) | set(b["services"]))}
    out["routers"] = {"original": a["routers"], "cast": b["routers"]}
    out["conduits"] = {"original": a["conduits"], "cast": b["conduits"]}
    out["cast_recipes"] = b["recipes"]
    out["traffic"] = {"original": a["traffic"], "cast": b["traffic"]}
    return out


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    a, b = summarize(Path(args[0])), summarize(Path(args[1]))
    out = compare(a, b)
    (ra, ha), (rb, hb) = router_shape(Path(args[0])), router_shape(Path(args[1]))
    out["routers"] = {"original": ra, "cast": rb,
                      "count": [len(ra), len(rb)],
                      "segment_sets_match": sorted(map(tuple, ra.values())) ==
                      sorted(map(tuple, rb.values()))}
    out["router_hops"] = {k: [ha.get(k), hb.get(k)] for k in sorted(set(ha) | set(hb))}
    print(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
