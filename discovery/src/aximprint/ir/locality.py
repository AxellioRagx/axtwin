"""Inside or outside the monitored network, inferred from what the endpoints SAY (2026-11-25).

The window layer's locality is the sensor's flag or, failing that, the address shape. That is the
only input the cast had for "replicate this host" vs "emulate it on the internet sink", and shape
is wrong both ways (a site's distant private subnets; a twin's private-addressed sink). The path
cannot settle it from every vantage either. This module weighs content evidence instead:

| evidence (per address, counted once) | reads as | weight |
|---|---|---|
| endpoint of Kerberos/LDAP/SMB/NetBIOS/RPC (`internal-protocol`) | inside | +3 |
| spoke for the site's directory domain (`site-domain`) | inside | +3 |
| a DHCP server's gateway / resolver / relay for a client | inside | +3 |
| on-link to the vantage (its own MAC at zero hops, `ir_l2`) | inside | +2 |
| serves, or resolves from, a name in an INTERNAL zone | inside | +2 |
| answers authoritatively for an internal-zone name | inside | +2 |
| serves, or resolves from, a PUBLIC name | outside | -2 |
| answers authoritatively for a public name | outside | -2 |
| presents a certificate from a public CA | outside | -2 |
| presents a self-signed or private-CA certificate | inside | +1 |
| address shape (RFC1918/link-local/loopback vs not) | prior | +-1 |

An **internal zone** is the site's own directory domain(s) -- learned from the capture itself
(Kerberos realm, LDAP base DN, CLDAP/DHCP domain), never declared -- or a TLD nobody can register
(`.local`, `.lan`, `.corp`, `.internal`, ...). A **public name** ends in a TLD the public DNS
delegates and is not under a site domain. A name in neither (an unknown TLD) votes for nothing.

A verdict is **decisive** when the content evidence alone (prior excluded) reaches +2, or -2 for
a public address and -4 for a private one (`DECISIVE_PRIVATE_EXTERNAL`); only a decisive verdict
overrides the window layer's. Then a /24 roll-up: a private /24 whose hosts are
decisively OUTSIDE and none decisively inside or on-link carries its undecided hosts outside too
(a remote site is remote as a whole), at lower confidence.

Pure and deterministic: rows in, rows out; ties break on sorted keys.
"""
from __future__ import annotations

import ipaddress
from collections import defaultdict
from typing import Iterable, Optional

from aximprint.windowing.locality_hints import host_name

WEIGHTS = {
    "internal-protocol": 3, "site-domain": 3,
    "dhcp-router": 3, "dhcp-resolver": 3, "dhcp-relay": 3,
    "on-link": 2,
    "internal-name": 2, "public-name": -2,
    "authoritative-internal": 2, "authoritative-public": -2,
    "public-ca": -2, "private-cert": 1,
}
#: Content evidence (prior excluded) at or beyond this magnitude overrides the window verdict.
DECISIVE = 2
#: ...except to call a PRIVATE address outside, which takes two independent public signals (e.g. a
#: public SNI AND a public-CA certificate) with nothing inside offsetting them. One public name
#: resolving to a private address is an appliance or split-horizon answer, not a remote host:
#: measured on corp-apcn 2026-11-25, `my.meraki.net` -> the Meraki gateway's LAN leg and
#: `dns.msftncsi.com` -> a ULA, both inside.
DECISIVE_PRIVATE_EXTERNAL = 4

#: TLDs the public DNS delegates. Every two-letter alphabetic TLD is a ccTLD and counts too
#: (`_public_tld`). Not the whole IANA list: a public name under a TLD missing here reads as
#: UNKNOWN (no vote), never as internal, so an omission costs evidence, not a wrong verdict.
PUBLIC_TLDS = frozenset("""
com net org info biz edu gov mil int name pro mobi asia tel travel jobs aero coop museum cat
app dev cloud online site xyz tech store shop live page news blog top club link space website
digital network services solutions systems email global world today life media agency studio
zone center group company works tools software host hosting download security
google microsoft azure windows office amazon aws apple
""".split())

#: TLDs no registry delegates: names under them are internal by construction.
NON_PUBLIC_TLDS = frozenset("""
local lan home corp internal intranet localdomain private priv dom ad test example invalid
localhost domain workgroup
""".split())

