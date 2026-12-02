# Traffic generation with TRex ASTF: emulated instances and traffic lines

**Status:** phase 2 built; phase 3 (canvas) built minimal 2026-11-24 (§4.4); the first traffic-app
batch built 2026-12-01 (§10.3); traffic apps as
templates, direction agreed 2026-12-01, T14, T15, T16 and T17a signed off 2026-12-02 (§14.3).
What is signed off and built lives in
`engine/src/axrange/trafficgen/SPEC.md`; this doc keeps the decisions still open (§9), the
spike record (§10) and the later phases (§11). Retire it when §9 is closed
and phases 3–5 are built or dropped.
**Supersedes** the crowd-node note (D1–D7, never signed off; removed
2026-11-24, in git history at `61764a0:docs/design/crowd-node.md`). Its
`kind: trafficgen` te node is not built; the Phase A evidence it cited
(`catalog/twins/trex-test/README.md`) still counts.

**Loop steps:** **customize** (step 3, canvas) and **discover** (persona and
traffic tiers). The deploy gate is unchanged: tapped traffic reaches a sensor,
confirmed by climbing capture metrics.

**Repo path:** `docs/design/traffic-generation-trex-astf.md`.

**Verified 2026-11-24:** the TRex constraints in §8.4 come from the spikes
(§10.1). Statements elsewhere that §8.4 does not cover are still unverified.

## 1. Problem

Today every traffic source in a twin is a VM running a persona over the
guest agent. That is right for servers of interest and wrong for volume:

- a discovered user LAN of 400 workstations costs 400 VMs, or is cast as a
  handful and loses its shape;
- the internet side is one sink VM with one address;
- `loadgen-*` and `xseg-*` personas exist but are hidden under Advanced and
  are still one process on one VM with one address.

We want load generation that a designer picks on the canvas and that
discovery can assign, with many addresses, real TCP, and payloads a sensor
parses as the real protocol.

## 2. The idea in three sentences

1. Every node group has a split count: **Real N · Emulated M**. Emulated
   instances have a name, a role and an address like any other instance, but
   no VM; a TRex ASTF generator answers for them.
2. Traffic is described as **traffic lines** on a node group: *talks to*
   (peer), *app mix*, *rate*. Client and server are derived from the lines.
3. Generator VMs are planned by the engine, like tap tunnels. The designer
   never places one.

This covers both uses with one setting:

| Use | Setting |
|---|---|
| Replace VMs with emulation | Real 0 · Emulated N |
| Add load on top of real nodes | Real 2 · Emulated 50 |
| Collapse many nodes into one generator | automatic: all emulated instances share planned generators |

## 3. Vocabulary

- **Traffic app:** one application conversation (HTTP browse, REST call, DNS
  lookup, SMB read, SQL query). A catalog entry with a source (a pcap or a
  programmatic ASTF program), a default port, tunables (request and response
  size, think time, keep-alive), and a flag `real_server_ok` (§6).
- **App mix:** a weighted set of traffic apps. This is the thing a user
  picks. It is a persona with `drive: trex-astf`, so `emits`, `requires`,
  `category`, `label` and `blurb` (Add-panel D1) apply unchanged. It replaces
  the hidden `loadgen-*` / `xseg-*` list in the UI.
- **Emulated instance:** an instance of a node group with no VM. It has a
  name (`rack1-web-3`), the group's role, and an address in the group's
  segment.
- **Traffic line:** `{ from: <group>, to: <group | external group>, mix,
  rate_cps, max_concurrent, schedule }`.
- **External group:** an emulated group on the internet segment (§5).
- **Generator:** a VM running TRex in ASTF mode with legs on the segments
  it serves. Planned, not designed.

## 4. Canvas

### 4.1 Selection panel, Traffic section (tfc, live)

For a selected node group:

- **Instances:** `Real [2] · Emulated [0]`. Emulated instances take the next
  free addresses in the segment (existing allocator).
- **Traffic lines** (a small table, add / remove rows):

  | Field | Notes |
  |---|---|
  | Talks to | Peer picker: any node group (real or emulated) or an external group. Search by name or role. |
  | App mix | Filtered to mixes whose `emits` fits the peer's role. |
  | Rate | Connections per second, plus a concurrency cap. Editable while live. |
  | Schedule | Flat, business-hours, or a learned curve (discovery). |

- **Badge** (derived, read-only): client, server, or both; and per line a
  tag **E-W** or **N-S** (§5).
- **Driver per line** (derived, shown as a hint):
  - emulated → emulated: TRex both ends;
  - emulated → real: TRex client-only, only mixes whose apps are all
    `real_server_ok`; others are greyed with "emulate the server end";
  - real → anything: today's guest-agent persona, unchanged.

A line whose *from* group is all real and whose mix is `trex-astf` is
refused with the reason ("TRex cannot send from a real VM's address; add
emulated instances").

### 4.2 On the canvas

- Emulated instances render as part of their group, hatched, with a count
  chip (`2 + 50`). A group with Real 0 renders fully hatched.
- Traffic lines render as thin directed arcs between groups, off by default
  behind a "Traffic" view toggle, reusing the glow overlay. Live, the arc
  width follows the generator's counters.
- **Generators are hidden.** A "Show generators" toggle reveals the planned
  VMs and their legs, read-only.
- **Design health line** gains: total planned rate against the twin's
  traffic budget, and unmet lines ("web → db: no server end").

### 4.3 Add panel

- Tools → **Internet** gains two options: *Internet users* and *Internet
  services* (§5).
- Tools → **Emulated group** (§9 T11 D): an emulated-only group on the
  segment it is dropped on.
- App mixes appear under each card's role list as "traffic only" roles, and
  in search. The Advanced-only "Traffic generators" category goes away once
  the old `loadgen-*` personas are migrated or retired.

### 4.4 Built (minimal phase 3, 2026-11-24)

Contract: `ui/src/features/edit-canvas/SPEC.md` ("Emulated instances and
traffic lines"). Built: §4.1's instances split (Real 0 shown as a hint, te
refuses it), the lines table (talks to, app mix filtered by the server end's
role, rate and concurrency cap; no schedule), the badge and E-W / N-S tag,
the row reasons (the TGN rules the canvas can see and the planner's
one-generator limit), "no traffic" for a real group or member (§9 T12); §4.2's
hatched external group with its count chip and the design health line as
the Twin panel's traffic summary (planned cps against `budget`, planned
generators); §4.3's Internet users / Internet services, and (2026-11-25, §9
T11 D) an **Emulated group** tool that places the same tfc-only group on any
segment; its lines are E-W. Not built: traffic
arcs, "Show generators", live rate edit, schedules, a hatched part on an
internal group's icon, app mixes in the role lists.

## 5. East-west and north-south

Direction is derived from where the two ends sit; nothing extra is
configured.

- **East-west:** both ends internal. Same segment, or across routers.
- **North-south:** one end is an external group on the `internet` segment:
  - **Internet users:** emulated clients with a public-looking address pool;
    lines go inward (to web, VPN, mail).
  - **Internet services:** emulated servers with a public-looking pool;
    internal groups have lines outward (browsing, SaaS, updates, DNS).

  Pools come from a reserved documentation or operator-chosen range and are
  routed through the generator's leg on the internet segment. The existing
  internet sink stays for real-VM traffic.

Example on `three-tier-dc-manual` (9 real VMs untouched):

| Line | From | To | Type |
|---|---|---|---|
| 1 | Internet users ×2000 | `rack{1,2,3}-web` (real nginx) | N-S, client-only HTTP |
| 2 | `rack1-web` +20 emulated | `rack1-db` +1 emulated | E-W in rack, TRex both ends |
| 3 | `rack1-web` emulated | `rack3-db` emulated | E-W across cores |
| 4 | `rack2-web` emulated | Internet services | N-S outbound |

## 6. Limits to state in the UI and docs

- **No traffic from a real VM's address.** "Add on top" of a real client
  means emulated siblings; of a real server means emulated clients aimed at
  it.
- **Client-only against a real service** works only for conversations the
  real service answers the same way every time (plain HTTP GET to nginx).
  Anything with a server nonce or negotiated crypto (SQL logins, TLS, SMB
  auth) needs TRex at both ends. `real_server_ok` on the traffic app records
  this; default false.
- **TLS between two emulated ends** is a replayed capture: a sensor sees a
  well-formed handshake, SNI and certificate, but nothing is decrypted or
  validated. Good for sensor metadata, not for testing a TLS-inspecting
  device.
- **Lines are independent.** An emulated request to a real web server does
  not cause a database call. Chains are not correlated.
- **Scale is virtual-NIC scale.** The budget is connections per second and
  Mbps per twin, bounded by the vnets, the routers and the mirrored tap
  path. Not millions of flows.

## 7. Discovery

Persona synthesis gains one decision per discovered group: **real or
emulated**.

- Default **real:** infrastructure and servers of interest (DC, DNS, file,
  database, anything with Windows-role evidence), and anything an attack
  step may land on.
- Default **emulated:** high-cardinality endpoint groups (workstations,
  IoT, phones) above a threshold, and all external peers, which become
  Internet users or Internet services.
- The operator can flip any group on the canvas (§4.1).

Traffic lines are synthesized from observed edges
(`src group, dst group, service`) using features the learners already
produce:

| Line field | From |
|---|---|
| mix (apps and weights) | `service` / `dst_port` shares per edge |
| rate | flows per window |
| app tunables | `flow_size_q`, `duration_q`, `interarrival_q` |
| schedule | `subbucket_flows` |

Sources with payloads (pcap) may later yield site-specific traffic apps
(§11 phase 5). Flow-only sources (SIEM) map service and port to the
built-in app library.

**Fidelity check:** tap the running twin, run discovery on that capture,
and diff the imprint against the original. This is the acceptance for
discovered traffic.

## 8. Storage and engine (built 2026-11-24, phase 2)

The contract of what was built is `engine/src/axrange/trafficgen/SPEC.md`;
this section records the shape and where it lives.

### 8.1 Where it is written

As proposed: the te schema does not change. `budget`, `emulated` and
`lines` live in the tfc profile (`trafficgen/profile.py`, hooked into
`parse_traffic_profile`; unknown keys inside the blocks are refused).
External groups are tfc-only (`external: true`, `segment`, `role`). The
gate's profile is `catalog/twins/three-tier-dc-manual/tfc/trafficgen.yaml`.

### 8.2 Planning

`trafficgen/plan.py`, pure and deterministic (a golden plan pins it):

1. addresses: each emulated group takes the first contiguous block of free
   addresses in its segment (ASTF pools are ranges), read from a static
   view of the te file's expansion (`trafficgen/twin.py`); each generator
   leg then takes one address;
2. one generator VM per distinct (client segment, server segment), one TRex
   port pair each (A1, A3, A5); an emulated group on two generators is
   refused in this phase;
3. one document per generator for the one generic ASTF profile
   (`trafficgen/astf_profile.py`); programs rendered to hex at plan time;
4. no router routes (in-segment addresses, A2).

Ops (`trafficgen/compose.py`): the catalog's clone / hardware / cloud-init
/ attach (literal inputs from the te deploy's recorded bridges and vnets) /
start / wait-guest-agent, then `provision-generator`, `load-traffic-profile`,
`start-traffic` (OP-TFC-030..050); `update-traffic` (OP-TFC-060) and
`stop-traffic` (OP-TFC-070) run outside apply. Validator rules PSN-120..140
and TGN-010..070 (`trafficgen/validate.py`). Destroy removes the generators
through their `clone-vm` rows.

### 8.3 Driver

`personas/drivers/trex_generator.py` beside the per-VM `trex_astf.py`:
pushes the in-VM wrapper (`trafficgen/guest_tg.py`), the generic profile,
the document and replay files over the guest agent, legs found by MAC. In
the VM one controller per TRex owns the ASTF client (A6), reconciles a
desired state, re-asserts the namespace addresses, holds each line under
`max_concurrent` and the budget's Mbps by lowering its multiplier, and
writes per-line stats; `GET /api/tfc` and `axrange tfc status
--adapter-config` read them. Live rate: `axrange tfc update-traffic`,
`POST /api/deploys/{id}/traffic-lines/{line}`.

**UI review fixes (2026-11-24).** TGN-060 (an app mix in `assignments[]`,
i.e. on real VMs with no emulated instances) runs on every tfc profile, not
only one with lines: in Check / Save (`POST /api/validate`, the document PUT),
in `tfc validate`, and in `resolve_traffic_bindings`, so every apply refuses
it. The canvas's persona dropdowns and the Add panel's role picker hide app
mixes until the instances split exists (§4). `trex-test` is the Phase A
spike rig (per-VM `knobs.side` driver, hand-placed TRex hosts); its
descriptions say so, and the trafficgen engine does not read it.

Not built in phase 2 (open): a narrowing re-apply that drops a whole
generator leaves its VM until a tfc destroy (the dropped lines on a kept
generator are removed). Built since (§8.3a): lines in `POST /api/tfc`'s
body, and the tap tier selecting generator legs.

### 8.3a API, Check and Deploy (built 2026-11-24, canvas task)

- `POST /api/tfc` takes `budget`, `emulated[]` and `lines[]` (typed, unknown
  keys refused) into the same `parse_traffic_profile` and apply as a file;
  the TGN checks run in `prepare_lines` at apply, as for a file.
- The API's tfc apply and the Deploy follow-on pass the image manifests (the
  generator template) and the twin's folder in the serve's catalog; before,
  lines planned from the API failed on "need the images root".
