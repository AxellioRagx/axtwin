# trafficgen: emulated instances and traffic lines on TRex ASTF generators

## What it is

Load that a tfc profile asks for without a VM per source: **emulated
instances** (addresses in a node group's segment, no VM) and **traffic lines**
(`from` group → `to` group, an app mix, a rate), played by **generator VMs**
the tfc tier plans and runs TRex ASTF on. Loop step: **drive realistic
traffic**, proved by the capture gate (tapped traffic reaches the sensor).

Status: phase 2 built and live-verified on dev45 2026-11-24 (design §10.2). Decisions and later
phases (canvas, discovery, client-only lines): `docs/design/traffic-generation-trex-astf.md`.

## Seam

- **Persona registry** (`axrange.personas`): an **app mix** is a persona with
  `drive: trex-astf` and a `mix:` list. It plays on traffic lines only, never
  on a VM. The per-VM form of the same drive (`knobs.side`, `trex-test`) is a
  different shape of the same drive; a persona carries exactly one of the two.
- **Traffic-app registry** (`axrange.trafficgen.apps`, `list_apps()`): lists every
  `catalog/traffic/apps/<id>/app.yaml` installed (`axrange.paths.TRAFFIC_APPS_DIR`);
  no hard-coded table. Lazy; a bad file is a warning and a validator finding.
- **tfc tier** (`axrange.o2control.traffic`): plans generator VMs, legs,
  addresses and one profile JSON per generator (`trafficgen.plan`, `trafficgen.compose`).
- **Persona driver** `trex-astf` (`axrange.personas.drivers.trex_astf`) and
  ops `provision-generator`, `load-traffic-profile`, `start-traffic`,
  `update-traffic`, `stop-traffic` (catalog `OP-TFC-030`…`070`; `OP-TFC-020`
  is `assign-role`), all over the guest agent through an in-VM
  wrapper (`trafficgen/guest_tg.py`).
- **API**, read-only: `GET /api/traffic-apps`, `GET /api/traffic-apps/{id}`
  (each tunable typed for a form, T15: `type` int | number | text | bool |
  choice | list, `label`, `unit`, `default`, `min`, `max`, `choices`, and for a
  list `item_type`, `max_items`, default `[{value, weight}]`; unset keys are
  left out); `GET /api/personas` adds `mix` and `real_server_ok` to each
  persona (empty / false for non-mixes).

## Config

### App mix (a persona file, `catalog/personas/<id>.yaml`)

```yaml
persona:
  id: web-browse
  category: traffic
  label: "Web browsing (emulated)"
  blurb: "Emulated users fetch pages over HTTP and HTTPS."
  os_family: linux               # the generator's OS
  drive: trex-astf
  emits:                         # as for any persona; must cover every app's (proto, port)
    - { proto: http, ports: [80],  peer_role: web-tier, transport: tcp }
    - { proto: tls,  ports: [443], peer_role: web-tier, transport: tcp }
  mix:                           # weights > 0, normalised per mix into shares of the line's rate
    - { app: http-browse, weight: 7 }
    - { app: tls-session, weight: 3 }
```

All of a line's apps go to its one peer, so a mix is coherent per peer role.
Built in (mix: apps and weights; peer role): `web-browse` (http-browse 7,
http-session 1, tls-session 3; web-tier), `api-east-west` (rest-api-call;
web-tier), `sql-oltp` (sql-query; db-tier), `mail` (smtp-send; mail-server),
`infra-telemetry` (syslog-msg 6, snmp-poll 2, ntp-sync 2;
monitoring-collector), `name-resolution` (dns-lookup; dns-resolver),
`directory-lookup` (ldap-search; domain-controller).

Installed apps (`catalog/traffic/apps/`; source; what one flow does; the
Zeek log it produces, `astf-sim --full` + Zeek 8.0):

| app | proto/port | source | one flow | Zeek |
|---|---|---|---|---|
| `http-browse` | http 80/tcp | program | GET a page, close | `http.log` |
| `http-session` | http 80/tcp | program | keep-alive: page, CSS, JS, form POST (302), portal, 256 KiB download | `http.log`, 6 rows per connection |
| `rest-api-call` | http 8080/tcp | program | POST JSON, think, GET it back | `http.log` |
| `sql-query` | mysql 3306/tcp | program (byte templates) | login, SELECT, UPDATE, quit | `mysql.log` |
| `smtp-send` | smtp 25/tcp | program | banner, EHLO, MAIL, RCPT, DATA, QUIT (server first) | `smtp.log` |
| `syslog-msg` | syslog 514/udp | 2 forms: RFC 3164, RFC 5424 | one datagram, no reply | `syslog.log` (conn `S0`) |
| `snmp-poll` | snmp 161/udp | program (byte templates) | v2c GET sysDescr.0, response | `snmp.log` |
| `ntp-sync` | ntp 123/udp | program (byte templates) | NTPv4 mode 3, mode 4 stratum 2 | `ntp.log` |
| `dns-lookup` | dns 53/udp | 7 forms (byte templates) | A x3 names, AAAA, PTR, SRV, NXDOMAIN | `dns.log` with each qtype |
| `ldap-search` | ldap 389/tcp | program (byte templates) | simple bind, subtree search, unbind | `ldap.log`, `ldap_search.log` |
| `tls-session` | tls 443/tcp | 8 forms: replayed captures (`build_corpus.sh`, `snis.txt`: SNI, page KB, captures per version) | TLS 1.2 or 1.3 to one of four SNIs | `ssl.log` with each SNI, `x509.log` (lab CA) |

### Traffic app (`catalog/traffic/apps/<id>/app.yaml`, plus files it names)

```yaml
app:
  id: http-browse                # = the directory name
  label: "HTTP browse"
  blurb: "GET a page, read the response, close."
  proto: http                    # what a sensor should log (Zeek service)
  transport: tcp                 # tcp | udp
  port: 80                       # default server port; a line may override
  real_server_ok: true           # the client end works against a real server
  source:                        # exactly one of program | pcap | forms
    program:
      - { send_text: "GET {path} HTTP/1.1\r\nHost: {server_name}\r\nUser-Agent: {user_agent}\r\nAccept: */*\r\nConnection: close\r\n\r\n" }
      - { reply_text: "HTTP/1.1 200 OK\r\nServer: nginx\r\nContent-Type: text/html\r\nContent-Length: {resp_bytes}\r\n\r\n" }
      - { reply: "3c68746d6c3e", size: "{resp_bytes}", fill: "3c703e" }
    # pcap: capture.pcap         # one flow, beside app.yaml, replayed as captured
  tunables:                      # name -> {default, min, max} | {default, choices}, + label, unit, list
    path:       { default: "/index.html" }
    resp_bytes: { default: 8192, min: 64, max: 1048576, label: "Response size", unit: bytes }
    think_ms:   { default: 0, min: 0, max: 60000 }
  provenance: "Hand-written request/response, nginx-shaped."
```

**Tunables** (T15, design doc §14.3). `label` (1..40 characters; the API
derives one from the name when absent) and `unit` (`bytes` | `ms` | `s` |
`count`, numeric tunables and int lists only) are for a form. A **list**
tunable (`list: text | int`, `max_items` 1..32, default 16) holds several
values for one name; its `default` is a non-empty list of scalars or `{value,
weight}` (weight > 0); `min` / `max` bound an int list's elements and
`choices` a text list's. At most one list per app is weighted, and an app that
opens with a server message declares none. Every value, a declared default
included, goes through one check (`apps.check_value`): the type, bounds and
choices, and text with no control characters, at most 256 characters.

**Variants** (T15). On a line, each form of an app is planned as V variants,
V = the longest list that form uses (1 when it uses none). Variant i fills
every list with element i mod its length (round robin), and its template
carries `"variant": i` (only when V > 1). Shares: an unweighted list splits
the form's share evenly; with a weighted list each element gets its weight's
share of the form whatever V is. Variants share the form's port and servers,
so they must differ in the client's first message; when they do not (a list
used only later, say a download name) the plan fails naming the list
(PSN-150's reason). A one-element list plans the same bytes as the scalar.

**Forms.** `source.forms` (instead of `program` / `pcap`) lists several
variants of one conversation: `[{name, weight (default 1), program | pcap}]`.
Each form is planned as its own template with `weight / sum(weights)` of the
app's share of the line's rate (so every flow of a form is still
byte-identical, but a line plays several). A single-source app is one form
named after the app. With two or more forms every form opens with a client
message and the forms differ in its first bytes (below); the loader refuses
anything else.

**Several templates on one port.** TRex v3.08 refuses two server templates on
one port and address range ("Server for UDP port 53: new IP range ...
overlaps"). When a line carries several templates on one (transport, port),
the planner gives them `l7_offsets` and the generic profile associates each
by the client's first message at those bytes (`ASTFAssociationRule(l7_map=
{"offset": [...]})`; `trafficgen/l7.py`). The offsets are the fewest (greedy,
at most 8) at which every template's first message differs; the release
refuses a collision ("already registered"). This needs the client to speak
first, so a server-first app (a banner: SMTP, MySQL) must have its port to
itself within a mix (PSN-150). Verified with `astf-sim --full` and Zeek
2026-12-01: 3 UDP templates on 53, 8 replayed TLS captures on 443 and 2 HTTP
programs on 80, every reply from its own server template, every flow `SF`.

Program steps (the driver's step language): `send` / `reply` (hex),
`recv: <n>`, `size` / `fill` padding, `send_text` / `reply_text` (UTF-8 with
`{name}` placeholders filled at plan time from tunables and the peer:
`server_name`, `server_ip`, `client_ip` from the peer, the rest from
tunables), `send_bytes` / `reply_bytes` (byte templates, below), `delay_ms`.
Literal braces in text are doubled (`{{` `}}`, as in JSON bodies); hex is
always quoted (an all-digit hex string is a YAML number). A UDP program has
no `recv`.

**In-flow cadence** (T16; read from v3.08's `ASTFProgram`, checked with
`astf-sim --full`). `delay_ms: {ms, jitter}` is a uniform delay over [ms, ms +
jitter] (client `delay_rand`); jitter 0 renders a plain `delay`.
`repeat: {times, steps}` loops its body n times on both programs (`set_var`,
`set_label`, the mirrored body, `jmp_nz`): one per program, not nested, 1..10000,
and `times: 1` renders the body inline. v3.08's `recv(n)` / `recv_msg(n)` wait
for a running total of what was received, and a loop replays the same
command, so the last receive before the loop and the last one in its body pass
`clear=True` (the total restarts and every pass waits for its own bytes). A UDP program with any delay gets
`set_keepalive_msg(longest delay + 5 s)` on both programs (without it every
flow is dropped at the first long gap); it is added by the generic profile in
the generator, not in the document. `http-session`, `rest-api-call` and
`sql-query` take `think_jitter_ms` (default 0, so today's bytes).

**Byte templates** (T17a, design doc §14.3; `trafficgen/parts.py`). A
`send_bytes` / `reply_bytes` step is a list of parts rendered at plan time
into the `send` / `reply` hex the generator plays: `{hex}`, `{text}` (with
placeholders), `{u8|u16|u32}` (big-endian), `{u16le|u24le|u32le}`, `{ipv4|ipv6}`,
`{dns_name}` (labels, root-terminated), `{ber: tag, parts}` (BER definite
length), `{group: name, parts}` and `{len: group, as: u8|u16|u24le|u32|lenenc|ber|dec}`
(a group's length; `dec` is ASCII digits, for Content-Length). A tunable that
fills an integer part declares `min` / `max` inside its width, and every
program renders at its defaults when it loads. The binary apps (`dns-lookup`,
`snmp-poll`, `ldap-search`, `sql-query`, `ntp-sync`) and the length-stated
HTTP bodies (`http-session`'s login form, `rest-api-call`'s JSON) are byte
templates whose tunables default to the old literals, so they render the
same bytes; there are no `gen_program.py` scripts.

**Variants and draws** (T17a). TRex plays fixed bytes per template (read from
v3.08's `ASTFProgram`: no command varies payload per flow), so variety is
planned: an app's `variants: N` (1..32, default 1; 1 for an app that opens
with a server message) plays each form as N templates. Variant 0 is the
defaults; variants 1..N-1 take a drawn value for every tunable with a
`draw` (`{int: [lo, hi]}` with optional `dist: log`, `{text: n, chars:
hex|alnum|digits|upper}`, `{hex: n}`; `trafficgen/draws.py`). Draws are
SHA-256 over (line id, app, form, variant, tunable, attempt) in counter mode
with integer arithmetic only, so a profile plans the same bytes everywhere.
Variants must differ in the client's first message: the planner re-draws a
colliding variant (up to 16 attempts) and fails naming the app when nothing
in the first message is drawn or listed (HTTP apps vary through a T15 list).
Drawn today: `dns-lookup`'s transaction ids, `snmp-poll`'s request id,
`ntp-sync`'s client transmit fraction. A variant's flows repeat its bytes;
per-flow change is timing and addresses.
**No site value in a program** (design doc §14.3 T17): anything a site
differs on (banner, header values, names, paths, sizes, credentials, query
text) is a tunable whose default is the value, never a literal. Every app
follows it since T17a; what stays literal is protocol constants (OIDs,
attribute and column names, flags) and sample data (`sql-query`'s ten rows,
`rest-api-call`'s order items). Programs are the default:
replayed captures carry their original Host headers, URIs and DNS answers
(spike A4). Replay is for TLS-shaped sessions.

### Validator rules

Text in `axrange.validator.catalog`, listed in `docs/contracts/VALIDATOR.md`
§5.12. PSN rules run with the persona catalog; TGN rules run in
`trafficgen.validate.check_lines` (from `axrange tfc validate`, and before a
tfc plan), against the twin's te file read through `trafficgen.twin.TwinView`.

| code | rule |
|---|---|
| PSN-120 | a `trex-astf` persona has exactly one of `mix` / `knobs.side`; `mix` only on `trex-astf` |
| PSN-130 | every `mix[].app` is installed; weights > 0 |
| PSN-140 | every app's (proto, port) appears in the mix's `emits` |
| PSN-150 | every template the mix puts on one (transport, port) (each form of each app there) opens with a client message, and those messages differ in their first bytes |
| TGN-010 | a line's `from` group has emulated instances |
| TGN-020 | a line's `to` group has emulated instances (no line to a real server in this phase) |
| TGN-030 | every emulated group, line end, external segment and mix resolves |
| TGN-040 | planned cps and estimated Mbps fit the budget, each line at its schedule's peak (T16) |
| TGN-050 | emulated addresses fit their segment and collide with no real address |
| TGN-060 | an app mix is not bound to a role or node in `assignments[]` (real VMs, no emulated instances); checked on every tfc profile: Check / Save (`POST /api/validate`, the document PUT), `tfc validate`, and at resolve, so every apply refuses it |
| TGN-070 | the target's platform has a generator image |
| TGN-080 | a line's lowest scheduled rate is at least one flow per 600 s (T16, spike S7) |
| TGN-100 | a line plans at most 128 templates and a generator at most 1,024 (forms x variants; T15, measured on v3.08) |
| PSN-160 | a mix entry's `tunables` / `variants` are its app's and pass their declaration; a mix names each app once (also run by `check_lines` on each line's mix) |
| TGN-110 | every app a line's `tunables` / `variants` names is in the line's mix |
| TGN-120 | every tunable a line sets is declared by its app (peer placeholders cannot be set) |
| TGN-130 | every value a line sets passes its declaration (`apps.check_value`), variants are 1..32 (1 for a server-first app or one that replays captures, and more only when a list or an unpinned draw reaches every form's first client message, the planner's own condition), and the layered values render valid messages |

App-file shape errors are warnings from the registry (`list_apps`), and
`AppSchemaError` from `load_app`.

### tfc profile additions

`budget {cps, mbps}`, `emulated[] {group, count, external, segment, role,
start}`, `lines[] {id, from, to, mix, rate_cps | per_host_every,
max_concurrent, schedule, tunables, variants}`; unknown keys inside the blocks
are refused.

**Rate and cadence** (T16, design doc §14.3). A line gives exactly one of
`rate_cps` and `per_host_every` (a duration, `90s` / `5m` / `1h`): the rate is
the `emulated[]` count of `from` divided by the interval, computed when the
profile is read. The client pool is `ASTFIPGenDist(distribution="seq")` with a
constant inter-arrival time, so client k opens a flow every `count / rate_cps`
seconds exactly (stdev 0 in astf-sim and live); a cap or a schedule factor f
stretches it by 1/f. `schedule` takes the per-VM driver's forms unchanged
(`trex_astf.normalize_schedule`: `{at, mult}`, `{every, mult: [..]}`, `{daily:
"HH:MM", mult}` UTC, `{diurnal: {peak, trough, peak_at, step}}`); a step's
`mult` is a factor on the line's current rate (planned, or as `update-traffic`
set it), 1 when no step applies, 0 pauses the line. The document carries
`schedule` (canonical) only when set. The line controller evaluates it with
`mult_at` (a verbatim copy of the driver's, pinned by a test) from the line's
schedule start `t0`, kept in the generator's state directory with the
schedule's hash: a controller restart and a reload keep the phase, a new
schedule starts again; the status shows `schedule_factor` (and `paused:
schedule`). TGN-040 and `update-traffic`'s budget check count each line at its
peak factor; TGN-080 refuses a lowest rate under one flow per 600 s. Factors
are read conservatively: 1 plus every step's `mult`. `max_concurrent`, when
unset, is the planner's `max(1, round(rate_cps x peak x max(10, 2 x D)))`,
D the line's longest planned flow time in seconds (its delays, jitter at the
top, times `repeat`) and `peak` its schedule's peak factor (1 without one), so
the default cap never holds a line below the peak it was asked to play; for
every unscheduled app shipped today that is `rate x 10`, as before.

**Override layers** (T14, design doc §14.3). A tunable's value is the app's
default, then the app-mix entry's `tunables` (`mix: [{app, weight, tunables,
variants}]`), then the line's `tunables: {<app id>: {<name>: <value>}}`; a
layer replaces a value whole (a list's elements and weights alike), and the
peer placeholders always come from the line's ends. `variants` resolves the
same way (line `variants: {<app id>: N}`, then the mix entry's, then the
app's). A value set above the default is pinned: T17a's draws skip it. The
parser checks shape only (a scalar, or a list of scalars and `{value,
weight}`; an empty map is dropped); PSN-160 and TGN-110..130 check names and
values. Nothing new goes into the generator document, so a profile with no
`tunables` or `variants` plans byte-identically, and a line with them changes
only its own templates. `POST /api/tfc` takes the same two keys per line
(dropped when unset); `GET /api/personas` shows each mix entry's `tunables`
and `variants`.

**What changes live.** A line's rate: `update-traffic`, live, flows kept.
Its `tunables` or `variants`, or a mix's or an app's defaults: a re-apply.
The generator VM and TRex stay (TRex's config holds ports and addresses
only); the new document is pushed and the controller removes and reloads each
line whose rendered line changed, at its recorded multiplier (that line's
open flows end, its counters restart). `load-traffic-profile` asks `desire
--state loaded --keep-running`, so the lines that did not change keep running
(T14-R). `provision-generator` restarts the controller when its code or the
generic profile changed (`code.json` in the state directory), so an engine
upgrade reaches a running generator; every line on it reloads once (T16).
After any restart, provision waits only for stats the controller wrote after
it (`wait_ready`), so an apply cannot pass on the old controller's numbers. Example: `catalog/twins/three-tier-dc-manual/
tfc/trafficgen.yaml`; field rules in the design doc §9 T2.

### Generator image

Image profile `generator` in `catalog/image-profiles.yaml`:
`{ image: null, platforms: { proxmox: trex-astf@v1 } }`. `trex-astf@v1` is
the golden template the `trex-test` twin already uses (Debian 12, TRex v3.08,
sha256-pinned; dev45 template 102). Live manifest and binding in the images
root (`manifests/trex-astf.yaml`, `bindings/proxmox/trex-astf.yaml`), copies
as test fixtures under `engine/tests/fixtures/images/`. No generator binding
on a platform (libvirt today) → TRex lines are refused at validate.
Per generator, set at clone: `cores = 1 + ceil(pairs / 4)`,
`memory = 2 GiB + 0.1 GiB × legs`, one NIC per leg.

## TRex constraints the plan must respect

Measured 2026-11-24 on dev45, TRex v3.08, `three-tier-dc-manual` (design §10.1).

- `low_end: true`, legs by Linux name (`net_af_packet`), one core; one
  data-path thread per port pair.
- **GRO/GSO/TSO off** on every leg, or TRex drops merged frames
  (`err_len_err`) and the server end retransmits.
- **Emulated addresses in the segment:** `stack: linux_based`, and each
  address added as a `/32` on its port's namespace veth
  (`trex-a-<port>-0-L`) so the kernel answers ARP. No router routes.
- **Legs:** one per (segment, role): a client leg per segment with emulated
  clients, a server leg per segment with emulated servers, padded with
  `dummy` to an even count. Any client port reaches any server port;
  `client_mask` bit n = TRex port n. A same-segment line needs a client leg
  whose `default_gw` is the server leg's IP (else it hairpins via the router).
- **Pools:** with N pairs every pool holds > N addresses, and a profile
  limited to one client port uses 1/N of each pool. One pool per (line, leg).
- **Live control:** one `ASTFClient` owns all profiles of a TRex process
  (two clients steal the context). `update(mult, pid_input=)` acts within 5 s;
  profiles start and stop independently; `stop()` cuts that profile's own
  open flows; an identical profile under a new id needs the old one removed
  (`stop(is_remove=True)`).
- **A template runs at 0.5 cps or more.** v3.08's profile schema refuses
  less ("Expected number greater than or equal to 0.500000"), which an app's
  forms make easy to hit (web-browse's eight TLS forms each get 3/88 of the
  line). A line whose smallest template is below that carries `cps_scale` (a
  power of two): the generic profile runs every template at `cps x
  cps_scale` and the controller divides TRex's multiplier by it, so the
  line's rate is unchanged (2026-12-01).
- **Template choice is random, weighted by cps** (`KxuNuRand`): the line's
  total rate is exact, each template's share converges like a weighted draw
  (astf-sim, 4,000 flows: worst template off by 4 % with 8 equal templates,
  13 % with 16, 22 % with 32). The client pool's `seq` cursor is shared by
  all of a line's templates, so each emulated client gets one flow every
  `clients / rate_cps` seconds regardless of the template mix.
- Map legs by MAC (the sixth NIC is `enp1s1`, not `ens24`, on i440fx).
- Hugepages: `20 + 40 × ports` 2 MiB pages (the image bakes 256).

## Acceptance

- **Through the discovery engines** (design doc §14.4; this is the app's
  acceptance, the Zeek-log check below is the developer pre-check): an app
  passes when the ingest plugin that would read the twin labels its flows as
  the intended protocol, judged by the cast's `_IR_PROTO_ALIASES` (by the
  app's port, the cast's own join, and by its declared `proto`), with the
  fields discovery reads. A manual twin is read through both engines on the
  sensor the tap feeds: `aximprint ingest --plugin axquery --source
  axquery:<reader> --from T0 --to T1 --scope <twin CIDRs>` (the reader
  publishes each UTC hour about a minute after it closes) and `aximprint
  ingest --plugin pcap --source pcap:<capture of the tap feeds> --scope <twin
  CIDRs>`. 2026-12-01 (`tfc/trafficgen-batch1.yaml` plus `api-east-west`):
  all eleven apps intended on both engines except `sql-query` on axquery,
  which labels it `other` exactly as it labels genuine MariaDB sessions
  (axquery names no MySQL); fields and the engine gaps in design doc §14.7.
- **Real release check of an app or the generic profile** (`astf_profile.py`):
  plan one line that plays it (any mix; the tests' `_plan` helper on the
  `three-tier-dc-manual` fixture), push `astf_profile.py`, the line's
  generator document and its replay files into a `trex-astf` VM (a linked
  clone of the template) and run
  `astf-sim -f astf_profile.py --full --pcap -d 10 -o OUT -t --doc DOC --line ID
  --files DIR`: it converts the program through the release (exit 0, no
  schema error). Then the pinned Zeek over OUT
  (`podman run --rm -v DIR:/in:ro -v OUT_DIR:/out -w /out docker.io/zeek/zeek:8.0
  zeek -C -r /in/OUT`) must write the app's log in the table above, every
  flow `SF` (UDP without a reply: `S0`). 2026-12-01: the batch's eight apps
  and `http-browse` beside `http-session` pass; 2026-11-24: `mysql.log` login /
  SELECT / UPDATE / quit, `http.log` GET 200 with the peer's Host,
  `ssl.log` TLS 1.3 with SNI, every flow `SF`. Use `--full`: the simple
  mode segfaults on a port + address-range association (v3.08), which the
  real daemon accepts (spike A3).
- **Automated** (beside the code, `engine/tests/test_trafficgen_*.py`): the
  apps registry lists what is installed and warns on a bad file, and the
  shipped programs are well-formed (REST lengths, whole MySQL packets;
  `test_trafficgen_apps.py`); every app of the 2026-12-01 batch converts to
  mirrored programs, plans deterministically and has its protocol's shape
  (`test_trafficgen_catalog_apps.py`: SMTP replies, BER for SNMP and LDAP,
  NTP echo, every DNS form, HTTP lengths, each TLS capture's SNI and
  version); forms, `l7_offsets`, `cps_scale` and PSN-150
  (`test_trafficgen_forms.py`); every catalog app at its defaults plans
  byte-identically (the batch-1 golden in `test_trafficgen_plan.py`, the
  proof for T17's tunables); each
  validator rule above has a code and a test; the planner turns a fixture of
  `three-tier-dc-manual` plus a hand-written tfc into the same generators,
  legs, addresses and profile JSON every run; the driver and ops run against a
  faked TRex (as the Zeek runner is faked); existing personas and tfc profiles
  load and plan unchanged.
- **Live** (dev45, `three-tier-dc-manual`, hand-written tfc): all tfc ops
  green and the twin's real personas still green; per-line counters climb in
  the tfc status; tapped traffic reaches XPress-SW-A and Zeek over a sample
  shows the emulated addresses in `conn.log` and `http.log`;
  `update-traffic` doubles one line's rate and the counters follow; tfc
  destroy removes the generators. The capture gate in `Claude.md` applies.
  2026-12-01 (first app batch, `tfc/trafficgen-batch1.yaml`): one line per new
  mix between emulated groups, 39/39 ops, counters climbing at the planned
  rates, and Zeek over the tapped sample writes `smtp`, `syslog`, `snmp`,
  `ntp`, `dns` (every qtype), `http`, `ldap`, `ldap_search`, `ssl` (every
  SNI) and `mysql` logs from the emulated addresses (design doc §10.3).
  2026-12-02 (templates, T14-T17a; `tfc/trafficgen-gate2.yaml`): a line
  `tunables` override (a DNS name and answer) reported by both discovery
  engines, drawn DNS variants, `per_host_every`, a live schedule factor and
  think-time jitter. A re-apply reloaded only the changed line. Design doc
  §14.7.

## Notes

- **The tap must see the generator.** A switch span selects the te ports
  present when the tap plan was applied; a generator's legs are not among
  them, so generator↔generator traffic on one segment is never mirrored and
  a routed flow is seen half per span. Re-apply the tap with the generator's
  legs after provisioning.
- No traffic from a real VM's address. Emulated → real lines need every app
  `real_server_ok` (refused in this phase). A twin's real databases may not
  listen on the LAN at all (Debian mariadb binds 127.0.0.1).
- One MAC and one TCP/IP fingerprint per generator leg; every flow of one
  template is byte-identical (a replayed TLS certificate included), so
  variety comes from an app's forms (DNS names and qtypes, TLS SNIs and
  versions), list variants (T15) and drawn variants (T17a); lines are
  independent.
- Licence: TRex is Apache-2.0; its bundled Python (scapy 2.4.3 is GPL-2) runs
  only inside the generator VM, as separate processes.
- Open: intermittent server retransmits on a first run after idle on a path
  through the core routers (design §10.1, S3).
