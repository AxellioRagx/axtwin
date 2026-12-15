# Operations — install, configure, run

How to run the instrument. Design is in `docs/ARCHITECTURE.md`; what bites in a
real run is at the end of this file and stays only while it still bites.

## 1. Install and test

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ./engine[api,dev] -e ./discovery[dev,acquire]
```

The two test trees are both named `tests/` and cannot run in one pytest
invocation (their `conftest.py` modules collide). Run them per package:

```sh
(cd engine    && ../.venv/bin/python -m pytest -q -n auto)
(cd discovery && ../.venv/bin/python -m pytest -q)
./discovery/scripts/verify_tier.sh          # discovery's cluster-free tier: determinism + CLI round-trip
```

Discovery's suite needs the `[acquire]` extra installed or half of it fails at
import. The engine's API tests inject fake backends and never run the real
`aximprint` binary unless a test chooses to.

## 2. Configure

| What | Where |
|---|---|
| Proxmox adapter: API URL and token, SSH key, SDN, O2 endpoints, `EXTERNAL_SENSORS` | `config/adapter.conf` (gitignored), from `config/adapter.conf.example`. Found at `/etc/axrange/adapter.conf`, then `config/`, then the cwd; `--adapter-config` / `AXRANGE_ADAPTER_CONFIG` override. |
| Named deploy targets, each with its state stores and protected deploys | `config/adapter.targets.example.yaml`, pointed at by `AXRANGE_TARGETS` |
| Observability stack | `o2/observability.conf` (gitignored), from its example beside the compose files |
| Image roots (manifests and bindings) | outside the checkout; `--images <root>` / `AXRANGE_IMAGES_ROOT`, the parent of `images/` |
| The contained lab (lab-mgmt behind lab-proxy): SSH jump, web sign-in, authenticator enrolment, user admin | `o2/lab-proxy/README.md`; secrets only in `~/.axrange/lab-pki/` on the orchestrator |
| Planner state DB and every other live-deploy artifact | with that deployment, `~/.axrange/state.db` by default; `--db` to choose |

Environment variables the API and CLI read:

| Variable | Meaning |
|---|---|
| `AXRANGE_ADAPTER_CONFIG`, `AXRANGE_DB`, `AXRANGE_EXTRA_DBS`, `AXRANGE_TARGETS` | adapter config, primary state store, extra read-only stores, targets file |
| `AXRANGE_IMAGES_ROOT`, `AXRANGE_SCENARIOS_DIR`, `AXRANGE_TWINS_DIR`, `AXRANGE_TWIN_CONFIGS_DIR`, `AXRANGE_PERSONAS_DIR` | content roots; unset defaults come from `axrange.paths` (`catalog/...`) |
| `AXRANGE_IMPRINTS_DIR` | where installed casts live and where a discovery run writes; must be set for a run so it never writes into the package fixtures |
| `AXRANGE_AXIMPRINT_BIN`, `AXRANGE_AXIMPRINT_STORE`, `AXRANGE_AXIMPRINT_TIMEOUT_S` | the `aximprint` executable, the IR store the API bakes PITs into and casts from, the per-verb timeout |
| `AXRANGE_AUTH`, `AXRANGE_API_TOKEN`, `AXRANGE_TRUSTED_PROXY_CIDRS`, `AXRANGE_SIGNIN_URL` | who may write (`api/Spec.md` A8): `none` (every write accepted; the default without a token, warned at startup), `proxy` (an `X-Forwarded-User` / `X-Auth-Request-Email` header from a peer in the trusted networks, default loopback only), `token` (`Authorization: Bearer <AXRANGE_API_TOKEN>`; the default once the token is set); comma-combine `proxy,token`. `GET /api/whoami` reports the caller; `AXRANGE_SIGNIN_URL` is where the console sends a 401 (e.g. `/oauth2/start?rd=`) |
| `AXRANGE_PROTECTED_DEPLOYS`, `AXRANGE_SPA_DIR` | deploy ids no write may touch without `override_protection`, the console bundle to co-serve |
| `AXRANGE_DISCOVERY_DB`, `AXRANGE_DISCOVERY_TIMEOUT_S` | the discovery-sources store (`~/.axrange/discovery.db`, 0600; holds endpoints, access and credentials) and the per-stage budget of a source-driven run (default 6 h) |
| `AXIMPRINT_SOURCE_USER`, `AXIMPRINT_SOURCE_PASSWORD`, `AXIMPRINT_SOURCE_API_KEY` | read by `aximprint`'s HTTP transport (axquery): the credential for a run by hand. `axrange serve` sets them for the subprocess from the source record; never put a secret in `argv` or the locator |

## 3. The loop by CLI

First target: `catalog/twins/corp-enterprise/` (its README has the full
sequence and the teardown). Run from the repo root; on a lab cluster add
`--images <root> --db <state.db>` to every command.

```sh
axrange o2 status                                                        # 0. standing sensors present?
axrange te deploy --config corp-enterprise                               # 1. the twin
axrange tap deploy catalog/twins/corp-enterprise/tap/default.yaml --target corp-enterprise   # 2. capture
axrange tfc deploy catalog/twins/corp-enterprise/tfc/default.yaml --target corp-enterprise   # 3. traffic
axrange exr run    catalog/twins/corp-enterprise/exr/ad-killchain.yaml --target corp-enterprise  # 4. attack
axrange te inventory corp-enterprise; axrange te info; axrange tap status --target corp-enterprise
axrange te destroy corp-enterprise --allow-destroy                       # cascades exr -> tfc -> tap -> te
```

`--target <name>` resolves to the newest live twin of that config. Per-host
traffic edits without a whole-profile re-apply:
`axrange tfc set-host <target> <host> --persona <p> [--role <r>]`.

**The O2 server half** (Grafana, Loki, Prometheus, Caldera, Wazuh manager) is
stood up by hand with docker compose on a host the twin can reach; the runbook
is `o2/README.md`. `axrange o2 deploy` stands up only the sensor VMs.

**The acceptance gate.** The loop is working when tapped traffic reaches a
sensor and its capture metrics climb: `tap status` for the bindings, the
sensor's own counters (`capture-healthcheck` on a `tcpdump-sensor`, the capture
health dashboard once O2 is up). For an external packetXpress sink confirm on
the appliance's own tooling; axRange cannot verify capture there and says so.

## 4. Discovery by CLI

```sh
aximprint plugins                                                   # installed ingest plugins + schemas (+ source_kind)
aximprint probe --plugin axquery --source axquery:http://127.0.0.1:9090   # reachable? span? vantage? -- no events pulled
aximprint ingest --plugin zeek --source <zeek log dir> --store imprint.duckdb [--vantage <tap>] [--network <name>]
aximprint status --store imprint.duckdb
aximprint bake --store imprint.duckdb --out ir.duckdb [--as-of <epoch>] [--replace] [--name NAME]   # was `materialize`, still accepted
aximprint pit list --store ir.duckdb                 # every PIT: id (the identity) and name (the label)
aximprint pit rename --store ir.duckdb <id or name> <new name>
aximprint pit copy --store ir.duckdb <id or name> <copy name>     # save-as; derived_from records the original
aximprint pit delete --store ir.duckdb <id or name>
aximprint cast --store ir.duckdb --pit <pit id> --out <cast dir> --imprint-id <id> [--assertions <file>]
aximprint install-cast <cast dir> ...                               # -> catalog/twins/<id>/ as a cast bundle
```

A `source` is sensor metadata (a Zeek log tree, an `eve.json`, an `axquery:`
locator), never a pcap. Pulling pcap off an appliance and running Zeek over it
is `aximprint acquire` (needs the `[acquire]` extra; it reaches a live
appliance and moves gigabytes, so it is never run unattended).

## 5. The API

```sh
AXRANGE_API_TOKEN=<token> axrange serve --host 0.0.0.0 --port 8080 \
  --adapter-config config/adapter.conf --images <root> --db <state.db> \
  --twins-dir catalog/twins --scenarios-dir catalog/target-environments \
  --imprints-dir <imprints dir> --spa-dir <console bundle>
