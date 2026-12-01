"""Synthesize axRange personas from observed traffic — `docs/JOURNAL_corpapcn_fidelity.md` GAP-C9.

The starter persona catalog is a set of hand-authored ARCHETYPES: what a corp workstation or a
web tier typically does. That is the right thing to ship and the wrong thing to drive a twin cast
from a real capture with, for two reasons this loop measured:

  * An archetype emits what its author imagined, not what the network was seen doing, so a role
    inferred from one signature gets driven by a persona emitting another and the twin cannot
    describe itself (GAP-C8, seven catalog rows).
  * An archetype's peer list may name roles the observed network never ran, which made the whole
    traffic profile unappliable (GAP-C5).

A persona generated from the evidence has neither problem BY CONSTRUCTION: its emits are the
ports the role's own members were observed dialling, and its peers are roles this twin actually
carries. The fixed-point check becomes a tautology rather than something to maintain.

What is inferred, and from what:

    emits[].ports      the dial census (`ir_entity.dial_ports`) of the role's members
    emits[].peer_role  whichever role in THIS twin serves that port; reserved
                       `multicast`/`broadcast` for link-local groups; the synthetic
                       `internet-sink-<n>` where the conversation left the network
    emits[].peer_scope `all` on a sink emit (that IS the fan-out), absent elsewhere
    emits[].proto      the port's well-known protocol where there is one, else raw tcp/udp
    volume             `ir_traffic_profile.bytes_per_window_q` (p50) of the role's members
    cadence            `ir_traffic_profile.flows_per_window_q` (p50) over the window length
    os_family          the role's catalog image (windows-* -> windows)

Everything is `defaulted` provenance in the twin config that references it — a synthesized
persona is a construction from observations, not an observation.
"""
from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from typing import Any, Optional

# `catalog` sits BELOW every layer and may be imported from any of them (CONVENTIONS §3); the
# sibling compiler already reads it. Needed here for the peer-resolution tiebreak below, which
# has to rank roles the way the catalog itself does rather than inventing a second order.
from aximprint.catalog import ROLE_CATALOG

# Well-known port -> protocol name, restricted to protocols axRange's persona schema accepts.
# Anything not here emits as raw `tcp`/`udp`, which is honest: the port was observed, the
# application protocol was not.
_PORT_PROTO = {
    53: "dns", 88: "kerberos", 123: "ntp", 137: "nbns", 161: "snmp", 389: "ldap",
    443: "https", 445: "smb", 514: "syslog", 636: "ldaps", 80: "http", 25: "smtp",
    587: "smtp", 993: "imaps", 1900: "ssdp", 1985: "hsrp", 2049: "nfs", 2055: "netflow",
    3128: "http", 3268: "ldap", 3389: "rdp", 5044: "beats", 5353: "mdns", 5355: "llmnr",
    5432: "postgres", 9090: "http", 9100: "http", 9997: "tcp", 22: "ssh", 8006: "https",
    3306: "mysql",
}
# -- the emit vocabulary is not the observation vocabulary (iteration 18) -------------------
#
# `_PORT_PROTO` names a protocol the way **axRange's persona schema** does, because that is
# what an emit has to be spelled as. `ir_edge.proto` names it the way **the sensor** does. The
# two vocabularies overlap on five values and disagree on nineteen, and the emit RANKING joins
# them by string equality -- so nineteen of the twenty-four protos this module can emit scored
# a permanent zero and sorted below every port that happened to agree.
#
# That is not cosmetic, and iteration 17 measured the cost. `443/tcp` is `https` here and `ssl`
# in the IR, so the source's single largest outbound protocol -- 243 of `generic-endpoint`'s
# 711 outbound rows -- could not be spent, while `53/udp` matched a real IR label and won the
# slot instead. The twin then dialled port 53 at the sink 773 times against a source that
# carries 17 DNS rows outbound, the sink's responders came up serving 53, aximprint re-inferred
# the sink as `dns-resolver` rather than `web-tier`, and several hundred edges relabelled:
# `generic-endpoint->web-tier` 315 -> 3, `->dns-resolver` -> 773, `role_edges` TVD 0.453 ->
# 0.887. **Protocol fidelity drives role attribution**, which is why a lookup that "only"
# affects ranking moved the second-largest axis in the fingerprint.
#
# Mapped to what the sensor RECORDS, never to what the port implies. Composite labels are
# token-matched (`quic,ssl` is `ssl`; `gssapi,smb,krb` is both `smb` and `krb`), since Zeek
# joins every analyzer that fired on one connection.
_IR_PROTO_ALIASES: dict[str, tuple[str, ...]] = {
    # -- agreeing already; listed so the table is the single place the join is stated --------
    "dns": ("dns",), "http": ("http",), "ntp": ("ntp",), "ssh": ("ssh",),
    # -- the nineteen that scored zero, where the sensor does have a counterpart ------------
    # TLS is `ssl`, and HTTP/3 arrives as the composite `quic,ssl`. 472 rows on this source:
    # the single biggest thing the ranking could not see.
    # axquery (XPress-SW-A's reader, 2026-11) labels the same sessions `tls`, so a cast from it
    # never weighted or paced 443 at all until this third token (pace-test, 2026-11-19).
    "https": ("ssl", "quic", "tls"),
    # Everything else carried inside TLS is `ssl` too -- the IR has no port column, so it
    # genuinely cannot tell one TLS session from another. Mapping them is truthful about that
    # ambiguity (they tie, and the dial-frequency tiebreak decides); on THIS source neither
    # port is dialled by anything, so both entries are inert here.
    "ldaps": ("ssl", "tls"), "imaps": ("ssl", "tls"),
    "kerberos": ("krb", "krb_tcp"),          # + the composite `gssapi,smb,krb`
    # Zeek splits LDAP by transport; axquery (6.1.1) names it `ldap`, and its connectionless form
    # `cldap`. Without these two the corp-apcn source's 242+155 LDAP flows paced nothing and
    # no cast workstation ever dialled 389 at its DC (2026-11-29). Suffix order keeps
    # `app_token` answering `ldap_tcp`/`ldap_udp`.
    "ldap": ("ldap_tcp", "ldap_udp", "ldap", "cldap"),
    "smb": ("smb",),                         # + `gssapi,smb,krb` / `gssapi,smb,ntlm`
    # Zeek analyzers whose service string is unambiguous, none of them observed on this
    # capture -- mapped anyway, because the table describes the sensor, not one capture.
    "smtp": ("smtp",), "rdp": ("rdp",), "snmp": ("snmp",), "syslog": ("syslog",),
    "nfs": ("nfs",),
    # Zeek's MySQL analyzer writes `mysql` (measured on the twin's sql-query traffic,
    # 2026-12-01). axquery's spelling is not pinned yet: it labelled the same TRex bytes
    # `other`, and a real client session is being read to see what it calls genuine MySQL
    # (traffic-generation design doc §14.7, G2). Zeek path only, for now.
    "mysql": ("mysql",),
}

#: Protos left DELIBERATELY unweighted, with the reason. Absence from `_IR_PROTO_ALIASES`
#: already means "scores zero"; this exists so that absence reads as a decision rather than an
#: oversight -- the whole defect being fixed above was an unexamined zero.
#:
#:   tcp            9997/tcp, and the fallback for every port `_PORT_PROTO` does not name.
#:                  The IR's `tcp`/`udp` labels mean "the sensor could not name the service"
#:                  -- 446 + 85 rows of UNIDENTIFIED traffic. Aliasing one arbitrary port to
#:                  that would hand it the entire unidentified mass, which is a bigger version
#:                  of the distortion this whole table exists to remove.
#:   mdns, llmnr,   GROUP ports. Their destination is a wire address, which carries no role,
#:   nbns, ssdp,    and `proto_weights` counts ROLE-to-role edges only -- so their own
#:   hsrp           conversations are structurally absent from the weight table. Any weight
#:                  they received would therefore be borrowed from a different conversation
#:                  (measured: the source's 14 multicast rows ARE labelled `dns`, so
#:                  `mdns -> dns` would credit 5353/udp with unicast port-53's 87 rows).
#:                  They also do not need it: a group port bypasses the quota and is spent
#:                  from the row count alone.
#:   beats,         No Zeek analyzer exists, so no label can be joined against.
#:   netflow
#:   postgres       Zeek's PostgreSQL analyzer is recent and its service string is pinned
#:                  nowhere in this repo. Unmapped rather than guessed -- a wrong token is a
#:                  silent zero, which is exactly the failure mode above.
_UNWEIGHTED_PROTOS = ("tcp", "mdns", "llmnr", "nbns", "ssdp", "hsrp", "beats", "netflow",
                      "postgres")


#: Sensor tokens that name the same analyzer under another sensor's spelling: an app token from
#: `services._EXTRA_APP_TOKENS` (Zeek's) -> what axquery writes for it.
_TOKEN_SYNONYMS: dict[str, tuple[str, ...]] = {"dce_rpc": ("rpc",)}


def _wanted_tokens(port: int, tok: Optional[str]) -> set:
    """The `ir_edge.proto` tokens an observed dial at `port` (app token `tok`) may carry."""
    wanted = set(_IR_PROTO_ALIASES.get(_PORT_PROTO.get(port, ""), ())) | {tok}
    return wanted | set(_TOKEN_SYNONYMS.get(tok or "", ()))


def observed_weight(weights: Counter, port: int) -> int:
    """How much observed conversation a dialled `port` carries, in the IR's own vocabulary.

    Token-matched against the comma-joined service label Zeek writes when several analyzers
    fire on one connection, so `quic,ssl` scores as `ssl` and `gssapi,smb,krb` scores as both
    `smb` and `kerberos`.
    """
    aliases = _IR_PROTO_ALIASES.get(_PORT_PROTO.get(port, ""))
    if not aliases:
        return 0
    wanted = frozenset(aliases)
    return sum(n for label, n in weights.items()
               if wanted & frozenset(str(label).split(",")))


# Ports whose "peer" is a multicast group or the local broadcast address, not a host.
_GROUP_PORTS = {1900: "multicast", 5353: "multicast", 5355: "multicast", 1985: "multicast",
                137: "broadcast", 67: "broadcast", 68: "broadcast"}

# -- the internet sink (`docs/JOURNAL_corpapcn_fidelity.md` GAP-C17) ------------------------
#
# 85% of the source's edges LEAVE the network, and an air-gapped twin can place none of them.
# The twin's hosts do not go quiet as a result -- they manufacture LOCAL edges to stay busy, so
# the same missing thing bounds two fingerprint axes in opposite directions at once (measured:
# `generic-endpoint->web-tier` local, source 3 vs twin 225, while local fan-out degree ran 6-20
# for 104 twin hosts against a source's 8). No persona budget can satisfy both while the twin
# has nowhere external to talk.
#
# So the twin gets somewhere: an ORDINARY node group, inside the twin, on its own segment,
# holding a synthetic role that stands in for "everything outside". A persona reaches it the
# only way axRange lets a persona reach anything -- BY ROLE. That is the safety property, and it
# is structural rather than a matter of care: `axrange/personas/schema.py::Emit` has no address
# or CIDR field at all, so a persona cannot name an arbitrary destination even deliberately, and
# peer resolution only ever yields in-twin host addresses. Synthetic outbound traffic therefore
# cannot reach the lab's real uplink no matter how this module is edited.
#
# NOT spelled `internet`/`egress`: those are two of axRange's four RESERVED_PEER_ROLES
# (`schema.py:64`), which resolve to nothing on the wire (axRange GAP-048) and which
# `responder.py::_NOT_A_HOST` excludes from listener synthesis -- a sink under either name would
# be a node nothing dials and nothing answers on.
SINK_ROLE = "internet-sink"

#: How many hosts hold each of the sink's sub-roles. BINARY, and that is the whole trick:
#: `peer_scope` yields either ONE peer or ALL of them, never a distribution, so a single
#: 16-host sink role would give every host on the network the identical fan-out of 16. A
#: persona composes any fan-out in 1..15 by emitting at the subset of these roles whose sizes
#: sum to it -- reproducing a real fan-out distribution with nothing but existing axRange role
#: machinery. Measured on the source: median 2, mean 4.485, max 53 distinct external peers per
#: host, and 7 of the 132 hosts with external conversations exceed 15 (the 16..53 tail).
#: Those 7 are knowingly clamped, which is a documented under-representation of the
#: busiest hosts rather than a hidden one.
SINK_BUCKETS = (8, 4, 2, 1)