#: Substrings of a certificate ISSUER CN (lower-cased) that name a public CA.
PUBLIC_CA_MARKERS = (
    "digicert", "let's encrypt", "isrg", "globalsign", "sectigo", "comodo", "godaddy",
    "go daddy", "entrust", "amazon", "google trust", "gts ca", "microsoft azure",
    "microsoft rsa tls", "microsoft ecc tls", "microsoft tls", "microsoft secure server",
    "microsoft it tls", "microsoft update secure server", "baltimore", "cloudflare",
    "apple public", "apple ist", "thawte", "geotrust", "rapidssl", "identrust", "starfield",
    "usertrust", "certum", "buypass", "ssl.com", "zerossl", "quovadis", "trustasia", "actalis",
    "harica", "symantec", "verisign", "network solutions", "certainly", "swisssign", "telia",
)
#: Let's Encrypt's intermediates are bare names.
PUBLIC_CA_EXACT = frozenset({"r3", "r10", "r11", "r12", "r13", "r14", "e1", "e5", "e6", "e7",
                              "e8", "e9", "yr1", "yr2", "ye1", "ye2"})


def _public_tld(tld: str) -> bool:
    return tld in PUBLIC_TLDS or (len(tld) == 2 and tld.isalpha())


def name_zone(name: str, site_domains: Iterable[str]) -> Optional[str]:
    """`'internal'`, `'public'` or `None` (unknown) for one server name."""
    n = host_name(name)
    if not n or n.endswith(".arpa"):
        return None
    for d in site_domains:
        if n == d or n.endswith("." + d):
            return "internal"
    if "." not in n:
        return "internal"                       # a single label resolves only on a search path
    tld = n.rsplit(".", 1)[1]
    if tld in NON_PUBLIC_TLDS:
        return "internal"
    if _public_tld(tld):
        return "public"
    return None


def public_ca(issuer: str) -> bool:
    i = str(issuer or "").strip().lower()
    return i in PUBLIC_CA_EXACT or any(m in i for m in PUBLIC_CA_MARKERS)


#: A MAC bound to more addresses than this is not any one host's own: it is the router or firewall
#: leg that a routed (or NAT-re-originated) side arrives with. Measured on corp-apcn 2026-11-25:
#: the edge firewall's MAC carried every root DNS server at a reset TTL, which read as zero hops.
OWN_MAC_MAX_ADDRESSES = 2


def onlink_addresses(l2: Iterable[tuple]) -> set[str]:
    """Addresses seen with a MAC of their OWN at the vantage: each `ir_l2` `(address, mac, ...)`
    whose MAC no more than `OWN_MAC_MAX_ADDRESSES` addresses share. Accepts row tuples or the
    IR's row dicts."""
    pairs = []
    for row in l2:
        a, m = (row["address"], row["mac"]) if isinstance(row, dict) else (row[0], row[1])
        if a and m:
            pairs.append((str(a), str(m)))
    fan: dict[str, set] = defaultdict(set)
    for a, m in pairs:
        fan[m].add(a)
    return {a for a, m in pairs if len(fan[m]) <= OWN_MAC_MAX_ADDRESSES}