```

Reads are open on the bind; every POST, PUT and DELETE goes through the one
write policy `AXRANGE_AUTH` selects (above): with a token set, as here, the
bearer; behind a reverse proxy that signs operators in, `AXRANGE_AUTH=proxy`
and the proxy's address in `AXRANGE_TRUSTED_PROXY_CIDRS` (the TCP peer is
checked, so `axrange serve` ignores `X-Forwarded-For`). For
discovery runs the environment must also carry `AXRANGE_AXIMPRINT_BIN`,
`AXRANGE_AXIMPRINT_STORE` and `AXRANGE_IMPRINTS_DIR`:

```sh
curl -s :8080/api/discovery/plugins
curl -s -X POST :8080/api/discovery/runs -H "Authorization: Bearer $AXRANGE_API_TOKEN" \
  -H 'content-type: application/json' \
  -d '{"plugin":"zeek","config":{"source":"/path/to/zeek/logs"},"name":"corp-imprint"}'
curl -s :8080/api/discovery/runs/<run id>      # queued | running | completed | failed | cancelled;
                                               # progress_ts = source time the ingest has reached
curl -s -X POST -H "Authorization: Bearer $AXRANGE_API_TOKEN" :8080/api/discovery/runs/<run id>/cancel   # 202; kills the stage, removes the belief store
curl -s -X DELETE -H "Authorization: Bearer $AXRANGE_API_TOKEN" :8080/api/discovery/runs/<run id>   # 204; forgets a finished run's record (the imprint stays)
curl -s :8080/api/imprints                       # every imprint (PIT) by id and name, with its twins
curl -s :8080/api/imprints/corp-imprint          # one, by id or name
curl -s -X PATCH -H "Authorization: Bearer $AXRANGE_API_TOKEN" -H 'content-type: application/json' \
  -d '{"name":"corp-apcn day one"}' :8080/api/imprints/corp-imprint   # rename; the id never changes