#: The largest fan-out the bucket family can express. Anything above it is clamped, not split
#: across a second sink -- see the truncation note above.
SINK_MAX_FANOUT = sum(SINK_BUCKETS)


def sink_sub_role(hosts: int) -> str:
    """The role name of the sink sub-group holding `hosts` instances."""
    return f"{SINK_ROLE}-{hosts}"


def sink_fanout_buckets(fanout: int) -> list[int]:
    """`5 -> [4, 1]` — the binary decomposition of a target external fan-out.

    Descending, so the widest fan-out lands on the highest-ranked (heaviest) port rather than
    on whatever rare port happens to sort last. Clamped to `SINK_MAX_FANOUT`; a negative or
    zero fan-out decomposes to nothing, which is a role that talked only locally.
    """
    n = max(0, min(SINK_MAX_FANOUT, int(fanout)))
    return [b for b in SINK_BUCKETS if n & b]


# Bands on bytes PER FLOW, not per window. Reading the per-window figure directly put every
# role in `bulk` — a synthesized persona that would have flooded the twin at 100x the rate its
# source ran at, which is the opposite of fidelity.
#: Multiples of a role's MEDIAN per-window volume that separate an outlier from the pack.
#: Wide on purpose: these are meant to isolate genuine heavy hitters and genuinely idle hosts,
#: not to slice a smooth distribution into arbitrary tiers. A role with no dispersion produces a
#: single band and the twin is unchanged.
_BAND_HEAVY, _BAND_LIGHT = 10.0, 0.1


#: Key under which a PIT VIEW carries bands decided on its base roles (`activity_bands`).
BANDS_KEY = "_activity_bands"


