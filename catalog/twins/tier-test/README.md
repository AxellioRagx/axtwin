# tier-test — ground truth for the TIERED discovery round trip

Nine segments behind four Debian routers in a tree, real protocol servers, real-tool clients,
east-west and north-south (both directions). Everything a cast could recover is in `te.yaml`.

```
 inet 100.66.0.0/24 --+                          +-- users-a 10.74.31.0/24   (cli-a x3)
                      edge --t-edge-- core --t-a-- dist-a
 dmz  10.74.10.0/24 --+   10.74.0.0/29  |  \
      (dmz-web)                         |   +--t-b-- dist-b -- users-b 10.74.41.0/24 (cli-b x3)
                     srv 10.74.20.0/24 -+  10.74.0.16/29  +--- lab-b 10.74.42.0/24 (lab-web)
                     (srv-dns, srv-web, srv-file)      t-a 10.74.0.8/29
```

`inet` (ext-web, ext-dns, ext-client) is addressed in 100.64.0.0/10, which no locality test
calls private, so the sensor and the discovery read it as the internet.

| traffic | path | routers |
|---|---|---|
| users → srv (DNS, HTTPS/HTTP, SMB, ICMP) | dist → core | 2 |
| users-a → lab-web | dist-a → core → dist-b | 3 |
| users-b → lab-web | dist-b | 1 |
| users → ext-web / ext-dns (NS out) | dist → core → edge | 3 |
| ext-client → dmz-web (NS in) | edge | 1 |

Tap (`tap/default.yaml`): `srv`, `lab-b`, `dmz` and the `t-edge` transit — every flow is captured
exactly once.

## What it needed (2026-11-20)

- **Engine — tiered Debian routing.** A Debian router knew only its own legs and its WAN default,
  so cross-tier traffic left by the WAN, NATed. The planner now derives static routes per router
  (`engine/src/axrange/planner/routes.py`), installed persistently by `configure-router`; a
  conduit may be implemented by a chain of routers.
- **Discovery — routed-topology evidence.** axquery serves `flow.orig_ttl/resp_ttl` and
  `flow.orig_mac/resp_mac`; they now reach the IR (`ir_route`, `ir_l2`, schema 1.7).
- **Cast — the router tree** (`discovery/src/aximprint/synth/routers.py`): additive-tree insertion
  over TTL router-hop distances, router legs found by MAC, invented transits for links never
  captured, a support floor so a host's own internet traffic cannot move its router.
- **Cast — personas:** a role per segment where one role spans several; emits composed from each
  observed (port, peer) incl. the internet sink; an internet-client persona for inbound NS.

## Live

- Deploy `tier-test-f5ff572b` (210 ops ok). From `cli-a01`: srv-web TTL 62 (2 routers), lab-web,
  ext-web and dmz-web TTL 61 (3 routers). dist-a carries the derived routes via core 10.74.0.9.
- Tap `tap-tier-test-f5ff572b-281a9cfc` (API), traffic `tfc deploy` (CLI) at 00:37 UTC; every
  persona emit `ok`, 0 fails.

## Round trip (imprint `pit-7ea828d3fe-1795136400`, run `disc-40ab70f9`, 01:00–02:00 UTC)

Cast through the API as `tier-cast` (in place) and `tier-cast-r75` (relocated to 10.75.0.0/16,
transits in 10.254.0.0/16). `discovery/scripts/compare_cast_to_twin.py`:

| axis | tier-test | cast |
|---|---|---|
| routers | 4 | 4 (`gw`=core, `gw-2`=dist-b, `gw-3`=edge, `gw-4`=dist-a), same segment sets |
| router hops, 15 segment pairs | — | 15/15 equal |
| hosts dmz / srv / users-a / users-b / lab | 1 / 3 / 3 / 3 / 1 | 1 / 3 / 3 / 3 / 1 |
| services | real | real (53/tcp and lab 443 never observed, so not declared) |
| users-a emits | 7 | 7, same peers and cadences (DNS 5s×8, HTTPS 10s, SMB 30s, lab HTTP 20s, ICMP 30s, out HTTPS 15s, out DNS 30s) |
| users-b emits | 5 | 5, same peers and cadences |
| ext-client → dmz | HTTPS 5s, HTTP 20s | `cast-internet-client` on the sink: HTTPS 5s, HTTP 20s |

The internet (`inet`, 3 hosts) is cast as the synthetic sink (3 hosts); the transit links carry
different addresses (observed as a /24, or invented /29s) by design.

## Live round trip (both twins on one sensor, 2026-11-20)

`tier-cast-r75` deployed beside `tier-test` (`tier-cast-r75-6d35b3c1`, 211 ops ok, taps on the same
four vantage segments), one hour of both imprinted together and compared with
`discovery/scripts/compare_imprints.py <ir> <ir> --map 10.74.10=10.75.0,10.74.20=10.75.1,10.74.31=10.75.2,10.74.41=10.75.3,10.74.42=10.75.4`.

- **03:00–04:00 UTC** (`~/.axrange/tier-rt/live`): hosts, roles and router hops all equal, all 12
  client flows (EW and NS) B/A = 1.00. The cast's SERVERS over-sent: NTP 7x the original, and
  DNS/HTTP/ICMP from the lab web server the original never sent. Cause: 2-flows-an-hour OS
  background (timesyncd, the host's resolver) cast as persona emits clamped UP to one fire per
  600 s, on top of the cast OS's own. Fixed (`f1d41bd`, `personas.below_persona_floor`): such a
  conversation gets no emit, a group with nothing else gets no persona, and the `internet-sink-2`
  group that existed only to answer it is gone. Re-cast, traffic re-applied 04:08 UTC (the two
  `internet-sink-2` VMs remain deployed, idle -- no incremental node removal).
- **05:00–06:00 UTC** (`~/.axrange/tier-rt/live2`), converged:

| axis | original | cast |
|---|---|---|
| hosts (role, listen) on 5 segments | dmz 1 web / srv dns, web, file / users 3+3 / lab 1 web | identical |
| router hops, 7 measured pairs | EXT-dmz 1, EXT-users 3, srv-users 2, users-a-lab 3, users-b-lab 1 | identical |
| 12 client flows per host per hour | DNS 5679 / 2877, HTTPS 720, HTTP 720 ×3, NS HTTPS 480, HTTP 360, NS DNS 240, SMB 240 / 120, ICMP 240 | all B/A 0.997–1.003 |
| server background | NTP 1–2/h, file-server apt 8/h | NTP 1–2/h (cast OS's own) |