curl -s -X PUT -H "Authorization: Bearer $AXRANGE_API_TOKEN" -H 'content-type: application/json' \
  -d @assertions.json :8080/api/imprints/corp-imprint/assertions     # the operator's claims (axr-assertions/1)
curl -s -X POST -H "Authorization: Bearer $AXRANGE_API_TOKEN" -H 'content-type: application/json' \
  -d '{"twin_id":"corp-twin","sensors":["XPress-SW-A"]}' :8080/api/imprints/corp-imprint/cast   # 201; the twin lands in the catalog
curl -s :8080/api/twins/corp-twin                # the twin's summary; /api/twins lists the catalog with cast_from
curl -s -X DELETE -H "Authorization: Bearer $AXRANGE_API_TOKEN" :8080/api/twins/corp-twin   # 204; 409 under a live deploy
curl -s -X DELETE -H "Authorization: Bearer $AXRANGE_API_TOKEN" :8080/api/imprints/corp-imprint   # 204; the PIT, its assertions and belief store
```

Run records live in `~/.axrange/discovery.db` (`AXRANGE_DISCOVERY_DB`) beside the
sources, so they survive a restart. Restarting while a run is active marks it
`failed` ("the API restarted while this run was running"): the thread driving the
chain died with the process. The `aximprint` child it started runs in its own
session and may outlive the restart; it stops on its own at the end of its
stage, and the next run under the same imprint id removes the belief store it
left before ingesting.

```sh
```

**Discovery sources (A7)** — a saved sensor endpoint plus how to reach it, the
thing the console's Discovery area edits. The same by `curl`, for an axquery on
an appliance's loopback behind an SSH tunnel (the host must already be in the
API host's `known_hosts`; the key must not need a passphrase):

```sh
curl -s -X POST :8080/api/discovery/sources -H "Authorization: Bearer $AXRANGE_API_TOKEN" \
  -H 'content-type: application/json' -d '{
    "name":"corp-apcn-reader","plugin":"axquery","endpoint":"http://127.0.0.1:9090",
    "access":{"transport":"ssh_tunnel","auth":"none",
              "ssh":{"host":"corp-apcn-reader.swlab.axellio.dom","user":"fxadmin","key_path":"/home/op/.ssh/id_ed25519","port":22}},
    "defaults":{"days":10,"network":"corp-apcn"}}'
curl -s -X POST :8080/api/discovery/sources/<id>/probe -H "Authorization: Bearer $AXRANGE_API_TOKEN"   # reachable, first_ts/last_ts, census
curl -s -X POST :8080/api/discovery/sources/<id>/runs  -H "Authorization: Bearer $AXRANGE_API_TOKEN" \
  -H 'content-type: application/json' -d '{"imprint_id":"corp-apcn-10d","days":10}'           # 202; poll /api/discovery/runs/<run id>
```

`auth` may instead be `basic` (+ `user`, and `password` in the body) or
`api_key` (+ `api_key` in the body, sent as a bearer token); `transport`
`direct` reaches the endpoint as given. A read never returns the secret.

**The console** is `ui/`: `cd ui && npm ci && npm run build`, then
`axrange serve ... --spa-dir ui/dist` (one origin, no CORS). For UI work,
`npm run dev` serves on `127.0.0.1:5173` and proxies `/api` to `:8080`. The
write token is typed into the header control for the tab; it is never stored.

## 6. MCP servers (Claude Code)

Two MCP servers back the adversary-emulation / detection loop from a Claude Code
session **on ragx-dev**: `caldera` (build and drive Caldera operations) and
`axquery-reader` (read an appliance's already-inferred entities and flows over
axquery, to identify the activity a run produced in the capture). Both are
User-scope (`claude mcp list`), registered in `~/.claude.json`, not in the repo —
this section is the shared how-to; the registration itself is per-host, local.

**Hard requirement: run the session on ragx-dev.** `axquery-reader` is an stdio
server whose launch command SSH-jumps to the reader:

```sh
claude mcp add axquery-reader -s user -- \
  ssh -J jump@10.80.72.15 fxadmin@10.255.240.40 /home/fxadmin/axquery-mcp/run-axquery-mcp.sh