def activity_bands(pit: dict) -> dict[str, str]:
    """`{entity_key: "heavy" | "light" | ""}` — where each host sits within its OWN role.

    The single most consequential property of a real network is that its traffic is dominated by
    a few hosts. Measured on CorpAPCN: `generic-endpoint` spans 102 hosts whose per-window bytes
    run 0 to 2,862,768 — the busiest is **1,423x the median**. Collapsing a role to one persona
    derived from its mean erases that, which is why the twin reproduced fan-out SHAPE well
    (TVD 0.055) and edge MIX badly (TVD 0.563): with no heavy hitters,
    `generic-endpoint -> web-tier` came out 38 against the source's 298.

    Shared by the compiler (which splits node groups) and the synthesizer (which gives each band
    its own emit rates). They must agree or a node lands in one band and is driven as another,
    so the rule lives here once rather than in both.

    LOCAL entities only, and that is a correction rather than a refinement (the residual of
    `3dedba8`, whose own message says the fix belonged in four places and made it in two). The
    roster here is role-bearing but was not locality-filtered: of 356 roled entities on this
    source, **233 are EXTERNAL** -- internet peers this twin will never deploy -- so every
    role's median, and therefore every band boundary, was decided by a population that is 65%
    hosts the twin does not contain. Measured effect on the 123 local roled entities:
    `''/light/heavy` 54/48/21 -> 48/45/30, moving 12 of them between bands.

    An external entity now falls out of the mapping entirely and `.get(key, "")` reads it as
    the base band, which is the honest default: it is not a twin host, so it has no band.

    A PIT view may carry the bands already decided (`BANDS_KEY`): `cli._qualify_split_roles`
    renames roles per segment AFTER the compiler banded them on the base role, and recomputing
    here over the per-segment roles moved hosts between bands (new-corp, 2026-11-26: the
    compiler banded 10.80.78.114 `light`, the synthesizer banded 10.80.20.56 `light`, so the
    light node had no persona and the light persona -- the only one dialling Kerberos/TCP at
    the domain controller -- had no node).
    """
    if BANDS_KEY in pit:
        return dict(pit[BANDS_KEY])
    vol = {p["entity_key"]: _p50(p.get("bytes_per_window_q"))
           for p in pit.get("ir_traffic_profile", [])}
    ents = [e for e in pit.get("ir_entity", [])
            if e.get("role") and e.get("locality") == "local"]
    med: dict[str, float] = {}
    for role in {e["role"] for e in ents}:
        vals = sorted(vol.get(e["entity_key"], 0.0) for e in ents if e["role"] == role)
        med[role] = vals[len(vals) // 2] if vals else 0.0

    out: dict[str, str] = {}
    for e in ents:
        m = med.get(e["role"], 0.0)
        if m <= 0:
            out[e["entity_key"]] = ""
            continue
        v = vol.get(e["entity_key"], 0.0)
        out[e["entity_key"]] = ("heavy" if v >= m * _BAND_HEAVY
                                else "light" if v <= m * _BAND_LIGHT else "")
    return out


_VOLUME_BANDS = ((2048, "low"), (32768, "med"), (1024 * 1024, "high"))

#: Ports at or above this are ephemeral client ports. They are the local end of somebody's
#: outbound connection, never a service, so treating one as a peer's listening port invents an
#: emit aimed at a port nothing will ever answer on.
_EPHEMERAL_FLOOR = 32768


def _volume_for(median_bytes: float) -> str:
    for ceiling, name in _VOLUME_BANDS:
        if median_bytes <= ceiling:
            return name
    return "bulk"


#: Bytes one fire puts on the wire per volume tier, mirroring axRange's own
#: `personas.drivers.scripted._VOLUME_PROFILE` (messages x bytes-per-message). Copied rather
#: than imported for the same reason `persona_cadence` is copied into `roles.yaml`: that catalog
#: is a separate repo on its own release cadence and is not a dependency of this one.
_TIER_BYTES = {"low": 2 * 256, "med": 8 * 4096, "high": 24 * 65536, "bulk": 64 * 1024 * 1024}


def _cadence_for(tier: str, observed_bytes_per_s: float) -> str:
    """Seconds between fires, RATE-MATCHED to the observed byte rate.

    Deriving cadence from flow COUNT (the obvious reading of "how often did it talk") is wrong
    by an order of magnitude, because a fire is not a flow: one `bulk` fire is 64 MiB, so firing
    at the source's ~9 flows/minute would offer ~7 MB/s against an observed 0.83 MB/s — 8.7x
    too fast, and across 102 endpoints that alone would exceed the capture path's measured
    2.6 Gbit/s ceiling. A twin that floods its own sensor is not a faithful twin.

    So: pick the tier from bytes-per-flow, then space the fires so tier_bytes/interval matches
    the rate actually observed.

    Clamped to [5s, 10m]. Below 5s a synthesized persona becomes a load generator by accident;
    above 10 minutes it will not fire often enough to appear in a short capture at all, which
    would make the twin unobservable for exactly the reason this work exists.
    """
    rate = max(1.0, float(observed_bytes_per_s or 1.0))
    return f"cyclic:{max(5, min(600, int(_TIER_BYTES.get(tier, 512) / rate)))}s"


# -- per-emit pacing from the edge table (pace-test round trip, 2026-11-19) -------------------
#
# The group-wide byte-rate cadence above (`_cadence_for`) reads `ir_traffic_profile`, which is
# floor-gated at `_RATE_MIN_WINDOWS` (4) windows. A one-hour axquery PIT has ONE window, every
# profile is NULL, the observed rate degrades to `max(1.0, 0)` = 1 B/s, and every emit of every
# persona fired once per 512 s. Measured on `pace-test` (ground truth: four clients each sending
# ~70 DNS queries, 9 HTTP GETs, 9 TLS sessions and 3 SMB reads a minute), the cast offered 0.2
# fires a minute per emit -- ~100x too slow -- and the same cadence for DNS as for SMB, though
# the source ran DNS 20x more often.
#
# `ir_edge` carries exact `flows` per (src, dst, proto) whatever the window count, so the pace is
# taken from there, PER EMIT: the flows a group's member hosts sent to the emit's peer on the
# emit's protocol, per host, per second of the PIT's span. A fire is `messages` flows to each
# resolved peer (axRange's scripted and command drivers both run one connection / one tool
# invocation per message), so the interval that reproduces the rate is `messages / rate`.

#: axRange's volume tiers -> messages per fire (`personas.drivers.scripted._VOLUME_PROFILE`).
_TIER_MESSAGES = {"low": 2, "med": 8, "high": 24, "bulk": 64}
_TIER_ORDER = ("low", "med", "high", "bulk")
#: The same clamp `_cadence_for` documents: below 5 s a persona is a load generator, above 10 min
#: it does not appear in a short capture.
_MIN_INTERVAL_S, _MAX_INTERVAL_S = 5, 600


def emit_flow_rates(pit: dict, bands: Optional[dict] = None) -> dict[tuple[str, str, str], float]:
    """`{(group, "port/transport", peer): flows per member host per second}` -- see
    `_flow_evidence`, which also yields the external fan-out."""
    return _flow_evidence(pit, bands)[0]


def _flow_evidence(pit: dict, bands: Optional[dict] = None) -> tuple[dict, dict]:
    """`{(group, "port/transport", peer): flows per member host per second}`.

    `peer` is the destination ROLE for a local destination and `SINK_ROLE` for an external one
    (what the sink stands in for). An edge is attributed to a port when the sensor's protocol
    label carries that port's application token (`services.app_token`, the sensor vocabulary);
    a port no table names falls back to the destination's own listen census. A rate exists only
    where an edge was observed, so an emit with no matching edge keeps the group cadence.
    """
    from aximprint.synth.services import app_token, edge_tokens, parse_port

    pit_row = (pit.get("ir_pit") or [{}])[0]
    span = float((pit_row.get("observed_to") or 0) - (pit_row.get("observed_from") or 0))
    if span <= 0:
        return {}, {}
    ents = {e["entity_key"]: e for e in pit.get("ir_entity") or []}
    ext_peers: dict = defaultdict(set)      # (group, spec) -> {(src, external dst)}
    members: Counter = Counter()
    group_of: dict[str, str] = {}
    for key, e in ents.items():
        if not e.get("role") or e.get("locality") != "local":
            continue
        b = (bands or {}).get(key, "")
        group_of[key] = f"{e['role']}-{b}" if b else e["role"]
        members[group_of[key]] += 1
    flows: Counter = Counter()
    for ed in pit.get("ir_edge") or []:
        group = group_of.get(ed.get("src_key"))
        dst = ents.get(ed.get("dst_key"))
        if not group or not dst:
            continue
        if dst.get("locality") == "local":
            peer = dst.get("role")
            if not peer:
                continue
        else:
            peer = SINK_ROLE
        tokens = edge_tokens(ed.get("proto"))
        if "icmp" in tokens:
            # ICMP has no port, so no dial census names it; keyed by the bare proto.
            flows[(group, "icmp", peer)] += int(ed.get("flows") or 0)
        src_dials = json.loads(ents[ed["src_key"]].get("dial_ports") or "[]")
        dst_listens = set(json.loads(dst.get("listen_ports") or "[]"))
        for spec in src_dials:
            parsed = parse_port(spec)
            if not parsed:
                continue
            tok = app_token(*parsed)
            wanted = _wanted_tokens(parsed[0], tok)
            if (tok and wanted & tokens) or (tok is None and spec in dst_listens):
                flows[(group, spec, peer)] += int(ed.get("flows") or 0)
                if peer == SINK_ROLE:
                    ext_peers[(group, spec)].add((ed["src_key"], ed["dst_key"]))
    rates = {k: n / members[k[0]] / span for k, n in flows.items() if members[k[0]]}
    fan = {k: len(v) / members[k[0]] for k, v in ext_peers.items() if members[k[0]]}
    return rates, fan


def below_persona_floor(rate_per_host: float, *, peers: int = 1) -> bool:
    """True when even the smallest fire (`low`, 2 messages) to each peer could not be paced at
    or under the 10-minute ceiling: fewer than ~12 flows a peer an hour.

    Such a conversation is the host's own background (systemd-timesyncd NTP, apt, its resolver),
    which the cast's own OS image reproduces unprompted. Clamping it UP to one fire per 600 s
    over-offers it on top of that background -- measured on `tier-test` (2026-11-20): NTP from
    every cast server at 7x the original's 2 flows an hour, and DNS/HTTP from the lab web
    server that the original never sent beyond its 7 resolver lookups."""
    per_peer = rate_per_host / max(1, peers)
    return per_peer <= 0 or _TIER_MESSAGES["low"] / per_peer > _MAX_INTERVAL_S


def pace_for(rate_per_host: float, *, peers: int = 1,
             min_tier: str = "low") -> tuple[str, str]:
    """`(cadence, volume)` reproducing `rate_per_host` flows a second across `peers` peers.

    The smallest tier at or above `min_tier` whose interval stays at or above the 5 s floor; at
    `bulk` the floor wins and the emit under-offers, which is the documented clamp, not a
    silent one -- the cadence string says 5 s."""
    per_peer = rate_per_host / max(1, peers)
    start = _TIER_ORDER.index(min_tier) if min_tier in _TIER_ORDER else 0
    tier = _TIER_ORDER[start]
    for tier in _TIER_ORDER[start:]:
        if per_peer <= 0 or _TIER_MESSAGES[tier] / per_peer >= _MIN_INTERVAL_S:
            break
    interval = _TIER_MESSAGES[tier] / per_peer if per_peer > 0 else _MAX_INTERVAL_S
    interval = max(_MIN_INTERVAL_S, min(_MAX_INTERVAL_S, int(round(interval))))
    return f"cyclic:{interval}s", tier


# -- protocol-faithful clients (axRange `drive: command`) -------------------------------------
#
# A scripted persona pushes tagged filler at the right port, so the cast's own real servers
# (bind9, nginx, samba -- `synth/services.py`) discard it and the re-capture records bare
# `udp`/`tcp` where the source recorded `dns`/`ssl`/`smb`. The iteration-18 note above measured
# what that costs: protocol fidelity drives role attribution. axRange's `command` driver runs a
# REAL client tool per message instead.
#
# Until 2026-11-29 a persona went `command` only when EVERY emit was one of five protocols
# (dns, http, https, smb, icmp), so one raw high port pushed all of a persona's emits -- its
# Kerberos and LDAP included -- back to filler, and Windows personas were always `scripted`.
# Measured on new-corp (report "Twin Traffic Generation", gaps 1-4): 14.6% unidentified TCP in the
# recapture against 1.4% in the source, no 88/tcp at all, the DC rediscovered as a file server and
# all eight workstations as generic endpoints. Now:
#
#   * the Linux table is every client axRange's command driver ships, plus its raw `tcp`/`udp`
#     rows -- the same tagged filler `scripted` sends, for the odd port no real client speaks,
#     so one such port no longer costs the persona its real protocols;
#   * a Windows persona on a DOMAIN-JOINED node in a twin with a DC uses the Windows table
#     (`klist`, `gpupdate`, `Get-WmiObject`, `Resolve-DnsName`/`nltest`, `w32tm`, `net use`),
#     whose rows address the DC BY NAME -- so they are used only for emits whose peer IS the DC;
#     everything else rides the raw rows at the peer's address.
#
#: proto -> the Debian packages the LINUX command template needs beyond the base image
#: (`axrange.personas.drivers.command.required_packages`; cross-checked by
#: `tests/test_synth_cast_pace.py`).
COMMAND_PROTO_PACKAGES: dict[str, tuple[str, ...]] = {
    "dns": ("dnsutils",), "http": ("curl",), "https": ("curl",), "smb": ("smbclient",),
    "icmp": (), "tcp": (), "udp": (),
    "kerberos": ("krb5-user",), "rpc": ("smbclient",), "ntp": ("ntpdate",),
    "ldap": ("ldap-utils", "libsasl2-modules", "libsasl2-modules-gssapi-mit"),
    "ssh": ("openssh-client", "sshpass"), "snmp": ("snmp",), "rdp": ("freerdp2-x11",),
}

#: The protos the WINDOWS command table drives (`axrange.personas.drivers.command_windows`).
WINDOWS_COMMAND_PROTOS = frozenset({"kerberos", "ldap", "dns", "smb", "rpc", "ntp",
                                    "http", "https", "tcp", "udp"})

#: Protos whose LINUX template cannot run without a credential (`credential_required`).
_CREDENTIAL_REQUIRED = frozenset({"kerberos", "snmp", "rdp"})

#: The protocols a domain member speaks to its DC whatever its user does -- the conversations an
#: idle twin VM does NOT produce on its own, unlike its NTP/apt/resolver background
#: (`below_persona_floor`). Port -> the Windows/Linux table row that speaks it.
DIRECTORY_PORTS: dict[tuple[int, str], str] = {
    (88, "tcp"): "kerberos", (88, "udp"): "kerberos", (389, "tcp"): "ldap",
    (3268, "tcp"): "ldap", (135, "tcp"): "rpc", (445, "tcp"): "smb",
}

#: The first dynamic RPC port. A member's DCOM call to its DC moves from 135 to one of these;
#: `Get-WmiObject` produces exactly that pair, so a dial at the DC here IS the rpc row.
_DYNAMIC_RPC_FLOOR = 49152


def windows_computer_name(hostname: str) -> str:
    """The ComputerName axRange gives a Windows node -- a copy of
    `axrange.config_exec.render.windows_computer_name` (aximprint does not import axrange at run
    time; `tests/test_synth_engines.py` cross-checks the two).

    Over 15 characters (the NetBIOS limit) the name is cut to 10 and given a 4-hex hash of the
    whole label, so `corp-workstation-10-80-48-core` and `corp-workstation-10-80-16-core` stay
    distinct -- under plain truncation all seven new-corp workstations joined the domain as ONE
    computer account `corp-workstatio`."""
    import hashlib
    import re as _re

    label = (hostname or "").split(".")[0]
    safe = _re.sub(r"[^A-Za-z0-9-]", "-", label).strip("-")
    if len(safe) <= 15:
        return safe
    digest = hashlib.sha1(safe.lower().encode()).hexdigest()[:4]
    return f"{safe[:10].rstrip('-')}-{digest}"


def domain_context(twin_config: dict) -> Optional[dict]:
    """What a cast persona needs to speak to the twin's Active Directory, or `None` when the twin
    has no DC: the realm, the DC's FQDN (its ComputerName under the domain, which is the name it
    registers in AD DNS and the host part of its SPNs), the roles whose nodes join the domain, and
    the identity a Linux client authenticates as (the first plain `Domain Users` member of the
    twin's `identity:` block -- an account the twin creates with the lab default password)."""
    tc = twin_config.get("twin_config", twin_config)
    nodes = tc.get("nodes") or []
    dc = next((n for n in nodes if str(n.get("role", "")).startswith("domain-controller")
               and any("domain" in p for p in n.get("provides") or [])), None)
    if dc is None:
        return None
    realm = next(p["domain"] for p in dc["provides"] if "domain" in p)
    ident = tc.get("identity") or {}
    users = [u for u in ident.get("users") or []
             if "Domain Users" in (u.get("groups") or []) and not u.get("password")
             and not u.get("spn") and not u.get("asrep_roastable")]
    user = users[0] if users else {"id": "alice", "ou": ""}
    realm_dn = ",".join(f"dc={p}" for p in realm.lower().split("."))
    ou = f"ou={user['ou']}," if user.get("ou") else "cn=Users,"
    return {
        "realm": realm,
        "dc_fqdn": f"{windows_computer_name(node_instances(dc)[0])}.{realm}".lower(),
        "dc_role": str(dc["role"]),
        "joined": frozenset(str(n["role"]) for n in nodes if n.get("joins") and n.get("role")),
        "user": str(user["id"]),
        "bind_dn": f"cn={user['id']},{ou}{realm_dn}",
        "base_dn": realm_dn,
    }


def _base_role(group: str) -> str:
    for suffix in ("-heavy", "-light"):
        if group.endswith(suffix):
            return group[: -len(suffix)]
    return group


def _is_dc(peer: str, domain: Optional[dict]) -> bool:
    return bool(domain) and (peer == domain["dc_role"] or peer.startswith("domain-controller"))


def is_directory_dial(peer: str, port: int, transport: str, domain: Optional[dict]) -> bool:
    """A member's Kerberos/LDAP/RPC/SMB/NTP dial at the twin's DC. Exempt from the persona floor
    (`below_persona_floor`): the floor assumes the twin's own image reproduces low-rate
    conversations as OS background, and an idle twin VM does not produce these -- measured on
    new-corp, the workstations' ~5/hour Kerberos and LDAP to the DC were dropped, the recapture
    showed no 88/tcp, and the DC was rediscovered as a file server. Paced at the 10-minute ceiling
    instead (`pace_for` clamps there)."""
    if not _is_dc(peer, domain):
        return False
    return ((port, transport) in DIRECTORY_PORTS or (port, transport) == (123, "udp")
            or (transport == "tcp" and port >= _DYNAMIC_RPC_FLOOR))


def is_resolver_chain(group: str, peer: str, port: int) -> bool:
    """A resolver's own DNS to ANOTHER resolver -- forwarding, which an idle twin resolver does
    not reproduce: its bind9 forwards to its gateway and answers the twin's only queried name
    from its own zone. Measured on new-corp: 10.20.196.205 queried 10.21.161.1 in the source, the
    twin never did, and that resolver's segment went missing from the recapture. Exempt from the
    persona floor like `is_directory_dial`, so the resolver's persona dials the peer resolver
    (addressed by role -- the twin address a forwarder line would need is not known at cast)."""
    return (port == 53 and _base_role(group).startswith("dns-resolver")
            and peer.startswith("dns-resolver") and peer != _base_role(group))


def drive_for(os_family: str, emits: list, group: str = "",
              domain: Optional[dict] = None) -> str:
    """`command` when a real-client table can carry this persona, else `scripted`.

    Linux: always, unless an emit is segment chatter (`broadcast`/`multicast` -- no client tool
    speaks to a group address). Windows: only on a node that joins the twin's domain, since every
    Windows row other than the raw ones needs the domain (a ticket, a GPO, the DC by name)."""
    if not emits or any(e.get("peer_role") in ("broadcast", "multicast") for e in emits):
        return "scripted"
    if os_family == "windows":
        joined = bool(domain) and (_base_role(group) in domain["joined"]
                                   or group in domain["joined"]
                                   or _is_dc(_base_role(group), domain))
        return "command" if joined else "scripted"
    return "command"


def engine_emits(os_family: str, emits: list, domain: Optional[dict]) -> list:
    """Rewrite a `command` persona's emits onto the rows its OS's table actually has.

    A proto with no row (nbns, syslog, a bare high port...) becomes the raw row of its transport:
    the port, peer and pacing are kept, and the bytes are the same filler `scripted` would send.
    Windows rows that address the DC by name are used only where the peer IS the DC; the same
    proto at any other peer rides the raw row. A Windows dial at the DC's endpoint mapper or one
    of its dynamic RPC ports becomes ONE `rpc` emit (`Get-WmiObject` makes both on the wire)."""
    out: list = []
    seen_rows: set = set()
    for e in emits:
        e = dict(e)
        proto = e.get("proto")
        if proto == "icmp":
            if os_family != "windows":            # no ping row in the Windows table
                out.append(e)
            continue
        port = int((e.get("ports") or [0])[0] or 0)
        transport = e.get("transport") or ("udp" if proto in ("dns", "ntp", "snmp") else "tcp")
        peer = str(e.get("peer_role") or "")
        if os_family == "windows":
            row = None
            if _is_dc(peer, domain):
                row = DIRECTORY_PORTS.get((port, transport))
                if transport == "tcp" and port >= _DYNAMIC_RPC_FLOOR:
                    row = "rpc"
                if (port, transport) == (123, "udp"):
                    row = "ntp"
            if proto == "dns" or (port == 53 and not row):
                row = "dns"
            if row:
                # ONE emit per (row, peer): 88/tcp and 88/udp are both `klist`, 389 and 3268
                # both a `gpupdate /force` -- a second copy would double a minute-long GP cycle.
                # Emits arrive busiest first, so the kept one carries the higher rate.
                if (row, peer) in seen_rows:
                    continue
                seen_rows.add((row, peer))
                fixed = {"kerberos": 88, "ldap": 389, "rpc": 135, "smb": 445, "ntp": 123,
                         "dns": 53}[row]
                # The transport each row puts first on the wire (and the one its template
                # accepts explicitly): klist is forced onto TCP by the row's own setup step.
                natural = {"kerberos": "tcp", "ldap": "tcp", "rpc": "tcp", "smb": "tcp",
                           "ntp": "udp", "dns": transport if transport in ("tcp", "udp")
                           else "udp"}[row]
                e.update(proto=row, ports=[fixed], transport=natural)
            else:
                e.update(proto=transport, transport=transport)
            out.append(e)
            continue
        # Linux
        if proto == "kerberos" and not _is_dc(peer, domain):
            proto = None                        # no KDC to answer it
        if proto not in COMMAND_PROTO_PACKAGES or proto in ("tcp", "udp"):
            e.update(proto=transport, transport=transport)
        elif not COMMAND_PROTO_TRANSPORTS.get(proto, frozenset({transport})):
            e.pop("transport", None)            # kinit chooses udp/tcp itself (krb5.conf)
        out.append(e)
    return out


def command_knobs(emits: Optional[list] = None, domain: Optional[dict] = None,
                  os_family: str = "linux") -> dict:
    """The `knobs` a cast command persona carries, matched to the cast's own servers.

    `dns_qname` is under the LAB realm the bind9 recipe is authoritative for (a wildcard answers
    every name in it); the smb share and file are the samba recipe's. A persona with nothing to
    authenticate stays `auth_credential: none` (the samba share is guest-readable). One that
    speaks to the DC, or uses a client with no anonymous mode, authenticates as the twin's own
    domain user with the lab default password (`auth_credential: default`, resolved by the
    traffic tier at run time -- a persona never carries a secret)."""
    from aximprint.synth.services import LAB_REALM, SMB_FILE, SMB_SHARE

    emits = emits or []
    if os_family == "windows":
        dc = domain["dc_fqdn"]
        return {"ad_domain": domain["realm"].lower(), "dc_name": dc, "fileserver": dc,
                "smb_share": "SYSVOL", "dns_qname": f"{dc}.", "force_kerberos_tcp": True}
    knobs = {"dns_qname": f"axrange-probe.{LAB_REALM}.", "auth_credential": "none",
             "smb_share": SMB_SHARE, "smb_file": SMB_FILE}
    protos = {e.get("proto") for e in emits}
    to_dc = any(_is_dc(str(e.get("peer_role") or ""), domain)
                and e.get("proto") in ("smb", "rpc", "ldap", "kerberos") for e in emits)
    if protos & _CREDENTIAL_REQUIRED or to_dc:
        knobs["auth_credential"] = "default"
    if domain:
        knobs.update(auth_user=domain["user"], auth_domain=domain["realm"].split(".")[0].lower(),
                     auth_realm=domain["realm"].upper(), ldap_bind_dn=domain["bind_dn"],
                     ldap_base_dn=domain["base_dn"], kerberos_spn=f"host/{domain['dc_fqdn']}",
                     rpc_command="srvinfo")
        smb_peers = {str(e.get("peer_role")) for e in emits if e.get("proto") == "smb"}
        if smb_peers and all(_is_dc(p, domain) for p in smb_peers):
            # The DC's SYSVOL, which every domain user can read; `serve-*.ps1` on the DC drops
            # the probe file there (`services.render_windows_serve_script`).
            knobs.update(smb_share="SYSVOL", smb_file=DC_PROBE_FILE)
    if "snmp" in protos:
        # Never the lab password in clear as a v2c community.
        knobs.update(snmp_community_source="public", snmp_oid="1.3.6.1.2.1.1.1.0")
    if "ssh" in protos:
        knobs.update(ssh_user="axr", ssh_remote_command="true")
    return knobs


#: The file the DC's serve script leaves in SYSVOL for an SMB client to fetch.
DC_PROBE_FILE = "axr-probe.bin"


def engine_persona(doc: dict, group: str, domain: Optional[dict]) -> dict:
    """Finish one synthesized persona: `drive`, emits rewritten for its table, and knobs."""
    p = doc["persona"]
    drive = drive_for(p["os_family"], p["emits"], group, domain)
    p["drive"] = drive
    base = {k: v for k, v in p["knobs"].items() if k in ("intensity", "schedule", "seed_jitter")}
    if drive == "command":
        p["emits"] = engine_emits(p["os_family"], p["emits"], domain)
        p["knobs"] = {**base, **command_knobs(p["emits"], domain, p["os_family"])}
    else:
        p["knobs"] = base
    return doc


#: proto -> the transports its axRange command template can put on the wire when an emit pins
#: one (`axrange.personas.drivers.command._CommandTemplate.explicit_transports`). `icmp` is its
#: own IP protocol: no transport applies. Measured 2026-11-25 on new-corp: corp clients' QUIC
#: (443/udp) was cast as `https` + `transport: udp` on a command persona, and the curl template
#: refused the whole persona at `tfc deploy` ("can only honour ['tcp'] on the wire").
COMMAND_PROTO_TRANSPORTS: dict[str, frozenset] = {
    "dns": frozenset({"tcp", "udp"}), "http": frozenset({"tcp"}), "https": frozenset({"tcp"}),
    "smb": frozenset({"tcp"}), "icmp": frozenset(), "tcp": frozenset({"tcp"}),
    "udp": frozenset({"udp"}), "kerberos": frozenset(), "rpc": frozenset({"tcp"}),
    "ntp": frozenset({"udp"}), "ldap": frozenset({"tcp", "udp"}), "ssh": frozenset({"tcp"}),
    "snmp": frozenset({"udp"}), "rdp": frozenset({"tcp"}),
}


def drop_undrivable_emits(personas: dict) -> tuple[dict, list[str]]:
    """Take out of every `drive: command` persona the emits its client tools cannot drive (a
    pinned transport the proto's template cannot honour), rather than let the engine refuse the
    whole persona. Returns `(personas, ["<persona>: <proto>/<transport> -> <peer>", ...])`; a
    persona left with no emit is removed. Not re-cast as something else: a QUIC conversation
    driven as TCP would be a protocol the source never spoke."""
    dropped: list[str] = []
    out = {}
    for pid, doc in personas.items():
        p = doc.get("persona", doc)
        if p.get("drive") != "command" or p.get("os_family") == "windows":
            # The Windows rows' transports are set by `engine_emits` to what each row takes.
            out[pid] = doc
            continue
        keep = []
        for e in p.get("emits", []):
            t = e.get("transport")
            ok = COMMAND_PROTO_TRANSPORTS.get(e.get("proto"))
            if t and ok is not None and e.get("proto") != "icmp" and t not in ok:
                dropped.append(f"{pid}: {e.get('proto')}/{t} -> {e.get('peer_role')}")
                continue
            keep.append(e)
        if keep:
            p["emits"] = keep
            out[pid] = doc
    return out, dropped


def client_packages(persona: dict) -> tuple[str, ...]:
    """The Debian packages a cast persona's host must install (empty unless `drive: command`)."""
    doc = persona.get("persona", persona)
    if doc.get("drive") != "command" or doc.get("os_family") == "windows":
        return ()
    return tuple(sorted({pkg for e in doc.get("emits", [])
                         for pkg in COMMAND_PROTO_PACKAGES.get(e.get("proto"), ())}))


def _p50(raw: Any) -> float:
    q = json.loads(raw) if isinstance(raw, str) else (raw or [])
    return float(q[len(q) // 2]) if q else 0.0


def emit_budgets(pit: dict, bands: Optional[dict] = None) -> dict[str, int]:
    """`{role_or_role-band: how many emits a persona of that group should carry}`, measured
    from the source's own edge rows.

    Keyed on the metric that is actually compared. `fan_out_degree` counts EDGE ROWS per
    source, and `ir_edge` is keyed `(src, dst, proto)` -- so a host talking to 2 peers over 4
    protocols scores 8, not 2. Budgeting distinct peer ROLES (the first attempt) therefore
    moved the wrong quantity: the twin's fan-out is driven by how many PROTOCOLS each persona
    emits, since every emit becomes its own edge row.

    Measured on CorpAPCN (iteration 10), rows-per-host medians:

        role                source   twin
        generic-endpoint       3.0    8.0   twin 2.7x too chatty
        corp-workstation      16.0    5.0   twin 3x too quiet
        dns-resolver           6.0    5.5   already right
        network-device         1.0    1.0   already right

    Note this budget is NOT uniformly a cap -- `corp-workstation` needs to emit MORE. The
    fixed `most_common(12)` was wrong in both directions at once, which is why a single
    hardcoded number could never fit: it over-served the twin's most numerous role and
    under-served its busiest one.

    Floor of 1: a group with dial evidence must still talk to someone, or it deploys and does
    nothing -- indistinguishable downstream from a broken node.

    Sized over LOCAL sources only -- the other half of `3dedba8`'s residual. A budget is "how
    many edge rows does a host of this group emit", and a host the twin will never deploy has
    no bearing on that. The unfiltered population was measurably wrong, not merely impure:
    `generic-endpoint` 103 local sources + 15 external, `web-tier` 2 + 1, and `file-server`
    **0 local + 1 external** -- a whole budget group synthesized from a host that exists only
    on the internet. Measured effect: `web-tier` 6 -> 5, `corp-workstation` 16 -> 17,
    `generic-endpoint` 3 -> 4, `generic-endpoint-heavy` 7 -> 9, and the groups `file-server`
    and `monitoring-collector-light` disappear entirely because both were purely external.
    """
    ents = pit.get("ir_entity") or []
    role_of = {e["entity_key"]: e.get("role") for e in ents}
    is_local = {e["entity_key"]: (e.get("locality") == "local") for e in ents}
    band_of = {e["entity_key"]: (bands or {}).get(e["entity_key"], "") for e in ents}
    rows: dict[str, int] = defaultdict(int)
    for ed in pit.get("ir_edge") or []:
        rows[ed.get("src_key")] += 1
    per_group: dict[str, list[int]] = defaultdict(list)
    for key, n in rows.items():
        base = role_of.get(key)
        if not base or not is_local.get(key):
            # Role-less background entities. Deliberately excluded from the BUDGET (they map
            # to no persona) but they are the bulk of the source's degree-1 bucket -- 211
            # hosts vs the twin's 56 -- and the twin_config drops role-less hosts by
            # construction. That part of the fan-out gap is structural, not tunable here.
            # External sources go with them, for the simpler reason that no twin host is one.
            continue
        b = band_of.get(key, "")
        per_group[f"{base}-{b}" if b else base].append(n)
    return {g: max(1, int(statistics.median(v))) for g, v in per_group.items() if v}


def proto_weights(pit: dict, bands: Optional[dict] = None) -> dict[str, Counter]:
    """`{role_or_role-band: Counter({proto: observed edge rows})}` -- how much of a group's
    actual conversation each protocol carries.

    An emit budget alone is not enough: it says HOW MANY emits a persona gets, and the
    selection then decides WHICH. Selecting by dial-port frequency (`ports.most_common`)
    counts how many hosts touched a port and is blind to how much of the conversation it
    carries, so a budget of 3 can be spent entirely on rare ports while the dominant one is
    dropped. Measured on CorpAPCN (iteration 11), which is exactly what happened:

        generic-endpoint->web-tier      source=298   twin=127   the heaviest edge, cut
        dns-resolver->generic-endpoint  source=3     twin=103   a cheap port over-served

    The two `role_edges` sub-metrics disagreed in the way that diagnoses this: key-set
    Jaccard IMPROVED (more of the source's distinct edges reproduced) while TVD WORSENED (the
    weights on them got further off) -- better coverage, worse proportion, which is the
    signature of a frequency-ranked selection.

    Weighted on edge ROWS -- one per `(src, dst, proto)` per window -- and on neither
    `flows` nor `bytes`. `fan_out`/`role_edges` increment by one per row whatever its flow
    count, so rows is the quantity the fingerprint actually compares; a row is one
    flow-SHAPED fact and is not one flow. This accumulated `ir_edge.flows` until iteration 19
    on the strength of exactly that conflation, and the two columns order the ports
    OPPOSITELY on this source (`docs/WORK_ORDER_proto_weight_rows.md` §2): DNS is many small
    flows per row and TLS fewer, fatter ones, so `53/udp` won every group on flows while
    `443/tcp` won five of six on rows -- 158 to 26 on the heavy band, where it lost 540 to
    870 on flows. The argument against `bytes` survives and is the same argument one column
    further: bytes would rank a single bulk transfer above a hundred small conversations that
    matter more to the shape, and flows would rank a hundred one-packet lookups on ONE edge
    above the same hundred conversations spread across many.

    **Two-branch on destination locality, since the sink exists.** A local roled destination
    weights the twin's internal conversation; an EXTERNAL roled one weights what now leaves
    via `SINK_ROLE`. Both are placeable, so both count -- and the difference is not marginal:
    `ssl` is 243 of this source's 711 outbound edge rows and its single largest outbound
    protocol, so a local-only weighting starved the twin's heaviest protocol out of the
    ranking entirely and left it emitting the cheap background ports instead.

    Excluding external destinations here was RIGHT while the twin had nowhere external to
    talk (`3dedba8`): aiming at 295 unplaceable web-tier edges drove it to manufacture local
    ones to match, measured `generic-endpoint->web-tier` local source 3 vs twin 225. That
    reasoning is now superseded by the sink absorbing them, not reversed -- and note what
    still holds: a ROLE-LESS destination is excluded either way, local or not, because
    nothing in the twin can stand in for a peer nothing could name.
    """
    ents = pit.get("ir_entity") or []
    role_of = {e["entity_key"]: e.get("role") for e in ents}
    band_of = {e["entity_key"]: (bands or {}).get(e["entity_key"], "") for e in ents}
    out: dict[str, Counter] = defaultdict(Counter)
    for ed in pit.get("ir_edge") or []:
        base = role_of.get(ed.get("src_key"))
        if not base or not role_of.get(ed.get("dst_key")):
            continue
        b = band_of.get(ed.get("src_key"), "")
        group = f"{base}-{b}" if b else base
        out[group][ed.get("proto")] += 1          # one per ROW, never `flows` (docstring)
    return out


def role_edge_targets(pit: dict) -> dict[str, Counter]:
    """`{src_role: Counter({dst_role_or_SINK_ROLE: observed edge rows})}` -- the source's own
    role-edge histogram, which is what `role_edges` compares against.

    Ranking emits by conversation weight (GAP-C18) fixes each persona in isolation and still
    misses the aggregate, because a role edge is `sum(hosts x emits at that role)` and BAND
    POPULATION dominates that sum. Measured on CorpAPCN (iteration 12/13): the light band is
    47 of 102 endpoints and its own weights bought dns+ntp, so it contributed ZERO web-tier
    edges no matter how well-shaped each persona was:

        generic-endpoint->dns-resolver  source=69    twin=207   3x too high
        generic-endpoint->web-tier      source=298   twin=134   2x too low

    Role-to-role, and since GAP-C17's sink exists the destination side is TWO-BRANCH: a local
    roled destination is itself, an external one is `SINK_ROLE`. The twin can now place both,
    the second as a fan-out at the sink rather than as a named peer -- which is the whole
    point of giving it an internet edge. `allocate_budget` then proportions the two against
    each other with no special case: the sink is just the largest entry in the Counter.

    Both branches require the destination to be ROLED, which keeps the histogram a role-to-role
    census on both sides. Counting unroled external peers in the sink bucket while unroled
    local ones stay excluded would tilt the proportion toward the sink by an artifact of role
    coverage rather than by anything the network did. Measured on this source, the resulting
    external share per role -- 0.800 `generic-endpoint`, 0.723 `corp-workstation`, 0.528
    `dns-resolver` -- lands within ~0.02 of the same shares measured directly off the edge
    table (0.804 / 0.733 / 0.548); admitting unroled external peers overshoots them by ~0.06.

    Superseded here (`3dedba8`): local-destination-only was right while the twin had nowhere
    external to talk, since the target `generic-endpoint->web-tier=298` is 295 external and 3
    local, and chasing it drove the twin to 225 local web-tier edges against a source with 3.
    Those 295 are now the sink's, which is where they belonged all along.
    """
    ents = pit.get("ir_entity") or []
    role_of = {e["entity_key"]: e.get("role") for e in ents}
    is_local = {e["entity_key"]: (e.get("locality") == "local") for e in ents}
    out: dict[str, Counter] = defaultdict(Counter)
    for ed in pit.get("ir_edge") or []:
        src, dst = role_of.get(ed.get("src_key")), role_of.get(ed.get("dst_key"))
        if not (src and dst):
            continue
        if is_local.get(ed.get("dst_key")):
            out[src][dst] += 1
        else:
            out[src][SINK_ROLE] += 1
    return out


def allocate_budget(budget: int, targets: Counter) -> Counter:
    """Split `budget` emit slots across destination roles in `targets`' proportions.

    Largest-remainder, so the allocation sums to exactly `budget` and the biggest share
    cannot be rounded away -- the failure that matters here is dropping the DOMINANT peer,
    which is precisely what a per-persona ranking did to `web-tier` (298 -> 134).
    """
    total = sum(targets.values())
    if budget <= 0 or total <= 0:
        return Counter()
    exact = {r: budget * n / total for r, n in targets.items()}
    alloc = Counter({r: int(v) for r, v in exact.items()})
    remaining = budget - sum(alloc.values())
    # Ties broken by target size so a deterministic cast stays deterministic.
    for role, _frac in sorted(exact.items(), key=lambda kv: (-(kv[1] - int(kv[1])), -targets[kv[0]], kv[0])):
        if remaining <= 0:
            break
        alloc[role] += 1
        remaining -= 1
    return +alloc


#: Suffix of a group's LOCAL-BEARING persona variant. The unsuffixed `cast-<group>` is the
#: EXTERNAL-ONLY one, and that asymmetry is deliberate in both directions: the plain name stays
#: the safe fallback target for a band whose own persona was never synthesized
#: (`cli.cmd_cast`, `scripts/install_cast_as_twin.py::_persona_for`), and the host that carries
#: local conversation is the one that has to say so.
LOCAL_VARIANT_SUFFIX = "-local"

#: Suffix of a group's CHATTER-ONLY variant: a host whose entire local presence is link-local
#: discovery (mDNS/LLMNR/SSDP/NBNS/DHCP) and which has no local peer at all. A real population
#: this size cannot be ignored -- 21 of this source's 122 twin-deployable hosts are exactly
#: that, 15 of them `generic-endpoint` -- and it is 19 of the 35 hosts in the source's own
#: single-local-edge bucket, i.e. most of the shape `fan_out_degree_local` is measured on.
CHATTER_VARIANT_SUFFIX = "-chatter"


def _round_half_up(x: float) -> int:
    """`round()` is banker's rounding — `round(0.5) == 0`, `round(1.5) == 2` — so two group
    sizes that should behave the same way don't. A cast is a deterministic artifact compared
    against its own previous run, so the tie has to break the same way every time regardless
    of parity."""
    return int(x + 0.5)


def local_population(pit: dict, bands: Optional[dict] = None) -> dict[str, dict]:
    """`{role_or_role-band: {hosts, bearers, rows, share, degree}}` — how the source spreads a
    group's LOCAL conversation across its own population.

    This is the measurement `allocate_budget` cannot make, and its absence is what bounded two
    fingerprint axes at once (`docs/JOURNAL_corpapcn_fidelity.md`, iteration 16). A budget is
    per HOST and integral, so a group whose local share is 21% of a budget of 4 allocates
    `round(0.84) == 1` local row to **every** host — the smallest non-zero allocation is one, so
    the twin acquires a floor of ~1 local edge per host that no proportion can go below.

    The source does not look like that. Measured on CorpAPCN, `generic-endpoint`:

        hosts                 103
        with any local edge     30      (median local degree is **0**)
        local edge rows         83      (2.77 per BEARER, not 0.81 per host)

    So local-versus-external has to be allocated across the POPULATION — most hosts entirely
    external, a minority carrying several local rows each — rather than inside each host, where
    integer rounding turns a minority behaviour into a universal one.

    Two numbers per group, both read off the source:

        share    bearers / hosts        — what fraction of the group talks locally at all
        degree   rows / bearers         — how much local conversation one bearer carries

    LOCAL roled sources with LOCAL roled destinations, on both sides. Same filter
    `emit_budgets` and `activity_bands` already apply, and for the same reason: a group's
    persona describes what its hosts IN THIS TWIN do, and 233 of this source's 356 roled
    entities are internet peers the twin never deploys. (`role_edge_targets` deliberately does
    NOT filter its source side — it answers a different question, "where did this ROLE's
    conversation go", and it is left exactly as it is.)
    """
    ents = pit.get("ir_entity") or []
    band_of = {e["entity_key"]: (bands or {}).get(e["entity_key"], "") for e in ents}
    local_roled = {e["entity_key"] for e in ents
                   if e.get("role") and e.get("locality") == "local"}
    # A local destination the twin cannot PLACE -- a multicast group, a broadcast address, a
    # link-local address. `compiler.py` uses exactly this test to keep them out of the node
    # roster ("49 local entities were observed on no provisionable network"), and the persona
    # side already has a vocabulary for them: `_GROUP_PORTS` resolves such an emit to the
    # reserved `multicast`/`broadcast` peer, which is a wire address rather than a host.
    unplaced_local = {e["entity_key"] for e in ents
                      if e.get("locality") == "local" and not e.get("segment")}
    rows: Counter = Counter()
    chatter: Counter = Counter()
    for ed in pit.get("ir_edge") or []:
        if ed.get("src_key") not in local_roled:
            continue
        if ed.get("dst_key") in local_roled:
            rows[ed["src_key"]] += 1
        elif ed.get("dst_key") in unplaced_local:
            chatter[ed["src_key"]] += 1

    groups: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for e in ents:
        if e["entity_key"] not in local_roled:
            continue
        b = band_of.get(e["entity_key"], "")
        groups[f"{e['role']}-{b}" if b else e["role"]].append(
            (rows.get(e["entity_key"], 0), chatter.get(e["entity_key"], 0)))

    out: dict[str, dict] = {}
    for group in sorted(groups):
        degs = groups[group]
        bearers = [r for r, _c in degs if r > 0]
        # DISJOINT from `bearers` by construction, because the two variants are alternatives:
        # a host that talks to a local peer is described by the local-bearing persona whether
        # or not it also chatters. This counts only the hosts whose local presence is chatter
        # and NOTHING else -- the ones the twin currently gives no local edge at all.
        chatterers = sum(1 for r, c in degs if r == 0 and c > 0)
        out[group] = {
            "hosts": len(degs), "bearers": len(bearers), "rows": sum(bearers),
            "share": len(bearers) / len(degs) if degs else 0.0,
            "chatter": chatterers,
            "chatter_share": chatterers / len(degs) if degs else 0.0,
            # Floor of 1 on a group that HAS bearers: a bearer with no local row is not a
            # bearer, so a mean that rounds to zero would silently empty the local side.
            "degree": max(1, _round_half_up(sum(bearers) / len(bearers))) if bearers else 0,
        }
    return out


def bearer_count(share: float, hosts: int) -> int:
    """How many of a node group's `hosts` carry the local-bearing variant.

    Rounded, not floored: a group of 3 hosts at a 29% bearer share is one bearer, and flooring
    would give a twin whose small segments are silently all-external. Clamped to `hosts` so a
    share of exactly 1.0 leaves nothing for the external-only variant to claim — the
    double-claim rule (axRange permits one persona instance per host) is upheld structurally by
    partitioning an ordered list, never by two independent selections agreeing.
    """
    if share <= 0 or hosts <= 0:
        return 0
    return max(1, min(hosts, _round_half_up(share * hosts)))


def select_bearers(instances: list[str], count: int) -> list[str]:
    """The `count` members of `instances` that carry local conversation — evenly spaced.

    Deterministic by CONSTRUCTION rather than by care: an arithmetic stride over a caller-sorted
    list, with no set iteration and no hashing anywhere in it (`LES-002`; the gates in
    `scripts/verify_pipeline_gates.sh` assert a cast is byte-identical across runs, and a set
    ordering that happened to be stable in one process is exactly the failure they exist to
    catch).

    Spaced rather than taken from the front, because a node group's instances are enumerated
    segment by segment: `instances[:count]` would put every locally-talking host of a role on
    the first one or two segments, which is a topology the source does not have and which the
    conduit census would then describe.
    """
    n = len(instances)
    if count <= 0 or n == 0:
        return []
    if count >= n:
        return list(instances)
    return [instances[(i * n) // count] for i in range(count)]


def _catalog_rank(role: str) -> int:
    """Where `role` sits in `ROLE_CATALOG`'s declaration order — earlier is more specific.

    `catalog/roles.py` sorts the file most-specific-first (`-len(requires)`, then `-len(dials)`)
    with a STABLE sort, so a role's index is "how much evidence its strongest rule demands, then
    where its author put it". First index wins for a role with several rows, which is the same
    rule `_rule_for` and `match_role` already apply.

    A role with no row at all — the synthetic `internet-sink-*` set, held out of `ROLE_CATALOG`
    by construction so no evidence can name one — sorts last, deterministically, rather than
    raising: it can legitimately appear in a vote if a future PIT carries one.
    """
    for i, rule in enumerate(ROLE_CATALOG):
        if rule.role == role:
            return i
    return len(ROLE_CATALOG)


def _resolve_serves(port: int, votes: Counter) -> str:
    """Which role answers `port` in this twin, from the observed listen census.

    Most votes wins. **A TIE is broken by the catalog's DECLARATION ORDER, never by row order**
    (`docs/WORK_ORDER_reference_ingest.md` §7.2, `LES-136`) — and the tie is real, not
    hypothetical: measured on the CorpAPCN PIT, port 389 draws `dns-resolver: 2`,
    `domain-controller: 2`, `file-server: 1`, and 445 draws 2-1-1.

    What it replaced, and why the replacement is in the mechanism rather than in the content:
    `Counter.most_common` breaks a tie on **insertion order**, which here is the order
    `pit["ir_entity"]` came back from DuckDB. So the peer every LDAP emit in the twin aimed at
    was decided by row order — `dns-resolver` won 389, and a cast twin's domain controller was
    never dialled for LDAP at all. Pinning `389/tcp` at the DC in the catalog would fix that one
    port and leave every other contended port (445 today, and whatever a wider capture adds)
    resolving by row order exactly as before; that is content papering over a mechanism, and the
    mechanism is what is wrong.

    Declaration order is the right tiebreak rather than merely a deterministic one: the catalog
    is already ordered most-specific-first, so "the role whose rule demanded the most evidence"
    wins a tie — `domain-controller` (88+389 jointly) over `dns-resolver` (53/udp alone). Role
    NAME is the final key so the order is total even between two rows of equal specificity that
    the catalog does not distinguish.
    """
    return min(votes.items(), key=lambda kv: (-kv[1], _catalog_rank(kv[0]), kv[0]))[0]


def _compose_emits(*, group: str, ranked: list, quota: Counter, budget: int,
                   serves: dict, gated: bool, sink_rows: int,
                   promote: Optional[str] = None) -> tuple[list[dict], int]:
    """One variant's emit list, and the number of edge ROWS it puts on the wire.

    Lifted out of `synthesize_personas` unchanged in behaviour so that one group can be spent
    several ways -- with a local quota, with none, with its link-local chatter promoted -- from
    the same ranked port list. `quota` is the LOCAL allocation only and `sink_rows` is what the
    caller has left for the sink, where previously the sink was just another entry in the quota
    Counter and the split was implicit.

    `promote` moves one port-spec to the front of the ranking. It exists for the chatter
    variant and nothing else: a group port carries no proto weight (its destination is a wire
    address, so `proto_weights` -- which counts ROLE-to-role edges -- can never score it), so
    it always ranks below every weighted protocol and is dropped the moment the budget's rows
    are spent. That is why the twin has 9 hosts in the source's 53-host single-local-edge
    bucket: it drops the one emit those hosts are made of.
    """
    if promote:
        ranked = ([kv for kv in ranked if kv[0] == promote]
                  + [kv for kv in ranked if kv[0] != promote])
    emits: list[dict] = []
    seen_ports: set = set()
    sink_left = sink_fanout_buckets(sink_rows)
    quota = +Counter(quota)
    rows = 0
    for port_proto, _n in ranked:
        if rows >= budget:
            break
        if port_proto in seen_ports:
            continue
        port, _, transport = port_proto.partition("/")
        pn = int(port)
        peer = _GROUP_PORTS.get(pn) or serves.get(pn)
        scope, weight = None, 1
        if pn not in _GROUP_PORTS and (peer is None or peer == group
                                       or (gated and quota.get(peer, 0) <= 0)):
            # Three ways a dialled port has no LOCAL home: nothing in this twin answers on
            # it (19 distinct port-specs on this source -- 138/udp, 5228/tcp, 8883/tcp,
            # 873/tcp, 2049/tcp and more, every one of them silently dropped before the
            # sink existed), the only answerer is this role itself, or the local peer's
            # share is already spent -- which, for the external-only variant, is every
            # peer, since its quota is empty by construction.
            #
            # The third case is what carries the heavy protocols. `443/tcp` resolves to a
            # local `web-tier`, so without it `ssl` would still be dropped after ranking
            # first: the source's 295 external web-tier edges buy no local quota, and the
            # port would be skipped rather than sent outbound.
            #
            # A multicast/broadcast port is deliberately NOT redirected: its peer is a wire
            # address on the local segment, which is a real local fact and not an
            # unsatisfied outbound one.
            if not sink_left:
                seen_ports.add(port_proto)
                continue
            weight = sink_left.pop(0)
            peer, scope = sink_sub_role(weight), "all"
        elif gated and pn not in _GROUP_PORTS:
            # A quota exists for this role: honour it, and skip a candidate whose peer is
            # already fully served. Falls through to plain ranking when the source shows this
            # role no role-to-role edges at all (nothing to proportion against).
            if quota.get(peer, 0) <= 0:
                continue
            quota[peer] -= 1
        # A GROUP PORT bypasses the quota entirely, and that is a fix rather than an
        # exemption. `multicast`/`broadcast` are wire addresses, so they can never BE a
        # quota key -- `role_edge_targets` only ever counts roles -- which made
        # `quota.get(peer, 0) <= 0` permanently true for them and skipped every one.
        # Link-local discovery is real observed traffic that costs a role no peer, so it is
        # spent from the budget's ROW count and nothing else.
        seen_ports.add(port_proto)
        rows += weight
        emit = {
            "proto": _PORT_PROTO.get(pn, transport or "tcp"),
            "ports": [pn], "peer_role": peer,
            "transport": transport or "tcp", "direction": "EW",
            # `optional`, always. Every peer here was resolved from THIS twin's own listen
            # census, so it exists by construction -- but axRange's PSN-090 requires any
            # non-optional peer to appear in `requires[]`, and declaring hard requires is
            # exactly what made a cast traffic profile unappliable to a twin missing one of
            # them (GAP-C5). "Talk to it if present" is both what satisfies the rule and
            # what is actually true of a synthesized persona.
            "optional": True,
            # `cadence` and `volume` are filled in by the caller: both need the group's
            # final row count, which is not known until every emit has been placed.
        }
        if scope:
            # Only ever set on a sink emit. Left ABSENT elsewhere rather than written as
            # the `one` default, so a diff of two casts shows fan-out where it actually is.
            emit["peer_scope"] = scope
        emits.append(emit)
    return emits, rows


def synthesize_personas(pit: dict, *, window_s: int = 60,
                        image_of: Optional[dict] = None,
                        chatter: bool = True,
                        domain: Optional[dict] = None) -> dict[str, dict]:
    """`{persona_id: persona document}` — one per role that has dial evidence.

    A role whose members were never seen dialling anything gets NO persona rather than an empty
    one: an empty persona is a node that deploys and does nothing, which is indistinguishable
    downstream from a broken one.

    `chatter` switches the CHATTER variant off (`aximprint cast --no-chatter`). Default ON, so
    the cast is unchanged by the option's existence. It exists because iteration 16 shipped two
    changes at once -- the population allocator and the chatter variant -- and moved five
    fingerprint axes in both directions, which makes neither change attributable:
    `fan_out_degree_local` 0.572 -> 0.162 (much better than projected) while
    `role_edges_local` 0.618 -> 0.742 and `external_dst_edge_share` 0.8054 -> 0.6653 (both
    worse, both away from the source). Running the allocator alone is the only way to read
    which half owns which axis. The `-local` variants are NOT switchable: they are the
    allocator, and the allocator is what this measures against.
    """
    ents = pit["ir_entity"]
    profiles = {p["entity_key"]: p for p in pit.get("ir_traffic_profile", [])}

    # Which role serves which port, in THIS twin — the peer resolution table. Built from the
    # observed listen census, so an emit can only ever point at a role that actually answers.
    serves_votes: dict[int, Counter] = defaultdict(Counter)
    for e in ents:
        if not e.get("role"):
            continue
        for p in json.loads(e.get("listen_ports") or "[]"):
            pn = int(p.split("/")[0])
            if pn >= _EPHEMERAL_FLOOR:
                continue
            # Count, do not first-wins: several roles may be observed listening on one port
            # (a DC and a file server both answer 445), and taking whichever entity happened
            # to sort first produced emits aimed at the wrong role — `smb -> dns-resolver`.
            serves_votes[pn][e["role"]] += 1

    serves: dict[int, str] = {p: _resolve_serves(p, v) for p, v in serves_votes.items()}

    bands = activity_bands(pit)
    dial_counts: dict[str, Counter] = defaultdict(Counter)
    byte_p50: dict[str, list] = defaultdict(list)
    flow_p50: dict[str, list] = defaultdict(list)
    for e in ents:
        base_role = e.get("role")
        # LOCAL members only, for the same reason every other census here is
        # (`3dedba8`): a persona for role R describes what R's hosts IN THIS TWIN do, and 233
        # of this source's 356 roled entities are internet peers the twin will never deploy.
        #
        # Not optional once `activity_bands` is locality-filtered, and the coupling is worth
        # spelling out because it inverts the sign of the fix. An external entity has no band
        # any more, so `.get(key, "")` files every one of them under its role's BASE group --
        # and measured on this source that turned the base `generic-endpoint` group's mean
        # per-window bytes from 11,622 into 85,726,890 (a factor of 7,375, `low` -> `bulk`)
        # on the strength of 15 external hosts, which would then have driven all 102 twin
        # endpoints at 64 MiB a fire. `_cadence_for`'s own docstring is the standing warning
        # here: a twin that floods its own sensor is not a faithful twin.
        if not base_role or e.get("locality") != "local":
            continue
        # Keyed on (role, band), so a heavy hitter's persona is derived from HEAVY hosts'
        # observations rather than from its role's mean. This is the whole point of banding:
        # without it every band would be driven at the same rate and the split would be cosmetic.
        b = bands.get(e["entity_key"], "")
        role = f"{base_role}-{b}" if b else base_role
        for p in json.loads(e.get("dial_ports") or "[]"):
            if int(p.split("/")[0]) < _EPHEMERAL_FLOOR:
                dial_counts[role][p] += 1
        tp = profiles.get(e["entity_key"])
        if tp:
            byte_p50[role].append(_p50(tp.get("bytes_per_window_q")))
            flow_p50[role].append(_p50(tp.get("flows_per_window_q")))

    budgets = emit_budgets(pit, bands)
    weights = proto_weights(pit, bands)
    edge_targets = role_edge_targets(pit)

    population = local_population(pit, bands)
    flow_rates = emit_flow_rates(pit, bands)

    out: dict[str, dict] = {}
    _rates_all, sink_fan = _flow_evidence(pit, bands)
    for group, ports in sorted(dial_counts.items()):
        evidence = _evidence_persona(group, flow_rates, sink_fan, image_of, domain)
        if evidence is not None:
            if evidence:
                out[f"cast-{group}"] = evidence
            continue
        # How many emits this group's observed edge-row count supports. Replaces a fixed
        # `most_common(12)`, which over-served `generic-endpoint` (8 rows/host vs the
        # source's 3) and under-served `corp-workstation` (5 vs 16) simultaneously.
        budget = budgets.get(group, 1)
        # Rank candidate ports by how much of THIS group's observed conversation the port's
        # protocol actually carries, falling back to dial frequency for anything the edge
        # table cannot weight. `most_common` order is preserved as the tiebreak, so a group
        # with no usable weights behaves exactly as before.
        wt = weights.get(group) or Counter()
        ranked = sorted(
            ports.most_common(),
            key=lambda kv: (-observed_weight(wt, int(kv[0].partition("/")[0])), -kv[1]),
        )
        # Spend the budget across DESTINATION ROLES in the source's own proportions, not
        # purely by port weight. A role edge is `sum(hosts x emits at that role)`, so the
        # most numerous band decides the histogram: ranking alone left the light band (47 of
        # 102 endpoints) buying dns+ntp and contributing zero web-tier edges, against a
        # source whose heaviest edge IS generic-endpoint->web-tier (GAP-C21).
        base_role = group
        for suffix in ("-heavy", "-light"):
            if base_role.endswith(suffix):
                base_role = base_role[: -len(suffix)]
                break
        targets = edge_targets.get(base_role) or Counter()
        # Gated on `targets`, not on the quota. A role whose entire observed conversation left
        # the network has an EMPTY local quota, and the old `if quota:` test read that as "no
        # proportions to honour" and fell through to plain ranking -- manufacturing exactly the
        # local edges the sink exists to stop. Measured: `web-tier` has 0 local role-to-role
        # edges against 226 external ones.
        gated = bool(targets)
        local_targets = Counter({r: n for r, n in targets.items() if r != SINK_ROLE})

        # What this group's own dialled ports can actually reach LOCALLY, per destination role.
        # A quota slot at a role no port of this group resolves to is unspendable, and before
        # this it was simply LOST -- the loop ran out of candidates and the persona emitted
        # fewer rows than its budget (the journal's "its ports run out before its budget does",
        # `corp-workstation` 16 budgeted / 8 emitted). Capping the allocation at what the ports
        # can carry and handing the remainder to the SINK conserves the budget instead, which
        # is what keeps `external_dst_edge_share` where the source put it -- and it is the same
        # reading the port loop already applies one level down: a conversation this twin cannot
        # place locally is one that left the network.
        capacity: Counter = Counter()
        for port_proto, _n in ranked:
            pn = int(port_proto.partition("/")[0])
            if pn in _GROUP_PORTS:
                continue
            peer = serves.get(pn)
            if peer and peer != group and peer in local_targets:
                capacity[peer] += 1

        # POPULATION allocation (`local_population`). The local share is spent across the
        # group's HOSTS -- a minority carrying `degree` local rows each, the rest entirely
        # external -- rather than inside every host, where `round(budget x share)` bottoms out
        # at one and gives the twin a floor of ~1 local edge per host that the source does not
        # have (its `generic-endpoint` median local degree is 0).
        pop = population.get(group) or {}
        degree = min(budget, int(pop.get("degree", 0) or 0))
        # A role the source shows NO outbound conversation for gets no sink rows, ever.
        # Spilling an unspendable LOCAL quota to the sink is right when the source did leave
        # the network -- it is the same reading the port loop already applies -- but for
        # `hypervisor` and `log-shipper`, whose every observed edge stayed inside, it would
        # invent outbound traffic their source counterparts never carried.
        outbound = targets.get(SINK_ROLE, 0) > 0

        def _sink(rows: int, _outbound=outbound) -> int:
            return max(0, rows) if _outbound else 0

        # (suffix, local quota, rows left for the sink, port to promote)
        variants: list[tuple[str, Counter, int, Optional[str]]] = [
            ("", Counter(), _sink(budget), None)]
        # The chatter variant: one link-local emit, the rest of the budget outbound. Promoted
        # rather than merely allowed, because a group port cannot win a slot on rank (see
        # `_compose_emits`) -- and ONE, because the population it describes is the host whose
        # entire local presence is that single discovery conversation.
        top_group_port = next((pp for pp, _n in ranked
                               if int(pp.partition("/")[0]) in _GROUP_PORTS), None)
        if chatter and top_group_port and (pop.get("chatter_share") or 0) > 0:
            variants.append((CHATTER_VARIANT_SUFFIX, Counter(), _sink(budget - 1),
                             top_group_port))
        if degree and capacity and gated:
            local = allocate_budget(degree, local_targets)
            local = +Counter({r: min(n, capacity[r]) for r, n in local.items()})
            if local:
                variants.append((LOCAL_VARIANT_SUFFIX, local,
                                 _sink(budget - sum(local.values())), None))

        base_emits: Optional[list] = None
        for suffix, quota, sink_rows, promote in variants:
            emits, rows = _compose_emits(group=group, ranked=ranked, quota=quota,
                                         budget=budget, serves=serves, gated=gated,
                                         sink_rows=sink_rows, promote=promote)
            if not emits:
                continue
            if suffix == "":
                # A COPY, taken before `cadence`/`volume` are written below. Comparing against
                # the live list would compare a decorated emit to a bare one and never match,
                # so every group would ship a variant identical to its base and a partition
                # that means nothing (found by mutation-testing this very check).
                base_emits = [dict(e) for e in emits]
            elif emits == base_emits:
                # A variant that composes to the base persona is not a variant. Dropped here
                # rather than left to be assigned, so a group whose ports cannot express the
                # split does not ship two identical documents and a partition that means
                # nothing (`network-device`, whose one port IS its chatter).
                continue
            # RATE, over the rows this VARIANT actually put on the wire.
            #
            # The role's observed byte rate is shared across its emits, not repeated per emit:
            # a host seen moving 800 KB/s in total does not move 800 KB/s on each of four
            # ports. The denominator therefore has to be the number of EDGE ROWS emitted --
            # which is why it is computed here rather than inside the loop, since a
            # `peer_scope: all` emit contributes its whole fan-out and the total is not known
            # until the last one is placed.
            #
            # It used to be `min(len(ports), budget)`, whose comment already CLAIMED to be the
            # row count. That was true only while every emit was worth exactly one row. Our own
            # sink emits broke the identity -- rows are now the sum of the fan-out weights and
            # exceed `len(ports)` -- so the twin over-offered by the ratio between them:
            # measured `dns-resolver-heavy` 2.43x, `domain-controller` 2.33x,
            # `monitoring-collector` 2.00x. A fan-out emit is still not divided a second time:
            # this is the rate ONE row carries, and `peer_scope: all` sends it to each host of
            # the sub-role, so a weight-4 emit moves exactly the four rows' worth of the
            # observed rate that those four rows represent.
            #
            # PER VARIANT, and that is what keeps the twin's offered rate unchanged by the
            # split: both variants of a group spend the same `mean_bytes`, so a host offers its
            # role's observed rate whether it talks locally or not.
            mean_bytes = sum(byte_p50[group]) / max(1, len(byte_p50[group]))
            mean_flows = sum(flow_p50[group]) / max(1, len(flow_p50[group]))
            tier = _volume_for(mean_bytes / max(1.0, mean_flows))
            per_row_rate = (mean_bytes / window_s) / max(1, rows)
            cadence = _cadence_for(tier, per_row_rate)
            img = _image_for(group, image_of)
            os_family = "windows" if "win" in img else "linux"
            drive = drive_for(os_family, emits, group, domain)
            for emit in emits:
                # PER EMIT where the edge table observed it (see `emit_flow_rates`); the group
                # cadence only where it did not. A command fire's bytes are the protocol's own,
                # so its tier buys messages alone and starts at `low`; a scripted fire also
                # spends the tier's bytes, so it keeps the group's byte tier as its floor.
                spec = f"{emit['ports'][0]}/{emit['transport']}"
                peer = SINK_ROLE if emit.get("peer_scope") == "all" else emit["peer_role"]
                rate = flow_rates.get((group, spec, peer))
                if rate:
                    fanout = int(emit["peer_role"].rsplit("-", 1)[-1]) \
                        if emit.get("peer_scope") == "all" else 1
                    emit["cadence"], emit["volume"] = pace_for(
                        rate, peers=fanout, min_tier="low" if drive == "command" else tier)
                else:
                    emit["cadence"], emit["volume"] = cadence, tier
            if drive == "command" and os_family == "linux":
                # ICMP echo to the LOCAL peers this variant already talks to, where the edge
                # table saw this group ping them. The port-driven composition above cannot
                # produce it (no port, no dial census), and only `command` can send it (`ping`;
                # a scripted fire is a socket at a port). pace-test pings its web tier 8x a
                # minute per client; without this the cast's protocol mix lacked it entirely.
                talked_to = {e["peer_role"] for e in emits if not e.get("peer_scope")}
                for peer in sorted(talked_to):
                    rate = flow_rates.get((group, "icmp", peer))
                    if rate:
                        c, v = pace_for(rate)
                        emits.append({"proto": "icmp", "peer_role": peer, "direction": "EW",
                                      "optional": True, "cadence": c, "volume": v})
            pid = f"cast-{group}{suffix}"
            out[pid] = engine_persona({"persona": {
                "id": pid,
                "os_family": os_family,
                # Never `real-service`: a synthesized persona exists to EMIT, and `real-service`
                # asserts a daemon the twin was never told to install, which is how six roles
                # ended up invisible in their own capture (GAP-C6). `command` where every emit
                # has a real client tool (see `COMMAND_PROTO_PACKAGES`), else `scripted`.
                "drive": drive,
                "emits": emits,
                # Deliberately empty. Every peer here was resolved from this twin's own listen
                # census, so it exists by construction; declaring hard requires would only
                # re-open GAP-C5 for no gain.
                "requires": [],
                "knobs": {"intensity": 1.0, "schedule": "24x7", "seed_jitter": True},
            }}, group, domain)
    inbound = internet_client_persona(pit, serves)
    if inbound:
        out[INTERNET_CLIENT_PERSONA] = inbound
    return out


def _image_for(group: str, image_of: Optional[dict]) -> str:
    """The image a persona group's hosts run. `image_of` is keyed by ROLE; a band group carries
    a `-heavy`/`-light` suffix the role does not (new-corp-v3, 2026-11-29: the heavy Windows
    workstations' personas fell back to `linux` and tfc refused the profile)."""
    image_of = image_of or {}
    if group in image_of:
        return image_of[group]
    for suffix in ("-heavy", "-light"):
        if group.endswith(suffix):
            return image_of.get(group[: -len(suffix)], "")
    return ""


def _evidence_persona(group: str, rates: dict, sink_fan: dict,
                      image_of: Optional[dict],
                      domain: Optional[dict] = None) -> Optional[dict]:
    """A persona composed straight from what the group was OBSERVED doing, or `None` when the
    edge table has no paced evidence for it (the budget/quota composer then runs as before).

    One emit per observed `(port, peer)` -- a local role, or the internet sink -- each paced at
    its own observed rate (`pace_for`). The budget composer below exists to match CorpAPCN's
    edge-ROW statistics when rates were unknowable; with exact per-conversation flow counts it
    loses real conversations instead: it keeps ONE emit per port, so a host that dials 443 both
    to the data-centre web tier and to the internet kept only one of them (measured on
    `tier-test`, 2026-11-20, where all north-south traffic vanished from the cast). A sink emit
    fans out to the largest sink sub-group not exceeding the observed distinct external peers
    per host, and divides the rate across them.
    """
    keys = sorted((k for k in rates if k[0] == group), key=lambda k: (-rates[k], k[1], k[2]))
    if not keys:
        return None
    emits = []
    for _g, spec, peer in keys:
        if spec == "icmp":
            continue                                  # added below, command clients only
        port, _, transport = spec.partition("/")
        pn = int(port)
        emit = {"proto": _PORT_PROTO.get(pn, transport or "tcp"), "ports": [pn],
                "transport": transport or "tcp", "direction": "NS" if peer == SINK_ROLE else "EW",
                "optional": True}
        fanout = 1
        if peer == SINK_ROLE:
            seen = sink_fan.get((group, spec), 1.0)
            fanout = max([b for b in sorted(SINK_BUCKETS) if b <= max(1, round(seen))] or [1])
            emit.update(peer_role=sink_sub_role(fanout), peer_scope="all")
        else:
            emit["peer_role"] = peer
        if (below_persona_floor(rates[(group, spec, peer)], peers=fanout)
                and not is_directory_dial(peer, pn, transport or "tcp", domain)
                and not is_resolver_chain(group, peer, pn)):
            continue
        emit["cadence"], emit["volume"] = pace_for(rates[(group, spec, peer)], peers=fanout)
        emits.append(emit)
    img = _image_for(group, image_of)
    os_family = "windows" if "win" in img else "linux"
    drive = drive_for(os_family, emits, group, domain)
    if drive == "command" and os_family == "linux":
        for _g, spec, peer in keys:
            if spec == "icmp" and peer != SINK_ROLE:
                c, v = pace_for(rates[(group, spec, peer)])
                emits.append({"proto": "icmp", "peer_role": peer, "direction": "EW",
                              "optional": True, "cadence": c, "volume": v})
    if not emits:
        # Observed, but only OS background: no persona at all, NOT the budget composer (which
        # would re-add the same sparse conversations at its own cadence).
        return {}
    return engine_persona({"persona": {
        "id": f"cast-{group}", "os_family": os_family, "drive": drive, "emits": emits,
        "requires": [],
        "knobs": {"intensity": 1.0, "schedule": "24x7", "seed_jitter": True},
    }}, group, domain)


#: The persona that plays the internet's CLIENTS, run on an internet-sink host.
INTERNET_CLIENT_PERSONA = "cast-internet-client"


def internet_client_persona(pit: dict, serves: dict) -> Optional[dict]:
    """Inbound north-south traffic: external peers that OPENED conversations to local services.

    The sink stands in for the internet as a responder only, so a cast reproduced outbound
    traffic and dropped inbound entirely -- measured on `tier-test` (2026-11-20), where an
    internet client browses the DMZ web server every few seconds and the cast had nothing that
    could start a flow from outside. This persona is that initiator: one emit per (local role,
    port) external entities were seen dialling, paced at the observed total rate (it runs on ONE
    sink host, `cli.py` assigns it), `drive: command` when every protocol has a real tool.
    """
    from aximprint.synth.services import app_token, edge_tokens

    pit_row = (pit.get("ir_pit") or [{}])[0]
    span = float((pit_row.get("observed_to") or 0) - (pit_row.get("observed_from") or 0))
    if span <= 0:
        return None
    ents = {e["entity_key"]: e for e in pit.get("ir_entity") or []}
    flows: Counter = Counter()
    for ed in pit.get("ir_edge") or []:
        src, dst = ents.get(ed.get("src_key")), ents.get(ed.get("dst_key"))
        if not src or not dst or src.get("locality") == "local":
            continue
        if dst.get("locality") != "local" or not dst.get("role"):
            continue
        tokens = edge_tokens(ed.get("proto"))
        for spec in json.loads(dst.get("listen_ports") or "[]"):
            port, _, transport = spec.partition("/")
            pn = int(port)
            if pn >= _EPHEMERAL_FLOOR:
                continue
            # The destination's OWN role, not the port's majority server (`serves`): with a
            # role per segment there are several 443 servers, and the one the internet reached
            # is the one it reached.
            tok = app_token(pn, transport or "tcp")
            wanted = _wanted_tokens(pn, tok)
            if tok and wanted & tokens:
                flows[(dst["role"], pn, transport or "tcp")] += int(ed.get("flows") or 0)
    if not flows:
        return None
    emits = []
    for (role, pn, transport), n in sorted(flows.items()):
        cadence, volume = pace_for(n / span)
        emits.append({"proto": _PORT_PROTO.get(pn, transport), "ports": [pn], "peer_role": role,
                      "transport": transport, "direction": "NS", "optional": True,
                      "cadence": cadence, "volume": volume})
    return engine_persona({"persona": {
        "id": INTERNET_CLIENT_PERSONA, "os_family": "linux", "drive": "command", "emits": emits,
        "requires": [],
        "knobs": {"intensity": 1.0, "schedule": "24x7", "seed_jitter": True},
    }}, INTERNET_CLIENT_PERSONA, None)


def node_instances(node: dict) -> list[str]:
    """The node ids axRange will actually deploy for one twin-config node group.

    A `count: N` group fans out to `<name>01..<name>0N`; a `count: 1` group (or one with no
    `count:` at all) keeps its BARE name. That asymmetry is the whole trap — half the groups
    look like they need no expansion, so a rule that always appends an index is as wrong as one
    that never does.

    Verified against axRange's own expander rather than inferred: on the corpapcn twin this
    reproduces all 138 instance ids exactly, including `corp-workstation-10-80-2` (count 3) ->
    `...-201/-202/-203`, `corp-workstation-10-80-48` (count 1) -> unchanged, and
    `internet-sink-2` -> `internet-sink-201`/`-202`.

    Lives here rather than only in `scripts/install_cast_as_twin.py` because BOTH now need it
    and they must agree exactly: the installer validates every emitted assignment against the
    instance set it derives, so two copies of this rule drifting apart would fail a cast at
    install time with "is not a host in target twin" — after the previous twin is already
    destroyed. One rule, imported by both.
    """
    name = str(node["name"])
    count = int(node.get("count", 1) or 1)
    return [name] if count <= 1 else [f"{name}{i:02d}" for i in range(1, count + 1)]


def _group_of(node: dict) -> tuple[str, str]:
    """`(base_role, group)` for one twin-config node — the band read back off its NAME.

    `compiler.py` puts the band INTO the node name (`generic-endpoint-heavy-10-80-2`) precisely
    so a heavy hitter is visible as such in the twin config rather than hidden inside a count,
    and that is the only place the band survives into the deployable documents.
    """
    role = str(node.get("role") or "")
    name = str(node.get("name") or "")
    for band in ("heavy", "light"):
        if f"-{band}-" in name or name.endswith(f"-{band}"):
            return role, f"{role}-{band}"
    return role, role


def plan_assignments(nodes: list[dict], personas: dict[str, dict],
                     population: dict[str, dict],
                     assignments: list[dict]) -> list[dict]:
    """Re-point a cast's traffic assignments at the twin's own nodes, splitting each group's
    hosts between its LOCAL-BEARING and EXTERNAL-ONLY persona variants.

    The split is what makes `local_population`'s measurement expressible at all. A persona is
    one document applied to many hosts, so "29% of this role talks locally" cannot be said
    inside a persona -- only by giving 29% of the role's hosts a different one. axRange's
    traffic profile can already say that: an assignment may name a NODE, and the installer
    expands a node group to its instances, so a group's hosts can be partitioned without the
    twin config moving at all. That is the whole reason this is a `tfc`-tier change and needs
    no redeploy.

    Three rules it has to hold, all of them failure modes rather than preferences:

      * **One persona instance per host.** axRange refuses a whole profile when two assignments
        claim one host ("claimed by both 'role:X' and 'node:Y'"), so a role that goes
        node-targeted must go FULLY node-targeted -- its role-level entry is dropped, not left
        alongside. The partition here is a single pass over an ordered list, so the two variants
        cannot both claim a host even in principle.
      * **A silent host is worse than a failure.** A band whose own persona was never
        synthesized falls back to its role's base persona rather than losing its assignment: its
        role-level entry has just been dropped, so an unmatched band would generate nothing at
        all and quietly shrink the twin (dev45, 2026-08-27: `dns-resolver-light-10-21-161`).
      * **Determinism.** Node groups are sorted by name and instances taken in order, so which
        hosts carry local conversation is a function of the twin config alone (`LES-002`).

    A role stays ROLE-targeted when every one of its hosts resolves to the same persona and it
    carries no bands -- that keeps `seed` and `intensity` on the assignment, which the
    node-targeted shape has never carried, and keeps this change to the roles that actually
    need splitting.
    """
    roled = [n for n in nodes if n.get("role")]
    by_group: dict[str, list[dict]] = defaultdict(list)
    for node in sorted(roled, key=lambda n: str(n.get("name") or "")):
        by_group[_group_of(node)[1]].append(node)

    banded = {_group_of(n)[0] for n in roled if _group_of(n)[1] != _group_of(n)[0]}
    # {node name: {instance: persona id}} -- built per GROUP, because the bearer share is a
    # property of the role's whole population and not of any one segment's node group.
    chosen: dict[str, dict[str, str]] = defaultdict(dict)
    for group, group_nodes in sorted(by_group.items()):
        base_role = _group_of(group_nodes[0])[0]

        def _persona(suffix: str, _g=group, _b=base_role) -> Optional[str]:
            # The bare `cast-<base_role>` tail is the BAND fallback and applies to the plain
            # lookup only. On a variant lookup it would answer "is there a chatter variant for
            # this group?" with the group's ORDINARY persona -- so with `--no-chatter`, where
            # no chatter variant exists anywhere, a banded group would hand its base role's
            # plain persona to `chatter_share x N` of its hosts and call that a split. Latent
            # while chatter is always on (every group that could ask had one); live the moment
            # the flag can turn it off.
            tail = (f"cast-{_b}",) if not suffix else ()
            for pid in (f"cast-{_g}{suffix}", f"cast-{_b}{suffix}") + tail:
                if pid in personas:
                    return pid
            return None

        # A group whose whole budget is local has no external-only variant to emit at all
        # (`log-shipper`: one port, one local peer, no observed outbound). Its hosts still
        # need a persona, so the first variant that exists becomes the group's default --
        # never `None`, which would leave the node SILENT after its role-level assignment has
        # been dropped.
        plain = (_persona("") or _persona(LOCAL_VARIANT_SUFFIX)
                 or _persona(CHATTER_VARIANT_SUFFIX))
        if plain is None:
            continue
        pop = population.get(group) or {}
        instances = [(n, i) for n in group_nodes for i in node_instances(n)]
        ids = [i for _n, i in instances]
        # Partitioned in ONE pass over one ordered list, and that is what upholds the
        # double-claim rule structurally: axRange refuses a profile in which two assignments
        # name the same host, and a partition cannot produce one even if the shares are wrong.
        # Bearers are taken first because a host that talks to a local peer is described by
        # the local-bearing persona whether or not it also chatters -- the same precedence
        # `local_population` counts the two populations with.
        picked: dict[str, str] = {}
        for suffix, key in ((LOCAL_VARIANT_SUFFIX, "share"),
                            (CHATTER_VARIANT_SUFFIX, "chatter_share")):
            variant = _persona(suffix)
            # No such variant to give out (the group's dialled ports reach no local peer or
            # carry no group port, or the source shows it no such population) -- nothing is
            # selected at all, so a group that cannot split cannot accidentally.
            if not variant or variant == plain:
                continue
            free = [i for i in ids if i not in picked]
            for i in select_bearers(free, bearer_count(pop.get(key, 0.0), len(ids))):
                if i not in picked:
                    picked[i] = variant
        for node, inst in instances:
            chosen[str(node["name"])][inst] = picked.get(inst, plain)

    node_of_role: dict[str, set[str]] = defaultdict(set)
    for node in roled:
        for pid in chosen.get(str(node["name"]), {}).values():
            node_of_role[str(node["role"])].add(pid)
    # A role goes node-targeted when it is banded (as before), or when its hosts do not all
    # resolve to one persona -- which is exactly the case the population split creates.
    node_targeted = {r for r, pids in node_of_role.items() if len(pids) > 1} | banded

    out: list[dict] = []
    for a in assignments:
        role = a.get("role")
        if role and role in node_targeted:
            continue
        if role and node_of_role.get(role):
            # Not banded and not split: keep the role-level entry, with its seed and
            # intensity, and only re-point it at the persona its hosts actually resolved to.
            a = {**a, "persona": next(iter(node_of_role[role]))}
        out.append(a)

    for node in sorted(roled, key=lambda n: str(n.get("name") or "")):
        if str(node.get("role")) not in node_targeted:
            continue
        picked = chosen.get(str(node["name"])) or {}
        if not picked:
            continue
        distinct = set(picked.values())
        if len(distinct) == 1:
            # The whole node group takes one persona: emit ONE group-level assignment and let
            # the installer expand it, exactly as before. Only a group the split actually cuts
            # through is written out instance by instance.
            out.append({"node": str(node["name"]), "persona": distinct.pop(),
                        "schedule": "24x7"})
            continue
        # Insertion order, not `sorted()`: instance ids are zero-padded to TWO digits, so a
        # group of 100+ hosts sorts `...100` before `...11`. `picked` was built in the
        # expander's own order, which is the one an operator reading the file expects.
        for inst, pid in picked.items():
            out.append({"node": inst, "persona": pid, "schedule": "24x7"})
    return out