- Check / Save of a twin document run `check_profile_file` (TGN-010..050;
  TGN-060 as before; TGN-070 is the deploy target's question, asked at apply)
  and the planner on each tfc profile with `emulated[]` / `lines[]`, and list
  every refusal. The planner's two-generator refusal names both lines.
- Deploy order: a twin whose default tfc profile has lines runs te → tfc →
  tap, so the generators stand when the tap plans; a tfc started on its own
  under a standing tap re-applies the tap plan.
- **The tap tier selects generator legs** (closes T3 point 8's follow-up, §9
  T13): `o2control/taps.py` `_with_generator_legs` adds the standing tfc
  deploy's generator VMs to the twin inventory the tap resolves against, so a
  segment tap mirrors their legs, and a leg on a native switch becomes a port
  of that switch (its OVS port), so the switch's SPAN names it.
- `GET /api/deploys/{id}` ops carry their `scope`; the UI groups a tfc
  deploy's generator ops by it.

### 8.4 TRex constraints that shape the plan

Verified by the spikes (§10.1); the list is kept in `engine/src/axrange/trafficgen/SPEC.md`
("TRex constraints the plan must respect").

## 9. Decisions for sign-off

Outcome 2026-11-24: **T1, T2, T3, T5 signed off** and built (phase 2).
2026-12-01: the first traffic-app batch is built (§10.3). **T16** (rate and
cadence on lines) was first proposed here (as T14); 2026-12-02 it is
re-proposed in §14.3, which supersedes the text here. T14–T17 are numbered
as in §14.3.
T4 is decided for external groups only (tfc-only, part of T2); internal
Real 0 groups stay open. **T6** is proposed (in-segment) and built that way
for phase 2, not yet signed off on its own. **T7, T8, T9 open.**
UI review 2026-11-24: T1 had been treated as granted on an implicit reply
(the SPEC.md instruction), recorded here as such. No T10: hand-placed TRex
hosts in te (`trex-test`) are the spike rig, not proposed as the product
model.

- **T1:** persona `drive: trex-astf` and a traffic-app catalog
  (`catalog/traffic/apps/`), served through the existing persona and a new
  read-only apps endpoint.
  **Signed off 2026-11-24**, amended by the user: the feature gets its own
  `engine/src/axrange/trafficgen/SPEC.md` (the apps registry moves to
  `axrange.trafficgen.apps`). A mix is a `trex-astf` persona with a `mix:`
  list; apps live in `catalog/traffic/apps/<id>/app.yaml`;
  `GET /api/personas` adds `mix` and `real_server_ok`;
  `GET /api/traffic-apps[/{id}]` is read-only. Contract: the spec ("Config").
- **T2:** tfc profile gains `emulated`, `lines` and `budget` (§8.1).
  **Signed off 2026-11-24** ("approved as written"). Fitted to the real
  parser (`o2control/traffic.py: parse_traffic_profile`). Three optional
  top-level keys beside `target`, `roles`, `assignments`, `replay`; nothing
  existing changes. A profile with only the new keys is valid. The parser
  ignores unknown top-level keys today, so inside the new blocks every
  unknown key is refused (fail loud).

  ```yaml
  traffic-profile:
    target: three-tier-dc-manual
    assignments:                     # unchanged: the twin's real personas
      - { role: web-tier, persona: web-tier }
      - { role: db-tier,  persona: db-tier }
    budget: { cps: 100, mbps: 60 }   # required when lines[] is present
    emulated:
      - { group: rack1-web, count: 20 }   # a te node group: role and segment from te
      - { group: rack3-db,  count: 1 }
      - { group: rack2-web, count: 5 }
      - { group: internet-users, external: true, segment: internet,
          role: internet-user, count: 200 }
    lines:
      - { from: rack1-web, to: rack3-db, mix: sql-oltp, rate_cps: 20, max_concurrent: 100 }
      - { from: internet-users, to: rack2-web, mix: web-browse, rate_cps: 30 }
  ```

  | key | type | rule |
  |---|---|---|
  | `budget.cps` | number > 0 | ceiling on the sum of `lines[].rate_cps`, at validate and on every `update-traffic` |
  | `budget.mbps` | number > 0 | ceiling on estimated Mbps (rate × app bytes) at validate; enforced live by the generator's controller (below) |
  | `emulated[].group` | string | a te node group name (`nodes[].name`), or an external group's name; each at most once |
  | `emulated[].count` | int ≥ 1 | instances added to the group, named `<group>-e01`… |
  | `emulated[].external` | bool, default false | true: a tfc-only group, not in te |
  | `emulated[].segment` | te segment name | required iff `external` |
  | `emulated[].role` | string | required iff `external`; else the te group's role |
  | `emulated[].start` | IPv4, optional | first address to try; default: the segment's lowest free address |
  | `lines[].id` | string, optional | default `<from>--<to>--<mix>`; unique; the handle `update-traffic` takes |
  | `lines[].from` / `to` | group name | must appear in `emulated[]` (this phase: both ends emulated) |
  | `lines[].mix` | persona id | a `trex-astf` persona with `mix:` |
  | `lines[].rate_cps` | number > 0 | new connections per second for the whole line, split over the mix by share |
  | `lines[].max_concurrent` | int ≥ 1, optional | default `rate_cps × 10` |

  - **Addresses** are allocated at plan time, deterministically: ascending
    from `start` (or the lowest host address) in the group's segment,
    skipping the gateway, every router leg, every te host address (pinned in
    te or recorded in the deployed inventory) and addresses already handed
    out. The policy is T6's proposal (in-segment, spike A2).
  - **Groups → hosts:** the planner reads the twin config's `nodes[]`
    (read-only; group name → instance ids, as `static_hosts_from_twin_config`
    does) and the deployed inventory (ids → IPs). The te file is never
    written.
  - **Caps are enforced in the generator, not only at validate.** Rate:
    each app's template `cps` is the line's rate times the app's share, and
    TRex's scheduler holds it (A1, A6). Concurrency and Mbps: TRex ASTF has no
    per-profile cap, so the in-VM controller reads each line's active flows
    and the generator's tx rate every few seconds and lowers that line's
    `mult` while it is over `max_concurrent` or the budget's Mbps, and
    `update-traffic` refuses a rate whose sum exceeds `budget.cps`.
  - **This phase refuses**, with a reason: a line whose `from` or `to` has no
    emulated instances, any line to a real server, and a `from` group that is
    all real.
  - **Externals are tfc-only groups.** This decides T4 for external groups
    only; an internal Real 0 group stays open under T4. Their pool is free
    addresses of the named segment (A2), not a public-looking range; T7 stays
    open.
  - Not in T2: schedules, per-line port override, client-only lines.

  *Cost of no* (lines on te instead): every traffic change becomes a te
  redeploy, against the design's "te does not change".
- **T3:** the tfc tier may plan and deploy generator VMs.
  **Signed off 2026-11-24** ("approved as written").

  1. **Model: hand-composed ops, like the tfc and tap tiers, not the O2
     surface's IR route.** The O2 surface builds an IR and runs
     `build_plan_and_ctx(tier="o2")`, but that emits the networks too. A
     generator joins the te's *existing* bridges, so, like `taps.py`, the tfc
     tier reads the te deploy's recorded outputs (bridge names, VLAN tags,
     vnet ids) and composes `OpInstance`s by hand. They run through the same
     executor and are torn down by `planner.teardown.destroy_deploy`. Naming
     and teardown already support it: `vm_name_for_host(tier="tfc")` gives
     `tfc-<6hex>-<host>`, and the tfc teardown gate accepts that shape.
  2. **Ops per generator,** reusing catalog ops with literal inputs:
     `clone-vm` (template from the `generator` image profile → binding),
     `configure-vm-hardware` (cores and memory per T5),
     `attach-vm-to-switch-port` (OVS segments: `bridge_name`, `vlan_tag`) or
     `attach-vm-to-vnet` (SDN segments: `vnet_id`) per leg, with deterministic
     MACs (`mac_for_nic`); then `start-vm`, `wait-guest-agent`. Then five new
     config-class ops over the guest agent (catalog `OP-TFC-020`…`060`), run
     by the tfc tier's existing guest-agent backend beside `drive-persona`:

     | op | does | retry |
     |---|---|---|
     | `provision-generator` | push the wrapper, generic profile and `trex_cfg.yaml`; offloads off, hugepages, `/32`s on the port namespaces; (re)start the TRex unit | converges: re-renders everything, restarts the unit only if `trex_cfg` changed, adds addresses idempotently |
     | `load-traffic-profile` | one ASTF profile per line (profile id = line id) from the generator's profile JSON | remove the profile id, then load |
     | `start-traffic` | start each line's profile with its client port mask | no-op if already transmitting |
     | `update-traffic` | `update(mult)` for one line, live (not in the apply plan; §5 below) | idempotent (sets, not adds) |
     | `stop-traffic` | stop and remove a line's profile (a line dropped on re-apply) | no-op if absent |

     The wrapper is the one controller per TRex process (A6): it owns the
     `ASTFClient`, enforces `max_concurrent` and the budget's Mbps (T2), and
     writes per-line stats for `heartbeat`. One tfc deploy holds both the
     existing `drive-persona` ops and the generator ops, with no dependency
     between them, so the real personas run as today.
  3. **Grouping: one generator VM per distinct (client segment, server
     segment) of the lines.** Lines that share a combination share its VM.
     Each VM runs one TRex process with one port pair: client leg on the
     `from` segment, server leg on the `to` segment (a same-segment
     combination: client leg's `default_gw` = the server leg's IP, §8.4).
     Reason: in a single-pair process any pool size works (A1, A5); with N
     pairs every pool needs more than N addresses (A3), and the gate's
     `rack3-db +1` is a 1-address pool. Packing several pairs into one VM is
     a later planner optimisation behind the same output, not phase 2.
     Gate: `rack1-lan → rack3-lan` and `internet → rack2-lan` → **2 VMs**,
     each 2 legs, 2 vCPU, 2.2 GiB. Planned names `gen-<from-seg>--<to-seg>`;
     leg IPs are allocated like emulated addresses (T2), one per leg.
  4. **Images root:** tfc apply now needs the images root (`--images`, the
     API's existing setting), but only when the profile has lines. A profile
     without lines plans exactly as today.
  5. **Live rate change:** `axrange tfc update-traffic <tfc-deploy> --line
     <id> --rate <cps>` and `POST /api/deploys/{id}/traffic-lines/{line}`
     `{rate_cps}`. Both check `budget.cps`, run `update-traffic` on that
     line's generator, and record the new rate on the deploy, so status and a
     later re-apply agree. Re-applying the tfc file with only a rate changed
     plans `update-traffic` instead of a reload.
  6. **Status:** per-line counters (connections opened, established,
     errors, bytes) come from the wrapper's stats through `heartbeat`, and
     appear in the tfc status the API already serves, keyed by line id.
  7. **Destroy:** tfc destroy removes the generator VMs (`clone-vm`'s cleanup)
     with everything else in the tier. A te destroy cascades as today.
  8. **The tap tier is unchanged in phase 2,** a documented limit. The spans
     select the te's ports, so a routed line is still mirrored (once per
     direction, on the router legs of its two segments), which is what the
     gate's two lines are. A same-segment generator↔generator line is
     invisible to the sensor until the tap tier also selects generator legs.
     That is a follow-up to sign off separately, not part of T3.

  *Cost of no* (generators as te nodes instead): a traffic edit becomes a te
  redeploy, and te would carry tfc-only VMs.
- **T4:** how a Real 0 group is declared (te `count: 0`, or tfc-only).
- **T5:** a `generator` image (TRex baked in) and its profile.
  **Signed off 2026-11-24** ("approved as written"): no new image; the
  generator is `trex-astf@v1` behind a Proxmox-only `generator` image
  profile. Contract: `engine/src/axrange/trafficgen/SPEC.md` ("Generator image").
- **T6:** address policy for emulated instances after spike S2: in-segment,
  or routed stub pools.
  **Proposal after A2 (not signed off):** in-segment. Emulated instances take
  free addresses in their group's segment (the existing allocator), and the
  generator's wrapper adds them as `/32`s on its port namespace under
  `stack: linux_based`. No `configure-routing` change. Routed stub pools only
  where a segment has no free addresses.
- **T7:** external pools: which ranges, and that they are routed at the
  internet segment.
- **T8:** discovery default threshold for "emulate this group".
- **T9:** retire or migrate `loadgen-*` / `xseg-*`.
- **T12 (recorded, no new key):** "no traffic" for a real group or member,
  so a twin runs TRex-only while its real VMs stay up idle. Written in
  today's vocabulary: no assignment resolves to those hosts. Their own
  `node:` bindings are removed, and a `role:` binding covering them is
  replaced by `node:` bindings (same persona, intensity, schedule) for the
  role's other hosts. Cost: the profile stops being role-general for that
  role (a later count change does not pick up new instances). The
  alternative, an `exclude:` list on a role assignment, is a tfc schema
  change and would need sign-off; not proposed unless the cost bites.
- **T13 (asked for in the canvas task, item 6, 2026-11-24):** the tap tier
  selects generator legs (T3 point 8's follow-up), built as §8.3a describes.
  T7 is not raised: external groups take free addresses of their segment,
  as the gate run did.
- **T11 (raised by the canvas task, item 5, 2026-11-25; decided D): one
  generator with several port pairs**, so an emulated group can be in lines
  to more than one segment (gate example: `internet-users → rack1-web` and
  `rack1-web → rack3-db`; today Check refuses the second line with the
  two-generator reason).
  *What is already generic:* `compose.py`, the in-VM wrapper (`guest_tg.py`:
  `port_limit` = legs, one namespace per port, `client_mask = 1 << client_port`,
  the A3 "port" mode) and `astf_profile.py` take any number of legs and a
  per-line `client_port`. Packing pairs is a planner change.
  *Why it is not contained:*
  1. **Pool split (A3, `trafficgen/SPEC.md` "Pools"):** with N pairs in one
     process, a profile limited to one client port uses 1/N of each pool, and
     every pool needs more than N addresses. On a 2-pair generator, Internet
     users ×200 originate from 100 addresses, and `rack3-db` ×2 is refused
     (2 ≤ N). The canvas's counts would no longer mean what they say.
  2. **One group on two legs of one segment (not spiked):** `rack1-web` is
     the server leg of pair 0 (odd port) and the client leg of pair 1 (even
     port), both on `rack1-lan`. An address can have one ARP owner on that L2
     (two namespaces answering for it flap the MAC). So pair 1 must send from
     addresses it does not own, and the return traffic lands on pair 0's
     port. Spike S3 gave every leg its own pool, so this is unproven.
  *Options:*
  - **B (recommended): spike S3b on dev45, then build.** Spike: one TRex VM
    (not a twin change), 4 legs, pair 0 `internet → rack1-lan`, pair 1
    `rack1-lan → rack3-lan`. `rack1-web`'s /32s sit only on port 1; pair 1's
    profile originates on port 2 with those sources. Pass means: pair 1 flows
    established, 0 drops, return frames counted on port 1, Zeek `SF` on the
    span. The spike also tries undoing the 1/N split by widening the profile's
    range, so that pair k's slice is exactly the group's block.
    Build, if it passes:
    - one generator per connected set of segment pairs (groups link pairs);
    - legs 2k/2k+1;
    - one ARP owner per (group, segment), the first leg in line order;
    - `client_port = 2k` per line, and sizing with `pairs = N`;
    - single-pair stays the fallback for any set the spike's checks exclude
      (or any pool ≤ N), and then the two-generator refusal stands.

    Cost: about ½ day of spike, plus about 1 day for the planner, document and
    tests (golden plan for the gate twin, two-segment group, fallback). If the
    spike fails on point 2, fall back to C or D.

    **S3b outcome (dev45, 2026-11-25; §10.1): B fails on point 2. The split in
    point 1 can be undone.** Return traffic for an address is delivered only
    on the leg that answers ARP for it, and TRex resets it there when the flow
    belongs to another port. Whichever leg owns `rack1-web`, the other role's
    flows die (R1 0/595, R2 86/599). Widening each profile's range so that
    pair k's 1/N slice is the group's block made every pair use all its
    addresses (R3: 20/20, 4/4, 4/4, 2/2), and with that, rule 1 no longer
    counts against multi-pair. So B as written is not built. What is left:
    C, which now fits the gate (with widening, each slice is used whole), or D.
    The diff below is kept for the record; a C build would reuse its grouping,
    legs, `client_port`, sizing and widening, and replace "one owner leg" with
    "disjoint slices per leg".
  - **C: split the group by role, no spike.** A group in lines on two pairs
    gives each leg a disjoint slice of its addresses (the proven A3
    mechanics). Cost: about 1 day. Semantic cost: the "both" group's client
    addresses are not its server addresses, and with the 1/N split each slice
    needs more than N addresses. `rack3-db` ×2 and `rack1-web` ×4 do not fit
    the gate's two pairs. *After S3b:* with widening, each slice is used whole
    and needs no more than one address, so the gate fits: `rack1-web` ×4 is 2
    serving and 2 calling. S3b's R0 and R3 ran exactly this layout (both
    pairs `SF`). The canvas would show the split on the row (e.g. "rack1-web:
    2 serve Internet users, 2 call rack3-db").
  - **D: no build.** The row's two-generator reason stands, and the twin
    models two emulated groups (e.g. `rack1-web-front` serving Internet users
    and `rack1-web-back` calling `rack3-db`). Cost: none; the canvas shows two
    groups.

  **Decided 2026-11-25: D.** No planner change; a group's lines stay on one
  (from segment, to segment) pair, and the two-generator reason stands. A
  group that both serves and calls across segments is modelled as two
  emulated groups. Two ways to do that:
  - **From the canvas today:** add a second node group on the segment (e.g.
    `rack1-app`: Real 1, "no traffic", Emulated 4) and put the other line on
    it. Real 0 is still refused (T4 open for internal groups), so this costs
    one idle real VM. Checked: `internet-users → rack1-web` plus
    `rack1-app → rack3-db` passes Check (0 errors, 2 generators).
  - **Emulated-only:** `emulated: { group: rack1-web-back, external: true,
    segment: rack1-lan, role: web-tier, count: 4 }` already passes TGN and the
    planner (TGN-030 allows `external` on any segment). **Built in the canvas
    2026-11-25** (asked for by the user): Tools → *Emulated group*, dropped on
    a segment; no real VM. Checked: `internet-users → rack1-web` plus
    `rack1-web-2 (emulated, rack1-lan) → rack3-db` passes Check (0 errors).

  *Exact diff if B is signed off and S3b passes* (contract text; code
  follows it; not built, see the outcome above):
  ```diff
  --- engine/src/axrange/trafficgen/SPEC.md  (Grouping)
  -One generator per distinct (client segment, server segment) of the lines;
  -lines sharing that pair share the generator. One TRex port pair per generator.
  +One generator per connected set of (client segment, server segment) pairs,
  +two pairs being connected when an emulated group is in lines on both. Pair k
  +is ports 2k (client) / 2k+1 (server); a line carries `client_port: 2k`.
  +An emulated group's addresses have one owner leg per segment (the first leg
  +in line order); other legs on that segment originate from them without
  +answering ARP. A set with a pool of N or fewer addresses (N = its pairs)
  +is planned single-pair, and a group then on two generators is refused (PLAN).
  --- engine/src/axrange/trafficgen/plan.py  (module docstring)
  -Grouping (T3 §3): one generator per distinct (client segment, server segment)
  -of the lines; lines sharing that pair share the generator. Each generator runs
  -one TRex process with one port pair: ...
  +Grouping (T3 §3, T11): one generator per connected set of segment pairs;
  +pair k = ports 2k/2k+1; one ARP owner leg per (group, segment); single-pair
  +fallback when any pool of the set holds N or fewer addresses.
  --- engine/src/axrange/trafficgen/plan.py  (plan_lines)
  -    combos: dict[tuple[str, str], list[Any]]   # one generator each
  +    sets: list[list[tuple[str, str]]]          # union-find over pairs sharing a group
  -    owner check raises "would need two generators" for any shared group
  +    owner check raises only across sets left single-pair by the pool rule
  -    legs = (Leg(CLIENT_PORT, ...), Leg(SERVER_PORT, ...))
  +    legs = [Leg(2k, client...), Leg(2k+1, server...) for k, pair in enumerate(set)]
  -    "namespaces": {str(leg.index): list(leg.addresses) for leg in legs}
  +    "namespaces": {str(leg.index): owned addresses only}
  -    "client_port": CLIENT_PORT
  +    "client_port": 2 * k
  -    cores, mem = sizing(pairs=1, legs=len(legs))
  +    cores, mem = sizing(pairs=len(set), legs=len(legs))
  --- generator_host_id
  +    multi-pair name: gen-<first client seg>--<first server seg>-x<N>
  ```
  Canvas: one change. `edit/traffic.ts` `plannedGenerators` / `generatorClash`
  mirror the connected-set rule; the row's reason text still comes from the
  planner at Check.

- **T16 (first proposed 2026-12-01; superseded 2026-12-02):** rate and
  cadence on lines. The current proposal, with the per-host spacing
  figures, the step mappings and the floor from spike S7 (§10.3), is in
  §14.3. The 2026-12-01 text is in git history (`9eac551`).

## 10. Spikes (before any sign-off beyond T5's image)

Run on dev45 against `three-tier-dc-manual`. Each ends with numbers or a
pasted output.

- **S1 TRex in a VM:** ASTF low-end mode on Proxmox SDN vnets. Max stable
  connections per second and Mbps for the stock HTTP profile across
  rack1 → rack3; CPU on the generator, the routers and the Proxmox host;
  with and without the tap tier.
- **S2 Addressing:** emulated client and server addresses inside
  `rack1-lan` next to real hosts. Does the gateway resolve them? If not,
  prove the routed stub pool.
- **S3 Port pairing:** one generator serving three (client, server) segment
  combinations. Pairs, VLAN sub-interfaces, or multiple instances; which
  works and what it costs.
- **S4 Sensor fidelity:** Zeek over the tapped capture of S1 produces
  `conn` with sane `conn_state`, plus `http`; repeat for a DNS and a
  replayed-TLS app (`dns`, `ssl` with SNI).
- **S5 Client-only:** TRex client against the real nginx on `rack1-web01`;
  and confirm the expected failure against mariadb.
- **S6 Live rate change** without restarting flows.

### 10.1 Results (dev45, 2026-11-24, TRex v3.08, spike VM 9701)

Scripts and raw output: `~/.axrange/spikes/trex-astf/` (outside the repo).

| Spike | Result | Evidence |
|---|---|---|
| A0 image | Reused template 102 (`img-trex-astf`, volid `axrpool:base-102-disk-0`, Debian 12, TRex v3.08). Apache-2.0. | `/opt/trex/VERSION`; upstream `LICENSE` |
| S1 throughput | 201.5 cps, 55.3 Mbps, 0 drops, 0 retransmits (GRO off), rack1→rack3 via agg-1, tap attached. agg-1 ≤ 14 % of 1 vCPU, cores < 1 %, generator 35–52 % of one core, host +2–3 % over a 31 % baseline. No-tap run not done (tap destroy not permitted in the session). | `out/a1-tap-*` |
| S2 addressing | Legacy and bare `linux_based`: gateway ARP `FAILED`. `linux_based` + namespace `/32`s: agg-1 resolves 10.200.2.100 → port MAC, 299/299 flows. | `out/a2-*` |
| S3 pairing | One TRex, 6 legs, 3 pairs, one core: rack1→rack3, rack1→rack1 (L2 direct), rack2→internet, 263–265 flows each, 100 % established; cross-pair works. VLAN sub-interfaces do not apply here: each rack segment is its own OVS bridge. Intermittent server retransmits on the rack2→internet path on a first run after idle (0 on repeat runs); no drop counter moved; not root-caused. | `out/a3-*` |
| S4 sensor | Each rack span mirrors only packets *from* the te ports present when it was installed: one span alone sees half flows (`SH`/`SHR`, `possible_split_routing`). Both spans merged: HTTP 316 `SF`, `http.log` GET 200; DNS 190 `dns.log` NOERROR; TLS 1.3 replay of a captured session 126 `ssl.log` established, SNI `portal.corp.example`. Replayed bytes show: `Host: 22.0.0.3`, fixed DNS answer `100.100.100.100`. | `out/a4/` |
| S5 client-only | Programmatic GET to the real nginx on rack1-web01 from 20 emulated rack2 addresses: 599/599, nginx logs 599 × 200. mariadb on rack1-db: 100/100 refused, because it listens on 127.0.0.1 only (Debian default; the twin's `listen: 3306` is not honoured). Its greeting carries a fresh 20-byte scramble per connection, so a replayed login cannot succeed even when reachable. | `out/a5`, nginx access.log |
| S6 live control | `update` ×1→×2→×1 tracked within 5 s; a second profile started and stopped beside two running ones; 0 drops on 182 long (20 s) flows; daemon PID unchanged. | `out/a6.txt` |
| S3b shared group (2026-11-25, §9 T11) | Spike VM 9702 (linked clone of 102) on a te-only `three-tier-dc-trex`; one TRex, 4 legs: 0 internet, 1 and 2 on `rack1-lan`, 3 `rack3-lan`; pair 0 Internet users → `rack1-web`, pair 1 `rack1-web` → `rack3-db`, 20 cps each, 60 s per run. **R1** (`rack1-web` /32s on port 1): pair 0 596/596; pair 1 0/595, with all 2,930 SYN-ACKs delivered to port 1 and RST there (Zeek `S0`). **R2** (on port 2): pair 1 556/598 (early drops = stale router ARP); pair 0 86/599. **R0** (disjoint: serving .200–.203 on port 1, calling .210–.213 on port 2): pair 1 594/594; each pair used exactly its 1/N half of every pool (10/20 clients, slice 0 for pair 0, slice 1 for pair 1). **R3** (R0 plus each range widened so slice k is the group's block): 20/20, 4/4, 4/4, 2/2 addresses used; pair 1 597/597; Zeek `SF` on both client legs. Pair 0 alone also shows server retransmits on the internet path (369, 1,063; 0 drops), so that is not caused by multi-pair (the A3 note). VM deleted and twin destroyed afterwards. | `~/.axrange/spikes/trex-astf/s3b/` |

**What this changes beyond §8.4:**
- **T3 and the tap tier:** a generator added after the tap tier is invisible
  to the rack spans except via router legs, and generator↔generator traffic
  on one segment is never mirrored. Provisioning a generator must be followed
  by re-applying the tap plan with the generator's legs selected.
- **T1 apps:** replayed captures carry their original Host headers, URIs and
  DNS answers. Built-in apps should be programmatic (`ASTFProgram`) with
  templated names; replay stays for TLS-shaped sessions.
- **§6 limits:** `real_server_ok` held for plain GET (100 %). A twin's real
  databases may not listen on the LAN at all.

### 10.2 Phase 2 deploy gate (dev45, 2026-11-24)

Profile `catalog/twins/three-tier-dc-manual/tfc/trafficgen.yaml` (by hand)
applied with `axrange tfc deploy` from this checkout onto
`three-tier-dc-manual-e6429691`; evidence in `~/.axrange/gate-trafficgen/`.

- **Ops:** every tfc op completed: 9 real `drive-persona` instances (web-tier
  x6, db-tier x3) and both generators' 10 ops each
  (`gen-rack1-lan--rack3-lan`, `gen-internet--rack2-lan`; 2 vCPU, 2253 MiB,
  legs on the te's bridges, VLAN tags 70/90 and vnet + tag 80).
- **Counters climb** (`axrange tfc status --adapter-config`, 30 s apart):
  web-browse 909 -> 1821 established (30.1 cps), sql-oltp 282 -> 930
  (19.8 cps), 0 errors.
- **Sensor:** XPress-SW-A's capture NIC received 19,161 packets in 21 s; of
  the four tap feeds' 17,693 frames in 20 s, 17,524 carry emulated addresses.
- **Zeek 8.0 over the merged feeds:** 948 `SF` flows from 220 distinct
  emulated clients to 6 emulated servers; `http.log` 385 x GET /index.html
  200 Host rack2-web (10.250.0.x -> 10.200.1.5-9); `mysql.log` 380 x login
  app / SELECT / UPDATE / quit (10.200.0.11-30 -> 10.200.2.5); `ssl.log` 185
  x TLS 1.3 SNI portal.corp.example.
- **update-traffic** 30 -> 60 cps on web-browse: 59.6 cps measured
  (5408 -> 7355 in 32 s), TRex PID 538 before and after, 0 errors, the other
  line unchanged.
- **Destroy** removed both generator VMs after one fix (the tfc teardown had
  no node for a placement-less deploy, `d36df1d`). The twin's original
  `tfc/default.yaml` was re-applied after.

**Re-run after the UI review (2c, 2026-11-24 19:50-19:57 UTC).** Same
profile, from this checkout, on `three-tier-dc-manual-e6429691`; evidence in
`~/.axrange/gate-trafficgen/2c-*` and `2c-base/`.

- **te and tfc files byte-identical:** sha256 of `te.yaml` (this checkout and
  the sibling's), `tfc/default.yaml` and `tfc/trafficgen.yaml` equal before
  and after (`te.yaml` 15323ccd...82cf).
- **Ops:** 29 of 29 completed (9 `drive-persona`, 2 x 10 generator ops).
- **Counters from the tfc status the API serves** (`GET /api/tfc`, 31 s
  apart): web-browse 3646 -> 4557 (29.4 cps), sql-oltp 2104 -> 2712
  (19.6 cps), 0 errors. The serve needed `--adapter-config` to read them:
  run from this checkout it no longer found the sibling's `config/adapter.conf`.
- **Sensor:** XPress-SW-A's capture NIC received 18,540 packets in 21 s.
- **Zeek:** 949 `SF` of 982 flows; 220 emulated clients, 6 emulated servers;
  `http.log` 410 x GET /index.html 200 Host rack2-web from 10.250.0.x;
  `mysql.log` 380 logins (10.200.0.11-30 -> 10.200.2.5); `ssl.log` 159 TLS
  1.3 SNI portal.corp.example. 19 `SHR` flows on internet -> rack2: see the
  open retransmit note in §10.1.
- **update-traffic** through `POST /api/deploys/{id}/traffic-lines/{line}`:
  web-browse 30 -> 60, measured 58.8 cps (7172 -> 8995 in 31 s), TRex PID
  539 before and after, 0 errors, sql-oltp unchanged.
- **Limits:** peak 80 cps, about 9 Mbit/s on the capture NIC; host CPU peak
  42 %, routers 4.7 % or less (watchdog, no trip). Generator VMs peaked at
  96 % of one core (2 vCPU each).
- **Destroy** removed both generator VMs (0 left); the original
  `tfc/default.yaml` was re-applied (`tfc-three-tier-dc-manual-e6429691-9c32a024`).

### 10.3 Traffic-app library, first batch (2026-12-01)

Built (one commit each; contract and app table in `trafficgen/SPEC.md`):
`smtp-send`, `syslog-msg` (forms RFC 3164 / 5424), `snmp-poll`, `ntp-sync`,
`dns-lookup` (seven forms), `http-session`, `ldap-search`, `tls-session` (a
corpus of eight captures from `build_corpus.sh`); mixes `mail`,
`infra-telemetry`, `name-resolution`, `directory-lookup`; `web-browse` gains
`http-session` at weight 1 (http-browse 7, tls-session 3: about 9 % of the
line's connections, ~330 KB each). Decided 2026-12-01: `ldap-search` gets its
own mix (`directory-lookup`); the TLS corpus stays in `web-browse`.

Every TRex name below was read out of the pinned release in a linked clone of
template 102 (scratch VM 9703: `trex_astf_profile.py`, `trex_astf_client.py`,
`astf/shared_port.py`, `astf/http_manual_commands_loop.py`); every app was
converted with `astf-sim --full` and read back by Zeek 8.0.

- **Several templates on one port.** v3.08 refuses two server templates on
  one port and address range ("Server for UDP port 53: new IP range ...
  overlaps"); `ASTFAssociationRule(l7_map={"offset": [...]})` tells them apart
  by the client's first bytes, for UDP, TCP programs and replayed captures,
  and refuses a collision ("already registered": offset 11 alone collides on
  the TLS corpus). Built as app forms + planner-chosen `l7_offsets`; a
  server-first app (banner) keeps its port to itself (PSN-150).
- **One-way UDP** (syslog) is valid in the step language as it stands and
  converts: the client sends, the server counts the message. No step change,
  no sign-off item. Zeek writes `syslog.log`; the conn is `S0` (no reply).
- **A template runs at 0.5 cps or more** (schema: "Expected number greater
  than or equal to 0.500000"). With forms, web-browse below ~14.7 cps would
  not have loaded; fixed with a per-line `cps_scale` (SPEC "TRex
  constraints").
- **Template count** (one line, 20 cps, 200 s in astf-sim; one low-end
  generator, 100 cps over a veth pair in VM 9703 for CPU):

  | templates | ratio abort | worst template share error (4,000 flows) | achieved cps | TRex process CPU |
  |---|---|---|---|---|
  | 1 | no | 0 % | 101.2 | 24.9 % of a core |
  | 8 | no | 4 % (6 % with weights 1..8) | 100.5 | 24.8 % |
  | 32 | no | 22 % | 101.6 | 25.1 % |
  | 128 | no | 22 % (scaled) | 101.1 | 24.9 % |

  Idle: 1.6 %. No ratio abort up to 128 templates with equal or 1..N weights
  (the existing per-template nudge holds). CPU is per flow, not per template.
  Template choice is a weighted draw, so a template's share is accurate to
  about `1 / sqrt(its flows)`: over a minute, ten templates at 30 cps are
  each within ~15 %; the line's total is exact. One generator carries well
  over the 10 templates `web-browse` now has; the practical bound is that
  each template keeps >= 0.5 cps after scaling (no limit on count found).
- **In-flow cadence (for T16), astf-sim:** a mirrored `set_var` /
  `set_label` / `jmp_nz` loop of 3 request/response rounds with a client
  `delay_rand(0.5 s, 1.5 s)` between them: 3 rounds per connection, gaps
  0.59 s and 0.60 s, every flow closed. A UDP loop of 4 rounds 2-3 s apart
  with `set_keepalive_msg(8000)` on both sides: 4 rounds, gaps 2.15-3.0 s;
  the same with 6-7 s gaps and the default keepalive: every flow dropped
  after its first round (`udps_keepdrops` 17 of 17).

**S7 (for T16): the lowest rate a line holds.** The real line controller
(`guest_tg.Controller` with `cps_scale`, 08a5577) and the generic profile
over a TRex daemon in VM 9703 (two legs on a veth pair inside the VM, so no
twin traffic), three lines planned from `three-tier-dc-manual` at one flow
per 10 s (`web-browse`, 10 templates, `cps_scale` 256), per 60 s (`mail`,
32) and per 600 s (`name-resolution`, 7 templates, 4096: TRex multiplier
0.000244), 300 s:

| line | expected in 300 s | opened (every 30 s) | errors |
|---|---|---|---|
| one per 10 s | 30 | 4, 7, 10, 13, 16, 19, 22, 25, 28 -> 30 | 0 |
| one per 60 s | 5 | 1, 2, 2, 3, 3, 4, 4, 5, 5 -> 5 | 0 |
| one per 600 s | 0.5 | 1 (at start) | 0 |

v3.08 accepts the scaled profiles and multipliers down to 0.000244 with
these rate ratios; each line's first flow fires at start (phase 0), then the
interval holds to the flow. The 600 s line shows only its first flow within
the 5-minute limit. The same through the live multiplier path on the gate
twin (below; `update-traffic` on running lines whose templates are >= 0.5
cps): one per 10 s 18 flows in 181 s (0.099 cps), one per 60 s 3, one per
600 s 0 (0.3 expected). Per-host spacing live: 200 internet users at 30 cps,
369 gaps between a client's flows in the gate capture, mean 6.667 s, stdev
0.000 (no cap active).

**Deploy gate (dev45, 2026-12-01).** Twin `three-tier-dc-manual-9ec60e20`
(te, then tap to XPress-SW-A: the internet mirror and the three rack spans),
then `catalog/twins/three-tier-dc-manual/tfc/trafficgen-batch1.yaml` by hand:
the two phase-2 lines plus one line per new mix, each between external
emulated groups on a routed path (mail-clients rack1 -> mail-relay rack3,
dns-clients rack1 -> dns-resolvers rack3, ldap-clients rack1 -> dc rack3,
infra-hosts rack2 -> collector rack3). Evidence in
`~/.axrange/gate-trafficgen-batch1/`.

- **Ops:** 39 of 39 tfc ops completed: 9 `drive-persona` (web-tier x6,
  db-tier x3) and 3 generators x 10 (`gen-rack1-lan--rack3-lan` with four
  lines, `gen-internet--rack2-lan`, `gen-rack2-lan--rack3-lan`; 2 vCPU,
  2253 MiB). Real personas still up: nginx active on the six web hosts,
  mariadb on the three db hosts.
- **Counters climb** (`axrange tfc status`, 32 s apart): name-resolution
  447 -> 1099 (20.1 cps), infra-telemetry 120 -> 606 (14.8), web-browse
  1155 -> 2128 (30.1), directory-lookup 112 -> 275 (4.9), mail 112 -> 275
  (4.9), sql-oltp 446 -> 1097 (19.6); errors flat (3 per line from start-up).
- **Sensor:** XPress-SW-A's capture NIC received 39,639 packets in 21 s
  (11 Mbit/s).
- **Zeek 8.0 over the four tap feeds (20 s, merged)**, every row from
  emulated addresses: `smtp.log` 95 (mail-clients 10.200.0.31-40 -> mail-relay
  10.200.2.6, EHLO, envelope, subject, 250 queued); `syslog.log` 170 (infra-hosts
  10.200.1.11-20 -> collector 10.200.2.11; CRON/INFO 109, LOCAL0/INFO 61);
  `snmp.log` 58 (v2c, corp-ro, the sysDescr); `ntp.log` 114 (mode 3 and mode 4
  stratum 2); `dns.log` 380 (dns-clients 10.200.0.41-50 -> 10.200.2.7-8: A for
  three names, AAAA, PTR, SRV, NXDOMAIN); `http.log` 741 (internet-users
  10.250.0.x -> rack2-web 10.200.1.5-9; 366 GET /index.html, 60 sessions with
  6 rows each); `ldap.log` 190 + `ldap_search.log` 95 (ldap-clients
  10.200.0.5-8 -> dc 10.200.2.9); `ssl.log` 151 (every SNI, TLS 1.2 and 1.3);
  `mysql.log` 1,516. 254 distinct emulated clients, 11 emulated servers.
  conn `SF` except syslog (`S0`, no reply) and 37 internet -> rack2 flows cut
  by the capture window or the open retransmit note (§10.1).
- **Limits:** peak 95 cps planned; host CPU peak 43.7 %, routers 5.8 % of a
  core or less (watchdog, no trip).
- **Fixed on the way** (one commit each): the line controller counted only
  `tcps_closed`, so both UDP lines were throttled by `max_concurrent`
  (name-resolution 2.45 of 20 cps) until `udps_closed` counted; and the te
  deploy's `apply-sdn-config` timed out (its tap re-attach scan ran `qm
  config` per running VM per bridge: 77 VMs with new-corp-v3 on dev45), now
  read from the config files (5 s).
- **Closed 2026-12-02 (T16):** `provision-generator` used to push a new
  `tg.py` but restart the controller only when TRex's config changed or the
  controller was down, so a wrapper fix reached running generators only by a
  tfc destroy and deploy (as done here). It now also restarts the controller
  when its code or the generic profile changed.
- Generators destroyed after; the twin's `tfc/default.yaml` re-applied
  (`tfc-three-tier-dc-manual-9ec60e20-54c8d66c`); the te and tap tiers left
  up.

## 11. Phases

1. **Spikes** (§10) and the generator image.
2. **One generator, hand-written tfc.** T1–T3, T5: driver, ops, generic
   profile, 5–6 built-in apps and mixes, TRex both ends. No canvas work.
   Gate: line 3 of §5 runs and the sensor's counters climb.
3. **Canvas.** Instances split, traffic lines table, badges, health line,
   Internet users / services, traffic view toggle.
4. **Client-only and live.** `real_server_ok`, live rate edit, per-line
   counters on the overlay, schedules (rate and cadence on lines: T16, proposed 2026-12-01; §14.3).
5. **Discovery.** Real / emulated decision, line synthesis, the
   rediscover-and-diff check. Later: pcap-derived apps with payload
   scrubbing.

## 12. Acceptance

- **Automated (phase 2):** the planner turns a tfc with lines into
  generators and a profile JSON deterministically; the validator refuses a
  TRex line from an all-real group, a non-`real_server_ok` mix aimed at a
  real server, and a plan over budget.
- **Automated (phase 3):** setting Emulated on a group writes tfc only; te
  is byte-identical; a line's badge and E-W / N-S tag follow its ends.
- **Live (eyes):** on `three-tier-dc-manual`, with no YAML, add the four
  lines of §5, deploy, change line 1's rate while running, and see the
  sensor's counters follow.
- **Discovery:** a twin cast from a pcap with a 200-host user LAN deploys
  with that LAN emulated, and the rediscovered imprint matches the original
  on role census and per-edge flow counts within an agreed tolerance.

## 13. Not in this design

TRex stateless mode, EMU, GTP-U, SIP/RTP and MQTT emulation, physical
generators, a metrics stack, correlated multi-hop transactions, and
impairment. Real protocol services stay real-service personas on VMs.

## 14. Traffic apps as templates: parameters, override layers, acceptance (direction agreed 2026-12-01)

Agreed in direction by the user on 2026-12-01 after the traffic-generation
re-evaluation. The exact schema diffs (T14–T16) still come back for sign-off
before code. Nothing in this section is built unless a line says so.

### 14.1 The model

A traffic app is a **template**: the protocol's message sequence and byte
layout, written once, versioned in the catalog and reused by every twin. What
differs per twin is **parameters** (names, SNI list, paths, sizes, think time,
mix weights, rate, cadence, schedule), which are data.

| Twin made by | Parameters come from | Editable before deploy |
|---|---|---|
| Manual design (canvas) | the app's declared defaults | yes, per line, on the canvas (after T14, T15) |
| Cast from a discovery | the imprint, written by the cast into the same line fields (phase 5) | yes, same fields |

Both paths write to the same place in the tfc profile. The same imprint cast
twice gives the same profile.

Naming is unchanged: the catalog path stays `catalog/traffic/apps/<id>/` and
the term stays "traffic app". "Template" may be used as a UI and docs label.

### 14.2 Where defaults live

Unchanged: each app's `app.yaml` carries a `tunables` section, and the
program in the same file uses the names as placeholders. A placeholder and
its default, bounds and choices are validated together by the loader, so they
are not split into a second file.

### 14.3 Decisions

- **T14 Override layers.** A tunable's value is resolved in a fixed order:
  app default, then mix (persona knobs), then line (`tunables` on the tfc
  line, keyed by app id). The line value is what the canvas or the cast
  writes. Today only the first layer exists: the planner always uses the
  default. Values are validated against the app's declaration at each layer.
  **Direction agreed 2026-12-01; signed off 2026-12-02 (below).**

  **T14 (signed off by the user 2026-12-02 with T14-R, and with the mix
  layer on `mix[].tunables`; built 2026-12-02): override layers on the
  persona mix and the tfc line.**

  *Built 2026-12-02* as below.
  - PSN-160 also runs inside `check_lines` for each line's mix, once per
    mix. The persona catalog checks run only in tests, so without that a
    twin's own mix values would reach the planner unchecked.
  - TGN-130 also renders the layered values (every list element), so a byte
    template's bad address, name or width is a finding instead of a plan
    error. Its message is `lines[{index}].{path}: {detail}`.
  - Number bounds print as integers (`above max 1048576`).
  - T14-R is `desire --state loaded --keep-running`. A test drives a
    re-apply with one changed line against the faked TRex: only that line
    is stopped, reloaded and started.
  - 149 rules. Both golden plans are unchanged.
  - The canvas contract text below is in `ui/src/features/edit-canvas/SPEC.md`,
    marked engine built, canvas not built.

  *The mix layer is `mix[].tunables`, not `knobs`.* On a `drive: trex-astf`
  persona, `knobs` is the per-VM generator form, and PSN-120 refuses a
  persona that carries it together with `mix:`. Knobs are also persona-wide,
  while a tunable belongs to one app. So a mix's value sits on the mix entry
  that names the app.

  *Persona diff* (`personas/schema.py`):
  ```diff
   @dataclass(frozen=True)
   class MixEntry:
       app: str
       weight: float
  +    tunables: Mapping[str, Any] = field(default_factory=dict)   # this mix's values for the app's tunables
  +    variants: Optional[int] = None                              # T17a; None -> the app's
   def _load_mix(pid: Any, raw: Any) -> tuple[MixEntry, ...]:
  -        unknown = sorted(set(e) - {"app", "weight"})
  +        unknown = sorted(set(e) - {"app", "weight", "tunables", "variants"})
  ```
  ```yaml
  # a twin's own persona (twins/<id>/personas/), or a catalog variant of a mix
  mix:
    - { app: http-browse, weight: 7, tunables: { page_title: "Staff Intranet", server_banner: "Apache/2.4.62 (Debian)" } }
    - { app: http-session, weight: 1 }
    - { app: tls-session, weight: 3 }
  ```

  *tfc diff* (`trafficgen/profile.py`):
  ```diff
   @dataclass(frozen=True)
   class LineSpec:
       id: str
       from_group: str
       to_group: str
       mix: str
       rate_cps: float
       max_concurrent: int
  +    tunables: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # {app id: {tunable: value}}
  +    variants: Mapping[str, int] = field(default_factory=dict)                # {app id: V} (T17a)
  -_LINE_KEYS = {"id", "from", "to", "mix", "rate_cps", "max_concurrent"}
  +_LINE_KEYS = {"id", "from", "to", "mix", "rate_cps", "max_concurrent", "tunables", "variants"}
  ```
  ```yaml
  lines:
    - from: internet-users
      to: rack2-web
      mix: web-browse
      rate_cps: 30
      tunables:
        http-browse: { page_title: "Customer Portal", resp_bytes: 24576 }
        http-session: { download_name: "price-list-2027.xlsx", think_ms: 500 }
  ```
  The parser checks shape and fails loud, as it does for every key in these
  blocks:
  - `tunables` maps an app id to a mapping from tunable name to value.
  - A value is a scalar (number, text, true or false) or a list whose
    elements are scalars or `{value, weight}`.
  - `variants` maps an app id to an integer.
  - A mapping anywhere else is refused.
  - An empty `tunables:` or `variants:`, or an app with an empty map, counts
    as none: the parser drops it.

  Whether the names and values are right is left to the validator (below).

  *Resolution* (`apps.resolve_values`, one function shared by the planner,
  the Mbps estimate and PSN-150):
  ```python
  def resolve_values(app, entry, line, peer) -> tuple[dict[str, Any], frozenset[str]]:
      """T14: the app's defaults, then the mix entry's `tunables`, then the
      line's `tunables[app.id]`; the peer placeholders last. Also returns the
      names set above the default: pinned, so T17a's draws skip them."""
  ```
  ```diff
  --- engine/src/axrange/trafficgen/plan.py
               for app_id, share in mix_shares(p):
                   app = apps[app_id]
  -                vals = app.default_values(values_base)
  +                vals, pinned = resolve_values(app, p.entry(app_id), ln, values_base)
  ```
  - A layer replaces a value whole: a list set on a line replaces the mix's
    or the default list, elements and weights alike. Nothing is merged.
  - `variants` resolves the same way: the line's value, else the mix
    entry's, else the app's.
  - A value equal to the default plans the default's bytes. Setting it only
    pins it against T17a's draws.
  - The peer placeholders (`server_name`, `server_ip`, `client_ip`) always
    come from the line's ends and cannot be set at any layer.
  - Three readers use the resolved values:
    - the planner;
    - `validate.form_bytes`, so TGN-040's Mbps estimate sees a larger
      `resp_bytes`;
    - PSN-150, so a mix value that makes two apps on one port open alike is
      caught on the persona.
  - Nothing new goes into the generator document: a line's templates carry
    its rendered bytes, as they do now. A profile with no `tunables` or
    `variants` plans byte-identically (both goldens), and a line that has
    them changes only its own templates.

  *Validator: four rules, persona category, pass 4.*
  ```diff
  --- engine/src/axrange/validator/catalog.py
  +    _R("PSN-160", RuleCategory.PERSONA, ERR, 4,
  +       "Every mix[] entry's tunables and variants are its app's and inside their declaration",
  +       description="A mix's values are its layer of an app's tunables (design §14.3, T14): each name is a "
  +                   "tunable the app declares, each value passes that declaration, and an app appears once "
  +                   "per mix (a line keys its own values by app id). Run on the catalog and, by check_lines, "
  +                   "on each line's mix (a twin's own personas included).",
  +       message_template="Persona '{persona_id}' mix[{index}] app '{app}': {why}"),
  +    _R("TGN-110", RuleCategory.PERSONA, ERR, 4,
  +       "Every app a line's tunables or variants names is in the line's mix",
  +       message_template="lines[{index}].{key}: app '{app}' is not in mix '{mix}' (its apps: {apps})"),
  +    _R("TGN-120", RuleCategory.PERSONA, ERR, 4,
  +       "Every tunable a line sets is one its app declares",
  +       description="The peer placeholders (server_name, server_ip, client_ip) come from the line's ends and "
  +                   "cannot be set.",
  +       message_template="lines[{index}].tunables.{app}: '{name}' is not a tunable of {app} ({why})"),
  +    _R("TGN-130", RuleCategory.PERSONA, ERR, 4,
  +       "Every value a line sets is inside its tunable's declaration",
  +       message_template="lines[{index}].{path}: {value} {why}"),
  -assert _BY_CAT[RuleCategory.PERSONA] == 23, _BY_CAT    # 22 + T15's TGN-100
  +assert _BY_CAT[RuleCategory.PERSONA] == 27, _BY_CAT
  -assert sum(_BY_CAT.values()) == 145
  +assert sum(_BY_CAT.values()) == 149
  ```
  TGN-120's `why` is either "it declares: a, b, c" (or "it declares none")
  or "`server_ip` is filled from the line's peer".

  The value rules are a single function, `apps.check_value(tunable, value)`.
  TGN-130, PSN-160 and the app loader (for a declared default) all call it,
  so the layers can never accept different values:

  | tunable type (T15's API `type`) | a value must be | `why` when it is not |
  |---|---|---|
  | `int` | an integer (not true or false), within `min` / `max` | "is not an integer", "is below min 128", "is above max 1048576" |
  | `number` | a number, within `min` / `max` | "is not a number", the same bounds |
  | `text` | text with no control characters, at most 256 characters | "is not text", "has a control character (\r at 12)", "is 300 characters (at most 256)" |
  | `bool` | true or false | "is not true or false" |
  | `choice` | one of `choices` | "is not one of [...]" |
  | `list` (T15) | 1..`max_items` elements; each a scalar of `item_type` or `{value, weight > 0}`, passing `min` / `max` / `choices`; once layered, at most one list per app carries weights | "has 40 items (max_items 16)", "item 3 is below min 0", "weight -1 is not > 0", "two lists carry weights (path, accept_language); one may" |
  | scalar where a list is declared, or the reverse | - | "is one value; this tunable is a list of text" / "is a list; this tunable takes one value" |
  | `variants` | 1..32, and 1 for an app that opens with a server message | "variants 40 is outside 1..32", "smtp-send opens with a server message; it takes no variants (PSN-150)" |

  A text value goes into a protocol message verbatim, and `send_text` frames
  on CRLF. A CR or LF in a header value would therefore inject a header, so
  control characters are refused at every layer. No declared default has
  one; the longest default today is 80 characters (`user_agent`). A value
  that makes two templates on one port open alike stays the planner's error
  (PSN-150's message, naming the line). Check already runs the planner.

  *API.* `POST /api/tfc` takes the same two keys per line. Lines are dumped
  with `exclude_none`, so a line without them reaches the parser exactly as
  it does today. `GET /api/personas` shows the mix layer, so a client can
  show each field's inherited value.
  ```diff
  --- engine/src/axrange/api/dtos.py
   class TrafficLineDTO(BaseModel):
       ...
       max_concurrent: Optional[int] = None
  +    tunables: Optional[dict[str, dict[str, Any]]] = None   # {app id: {tunable: value}}
  +    variants: Optional[dict[str, int]] = None              # {app id: V} (T17a)
   class PersonaMixEntryDTO(BaseModel):
       ...
       real_server_ok: bool = False
  +    tunables: dict[str, Any] = {}       # the mix layer, as the persona file has it
  +    variants: Optional[int] = None      # T17a
  ```
  ```json
  {"target": "three-tier-dc-manual-9ec60e20",
   "budget": {"cps": 120, "mbps": 80},
   "emulated": [{"group": "internet-users", "external": true, "segment": "internet", "role": "internet-user", "count": 200},
                {"group": "rack2-web", "count": 5}],
   "lines": [{"from": "internet-users", "to": "rack2-web", "mix": "web-browse", "rate_cps": 30,
              "tunables": {"http-browse": {"page_title": "Customer Portal", "resp_bytes": 24576}}}]}
  ```
  A TGN-110, TGN-120 or TGN-130 error refuses the apply the way any other
  TGN error at apply does today.

  *Contract text for `ui/src/features/edit-canvas/SPEC.md`* (added under
  "Emulated instances and traffic lines" when T14 is built, marked "engine
  built, canvas not built"; this task writes no canvas code):
  > - **Parameters** (T14, T15): a line row opens one block per app of its
  >   mix that declares tunables (`GET /api/traffic-apps`, `tunables`, typed).
  >   The form comes from the types, with no per-app code:
  >   - `int` or `number`: a number field with min, max and unit;
  >   - `text`: a text field;
  >   - `bool`: a switch;
  >   - `choice`: a select;
  >   - `list`: a list editor (add, remove, reorder, a weight per element
  >     when the list is weighted, up to `max_items`).
  >
  >   Each field shows its inherited value as the placeholder, labelled
  >   "from mix" (`GET /api/personas`, `mix[].tunables`) or "default" (the
  >   app's). Peer placeholders are never fields.
  > - Editing writes only the names changed, under
  >   `lines[i].tunables.<app id>.<name>`. Clearing a field removes its key,
  >   and an app map or `tunables` left empty is removed too. A line nobody
  >   edited therefore writes no `tunables` key, and the file stays
  >   byte-identical.
  > - `variants` (T17a) is a number per app, 1..32, written to
  >   `lines[i].variants.<app id>` and hidden for an app that opens with a
  >   server message.
  > - Row reasons mirror TGN-110, TGN-120 and TGN-130 per field, in the
  >   rules' own text.
  > - On a deployed twin, a parameter change applies at the next tfc
  >   deploy. That restarts the line, and its open flows end; the panel says
  >   so. te is never written.

  *What changes live and what needs a reload.*

  | change | how it reaches a running twin | on the generator |
  |---|---|---|
  | a line's `rate_cps` | live: `POST /api/deploys/{id}/traffic-lines/{line}` (built) | the multiplier only; open flows are kept |
  | a line's `tunables` or `variants` | re-apply the tfc profile (`POST /api/tfc`, or Deploy tfc) | The VM and TRex keep running (TRex's config holds only ports and addresses), and the new document is pushed. The controller removes and reloads each line whose rendered line changed, at its recorded multiplier. That cuts the line's open flows and restarts its counters. |
  | a mix's `tunables` or `variants`, or an app's defaults | edit the persona or `app.yaml`, then re-apply each twin | as above, for every line that plays that mix; nothing reaches a running twin before its next apply |

  *Today a re-apply also pauses the lines that did not change.*
  `load-traffic-profile` sets every line of the generator to `loaded`, which
  stops it and cuts its open flows, and `start-traffic` starts them again,
  so every line on that generator stops for a few seconds.

  **T14-R (signed off with T14):** `load-traffic-profile` calls
  `desire --state loaded --keep-running`, which leaves a line that is
  already running in the running state. A line whose rendered bytes changed
  is still reloaded by the controller's existing per-line sha check. With
  T14-R, a parameter change restarts only its own line. Without it, every
  re-apply pauses every line on the generator, as it does today.

  *Deploy gate.* One override line goes into the gate profile and must show
  up in both engines' table:
  - after T17a, `dns-lookup`'s query names set on the `name-resolution` line
    (axquery's `dns_query` hint; the Zeek path's DNS identity);
  - an HTTP override such as `path` would show in Zeek's `http.uri` only,
    because axquery reads only Host (G4).

  *Tests:*
  - **Parser:** each shape refusal; empty maps dropped.
  - **Persona loader:** `tunables` and `variants` read; an unknown key still
    refused.
  - **Resolution, one test per layer:** default only, mix over default,
    line over mix; a list replaced whole; peer placeholders untouched; the
    pinned names.
  - **Validator:** one test per code, and per `why` row of the value table;
    the rule-count asserts.
  - **Planner:**
    - a profile with `tunables: {}` plans identically to one without;
    - both goldens unchanged;
    - an override changes only its own line's templates, and every other
      line is byte-identical;
    - TGN-040 sees a resolved `resp_bytes`;
    - PSN-150 is checked with a mix value.
  - **API:** a body with tunables reaches the parser and plans; a body
    without them dumps no key; `PersonaMixEntryDTO` carries the mix layer.
  - **T14-R:** against the faked TRex, a re-apply with one changed line
    removes and reloads only that line, and the others see no stop.

  *Cost:* about 1 day, including T14-R (about 2 h).
- **T15 Tunable metadata.** A tunable may also declare `label`, `unit` and a
  list type (several values for one name, such as paths, query names or an
  SNI list), so the canvas can draw a form with no per-app UI code and the
  planner can expand a list into template variants with the app's rate split
  across them. Today a tunable allows only `default`, `min`, `max`,
  `choices`. **Direction agreed 2026-12-01; signed off 2026-12-02 (below).**

  **T15 (signed off by the user 2026-12-02 as proposed; not built): tunable
  metadata and lists.** Build order: T15, T17a, T14, T16 (T14's `variants`
  and the deploy gate's both-engine override need T17a).

  *Built 2026-12-02* as below, with two details settled in the build: V is
  per form, the longest list *that form uses* (a form using no list stays
  one template, so a list in one of `dns-lookup`'s forms cannot collide the
  others), and the loader runs every declared default through the same
  value check T14's layers will use (`apps.check_value`: type, bounds,
  choices, and text with no control characters, at most 256 characters).
  `TGN-100` is in the catalog (145 rules) and `docs/contracts/VALIDATOR.md`.
  `GET /api/traffic-apps` serves typed tunables and leaves unset keys out.
  Both golden plans are unchanged; a one-element list plans the scalar's
  bytes. `variants` and `draw` on the DTO come with T17a.

  *Schema diff* (`app.yaml` `tunables:`, fitted to `trafficgen/apps.py`):
  ```diff
  --- engine/src/axrange/trafficgen/apps.py
   @dataclass(frozen=True)
   class Tunable:
       name: str
       default: Any
       min: Optional[float] = None
       max: Optional[float] = None
       choices: tuple[Any, ...] = ()
  +    label: str = ""                       # for a form; "" -> derived from the name
  +    unit: Optional[str] = None            # bytes | ms | s | count
  +    item_type: Optional[str] = None       # set for a list: text | int
  +    weights: tuple[float, ...] = ()       # a list's per-element weights (all 1 when not given)
  +    max_items: int = 0                    # a list's longest allowed value
   def _load_tunable(name: str, raw: Any) -> Tunable:
  -    unknown = sorted(set(raw) - {"default", "min", "max", "choices"})
  +    unknown = sorted(set(raw) - {"default", "min", "max", "choices", "label", "unit", "list", "max_items"})
  ```
  ```yaml
  tunables:
    resp_bytes: { default: 8192, min: 128, max: 1048576, label: "Response size", unit: bytes }
    think_ms:   { default: 200, min: 0, max: 60000, label: "Think time", unit: ms }
    path:
      label: "Pages fetched"
      list: text
      max_items: 16
      default:
        - { value: /index.html, weight: 3 }
        - { value: /news/, weight: 2 }
        - /hr/benefits.html                     # weight 1
  ```

  | key | value | rule |
  |---|---|---|
  | `label` | text, 1..40 characters | optional; without it the API derives one (`resp_bytes` -> "Resp bytes") |
  | `unit` | `bytes` \| `ms` \| `s` \| `count` | numeric tunables and `int` lists only |
  | `list` | `text` \| `int` | the tunable holds several values: `default` is a non-empty list whose elements are scalars of that type or `{value, weight}` (weight > 0) |
  | `max_items` | 1..32 | lists only, default 16; a longer default is refused |
  | `min` / `max` | numbers | on an `int` list they bound every element |
  | `choices` | list | on a `text` list every element is one of them |
  | - | - | at most one list per app carries weights; a list cannot also have a T17a `draw`; a server-first app (SMTP, MySQL) declares no list (its templates cannot share a port, PSN-150) |

  A program names a list like any tunable (`GET {path} HTTP/1.1`); each
  variant fills it with one element.

  *API* (`GET /api/traffic-apps[/{id}]`): the tunables map becomes typed.
  Every key it returns today keeps its name and meaning, so readers keep
  working (the console reads none of it yet).
  ```diff
  --- engine/src/axrange/api/dtos.py
  +class TrafficTunableDTO(BaseModel):
  +    type: str                         # int | number | text | bool | choice | list
  +    label: str                        # as declared, or derived from the name
  +    unit: Optional[str] = None
  +    default: Any                      # a list: [{"value": v, "weight": w}, ...]
  +    min: Optional[float] = None
  +    max: Optional[float] = None
  +    choices: Optional[list[Any]] = None
  +    item_type: Optional[str] = None   # lists: text | int
  +    max_items: Optional[int] = None   # lists
  +    draw: Optional[dict[str, Any]] = None   # T17a
   class TrafficAppDTO(BaseModel):
  -    tunables: dict[str, dict[str, Any]] = {}
  +    tunables: dict[str, TrafficTunableDTO] = {}
  +    variants: int = 1                 # T17a
  ```
  `type` is `choice` when `choices` is set, `list` when `list` is, else from
  the default (`bool`, `int`, `number`, `text`). Example:
  `"path": {"type": "list", "item_type": "text", "label": "Pages fetched",
  "max_items": 16, "default": [{"value": "/index.html", "weight": 3}, ...]}`.

  *Planner: a list expands into variants.* For each form of an app on a
  line, V = max(the longest list's length, the app's T17a `variants`, 1).
  Variant i fills every list with element i mod that list's length, so every
  element is played and lists of unequal length pair round-robin; T17a's
  draws apply as T17a says (variant 0 is the first elements and the
  defaults). Shares: variant i gets the form's share x w_i / sum(w), where
  w_i is the weighted list's element weight divided by the number of
  variants carrying that element (1 when no list is weighted), so an
  element's share of the app is its weight's share whatever V is. Variants
  share the form's port and server range, so they must differ in the
  client's first message (PSN-150's rule): a list used only after the first
  message (say a download path) cannot expand, and the plan fails naming the
  app and the list. No shipped app declares a list, so both golden plans
  stay byte-identical.

  *Ceilings, measured on v3.08.* Rate ratios: no abort with up to 128
  templates on one line at equal shares or 1..N (a 128:1 spread; astf-sim,
  §10.3); the only rate floor is the schema's 0.5 cps per template, which
  `cps_scale` lifts. Per generator (2026-12-01, a 2-vCPU, 2253 MiB VM sized
  as a generator, TRex over a veth pair inside it, 100 cps in total):

  | lines x templates | templates | loaded | achieved cps | errors | TRex process CPU | RSS |
  |---|---|---|---|---|---|---|
  | 1 x 128 | 128 | yes | 100.7 | 0 | 24.2 % of a core | 210 MiB |
  | 4 x 64 | 256 | yes | 100.8 | 0 | 24.2 % | 216 MiB |
  | 8 x 64 | 512 | yes | 97.6 | 0 | 24.0 % | 225 MiB |
  | 4 x 128 | 512 | yes | 100.8 | 0 | 24.2 % | 225 MiB |
  | 8 x 128 | 1024 | yes | 100.7 | 0 | 24.5 % | 229 MiB |

  Idle RSS 207 MiB. Templates cost almost nothing (about 22 KiB each); the
  generator's cost is per flow. The binding limits are cps (as now) and a
  template's share accuracy, a weighted draw good to about `1/sqrt(its
  flows)`. **Ceilings proposed: 32 variants per app form (`max_items`, T17a
  `variants`), 128 templates per line, 1,024 per generator**, the measured
  figures, refused at Check by a new rule **TGN-100** ("line L plans N
  templates (ceiling 128)" / "generator G plans N templates (ceiling
  1024)").

  *Tests:* each loader rule; the API's types, derived labels and list
  defaults; expansion (round-robin pairing, weighted shares summing to the
  form's share, variant 0 the first elements); a list used after the first
  message refused; a server-first app with a list refused; TGN-100 at both
  ceilings; both golden plans unchanged. *Cost:* about 1 day.
- **T16 Rate and cadence on a line.** `schedule` (the `at`, `every`, `daily`,
  `diurnal` forms the per-VM driver already has), `per_host_every` as an
  alternative to `rate_cps` (emulated hosts divided by the interval, at plan
  time), and in-flow cadence through tunables plus two step-language
  additions (a random delay, a bounded loop). Needs the low-rate spike
  (one flow per 10 s, 60 s, 600 s) first. **Signed off 2026-12-02 (below).**

  **T16 (signed off by the user 2026-12-02 as proposed, with the `ms` +
  `jitter` delay, the planner's `max_concurrent` default and the controller
  restart on a new `tg.py`; built 2026-12-02): rate and cadence on a line.**

  *Built 2026-12-02* as below.
  - A line without `max_concurrent` now parses to `None`, and the planner
    writes the default. Both golden plans are unchanged.
  - The controller restart covers `tg.py` and the generic profile together
    (`code.json` in the state directory).
  - The controller's cap floor scales with the asked multiplier
    (`0.05 x min(1, asked)`; 0.05 before). A schedule factor under 0.05
    would otherwise have been raised by the cap.
  - The status says `paused: schedule` while a factor of 0 holds.
  - The live gate is in §14.7.

  *Code review of T14-T17a (2026-12-02, before the live gate).* Fixed:
  - **A `repeat` loop stopped waiting after its first pass.** v3.08's
    `recv(n)` waits for a running total (`total_rcv_bytes`), and a loop
    replays the same command. The last receive before the loop and the last
    in its body now pass `clear=True`, and a test computes the release's
    watermarks.
  - **An apply could pass on the old controller's stats** after a restart.
    Provision now waits for stats written after the restart.
  - **Check passed variants the planner refuses.** TGN-130, PSN-160 and the
    loader now refuse more than one variant unless a list or an unpinned
    draw reaches every form's first message. They also refuse variants for
    an app that replays captures.
  - **A schedule step dropped a remembered cap.** The cap is now kept at
    factor 1 and scaled.
  - **Smaller fixes:**
    - the UDP keepalive covers back-to-back delays;
    - the schedule clock starts when the line is first asked to run;
    - `t0` entries for removed lines are pruned;
    - a leading `repeat` holding only delays is not taken as server-first.

  **Decided by the user 2026-12-02:** the default `max_concurrent` is
  multiplied by the schedule's peak factor:
  `max(1, round(rate x peak x max(10, 2 x D)))`. Without that, a scheduled
  line with long flows (D = 8 s at a x3 peak) was held below its peak by
  the default cap. Unscheduled lines and the goldens are unchanged, and an
  explicit `max_concurrent` still wins. This supersedes §9's 2026-12-01 text and the earlier task's
  Part B. The content is the same (`schedule`, `per_host_every`, the two step
  additions), with the line's `tunables` moved to T14. The low-rate spike
  (S7, §10.3) is done and sets the floor below. Every TRex call named here
  was read from the pinned release (`/opt/trex/current` on a clone of the
  generator template, v3.08, `trex_astf_profile.py`).

  *tfc diff* (`trafficgen/profile.py`, on top of T14's):
  ```diff
   @dataclass(frozen=True)
   class LineSpec:
       id: str
       from_group: str
       to_group: str
       mix: str
  -    rate_cps: float
  -    max_concurrent: int
  +    rate_cps: float                            # given, or emulated count of `from` / per_host_every
  +    max_concurrent: Optional[int]              # None -> the planner's default (below)
       tunables: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)   # T14
       variants: Mapping[str, int] = field(default_factory=dict)                 # T14 / T17a
  +    per_host_every_s: Optional[float] = None   # as written, for the status and the canvas
  +    schedule: tuple[dict[str, Any], ...] = ()  # trex_astf.normalize_schedule(raw): canonical steps
  -_LINE_KEYS = {"id", "from", "to", "mix", "rate_cps", "max_concurrent", "tunables", "variants"}
  +_LINE_KEYS = {"id", "from", "to", "mix", "rate_cps", "per_host_every", "max_concurrent",
  +              "schedule", "tunables", "variants"}
  ```
  ```yaml
  lines:
    - from: internet-users                  # 200 emulated users
      to: rack2-web
      mix: web-browse
      per_host_every: 2m                    # rate_cps = 200 / 120 s = 1.667
      schedule: [ { diurnal: { peak: 1.5, trough: 0.2, peak_at: "14:00", step: 1h } } ]
    - { from: infra-hosts, to: collector, mix: infra-telemetry, rate_cps: 15,
        schedule: [ { every: 10m, mult: [1, 0.25] } ] }
  ```

  | key | value | rule (parser, fail loud) |
  |---|---|---|
  | `rate_cps` | number > 0 | exactly one of `rate_cps` and `per_host_every` |
  | `per_host_every` | duration (`90s`, `5m`, `1h`; the per-VM driver's `_seconds`) | `rate_cps` = the `emulated[]` count of `from` / seconds, computed when parsing. Refused when `from` has no `emulated[]` entry (TRex sends only from emulated addresses). |
  | `schedule` | list | the per-VM driver's step forms, unchanged (`trex_astf.normalize_schedule`, the one copy, imported lazily). The forms are `{at: 5m, mult}` (once, from the line's start), `{every: 10m, mult: [1, .5]}` (round robin), `{daily: "14:00", mult}` (UTC) and `{diurnal: {peak, trough, peak_at, step}}`. A later step overrides an earlier one. Its errors become the parser's. |

  - **What a step's `mult` means on a line.** It is a factor on the line's
    current rate: the planned rate, or the one `update-traffic` last set.
    The factor is 1 when no step applies, and 0 pauses the line.
  - **Time of day.** `daily` and `diurnal` read UTC from the generator's
    clock.

  *Per-host spacing* (how exact `per_host_every` is). The line's client pool
  is `ASTFIPGenDist(distribution="seq")`: one cursor shared by all of a
  line's templates, with a constant inter-arrival time. So client k opens a
  flow every `count / rate_cps` seconds exactly:
  - in astf-sim, stdev 0 over 109 flows on 7 templates, and over 80 replayed
    TLS flows;
  - live on the gate, 200 users at 30 cps gave 369 gaps with mean 6.667 s
    and stdev 0.000.

  The spacing moves only with the multiplier: a cap or a schedule factor f
  stretches it by 1/f. It holds per line, so a host on two lines gets both
  lines' flows.

  *Validator.*
  ```diff
  --- engine/src/axrange/validator/catalog.py
  +    _R("TGN-080", RuleCategory.PERSONA, ERR, 4,
  +       "A line's lowest scheduled rate is at least one flow per 600 s",
  +       description="The slowest rate spike S7 held on v3.08 (design §10.3); lower needs a run longer than the "
  +                   "5-minute limit. Lowest = rate_cps x the smallest non-zero schedule factor (0 pauses).",
  +       message_template="lines[{index}]: lowest rate {cps} cps (one flow per {every}) is under one per 600 s"),
  -assert _BY_CAT[RuleCategory.PERSONA] == 27, _BY_CAT    # after T15 and T14
  +assert _BY_CAT[RuleCategory.PERSONA] == 28, _BY_CAT
  -assert sum(_BY_CAT.values()) == 149
  +assert sum(_BY_CAT.values()) == 150
  ```
  - **TGN-040 checks the peak.** The cps check is
    `sum(rate_cps x peak factor)` against `budget.cps`, and the Mbps estimate
    (on T14's resolved values) uses the peak factor too.
  - **The factors are read conservatively:** {1} plus every `mult` in the
    schedule. The peak is the largest; the lowest is the smallest non-zero
    one. A schedule never in force at 1 is over-counted, never
    under-counted.
  - **`update-traffic`'s budget check** (`tfc.update_line_rate`) also uses
    the line's peak factor.
  - **TGN-080 takes the code** the 2026-12-01 text gave the tunables rule,
    which is now T14's TGN-110..130.

  *Planner.*
  - A document line carries `schedule` (canonical steps) only when the line
    has one, so both golden plans stay byte-identical.
  - `cps_scale` is computed as now. It depends on the template rates, not on
    the schedule: S7 ran TRex multipliers down to 0.000244 (scale 4096).
  - **`max_concurrent`'s default moves from the parser to the planner** and
    becomes `max(1, round(rate_cps x max(10, 2 x D)))`. D is the line's
    longest planned flow time in seconds: the sum of its delays, with jitter
    at its maximum, times `repeat`.
  - Today's longest D is under 1 s (`http-session`, 2 x 200 ms), so the
    default is unchanged at `rate x 10`. Without the change, a 10-round
    session 1.5 s apart (D = 15 s) would be throttled by the old default.

  *Line controller* (`guest_tg.py`).
  - `mult_at` is copied in verbatim, and a test asserts its source equals
    `personas.drivers.trex_astf.mult_at` (`render_controller` already
    embeds it in the per-VM controller).
  - Per line, the controller keeps `t0` in the state directory, with a hash
    of the schedule's canonical steps. `t0` survives a controller restart
    and a T14-R reload; it resets when the schedule changes or the line is
    removed.

  ```diff
  --- engine/src/axrange/trafficgen/guest_tg.py
  +def mult_at(steps, base, elapsed_s, utc_sec_of_day):   # verbatim: personas/drivers/trex_astf.py
  +    ...
                   rec = {"state": want["state"], "mult_desired": want["mult"], ...}
  +                sched = lines[lid].get("schedule") or []
  +                t0 = self._t0(lid, sched)               # STATE_DIR/t0.json {lid: [t0, sha(sched)]}
  +                factor = mult_at(sched, 1.0, now - t0, int(now % 86400)) if sched else 1.0
  +                rec["schedule_factor"] = factor
  -                m_eff = capst["m"] if capst else want["mult"]
  +                m_eff = capst["m"] if capst else want["mult"] * factor
  ```
  - The existing `max_concurrent` and Mbps caps act on `want x factor`.
    TRex gets `m_eff / cps_scale` through `update`, which acts within 5 s
    (S6).
  - A factor of 0 stops the profile, which stays loaded and has its open
    flows cut. A later factor above 0 starts it again.
  - The status (`GET /api/tfc`, `lines[lid]`) gains `schedule_factor`. That
    map is passed through, so no DTO changes.

  **The controller update must reach running generators.** Today
  `provision-generator` pushes a new `tg.py` but restarts the controller
  only when TRex's config changed or the controller is down. That is §10.3's
  open item. T16 closes it: provision also restarts the controller when
  `tg.py`'s content changed. Every line on that generator then reloads once.
  That happens on an engine upgrade, never on a parameter change.

  *Step language for in-flow cadence* (apps' `program:`; checked with
  `astf-sim --full`, §10.3):

  | step | maps to (v3.08) | rule |
  |---|---|---|
  | `delay_ms: <ms or {t}>` | client `ASTFProgram.delay(usec)` | unchanged |
  | `delay_ms: {ms: <ms or {t}>, jitter: <ms or {t}>}` | client `delay_rand(min_usec, max_usec)`, uniform over [ms, ms + jitter] | jitter 0 renders a plain `delay`. An app adopts it by keeping its `think_ms` and adding `think_jitter_ms` (default 0), so it plans byte-identically, keeps its tunable's meaning, and needs no rule pairing two values. |
  | `repeat: {times: <n or {t}>, steps: [...]}` | both programs: `set_var("r0", n)`, `set_label("r0:")`, the mirrored body, `jmp_nz("r0", "r0:")`. `jmp_nz` decrements and jumps while non-zero, so the body runs n times. | One per program, not nested. The body may hold any step except `repeat`. 1 <= n <= 10000, and n = 1 renders the body inline (byte-identical adoption). The Mbps estimate and D multiply the body by n. |
  | (implicit, UDP) | `set_keepalive_msg(msec)` first in both programs | A UDP program with any delay gets its longest delay (jitter included) + 5 s. Without it, every flow is dropped at the first long gap (astf-sim: `udps_keepdrops` 17 of 17 with 6-7 s gaps). No UDP program has a delay today, and it is added in the generator, not the document. |

  ```diff
  --- engine/src/axrange/trafficgen/apps.py
  -_ACTIONS = (..., "recv", "delay_ms")
  +_ACTIONS = (..., "recv", "delay_ms", "repeat")
  ```
  - `render_steps` renders a jittered delay as `{"delay_ms": [lo, hi]}` and
    a repeat as `{"repeat": n, "steps": [...]}`. The generic profile
    (`astf_profile._program_pair`) maps those to the calls above.
  - `first_client_message` looks into a leading `repeat`, so l7 association
    and PSN-150 see the same first bytes.
  - With T14, a line can set `think_ms`, `think_jitter_ms` or a `times`
    tunable like any other value. With T17a, these can be drawn per variant.
  - **Adopted in T16, byte-identical at defaults:** `http-session`,
    `rest-api-call` and `sql-query` gain `think_jitter_ms` (default 0). No
    shipped app gains a `repeat` yet; it is for apps that loop (say
    `sql-query`'s queries, once T17a lets the count be a tunable).

  *API.*
  ```diff
  --- engine/src/axrange/api/dtos.py
   class TrafficLineDTO(BaseModel):
  -    rate_cps: float
  +    rate_cps: Optional[float] = None                  # exactly one of rate_cps / per_host_every
  +    per_host_every: Optional[str] = None              # a duration: "90s", "5m", "1h"
  +    schedule: Optional[list[dict[str, Any]]] = None   # the per-VM driver's step forms
  ```
  - Lines are dumped with `exclude_none`, so an existing body reaches the
    parser unchanged.
  - `POST /api/deploys/{id}/traffic-lines/{line}` keeps taking `rate_cps`.
    For a `per_host_every` line, the new rate replaces the computed one
    until the next apply, as for any line.

  *Canvas: contract only (no canvas code here).*
  - Today a canvas edit rewrites the whole `lines:` block from {id, from,
    to, mix, rate_cps, max_concurrent} (`edit/tfc.ts` `blockLines`).
  - That rewrite drops `tunables`, `variants` and `schedule`.
  - It also skips, and so deletes, a line that has no `rate_cps`.

  Contract line for `ui/src/features/edit-canvas/SPEC.md`, added with T14's:
  > - The canvas keeps every line key it does not edit (`tunables`,
  >   `variants`, `schedule`, `per_host_every`) byte for byte. A
  >   `per_host_every` line is shown with its computed rate and is read-only
  >   in the rate column. Schedules stay hand-written or cast-written until
  >   a canvas prompt adds them.

  Until that canvas prompt lands, a hand-written schedule or override
  survives only if nobody edits that profile's lines on the canvas.
  `trafficgen/SPEC.md` will say so.

  *Deploy gate (T16 part).* Same hard limits: at most 200 cps, 100 Mbps and
  5 minutes, stopping on router or host CPU above 90 %. The gate profile
  gets:
  - one `per_host_every` line, its rate shown in the status;
  - one scheduled line (`every: 1m, mult: [1, 0.25]`), where the status's
    `schedule_factor` and `cps_now` follow within 5 s of each step;
  - `rest-api-call` with `think_jitter_ms` set (T14), its connection
    durations spread in the Zeek path's `conn.log`.

  *Tests:*
  - **Parser:**
    - `per_host_every`: durations; exactly one of the two keys; `from` not
      emulated; the computed rate;
    - each schedule form and error;
    - the planner's `max_concurrent` default, unchanged for every shipped
      app.
  - **Validator:** TGN-040 at the peak; TGN-080 at and under the floor;
    `update_line_rate` at the peak; the rule-count asserts.
  - **Planner:** `schedule` in the document only when set; both goldens
    unchanged; a `per_host_every` line equal to a `rate_cps` line plans the
    same document.
  - **Steps:**
    - a jittered delay becomes `delay_rand`, and jitter 0 becomes `delay`;
    - `repeat` becomes `set_var` / `set_label` / `jmp_nz` on both programs
      (fake API call log), and `times: 1` renders inline;
    - nested or second repeats are refused;
    - UDP keepalive is added only when there is a delay;
    - a leading repeat's first message is found;
    - the Mbps estimate and D are multiplied by n;
    - the three adopting apps' goldens are unchanged.
  - **Controller** (faked TRex):
    - the factor reaches `update`;
    - factor 0 stops and a later factor above 0 starts;
    - `t0` is kept across a controller restart and a reload, and reset on a
      schedule change;
    - `mult_at`'s source matches the driver's.
  - **Provision:** the controller restarts when `tg.py` changed and not
    otherwise.

  *Cost:* about 1 day for the schema, validator, planner, controller and
  provision fix; about ½ day for the two steps, the three app adoptions and
  their tests; then the live gate.
- **T17 No site value in a program.** Anything a site would differ on (server
  banner, headers, names, sizes) is a declared tunable with a default, never
  a literal in a program or a generator script. Example to fix:
  `http-browse` hard-codes `Server: nginx/1.22.1` and its Accept headers.
  **Agreed 2026-12-01.**

  *Built 2026-12-01 (text programs), one commit per app, byte-identical at
  defaults (the phase-2 golden and a new golden of the batch-1 gate profile,
  which carries every catalog app, are unchanged):* `http-browse`
  (`server_banner`, `accept`, `accept_language`, `page_title`),
  `http-session` (the six paths, `server_banner`, `accept`,
  `accept_language`, `page_title`, `cookie_name`), `rest-api-call`
  (`user_agent`, `api_path`), `smtp-send` (`mail_domain`, `server_banner`,
  `size_limit`), `syslog-msg` (`cron_command`, `app_name`, `sd_id`).
  `tls-session` needs no change: its site values (SNI list, page size) are
  data in `snis.txt`; what else the build fixes is invisible inside TLS (the
  path) or must stay (the lab CA's name, the curl/OpenSSL client).

  *Not expressible today, so still literal:* values inside binary programs
  (`dns-lookup` names, answers and SOA; `snmp-poll` community and sysDescr;
  `ldap-search` bind DN, password, base DN, account and the returned entry;
  `sql-query` server version, user, database, table and column names, query
  text and rows; `ntp-sync` stratum, poll and refid), and text whose length a
  header states (the `http-session` login body, `rest-api-call`'s JSON
  bodies). The step language fills placeholders in text only, and a text
  value cannot move a BER, DNS, MySQL or Content-Length length field.

  **T17a (signed off by the user 2026-12-02 as amended; not built): byte
  templates, and per-variant randomness.** Built after T15, before T14.

  *Built 2026-12-02* as below (`trafficgen/parts.py`, `trafficgen/draws.py`):
  - The five binary apps and the two length-stated HTTP bodies are byte
    templates; every form rendered byte for byte as before, and both golden
    plans are unchanged. The four `gen_program.py` scripts are removed.
  - New tunables: `dns-lookup` 30 (names, answers, SOA, TTL, seven
    transaction ids), `snmp-poll` 3, `ntp-sync` 10, `ldap-search` 10,
    `sql-query` 10, `http-session` 4 (session id, login form),
    `rest-api-call` 3 (customer and order id, currency).
  - Drawn per variant: `dns-lookup`'s transaction ids, `snmp-poll`'s
    request id (kept in 0x01000000..0x7fffffff, so the 4-byte BER INTEGER
    stays minimal and positive), and `ntp-sync`'s client transmit fraction
    (the reply's origin echoes it). Every app keeps `variants: 1`.
  - Settled in the build:
    - a tunable filling an integer part must declare `min` / `max` inside
      the width, and every program must render at its defaults when it
      loads, so a bad value is caught early;
    - `log` draws are log-uniform by octave (a bit length uniform over the
      range's, then uniform inside it), integer-only, so they are the same
      on every host;
    - a TLS repeat keeps the first capture's bare name (`<sni>--tls12`)
      and suffixes the rest (`--tls12--2`, ...), so today's forms keep
      their names.
  - What stays literal: protocol constants (OIDs, LDAP attribute and MySQL
    column names, flags) and sample data (`sql-query`'s ten rows,
    `rest-api-call`'s order items).
  - No capture was rebuilt: every `snis.txt` count is 1.

  *Byte templates.* Two step actions, `send_bytes` and `reply_bytes`, whose
  value is a list of parts rendered at plan time into the `send` / `reply`
  hex the generic profile already plays (nothing changes in the generator
  VM, the profile or the l7 association, which all see rendered bytes):

  ```diff
  --- engine/src/axrange/trafficgen/apps.py
  -_ACTIONS = ("send", "reply", "send_text", "reply_text", "recv", "delay_ms")
  -_PADDABLE = ("send", "reply", "send_text", "reply_text")
  +_ACTIONS = ("send", "reply", "send_text", "reply_text", "send_bytes", "reply_bytes",
  +            "recv", "delay_ms")
  +_PADDABLE = ("send", "reply", "send_text", "reply_text", "send_bytes", "reply_bytes")
  ```

  | part | renders as | rule |
  |---|---|---|
  | `{hex: "<hex or {t}>"}` | the bytes | non-empty hex; a `{t}` value must be hex |
  | `{text: "<string>"}` | UTF-8 after `{tunable}` substitution | as `send_text` |
  | `{u8\|u16\|u32: <n or "{t}">}` | unsigned, big-endian | the value fits the width, checked at plan time |
  | `{u16le\|u24le\|u32le: <n or "{t}">}` | unsigned, little-endian | for MySQL headers |
  | `{ipv4\|ipv6: "<address or {t}>"}` | packed address | a valid address |
  | `{dns_name: "<name or {t}>"}` | DNS labels, uncompressed, root-terminated | labels <= 63, name <= 255 |
  | `{ber: "<tag hex>", parts: [...]}` | tag, BER definite length, the parts | for SNMP and LDAP; length <= 65535 |
  | `{group: <name>, parts: [...]}` | the parts, with a name | names unique within one step |
  | `{len: <group>, as: u8\|u16\|u24le\|u32\|lenenc\|ber\|dec}` | the named group's length in that encoding (`dec`: ASCII digits, for Content-Length) | the group is in the same step |

  Example: `snmp-poll`'s GetRequest, community and request id tunables
  (rendered at today's defaults it is byte for byte the generator's output):
  ```yaml
  - send_bytes:
      - ber: "30"
        parts:
          - { ber: "02", parts: [ { hex: "01" } ] }              # version 2c
          - { ber: "04", parts: [ { text: "{community}" } ] }
          - ber: "a0"
            parts:
              - { ber: "02", parts: [ { u32: "{request_id}" } ] }
              - { ber: "02", parts: [ { hex: "00" } ] }
              - { ber: "02", parts: [ { hex: "00" } ] }
              - { ber: "30", parts: [ { ber: "30", parts: [ { hex: "06082b06010201010100" }, { hex: "0500" } ] } ] }
  ```

  *Variants.* TRex v3.08 plays fixed buffers per template: read from the
  pinned release's `ASTFProgram`, no command changes payload bytes per flow.
  Per flow only timing (`delay_rand`), the client address (`ASTFIPGenDist`
  `seq` / `rand`) and TRex's own source port and TCP sequence number vary;
  `set_next_template` / `exec_template` chain flows, they do not vary them.
  So randomness is drawn at plan time: an app's form on a line is rendered
  as V variants, each its own template with its own drawn values.

  ```diff
  --- engine/src/axrange/trafficgen/apps.py
   @dataclass(frozen=True)
   class Tunable:
       name: str
       default: Any
       min: Optional[float] = None
       max: Optional[float] = None
       choices: tuple[Any, ...] = ()
  +    draw: Optional[dict[str, Any]] = None    # a per-variant value; variant 0 keeps `default`
   @dataclass(frozen=True)
   class TrafficApp:
       ...
  +    variants: int = 1                        # variants per form on a line (a line may set its own, T14)
  -_APP_KEYS = {..., "source", "tunables", "provenance"}
  +_APP_KEYS = {..., "source", "tunables", "provenance", "variants"}
  ```
  ```yaml
  tunables:
    txid:       { default: 23100, min: 0, max: 65535, draw: { int: [0, 65535] } }
    session_id: { default: "6f1c2e9a4b7d40c3a8e5f2b1d9c07e64", draw: { text: 32, chars: hex } }
    scramble:   { default: "3a5f2c7e41316b265d2f6e4c3b7a215e56294d33", draw: { hex: 20 } }
    page_bytes: { default: 12288, min: 512, max: 1048576, draw: { int: [4096, 65536], dist: log } }
  variants: 1
  ```

  | `draw` | value per variant | rule |
  |---|---|---|
  | `{int: [lo, hi]}`, optional `dist: uniform \| log` | an integer in [lo, hi]; `log` is log-uniform, for sizes | inside the tunable's `min` / `max`; excludes `choices` |
  | `{text: n, chars: hex \| alnum \| digits \| upper}` | n characters from the set | 1 <= n <= 256 |
  | `{hex: n}` | n random bytes as hex, for `{hex: "{t}"}` parts | 1 <= n <= 256 |

  - *Variant 0 is the defaults*, so `variants: 1` (every shipped app) plans
    exactly today's bytes; variants 1..V-1 draw every tunable that has a
    `draw`. A tunable the line sets (T14) is pinned: not drawn.
  - *Deterministic:* draws come from SHA-256 over (line id, app, form,
    variant, tunable, attempt) in counter mode, not from Python's `random`,
    so a profile plans the same bytes on any host and Python version; the
    golden plans and "the same imprint cast twice gives the same profile"
    hold.
  - *Shares:* each variant gets its form's share / V (T15's weighted lists
    refine this).
  - *Server association:* a form's variants share its port and server
    range, so they must differ in the client's first message within 8
    offsets (PSN-150's rule). The planner re-draws a colliding variant
    (attempt + 1, up to 16) and fails the plan, naming the app, when the
    first message holds no drawn value. HTTP's first request carries none
    by nature; HTTP apps vary through a list (T15: paths) or a drawn cookie
    in the first request. A server-first app (SMTP, MySQL) cannot have
    variants on one server range: the loader refuses `variants` > 1 there
    and T14's validator refuses a line asking for it (splitting the server
    pool across variants is possible in ASTF and left for later).
  - *Ceilings:* V <= 32 per app per line; a line's templates (forms x
    variants over its mix) <= 128, the most one line has run with no
    rate-ratio abort and CPU per flow, not per template (§10.3); the
    per-generator figure is T15's. Every template keeps >= 0.5 cps through
    `cps_scale`, as now.
  - *Not per flow:* the flows of one variant repeat its bytes; with V
    variants a sensor sees V payloads in rotation. Per-flow change stays
    timing (T16's random delay) and addresses.
  - *TLS corpus:* `snis.txt` gains a third column, captures per SNI and
    version (default 1), and `build_corpus.sh` records each as its own form
    (`<sni>--tls13--<k>`) with its own ClientHello random, session id and key
    share: today every flow of an SNI replays one handshake, the most visible
    repeat in the batch. The forms tell themselves apart by the random bytes.
  - *What it buys discovery:* spread in bytes per flow (sizes drawn per
    variant instead of one value) and, with T15's lists, several names per
    app. Payload uniqueness itself is not read by discovery; it is for a
    person or an IDS looking at the twin.

  *Loader:* the parts table's rules; every `{name}` in a part is a tunable or
  peer placeholder; a `draw` within the tunable's bounds; `variants` 1..32,
  and 1 for a server-first app. *Planner:* renders parts with the rest of the
  program, expands forms x variants, and the mirrored `recv` counts follow
  the rendered lengths, as now. *Proof per app:* each binary app is rewritten
  as byte templates with tunables defaulting to today's literals, both golden
  plans stay byte-identical, and the `gen_program.py` scripts are then
  removed (they would otherwise be the literals' second home). *Tests:* a
  draw's value is pinned (stability), variant 0 equals the defaults, a
  collision is re-drawn, a server-first app refuses variants, the ceilings.
  *Cost:* about 1 day for the renderer, loader and tests; about 1 day to
  rewrite the five binary apps and the two HTTP bodies; about 1 day for
  variants, the draws and the TLS repeat column.

### 14.4 Acceptance follows the discovery engine

An app is not accepted on "a Zeek log appears". It passes when the discovery
ingest plugin that produced the twin's imprint labels the app's flows as the
intended protocol, with the fields discovery reads.

| Imprint came from | Check the app through |
|---|---|
| axquery | axquery, on the sensor the tap feeds |
| pcap | the Zeek path (`zeekrun`) |
| SIEM | the SIEM plugin's rows, where a twin-side source exists; otherwise the nearest of the two above, stated |

Zeek over a capture file may stay as a fast developer pre-check. The engines
label protocols differently, so the check reuses the cast's sensor-label
alias table (`_IR_PROTO_ALIASES`) rather than a second mapping. This replaces
the per-app "Zeek log" criterion used in spike A4 and the phase 2 gate for
all new apps; §12's rediscover-and-diff check is the same idea at twin scale.

### 14.5 What tuning can and cannot do

- A metadata-only source (axquery, SIEM) can fill parameters but cannot
  yield a new app: there is no payload to learn a grammar from.
- A pcap source may later yield site-specific apps from scrubbed flows
  (phase 5, not started).
- The TLS capture corpus sits between the layers: the build tool is written
  once; the captures are rebuilt per site from the discovered SNI list,
  signed by the lab CA. A real certificate, chain or key is never used.

### 14.6 App backlog

First batch (task prompt `traffic-apps`, 2026-11-30): `smtp-send`,
`syslog-msg`, `snmp-poll`, `ntp-sync`, `dns-lookup` variants, `http-session`,
`ldap-search`, and `tls-session` as a per-SNI corpus; mixes `mail`,
`infra-telemetry`, `name-resolution`. Next: `modbus-poll`, `mqtt-pubsub`,
`postgres-query`, `imap-session`, `ssh-session` (replay), `opcua-session`,
`dnp3-poll`, `netflow-export`. Not suited to ASTF: Kerberos, SMB/RPC/DRSUAPI,
multicast and broadcast chatter, FTP data and TFTP.

### 14.7 Acceptance record and Zeek vs axquery gaps (running list)

**First engine-matched acceptance (2026-12-01, §14.4).** `three-tier-dc-manual`
is manual, so every app was read through both engines on dev45: the
`trafficgen-batch1` profile (plus an `api-east-west` line), about 4 minutes of
traffic, a 30 s capture of the twin's four tap feeds read by
`aximprint ingest --plugin pcap` (Zeek 8.0), and the same 30 s read from
XPress-SW-Reader by `aximprint ingest --plugin axquery`, both with
`--scope 10.200.0.0/16 --scope 10.250.0.0/16`. Intended labels come from the
cast's `_IR_PROTO_ALIASES`, looked up by the app's port (the cast's own join)
and by its declared `proto`. Evidence: `~/.axrange/gate-trafficgen-batch1/acceptance/`.

- Intended on both engines: `dns-lookup`, `http-browse`, `http-session`,
  `ldap-search`, `ntp-sync`, `rest-api-call` (by declared `proto: http`; the
  cast's port table has no 8080), `smtp-send`, `snmp-poll`, `syslog-msg`,
  `tls-session`. Flows the Zeek path leaves unlabelled are cut by the capture
  (G11), never by the app.
- **`sql-query`.** Zeek labels it `mysql`, axquery `other`. The alias
  table had no MySQL entry; by the user's call (2026-12-01) it now maps
  `mysql` to Zeek's `mysql` (and 3306 to `mysql` in the cast's port table,
  which the table's invariant requires), so the Zeek path is intended. To
  see what axquery calls genuine MySQL, a real `mariadb` 10.11 client on
  rack1-db ran 40 plain sessions (login, `SELECT VERSION()`, `SHOW
  DATABASES`, one `information_schema` query) against the real MariaDB on
  rack3-db across the tap, 18:20:56-18:21:57 UTC: **axquery labels all 40
  `other`, the Zeek path all 40 `mysql`.** This axquery build names no
  MySQL, so the app's `other` is what real MySQL looks like there; no byte
  change can earn a label. (rack3-db was opened for the run with a
  temporary bind address and user, then put back.)
- **Twin finding, not an engine gap:** the twin's real MySQL path never
  runs. The DB hosts' `mariadb-server` keeps Debian's `bind-address =
  127.0.0.1` although the te declares `listen: 3306`, and the web hosts have
  no MySQL client, so the `web-tier` persona's declared 3306 traffic to
  `db-tier` cannot happen (no 3306 flow in five hours on axquery).

**Deploy gate of T14-T17a (dev45, 2026-12-02, after the code review's
fixes).** Twin `three-tier-dc-manual-9ec60e20`.
`catalog/twins/three-tier-dc-manual/tfc/trafficgen-gate2.yaml` is the batch-1
profile plus one line per new feature:
- a `tunables` override on name-resolution: `intranet_name:
  payroll.corp.example`, `intranet_ip: 203.0.113.77`;
- `variants: {dns-lookup: 2}` on the same line;
- `per_host_every: 10s` on web-browse;
- `schedule: [{every: 1m, mult: [1, 0.25]}]` on infra-telemetry;
- `think_ms: 200, think_jitter_ms: 800` on api-east-west.

Evidence is in `~/.axrange/gate-trafficgen-templates/`.

- **Deploy:** exit 0 in 3 min 20 s, three generators, all 7 lines running at
  plan. Web-browse ran at 20.0 cps from `per_host_every` (200 users / 10 s);
  the DNS line plays 14 templates (7 forms x 2 variants).
- **Schedule, live:** the controller's `schedule_factor` went 0.25 (3.46
  cps), then 1.0 (14.8 cps) a minute later, against 15 cps planned.
- **T14-R, live:** a re-apply with only the DNS override changed took 35 s.
  The DNS line was reloaded (its counter restarted at 283); the other six kept
  counting (sql-oltp 4,195 to 5,134, web-browse 4,501 to 5,474), and the
  scheduled line kept its phase.
- **Variants, live:** Zeek's `dns.log` shows exactly two transaction ids per
  form: the default and one drawn (for example `payroll.corp.example` A 23100
  and 6870).
- **Jitter, live:** rest-api-call connections lasted 0.2 to 1.0 s (median
  0.597 s, stdev 0.234 s; uniform 200 + 0..800 ms predicts 0.6 and 0.231).
  Two flows read 3 ms, but they have no SYN and started before the capture.
- **The loop fix, astf-sim on a gate generator:**
  - an HTTP keep-alive session looping 3 requests with jittered think time:
    25 connections, bytes balanced both ways (4,850 and 5,475), all `SF`, 5
    requests per connection in order in `http.log`;
  - a UDP exchange looping 4 rounds with 6 s gaps: 60 packets each way, no
    keepalive drops.
- **Limits:** about 4.5 min of traffic, at most 90 cps planned. Host CPU
  peaked at 40.1 %, routers at 5.6 % of a core, generators at 72 %; the
  watchdog never tripped. The sensor received 87,807 packets in the 60 s
  window.
- **After:** the gate deploy was destroyed (no generators remain) and
  `tfc/default.yaml` was re-applied (`tfc-three-tier-dc-manual-9ec60e20-8c0a9bc2`).
- **Through the engines** (the 60 s window, both plugins, `--scope` as in
  §14.4):
  - **The override is visible in both.** axquery shows `dns_query:
    payroll.corp.example` on 453 flows. The Zeek path shows it as a DNS
    identity (`payroll.corp.example` -> 203.0.113.77, and on AAAA) that
    `--scope` drops, because the answer is outside the twin (G3).
  - Every other row matches the first acceptance: 10 of 11 apps as
    intended in each engine; sql-query is `other` on axquery (G2).
  - The rewritten byte-template apps carry the same fields as before
    (SNMP community and sysDescr, LDAP base and filter, NTP stratum).

| app | engine | label reported (flows) | fields populated | verdict |
|---|---|---|---|---|
| dns-lookup | axquery | `dns` 1200 | port 53/udp; bytes out/in median 84/100; dns_query: payroll.corp.example (453), mail.corp.example (226), files.corp.example (214), … | intended (table: dns) |
| dns-lookup | Zeek path | `dns` 1179 | port 53/udp; bytes out/in median 38/54; query names only via DNS identity (A/AAAA answers): files.corp.example, mail.corp.example, payroll.corp.example; kept by --scope 0 | intended (table: dns) |
| http-browse | axquery | `http` 762 | port 80/tcp; bytes out/in median 767/8967; http_host: rack2-web (762) | intended (table: http) |
| http-browse | Zeek path | `http` 747, `(none)` 18 | port 80/tcp; bytes out/in median 269/8299; host: rack2-web (1396); uri: /index.html (747), / (109), /static/css/site.css (108), …; method: GET (1288), POST (108); status_code: 200 (1301), 302 (109) | partly (747/765) (table: http) |
| http-session | axquery | `http` 110 | port 80/tcp; bytes out/in median 5120/333762; http_host: rack2-web (110) | intended (table: http) |
| http-session | Zeek path | `http` 109 | port 80/tcp; bytes out/in median 1752/318508; host: rack2-web (1396); uri: /index.html (747), / (109), /static/css/site.css (108), …; method: GET (1288), POST (108); status_code: 200 (1301), 302 (109) | intended (table: http) |
| ldap-search | axquery | `ldap` 300 | port 389/tcp; bytes out/in median 575/633; ldap_base_dn: DC=corp,DC=example (300) | intended (table: cldap, ldap, ldap_tcp, ldap_udp) |
| ldap-search | Zeek path | `ldap_tcp` 295 | port 389/tcp; bytes out/in median 217/275; base_object: DC=corp,DC=example (295); filter: (&(objectClass=user)(sAMAccountName=j.do (295); opcode: bind simple (295), unbind (295); object: CN=svc-portal,OU=Service Accounts,DC=cor (295) | intended (table: cldap, ldap, ldap_tcp, ldap_udp) |
| ntp-sync | axquery | `ntp` 86 | port 123/udp; bytes out/in median 94/94 | intended (table: ntp) |
| ntp-sync | Zeek path | `ntp` 86 | port 123/udp; bytes out/in median 48/48; version: 4 (172); mode: 3 (86), 4 (86); stratum: 0 (86), 2 (86) | intended (table: ntp) |
| rest-api-call | axquery | `http` 300 | port 8080/tcp; bytes out/in median 1041/796; http_host: api-servers (300) | intended (table: http) |
| rest-api-call | Zeek path | `http` 295, `(none)` 2 | port 8080/tcp; bytes out/in median 613/508; host: api-servers (585); uri: /api/v1/orders (295), /api/v1/orders/90413 (290); method: POST (295), GET (290); status_code: 201 (295), 200 (290) | partly (295/297) (table: http) |
| smtp-send | axquery | `smtp` 300 | port 25/tcp; bytes out/in median 5125/1026 | intended (table: smtp) |
| smtp-send | Zeek path | `smtp` 295 | port 25/tcp; bytes out/in median 4207/318; helo: ws-0142.corp.example (295); mailfrom: j.doe@corp.example (295); rcptto: it-reports@corp.example (295); subject: Weekly status (295) | intended (table: smtp) |
| snmp-poll | axquery | `snmp` 85 | port 161/udp; bytes out/in median 90/170 | intended (table: snmp) |
| snmp-poll | Zeek path | `snmp` 82 | port 161/udp; bytes out/in median 44/124; version: 2c (82); community: corp-ro (82); display_string: Linux sw-access-01 6.1.0-28-amd64 #1 SMP (82) | intended (table: snmp) |
| sql-query | axquery | `other` 1200 | port 3306/tcp; bytes out/in median 813/1037 | NOT intended (table: mysql) |
| sql-query | Zeek path | `mysql` 1180 | port 3306/tcp; bytes out/in median 245/539 | intended (table: mysql) |
| syslog-msg | axquery | `syslog` 237 | port 514/udp; bytes out/in median 149/0 | intended (table: syslog) |
| syslog-msg | Zeek path | `syslog` 233 | port 514/udp; bytes out/in median 0/0; facility: CRON (150), LOCAL0 (83); severity: INFO (233) | intended (table: syslog) |
| tls-session | axquery | `tls` 328 | port 443/tcp; bytes out/in median 1118/16268; sni: intranet.corp.example (96), sso.corp.example (82), wiki.corp.example (76), …; cert_issuer: axrange lab CA (168); cert_subject: intranet.corp.example (54), sso.corp.example (48), wiki.corp.example (34), … | intended (table: quic, ssl, tls) |
| tls-session | Zeek path | `ssl` 324, `(none)` 4 | port 443/tcp; bytes out/in median 480/15270; server_name: intranet.corp.example (94), sso.corp.example (82), wiki.corp.example (75), …; version: TLSv12 (167), TLSv13 (159) | partly (324/328) (table: quic, ssl, tls) |

**Gaps between the two engines**, measured on the same traffic; added to as
later steps find more:

| # | What | Zeek path (`pcap` / `zeek` plugin) | axquery plugin | Consequence, status |
|---|---|---|---|---|
| G1 | Label spelling | TLS `ssl`, LDAP `ldap_tcp` | TLS `tls`, LDAP `ldap` | covered by `_IR_PROTO_ALIASES` |
| G2 | MySQL | `mysql` (alias added 2026-12-01) | `other` (unidentified), on the TRex bytes and on 40 genuine MariaDB 10.11 sessions alike | axquery names no MySQL: a cast from axquery cannot tell a MySQL edge from any unnamed TCP; the Zeek path can |
| G3 | DNS query names | only as name -> address bindings from A/AAAA answers; PTR, SRV and NXDOMAIN carry none; dropped by `--scope` when the answer is outside the twin (`dns-lookup` answers are 203.0.113.x / 2001:db8::, so none survive) | `dns_query` on every DNS flow, every qtype | a Zeek-path imprint at twin scope learns no names from `dns-lookup` at its defaults. Since T17a the answers are tunables, so a line can give an in-twin answer address; that this keeps the name through `--scope` is not yet tested |
| G4 | HTTP fields | host, uri, method, status, user agent, referrer, body lengths, MIME types, file names; the `Server:` header as software inventory (`nginx/1.22.1`) | Host only (`http_host`) | a path, user agent or banner is visible through Zeek only; an axquery imprint can fill Host and nothing else |
| G5 | TLS fields | SNI and version per connection; certificate subject and issuer once per server (`known_certs`), not per flow; JA3/JA3S empty | SNI per flow; certificate issuer and subject on TLS 1.2 flows only (1.3 encrypts the certificate: 129 of 243); no version | TLS version reaches discovery through Zeek only |
| G6 | LDAP fields | base, filter, scope, result count, bind DN, operations | base DN only | filter and bind DN through Zeek only |
| G7 | SMTP, SNMP, NTP, syslog fields | SMTP helo, from, to, subject; SNMP version, community, sysDescr; NTP version, mode, stratum; syslog facility, severity, message | none beyond label, ports, sizes | these apps' tunables are visible through Zeek only |
| G8 | Byte counts | L4 payload (DNS 39 B out) | frame bytes (DNS 85 B out: +46 per packet); TCP likewise (http-browse 269 vs 767 B out) | size features are engine-specific; a rediscover-and-diff (§12) must not compare raw bytes across engines |
| G9 | One-way UDP bytes | Zeek writes `orig_bytes` `-` on a single-datagram `S0` flow and the plugin reads `-` on `S0` as 0, so every syslog flow reads 0 B | 149 B out | the plugin's "S0 exchanged nothing" holds for TCP, not one-way UDP; open, discovery side |
| G10 | Where names attach | to records keyed on the server's address and port, not to the flow: two apps on one server port (`http-browse`, `http-session` on rack2-web:80) are told apart by content (uri) only | hints ride on each flow | per-app attribution is direct on axquery, by content on Zeek |
| G11 | Window edges | a capture loses the label on flows already open when it began; feeds merged from two vantage points lose it on flows whose SYN order is lost (27 of 830 web flows; none on the single bidirectional feed) | every flow overlapping the window, whole and labelled | capture method, not app bytes; take the pcap path from one bidirectional feed per path where possible |
| G12 | ARP | none | ARP as flows (`arp`, port 0): 244 to emulated addresses in 20 s | edge census differs by engine |
| G13 | Vantage | none unless `--vantage` is given | from the source (`XPress-SW-B/XPress-SW-A:12`) | — |