```

That jump is key-only *from ragx-dev*; from a laptop it demands a TOTP per
connection, which a stdio launch can't answer — so it only works from here. The
wrapper on the reader owns everything else (socket routing, the axquery token via
fxadmin NOPASSWD sudo, the offline Python venv); the reader must have
`axquery.service` up and ragx-dev's host key trusted for the `rocky` user. The
`caldera` server is `sudo -u axrcaldmcp /opt/axr-caldera-mcp/run.sh`.

A running session loads MCP servers only at startup, so after adding one:
restart the session (or `/mcp` → reconnect), approve it when prompted, and use
`/mcp` to confirm it connected and to list `axquery-reader`'s 24 tools.

Live realities of the reader:

- It is a **release build** — dev-only tools (beacons, detectors) answer
  "held back".
- **Aggregating queries need an `after`/`before` window** or they 413 on the
  ~50-day dataset.

## 7. What bites

Durable gotchas from real runs. Delete one when the cause is fixed.

- **A `te deploy` may retry an app op once** on the Debian apt-daily race
  (`dpkg` lock held by unattended-upgrades); attempt 2 passes. Expect it.
- **The mirror transport MTU (1600) lives in the o2 zone.** New o2 transport
  zones get `mtu 1600` at creation. On a zone created before 2026-11-17, every
  tap apply raises the transport bridge and its VM legs at run time, but the
  next SDN apply (any te deploy) resets the bridge to 1500 and the mirror
  fragments again: safe, but out of order at the sensor. To persist it on such
  a zone, first run a tap apply (so the legs are already 1600), then
  `pvesh set /cluster/sdn/zones/<o2 zone> --mtu 1600 && pvesh set /cluster/sdn`.
  Never in the other order: a bridge above a 1500 leg drops full-size
  mirrored frames outright. Check with `nstat -az IpFragCreates` on the node
  (it should stay flat) and `ens19` rx against `gre-cap` rx on the sensor
  (1.00 outer packet per frame). The sensor needs GRO off on both
  (o2/tcpdump-sensor/README.md). corp-twin's `mirror-mtu-path.sh` is
  superseded. dev45's `o2zbe2d1` was persisted this way on 2026-11-18.
- **Judge a persona at the application layer**, by heartbeat and message
  success, not by wire bytes: SMB can look alive on the wire while every send is
  reset.
- **Flat `tshark` `tcp.analysis.*` counters are meaningless** on a capture
  tapped at more than one hop.
- **Never build into `o2/console/dist` or `ui/dist` while `axrange serve` is serving it.**
- **Every store read opens read-only**; empty `-wal` and `-shm` files may
  appear beside a store, and `immutable=1` must never be used.
- **`axrange serve` fails loud** when a targets file is combined with
  cluster-identity environment variables, or a named extra store is missing.
  A deploy id present in two stores of one target is refused (`409
  ambiguous-store`). A protected deploy needs `override_protection=<id>` on
  every write.
- **A whole-profile `tfc deploy` restarts every persona unit** on the twin; use
  `tfc set-host` or the API's per-host apply for one host.
- **An interrupted `tfc destroy` blocks its retry for about seven minutes**
  (the lease); wait. A plain `te deploy` after a destroy mints a new deploy id.
- **An external sink's capture is never verified by axRange**; confirm it on
  the appliance.
- **Live-deploy data lives with the state DB, never in the checkout.**
- **A source-driven discovery run is hours, not minutes.** Measured 2026-10-27
  on `corp-apcn-reader` through the tunnel: one hour of the index takes about
  4.5 min ingest→install, so ten days is on the order of a day. The default
  per-stage budget is 6 h (`AXRANGE_DISCOVERY_TIMEOUT_S`); raise it for a long
  window or the ingest is killed at the budget and the run reads `failed`.
- **The tunnel is BatchMode ssh.** A key with a passphrase, a host missing from
  `known_hosts`, or an agent-only key fails at once with ssh's own message on
  the run or probe record; nothing prompts. Add the host key by hand first.
- **A run's imprint lands in `AXRANGE_IMPRINTS_DIR`.** Pointed at
  `catalog/twins`, that is inside the checkout: review the bundle before
  committing it, or point the dir elsewhere for throwaway runs.