def _subject(addr: str) -> bool:
    """Whether an address can be a host's: not unspecified, multicast or broadcast."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return not (ip.is_unspecified or ip.is_multicast or addr == "255.255.255.255")


def _shape(addr: str) -> int:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return 0
    return 1 if (ip.is_private or ip.is_loopback or ip.is_link_local) else -1


def _slash24(addr: str) -> Optional[str]:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return None
    if ip.version != 4:
        return None
    return str(ipaddress.ip_network(f"{addr}/24", strict=False))


def infer(hints: Iterable[tuple], dns_bindings: Iterable[tuple],
          l2: Iterable[tuple]) -> dict[str, dict]:
    """Address -> `{verdict, confidence, score, content, evidence}`.

    `hints`: `(address, hint, detail, flows)` from `locality_hints`. `dns_bindings`: `(ip, name,
    ...)` -- the referenced DNS answers. `l2`: `(address, mac, flows)` from `ir_l2`.
    `verdict` is `'local'`/`'external'`; `content` is the score without the address-shape prior;
    `evidence` a sorted list of the kinds that voted, `+`/`-` prefixed.
    """
    hints = list(hints)
    site = sorted({host_name(d) for _a, h, d, *_ in hints if h == "site-domain" and host_name(d)})
    kinds: dict[str, set] = defaultdict(set)

    def vote(addr: str, kind: str) -> None:
        if addr:
            kinds[addr].add(kind)

    for addr, hint, detail, *_ in hints:
        if hint in ("internal-protocol", "site-domain", "dhcp-router", "dhcp-resolver",
                    "dhcp-relay"):
            vote(addr, hint)
        elif hint == "name":
            z = name_zone(detail, site)
            if z:
                vote(addr, f"{z}-name")
        elif hint == "dns-authoritative":
            z = name_zone(detail, site)
            if z:
                vote(addr, f"authoritative-{z}")
        elif hint == "cert-issuer":
            vote(addr, "public-ca" if public_ca(detail) else "private-cert")
        elif hint == "self-signed":
            vote(addr, "private-cert")
    for ip, name, *_ in dns_bindings:
        z = name_zone(name, site)
        if z:
            vote(str(ip), f"{z}-name")
    for addr in onlink_addresses(l2):
        vote(addr, "on-link")

    out: dict[str, dict] = {}
    for addr in sorted(a for a in kinds if _subject(a)):
        ks = kinds[addr]
        content = sum(WEIGHTS[k] for k in ks)
        prior = _shape(addr)
        score = content + prior
        decisive = (content >= DECISIVE if content > 0 else
                    -content >= (DECISIVE_PRIVATE_EXTERNAL if prior > 0 else DECISIVE))
        # Undecided evidence publishes the shape verdict it leaves standing, never a verdict
        # it is not strong enough to impose.
        lean = content if decisive else prior
        verdict = "local" if lean > 0 or (lean == 0 and prior >= 0) else "external"
        out[addr] = {
            "verdict": verdict, "score": score, "content": content,
            "confidence": round(min(0.99, 0.5 + 0.1 * abs(score)), 2) if decisive else 0.5,
            "evidence": sorted(("+" if WEIGHTS[k] > 0 else "-") + k for k in ks),
            "decisive": decisive,
        }
    _rollup(out)
    return out


def _rollup(out: dict[str, dict]) -> None:
    """A private /24 decisively outside (and nothing in it decisively inside or on-link) takes
    its undecided hosts with it. Marks them in place; addresses absent from `out` are added by
    `apply` when it sees them, through `rollup_of`."""
    by24: dict[str, list[str]] = defaultdict(list)
    for a in out:
        s = _slash24(a)
        if s:
            by24[s].append(a)
    for s, addrs in by24.items():
        if _shape(addrs[0]) <= 0:
            continue
        dec = [out[a] for a in addrs if out[a]["decisive"]]
        inside = any(r["verdict"] == "local" for r in dec) or any(
            "+on-link" in out[a]["evidence"] for a in addrs)
        if dec and not inside:
            for a in addrs:
                if not out[a]["decisive"]:
                    out[a].update(verdict="external", confidence=0.6,
                                  evidence=out[a]["evidence"] + ["-segment-rollup"],
                                  decisive=True)
            out.setdefault("__external24__", {}).setdefault("cidrs", []).append(s)


def rollup_of(out: dict[str, dict]) -> set[str]:
    """The private /24s the roll-up carried outside."""
    return set((out.get("__external24__") or {}).get("cidrs", []))


def entity_verdict(addresses: Iterable[str], out: dict[str, dict],
                   current: Optional[str]) -> tuple[Optional[str], Optional[dict]]:
    """One entity's locality after inference: the decisive verdict its addresses agree on (summed
    score), else `current` unchanged. Returns `(verdict, row-or-None)`; the row is the strongest
    decisive address's, for provenance."""
    if current is None:
        return None, None
    ext24 = rollup_of(out)
    rows = []
    for a in sorted(addresses):
        r = out.get(a)
        if r is None and _slash24(a) in ext24:
            r = {"verdict": "external", "score": -1, "content": -1, "confidence": 0.6,
                 "evidence": ["-segment-rollup"], "decisive": True}
        if r is not None and r.get("decisive"):
            rows.append((a, r))
    if not rows:
        return current, None
    total = sum(r["score"] for _a, r in rows)
    if total == 0:
        return current, None
    verdict = "local" if total > 0 else "external"
    best = max(rows, key=lambda ar: (abs(ar[1]["score"]), ar[0]))[1]
    return verdict, best
